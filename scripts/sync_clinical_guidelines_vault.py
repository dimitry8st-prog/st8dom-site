"""Обновляет GitHub-реестр и Obsidian-заметки из официального API Минздрава."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clinical_guidelines import (
    GUIDELINE_SPECIALTIES,
    OFFICIAL_SOURCES,
    SNAPSHOT_SCHEMA_VERSION,
    SourceDeferredError,
    _canonical_hash,
    _http_status,
    _minzdrav_payload,
    _official_url,
    _parse_date,
    classify_guideline_specialties,
    failure_phase,
    fetch_aao_hnsf_guidelines,
    fetch_minzdrav_page,
    is_neurology_or_neurosurgery,
)

REGISTRY_PATH = ROOT / "data" / "clinical_guidelines.json"
VAULT_DIR = ROOT / "obsidian-vault" / "Клинические рекомендации" / "Входящие"


def _yaml_string(value) -> str:
    return json.dumps(str(value or ""), ensure_ascii=False)


def _safe_filename(source_key: str, external_id: str) -> str:
    stem = re.sub(r"[^0-9A-Za-zА-Яа-я_-]+", "-", f"{source_key}-{external_id}")
    return f"{stem.strip('-')[:140]}.md"


def render_obsidian_note(item: dict) -> str:
    """Создаёт детерминированную заметку без медицинской интерпретации AI."""
    fields = {
        "type": "clinical-guideline",
        "review_status": "needs-human-review",
        "source_key": item["source_key"],
        "external_id": item["external_id"],
        "title": item["title"],
        "organization": item.get("organization"),
        "version": item.get("version"),
        "published_on": item.get("published_on"),
        "codes": item.get("codes"),
        "specialties": item.get("specialties"),
        "specialty_tags": ",".join(item.get("specialty_tags") or []),
        "official_url": item["url"],
        "source_status": item.get("status", "active"),
    }
    frontmatter = "\n".join(f"{key}: {_yaml_string(value)}" for key, value in fields.items())
    specialty_tags = item.get("specialty_tags") or []
    profile_tags = ", ".join(
        GUIDELINE_SPECIALTIES[slug].casefold()
        for slug in specialty_tags
        if slug in GUIDELINE_SPECIALTIES
    )
    return (
        f"---\n{frontmatter}\n"
        f"tags: [клинические-рекомендации, {profile_tags or 'другой-профиль'}, на-проверку]\n"
        "---\n\n"
        f"# {item['title']}\n\n"
        "## Официальная карточка\n\n"
        f"- Источник: [{OFFICIAL_SOURCES[item['source_key']]['name']}]({item['url']})\n"
        f"- Организация: {item.get('organization') or 'не указана'}\n"
        f"- Версия: {item.get('version') or 'не указана'}\n"
        f"- Коды МКБ: {item.get('codes') or 'не указаны'}\n\n"
        "## Рабочие заметки\n\n"
        "> Заполняются после изучения оригинала. AI не формирует медицинские выводы автоматически.\n\n"
        "## Проверка Степановым Д.А.\n\n"
        "- [ ] Открыт официальный документ\n"
        "- [ ] Проверены актуальность и версия\n"
        "- [ ] Подготовлены практические выводы с точными ссылками\n"
        "- [ ] Материал допущен в RAG\n"
    )


def load_registry() -> dict[tuple[str, str], dict]:
    if not REGISTRY_PATH.exists():
        return {}
    payload = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    return {
        (item["source_key"], item["external_id"]): item
        for item in payload.get("items", [])
    }


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", delete=False, dir=str(path.parent), prefix=f".{path.name}."
    ) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    temporary.replace(path)


def write_registry_and_notes(registry: dict[tuple[str, str], dict]) -> int:
    """Нормализует профили и сохраняет текущий реестр без сетевых запросов."""
    previous_registry = load_registry()
    for item in registry.values():
        item["specialty_tags"] = list(classify_guideline_specialties(item))
    items = sorted(
        registry.values(), key=lambda row: (row["source_key"], row["title"].casefold())
    )
    payload = json.dumps({"schema_version": 1, "items": items}, ensure_ascii=False, indent=2) + "\n"
    previous_text = REGISTRY_PATH.read_text(encoding="utf-8") if REGISTRY_PATH.exists() else None
    # Готовим заметки во временной области и публикуем согласованный набор
    # только после успешной подготовки реестра.
    prepared_notes: list[tuple[Path, bytes]] = []
    for item in items:
        note = VAULT_DIR / _safe_filename(item["source_key"], item["external_id"])
        rendered = render_obsidian_note(item).encode("utf-8")
        if note.exists():
            existing = note.read_bytes()
            previous = previous_registry.get((item["source_key"], item["external_id"]))
            # Перезаписываем только прежнюю автоматически созданную версию.
            # Любые ручные правки, в том числе отметки ревью, оставляем как есть.
            if existing == rendered or previous is None:
                continue
            if existing != render_obsidian_note(previous).encode("utf-8"):
                continue
        prepared_notes.append((note, rendered))

    if previous_text == payload and not prepared_notes:
        return len(items)

    _atomic_write_text(REGISTRY_PATH, payload)
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    for note, rendered in prepared_notes:
        with tempfile.NamedTemporaryFile(
            "wb", delete=False, dir=str(note.parent), prefix=f".{note.name}."
        ) as handle:
            handle.write(rendered)
            temporary_note = Path(handle.name)
        temporary_note.replace(note)
    return len(items)


def _source_error(exc: Exception) -> str:
    """В отчёт попадает причина, но не тело ответа или данные окружения."""
    if isinstance(exc, SourceDeferredError):
        return "deferred"
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.HTTPError) and response is not None:
        return f"HTTP {response.status_code}"
    return type(exc).__name__


def _source_diagnostics(
    *,
    ok: bool,
    scanned: int = 0,
    matched: int = 0,
    elapsed_seconds: float = 0.0,
    coverage_mode: str | None = None,
    collector_sha: str | None = None,
    attempt_log: list | None = None,
    error: Exception | None = None,
    failed_page: int | None = None,
    last_success_at: str | None = None,
) -> dict:
    payload = {
        "ok": ok,
        "scanned": scanned,
        "matched": matched,
        "elapsed_seconds": round(elapsed_seconds, 2),
    }
    if coverage_mode:
        payload["coverage"] = coverage_mode
    if collector_sha:
        payload["collector_sha"] = collector_sha
    if attempt_log:
        payload["attempts"] = attempt_log
    if last_success_at:
        payload["last_success_at"] = last_success_at
    if failed_page is not None:
        payload["failed_page"] = failed_page
    if error is not None:
        payload["error"] = _source_error(error)
        payload["failure_phase"] = failure_phase(error)
        status = _http_status(error)
        if status is not None:
            payload["http_status"] = status
        if isinstance(error, SourceDeferredError):
            payload["deferred"] = True
            payload["ok"] = False
    return payload


def _validate_snapshot_pagination(snapshot: dict) -> None:
    result = snapshot["result"]
    coverage = snapshot.get("coverage") or {}
    sources = result.get("sources") or {}
    minzdrav = sources.get("minzdrav") or {}
    if not minzdrav.get("ok"):
        return
    pages_seen = []
    for entry in minzdrav.get("attempts") or []:
        if entry.get("phase") == "ok" and isinstance(entry.get("page"), int):
            pages_seen.append(entry["page"])
    if pages_seen:
        expected = list(range(1, max(pages_seen) + 1))
        if pages_seen != expected:
            raise ValueError("Снимок содержит пропуски или повторы страниц Минздрава.")
        mode = coverage.get("mode")
        requested = coverage.get("pages")
        if mode == "limited" and isinstance(requested, int) and max(pages_seen) > requested:
            raise ValueError("Снимок заявляет ограниченный охват, но прочитано больше страниц.")


def apply_snapshot(path: Path) -> dict:
    """Сливает только успешно собранные на VPS источники; старое не удаляет."""
    raw = path.read_bytes()
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Снимок рекомендаций превышает лимит размера.")
    text = raw.decode("utf-8")
    stripped = text.lstrip().casefold()
    if stripped.startswith("<!doctype") or stripped.startswith("<html"):
        raise ValueError("Снимок содержит HTML вместо JSON.")
    try:
        snapshot = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Снимок рекомендаций повреждён и не является JSON.") from exc
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise ValueError("Неизвестный формат снимка рекомендаций.")
    for field in ("run_id", "collected_at", "collector_sha", "content_sha256"):
        value = snapshot.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"В снимке отсутствует корректное поле {field}.")
    coverage = snapshot.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("mode") not in {"limited", "full"}:
        raise ValueError("В снимке отсутствует режим охвата.")
    if coverage["mode"] == "limited" and not isinstance(coverage.get("pages"), int):
        raise ValueError("Ограниченный снимок должен указывать число страниц.")
    try:
        collected_at = datetime.fromisoformat(snapshot["collected_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("В снимке некорректное время сбора UTC.") from exc
    if collected_at.tzinfo is None:
        raise ValueError("Время сбора снимка должно быть в UTC.")
    age_hours = (datetime.now(timezone.utc) - collected_at.astimezone(timezone.utc)).total_seconds() / 3600
    if age_hours > 24:
        raise ValueError("Снимок устарел и отклонён до записи.")

    result, items = snapshot.get("result"), snapshot.get("items")
    if not isinstance(result, dict) or not isinstance(items, list):
        raise ValueError("Снимок рекомендаций не содержит результата и карточек.")
    sources = result.get("sources")
    if not isinstance(sources, dict) or set(sources) != {"minzdrav", "aao_hnsf"}:
        raise ValueError("В снимке отсутствует отчёт по ожидаемым источникам.")
    if any(not isinstance(row, dict) or type(row.get("ok")) is not bool for row in sources.values()):
        raise ValueError("Некорректный статус источника в снимке.")
    if type(result.get("ok")) is not bool or result["ok"] != all(row["ok"] for row in sources.values()):
        raise ValueError("Итог снимка противоречит статусам источников.")
    if not isinstance(result.get("errors"), list) or bool(result["errors"]) == result["ok"]:
        raise ValueError("Некорректный список ошибок в снимке.")
    for source_name, source_result in sources.items():
        if source_result.get("ok") and source_result.get("deferred"):
            raise ValueError(f"Источник {source_name} не может быть одновременно успешным и отложенным.")
        scanned = source_result.get("scanned")
        matched = source_result.get("matched")
        if source_name == "minzdrav" and source_result.get("ok"):
            if type(scanned) is not int or scanned < 0 or type(matched) is not int or matched < 0:
                raise ValueError("Несогласованные счётчики Минздрава в снимке.")
            if matched > scanned:
                raise ValueError("Число совпадений Минздрава превышает число прочитанных строк.")

    expected_hash = _canonical_hash({"items": items, "result_sources": sources})
    if snapshot["content_sha256"] != expected_hash:
        raise ValueError("SHA-256 канонического содержимого снимка не совпадает.")

    _validate_snapshot_pagination(snapshot)

    # Проверяем весь пакет до первой записи; посторонний URL/источник не попадёт
    # ни в GitHub, ни на портал. Снимок не заменяет существующий реестр целиком.
    additions = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Некорректная карточка в снимке.")
        source = item.get("source_key")
        if source not in sources or not sources[source]["ok"]:
            raise ValueError("Снимок содержит карточку непроверенного источника.")
        external_id, title = item.get("external_id"), item.get("title")
        if not isinstance(external_id, str) or not 1 <= len(external_id) <= 160:
            raise ValueError("Некорректный идентификатор карточки в снимке.")
        if not isinstance(title, str) or not 2 <= len(title) <= 500:
            raise ValueError("Некорректное название карточки в снимке.")
        _official_url(source, item.get("url"))
        _parse_date(item.get("published_on"))
        key = (source, external_id)
        if key in additions:
            if additions[key] != item:
                raise ValueError("Конфликтующие дубликаты ID в снимке.")
            continue
        additions[key] = item

    registry = load_registry()
    review_flags = []
    previous_by_source = {
        source: {key for key in registry if key[0] == source}
        for source in ("minzdrav", "aao_hnsf")
    }
    for key, item in additions.items():
        previous = registry.get(key)
        if previous and previous.get("version") == item.get("version"):
            prev_hash = _canonical_hash({k: previous.get(k) for k in sorted(previous)})
            next_hash = _canonical_hash({k: item.get(k) for k in sorted(item)})
            if prev_hash != next_hash:
                review_flags.append({
                    "code": "version_content_conflict",
                    "source_key": key[0],
                    "external_id": key[1],
                })
        if previous and previous.get("published_on") and item.get("published_on"):
            if str(item["published_on"]) < str(previous["published_on"]):
                review_flags.append({
                    "code": "suspicious_rollback",
                    "source_key": key[0],
                    "external_id": key[1],
                })

    # Ограниченный охват не удаляет карточки: отсутствие в выборке не повод для отката.
    for source_name, source_result in sources.items():
        if not source_result.get("ok"):
            continue
        if coverage.get("mode") == "full":
            incoming = {key for key in additions if key[0] == source_name}
            disappeared = previous_by_source[source_name] - incoming
            if disappeared and len(disappeared) >= max(3, len(previous_by_source[source_name]) // 2):
                review_flags.append({
                    "code": "card_disappearance",
                    "source_key": source_name,
                    "count": len(disappeared),
                })

    registry.update(additions)
    stored = write_registry_and_notes(registry)
    merged = {
        **result,
        "stored": stored,
        "collection_location": snapshot.get("collection_location") or "portal-vps",
        "run_id": snapshot["run_id"],
        "collector_sha": snapshot["collector_sha"],
        "coverage": coverage,
        "content_sha256": snapshot["content_sha256"],
        "review_flags": review_flags,
        # Клиническое уведомление не формируется автоматически: нужна сверка
        # официальной публикации, пункта/редакции и клинической значимости.
        "clinical_notification": False,
    }
    return merged


def sync(
    pages: int,
    full: bool = False,
    registry_only: bool = False,
    *,
    budget_deadline: float | None = None,
    collector_sha: str | None = None,
    coverage_mode: str | None = None,
) -> dict:
    registry = load_registry()
    if registry_only:
        return {
            "ok": True,
            "scanned": 0,
            "matched": 0,
            "international": 0,
            "stored": write_registry_and_notes(registry),
            "sources": {},
            "errors": [],
            "clinical_notification": False,
        }
    scanned = matched = 0
    sources, errors = {}, []
    coverage_mode = coverage_mode or ("full" if full else "limited")
    # Изменения источника сливаются только после успешного прохода всех его
    # запрошенных страниц. Другой источник проверяется даже при первом сбое.
    russian = {}
    current_page = 1
    started = time.monotonic()
    attempt_log: list[dict] = []
    minzdrav_error = None
    try:
        while True:
            source_data = fetch_minzdrav_page(
                current_page=current_page,
                page_size=50,
                budget_deadline=budget_deadline,
                attempt_log=attempt_log,
            )
            rows = source_data["Data"]
            scanned += len(rows)
            seen_ids: dict[tuple[str, str], dict] = {}
            for source_item in rows:
                if not source_item.get("NPC_approved") or not is_neurology_or_neurosurgery(source_item):
                    continue
                item = _minzdrav_payload(source_item)
                key = (item["source_key"], item["external_id"])
                previous = seen_ids.get(key)
                if previous is not None and previous != item:
                    raise RuntimeError("Минздрав вернул конфликтующие дубликаты ID на странице.")
                if key not in seen_ids:
                    matched += 1
                seen_ids[key] = item
                russian[key] = item
            total = int(source_data["TotalRecords"])
            if not rows or scanned >= total or (not full and current_page >= pages):
                break
            current_page += 1
            if current_page > 40:
                raise RuntimeError("Остановлено после 40 страниц: проверьте API Минздрава.")
        registry.update(russian)
        sources["minzdrav"] = _source_diagnostics(
            ok=True,
            scanned=scanned,
            matched=matched,
            elapsed_seconds=time.monotonic() - started,
            coverage_mode=coverage_mode,
            collector_sha=collector_sha,
            attempt_log=attempt_log,
            last_success_at=datetime.now(timezone.utc).isoformat(),
        )
    except (requests.RequestException, ValueError, RuntimeError, SourceDeferredError) as exc:
        minzdrav_error = exc
        error = _source_error(exc)
        sources["minzdrav"] = _source_diagnostics(
            ok=False,
            scanned=scanned,
            matched=matched,
            elapsed_seconds=time.monotonic() - started,
            coverage_mode=coverage_mode,
            collector_sha=collector_sha,
            attempt_log=attempt_log,
            error=exc,
            failed_page=current_page,
        )
        errors.append(f"minzdrav: {error}")

    international = []
    aao_attempts: list[dict] = []
    aao_started = time.monotonic()
    try:
        international = fetch_aao_hnsf_guidelines(
            budget_deadline=budget_deadline,
            attempt_log=aao_attempts,
        )
        additions = {
            (item["source_key"], item["external_id"]): item for item in international
        }
        registry.update(additions)
        sources["aao_hnsf"] = _source_diagnostics(
            ok=True,
            scanned=len(international),
            matched=len(international),
            elapsed_seconds=time.monotonic() - aao_started,
            coverage_mode=coverage_mode,
            collector_sha=collector_sha,
            attempt_log=aao_attempts,
            last_success_at=datetime.now(timezone.utc).isoformat(),
        )
    except (requests.RequestException, ValueError, RuntimeError, SourceDeferredError) as exc:
        error = _source_error(exc)
        sources["aao_hnsf"] = _source_diagnostics(
            ok=False,
            scanned=0,
            matched=0,
            elapsed_seconds=time.monotonic() - aao_started,
            coverage_mode=coverage_mode,
            collector_sha=collector_sha,
            attempt_log=aao_attempts,
            error=exc,
        )
        errors.append(f"aao_hnsf: {error}")

    return {
        "ok": not errors,
        "scanned": scanned,
        "matched": matched,
        "international": len(international),
        "stored": write_registry_and_notes(registry),
        "sources": sources,
        "errors": errors,
        "coverage": {"mode": coverage_mode, "pages": None if full else pages},
        "collector_sha": collector_sha,
        "clinical_notification": False,
        "minzdrav_preserved": minzdrav_error is not None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--snapshot", type=Path, help="Слить снимок официальных источников с VPS без сетевых запросов.")
    parser.add_argument("--report-file", type=Path, help="JSON-отчёт о результате каждого источника.")
    parser.add_argument(
        "--registry-only",
        action="store_true",
        help="Обновить профили и Obsidian-заметки из локального JSON без сети.",
    )
    args = parser.parse_args()
    if args.snapshot and args.registry_only:
        parser.error("--snapshot несовместим с --registry-only")
    result = apply_snapshot(args.snapshot) if args.snapshot else sync(max(1, args.pages), args.full, args.registry_only)
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    report = json.dumps(result, ensure_ascii=False)
    print(report)
    if args.report_file:
        args.report_file.write_text(report + "\n", encoding="utf-8")
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
