"""Temporary source failures must not block another source or erase old cards."""
import json
import sys
from datetime import datetime, timedelta, timezone

import pytest
import requests

import clinical_guidelines as guidelines
from scripts import sync_clinical_guidelines_vault as collector
from scripts.export_remote_clinical_guidelines import export_snapshot


def response(status=200, payload=None, text=None, url=guidelines.MINZDRAV_API_URL, headers=None):
    result = requests.Response()
    result.status_code = status
    result.url = url
    result.encoding = "utf-8"
    result._content = (text if text is not None else json.dumps(payload)).encode()
    if headers:
        result.headers.update(headers)
    return result


def russian_item():
    return {
        "Name": "Мигрень", "NPC_approved": True, "CodeVersion": "recovery-1",
        "Version": 1, "Status": 0, "PublishDateStr": "2026-11-15",
        "Developers": [], "Mkbs": [{"MkbCode": "G43"}],
        "Specialities": [{"ReferenceName": "Неврология"}],
    }


def international_item():
    return {
        "source_key": "aao_hnsf",
        **guidelines.AAO_HNSF_WATCHED_GUIDELINES["cpg-tinnitus-update"],
        "published_on": "2026-10-12", "status": "active",
    }


def no_jitter(monkeypatch):
    monkeypatch.setattr(guidelines.random, "uniform", lambda *args, **kwargs: 0.0)


def enrich_snapshot(snapshot):
    """Добавляет обязательные поля снимка для ручных тестовых пакетов."""
    sources = snapshot["result"]["sources"]
    items = snapshot["items"]
    snapshot.setdefault("schema_version", guidelines.SNAPSHOT_SCHEMA_VERSION)
    snapshot.setdefault("run_id", "test-run")
    snapshot.setdefault("collected_at", datetime.now(timezone.utc).isoformat())
    snapshot.setdefault("collector_sha", "a" * 64)
    snapshot.setdefault("coverage", {"mode": "limited", "pages": 5})
    snapshot["content_sha256"] = guidelines._canonical_hash(
        {"items": items, "result_sources": sources}
    )
    return snapshot


@pytest.mark.parametrize("failure", [500, 503, 429, requests.ReadTimeout("test")])
def test_minzdrav_recovers_on_third_attempt_with_same_page(monkeypatch, failure):
    no_jitter(monkeypatch)
    pauses, calls = [], []
    monkeypatch.setattr(guidelines.time, "sleep", pauses.append)

    def post(url, **kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            if isinstance(failure, Exception):
                raise failure
            return response(failure)
        return response(payload={"Data": [russian_item()], "TotalRecords": 1})

    data = guidelines.fetch_minzdrav_page(current_page=1, page_size=25, request_post=post)
    assert len(data["Data"]) == 1
    assert pauses == [1.0, 2.0]
    assert len(calls) == 3
    assert all(call["json"] == calls[0]["json"] for call in calls)
    assert calls[0]["json"]["pageSize"] == 25
    assert calls[0]["allow_redirects"] is False
    assert calls[0]["verify"] is True


@pytest.mark.parametrize("status,attempts", [(403, 1), (401, 1), (404, 1), (500, 3)])
def test_minzdrav_stops_after_bounded_failures(monkeypatch, status, attempts):
    no_jitter(monkeypatch)
    monkeypatch.setattr(guidelines.time, "sleep", lambda _: None)
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        return response(status)

    with pytest.raises(requests.HTTPError):
        guidelines.fetch_minzdrav_page(request_post=post)
    assert len(calls) == attempts


def test_minzdrav_does_not_retry_tls_validation_failure(monkeypatch):
    pauses = []
    monkeypatch.setattr(guidelines.time, "sleep", pauses.append)

    def post(*args, **kwargs):
        raise requests.exceptions.SSLError("certificate validation failed")

    with pytest.raises(requests.exceptions.SSLError):
        guidelines.fetch_minzdrav_page(request_post=post)
    assert pauses == []


@pytest.mark.parametrize("payload", [
    [], {}, {"Data": [None], "TotalRecords": 1},
    {"Data": [], "TotalRecords": 0}, {"Data": [], "TotalRecords": 25},
    {"Data": [], "TotalRecords": -1},
    {"Data": [], "TotalRecords": True},
])
def test_minzdrav_invalid_or_incomplete_page_is_not_success(payload):
    with pytest.raises(RuntimeError):
        guidelines.fetch_minzdrav_page(request_post=lambda *a, **kw: response(payload=payload))


def test_minzdrav_rejects_html_instead_of_json():
    with pytest.raises(RuntimeError, match="HTML"):
        guidelines.fetch_minzdrav_page(
            request_post=lambda *a, **kw: response(
                text="<!DOCTYPE html><html>blocked</html>",
                headers={"Content-Type": "text/html"},
            )
        )


def test_minzdrav_does_not_follow_api_redirect():
    with pytest.raises(guidelines.GuidelineValidationError):
        guidelines.fetch_minzdrav_page(request_post=lambda *a, **kw: response(302, text=""))


def test_minzdrav_honours_retry_after_seconds_and_http_date(monkeypatch):
    no_jitter(monkeypatch)
    pauses = []
    monkeypatch.setattr(guidelines.time, "sleep", pauses.append)
    when = datetime.now(timezone.utc) + timedelta(seconds=7)
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return response(429, headers={"Retry-After": "4"})
        if len(calls) == 2:
            return response(503, headers={"Retry-After": when.strftime("%a, %d %b %Y %H:%M:%S GMT")})
        return response(payload={"Data": [russian_item()], "TotalRecords": 1})

    guidelines.fetch_minzdrav_page(request_post=post)
    assert pauses[0] == 4.0
    assert 5.0 <= pauses[1] <= 8.0


def test_minzdrav_defers_when_retry_exceeds_budget(monkeypatch):
    no_jitter(monkeypatch)
    monkeypatch.setattr(guidelines.time, "sleep", lambda _: None)
    deadline = __import__("time").monotonic() + 1

    def post(*args, **kwargs):
        return response(429, headers={"Retry-After": "30"})

    with pytest.raises(guidelines.SourceDeferredError):
        guidelines.fetch_minzdrav_page(request_post=post, budget_deadline=deadline)


def test_aao_layout_change_is_reported_instead_of_green_empty_collection():
    with pytest.raises(guidelines.GuidelineValidationError, match="каталог изменился"):
        guidelines.fetch_aao_hnsf_guidelines(request_get=lambda *a, **kw: response(
            text="<html>New catalogue layout</html>", url=guidelines.AAO_HNSF_GUIDELINES_URL,
        ))


def test_aao_rejects_redirect_to_foreign_domain():
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return response(302, text="", url=url, headers={"Location": "https://evil.example/guide"})
        return response(text="should not be read", url=url)

    with pytest.raises(guidelines.GuidelineValidationError, match="HTTPS-хост"):
        guidelines.fetch_aao_hnsf_guidelines(request_get=get)
    assert len(calls) == 1


def test_aao_recovers_from_transient_failure(monkeypatch):
    no_jitter(monkeypatch)
    monkeypatch.setattr(guidelines.time, "sleep", lambda _: None)
    calls = []

    def get(*args, **kwargs):
        calls.append(1)
        return response(
            503 if len(calls) == 1 else 200,
            text='''<a href="/cpg-tinnitus-update/">Tinnitus Update</a>
                Clinical Practice Guideline: Tinnitus Update published in
                Otolaryngology-Head and Neck Surgery on October 12, 2026.''',
            url=guidelines.AAO_HNSF_GUIDELINES_URL,
        )

    assert guidelines.fetch_aao_hnsf_guidelines(request_get=get) == [international_item()]
    assert len(calls) == 2


@pytest.fixture
def registry(monkeypatch, tmp_path):
    path = tmp_path / "registry.json"
    monkeypatch.setattr(collector, "REGISTRY_PATH", path)
    monkeypatch.setattr(collector, "VAULT_DIR", tmp_path / "vault")
    old = guidelines._minzdrav_payload({**russian_item(), "CodeVersion": "old-1"})
    path.write_text(json.dumps({"items": [old]}, ensure_ascii=False), encoding="utf-8")
    return path


def fail_minzdrav(**kwargs):
    raise requests.HTTPError("body must not enter report", response=response(500))


def test_russian_outage_still_saves_international_and_repeat_does_not_duplicate(monkeypatch, registry):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", fail_minzdrav)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    result = collector.sync(5)
    assert result["ok"] is False
    assert result["errors"] == ["minzdrav: HTTP 500"]
    assert result["sources"]["aao_hnsf"]["ok"] is True
    assert result["minzdrav_preserved"] is True
    assert result["clinical_notification"] is False
    assert result["stored"] == 2
    original = registry.read_text()
    assert collector.sync(5)["stored"] == 2
    assert registry.read_text() == original
    assert {row["external_id"] for row in json.loads(original)["items"]} == {
        "old-1", "AAO-HNSF-TINNITUS-UPDATE-2026",
    }


def test_failed_second_page_does_not_commit_partial_source(monkeypatch, registry):
    def page(**kwargs):
        if kwargs["current_page"] == 1:
            return {"Data": [russian_item()], "TotalRecords": 100}
        raise requests.ReadTimeout("test")

    monkeypatch.setattr(collector, "fetch_minzdrav_page", page)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    result = collector.sync(5)
    ids = {row["external_id"] for row in json.loads(registry.read_text())["items"]}
    assert result["sources"]["minzdrav"]["ok"] is False
    assert result["sources"]["minzdrav"]["failed_page"] == 2
    assert result["sources"]["minzdrav"]["scanned"] == 1
    assert result["sources"]["minzdrav"]["failure_phase"] == "read"
    assert "recovery-1" not in ids
    assert "old-1" in ids and international_item()["external_id"] in ids


def test_international_outage_still_saves_russian_source(monkeypatch, registry):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", lambda **kw: {
        "Data": [russian_item()], "TotalRecords": 1,
    })

    def fail(**kwargs):
        raise guidelines.GuidelineValidationError("layout changed")

    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", fail)
    result = collector.sync(5)
    assert result["ok"] is False
    assert result["sources"]["minzdrav"]["ok"] is True
    assert result["sources"]["minzdrav"]["coverage"] == "limited"
    assert result["stored"] == 2
    assert result["errors"] == ["aao_hnsf: GuidelineValidationError"]


def test_command_persists_report_and_fails_when_both_sources_unavailable(monkeypatch, registry, tmp_path, capsys):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", fail_minzdrav)
    def fail(**kwargs):
        raise requests.ReadTimeout("private text")
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", fail)
    report = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["sync", "--report-file", str(report)])
    with pytest.raises(SystemExit) as error:
        collector.main()
    assert error.value.code == 1
    data = json.loads(report.read_text())
    assert data["stored"] == 1
    assert data["ok"] is False
    assert len(data["errors"]) == 2
    assert "checked_at" in data
    assert "private text" not in capsys.readouterr().out


def test_successful_sources_produce_ok_report(monkeypatch, registry):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", lambda **kw: {
        "Data": [russian_item()], "TotalRecords": 1,
    })
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    result = collector.sync(5)
    assert result["ok"] is True and result["errors"] == []
    assert result["stored"] == 3
    assert result["coverage"]["mode"] == "limited"


def test_registry_refresh_preserves_edited_obsidian_notes(monkeypatch, registry):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", lambda **kw: {
        "Data": [russian_item()], "TotalRecords": 1,
    })
    item = international_item()
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [item])
    collector.sync(5)

    edited_note = collector.VAULT_DIR / "minzdrav-recovery-1.md"
    original = edited_note.read_bytes()
    reviewed = original.replace(b"needs-human-review", b"reviewed") + "\nРучная заметка.\n".encode("utf-8")
    edited_note.write_bytes(reviewed)
    pristine_note = collector.VAULT_DIR / f"aao_hnsf-{item['external_id']}.md"

    item["version"] = "2026 update (corrected)"
    collector.sync(5)

    assert edited_note.read_bytes() == reviewed
    assert item["version"] in pristine_note.read_text(encoding="utf-8")


def test_remote_snapshot_does_not_change_original_registry_or_notes(monkeypatch, registry):
    original = registry.read_text()
    vault = collector.VAULT_DIR
    vault.mkdir()
    note = vault / "my-note.md"
    note.write_text("Reviewed personal notes")
    monkeypatch.setattr(collector, "fetch_minzdrav_page", lambda **kw: {
        "Data": [russian_item()], "TotalRecords": 1,
    })
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    snapshot = export_snapshot()
    assert registry.read_text() == original
    assert note.read_text() == "Reviewed personal notes"
    assert collector.REGISTRY_PATH == registry and collector.VAULT_DIR == vault
    assert snapshot["result"]["ok"] is True
    assert snapshot["coverage"]["mode"] == "limited"
    assert snapshot["schema_version"] == 1
    assert snapshot["collector_sha"]
    assert snapshot["content_sha256"]
    assert {row["external_id"] for row in snapshot["items"]} == {
        "recovery-1", international_item()["external_id"],
    }


def test_remote_export_reuses_one_session_across_pages_and_restores_fetch(monkeypatch, registry):
    calls = []
    original_fetch = collector.fetch_minzdrav_page

    def post(session, url, **kwargs):
        calls.append((session, kwargs["json"]["currentPage"]))
        return response(payload={"Data": [russian_item()], "TotalRecords": 2})

    monkeypatch.setattr(requests.Session, "post", post)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    snapshot = export_snapshot(pages=2)
    assert snapshot["result"]["ok"] is True
    assert len(calls) == 2
    assert calls[0][0] is calls[1][0]
    assert [page for _, page in calls] == [1, 2]
    assert collector.fetch_minzdrav_page is original_fetch


@pytest.mark.parametrize("recovers", [True, False])
def test_remote_export_spaces_connection_retries_and_reports_outcome(monkeypatch, registry, recovers):
    no_jitter(monkeypatch)
    pauses, timeouts = [], []
    monkeypatch.setattr(guidelines.time, "sleep", pauses.append)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])

    def post(self, url, **kwargs):
        timeouts.append(kwargs["timeout"])
        if len(timeouts) < 3 or not recovers:
            raise requests.ConnectTimeout("private connection details")
        return response(payload={"Data": [russian_item()], "TotalRecords": 1})

    monkeypatch.setattr(requests.Session, "post", post)
    snapshot = export_snapshot()
    result = snapshot["result"]
    minzdrav = result["sources"]["minzdrav"]
    assert timeouts == [(10, 35)] * 3 and pauses == [1.0, 2.0, 30]
    assert result["ok"] is recovers
    assert result["sources"]["aao_hnsf"]["ok"] is True
    assert minzdrav["elapsed_seconds"] >= 0
    assert snapshot["coverage"]["mode"] == "limited"
    if recovers:
        assert minzdrav["scanned"] == 1
        assert "failed_page" not in minzdrav
        assert minzdrav["attempts"][-1]["phase"] == "ok"
    else:
        assert minzdrav["error"] == "ConnectTimeout"
        assert minzdrav["failure_phase"] == "connect"
        assert minzdrav["failed_page"] == 1 and minzdrav["scanned"] == 0
        assert {item["source_key"] for item in snapshot["items"]} == {"aao_hnsf"}
        assert "private connection details" not in json.dumps(snapshot)


def test_remote_export_defers_when_connect_timeout_backoff_exceeds_budget(monkeypatch, registry):
    no_jitter(monkeypatch)
    monkeypatch.setattr(guidelines.time, "sleep", lambda _: None)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])

    def post(self, url, **kwargs):
        raise requests.ConnectTimeout("slow path")

    monkeypatch.setattr(requests.Session, "post", post)
    snapshot = export_snapshot(budget_seconds=25)
    minzdrav = snapshot["result"]["sources"]["minzdrav"]
    assert minzdrav["ok"] is False
    assert minzdrav["deferred"] is True
    assert minzdrav["error"] == "deferred"
    assert snapshot["result"]["sources"]["aao_hnsf"]["ok"] is True


def test_snapshot_merge_preserves_existing_cards_after_partial_remote_failure(monkeypatch, registry, tmp_path):
    monkeypatch.setattr(collector, "fetch_minzdrav_page", fail_minzdrav)
    monkeypatch.setattr(collector, "fetch_aao_hnsf_guidelines", lambda **kw: [international_item()])
    snapshot = export_snapshot()
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snapshot))
    result = collector.apply_snapshot(path)
    assert result["stored"] == 2 and result["ok"] is False
    assert result["collection_location"] == "portal-vps"
    assert result["clinical_notification"] is False
    assert collector.apply_snapshot(path)["stored"] == 2
    assert {row["external_id"] for row in json.loads(registry.read_text())["items"]} == {
        "old-1", international_item()["external_id"],
    }


@pytest.mark.parametrize("change", ["url", "source", "status", "shape", "hash", "html", "stale"])
def test_snapshot_rejects_untrusted_or_inconsistent_data_before_writing(registry, tmp_path, change):
    original = registry.read_text()
    snapshot = enrich_snapshot({
        "schema_version": 1,
        "result": {"ok": True, "errors": [], "sources": {
            "minzdrav": {"ok": True, "scanned": 1, "matched": 0},
            "aao_hnsf": {"ok": True, "scanned": 1, "matched": 1},
        }},
        "items": [international_item()],
    })
    if change == "url":
        snapshot["items"][0]["url"] = "https://example.org/untrusted"
        snapshot["content_sha256"] = guidelines._canonical_hash(
            {"items": snapshot["items"], "result_sources": snapshot["result"]["sources"]}
        )
    elif change == "source":
        snapshot["items"][0]["source_key"] = "unknown"
        snapshot["content_sha256"] = guidelines._canonical_hash(
            {"items": snapshot["items"], "result_sources": snapshot["result"]["sources"]}
        )
    elif change == "status":
        snapshot["result"]["sources"]["aao_hnsf"]["ok"] = False
        snapshot["content_sha256"] = guidelines._canonical_hash(
            {"items": snapshot["items"], "result_sources": snapshot["result"]["sources"]}
        )
    elif change == "shape":
        snapshot["items"] = None
    elif change == "hash":
        snapshot["content_sha256"] = "0" * 64
    elif change == "html":
        path = tmp_path / "snapshot.json"
        path.write_text("<html>nope</html>")
        with pytest.raises(ValueError):
            collector.apply_snapshot(path)
        assert registry.read_text() == original
        return
    else:
        snapshot["collected_at"] = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError):
        collector.apply_snapshot(path)
    assert registry.read_text() == original


def test_snapshot_marks_version_content_conflict_for_review(registry, tmp_path):
    item = international_item()
    first_payload = enrich_snapshot({
        "result": {"ok": True, "errors": [], "sources": {
            "minzdrav": {"ok": True, "scanned": 0, "matched": 0},
            "aao_hnsf": {"ok": True, "scanned": 1, "matched": 1},
        }},
        "items": [item],
    })
    first = tmp_path / "first.json"
    first.write_text(json.dumps(first_payload))
    collector.apply_snapshot(first)
    changed = dict(item)
    changed["title"] = "Clinical Practice Guideline: Tinnitus Update (edited title)"
    second_payload = enrich_snapshot({
        "result": {"ok": True, "errors": [], "sources": {
            "minzdrav": {"ok": True, "scanned": 0, "matched": 0},
            "aao_hnsf": {"ok": True, "scanned": 1, "matched": 1},
        }},
        "items": [changed],
    })
    second = tmp_path / "second.json"
    second.write_text(json.dumps(second_payload))
    result = collector.apply_snapshot(second)
    assert any(flag["code"] == "version_content_conflict" for flag in result["review_flags"])
    assert result["clinical_notification"] is False


def test_parse_retry_after_supports_seconds_and_http_date():
    assert guidelines.parse_retry_after("12") == 12.0
    when = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
    header = "Sat, 06 Dec 2026 16:00:10 GMT"
    assert guidelines.parse_retry_after(header, now=when) == 10.0
