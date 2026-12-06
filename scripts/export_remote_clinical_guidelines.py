"""Read official metadata on the portal VPS; return JSON without changing its DB.

GitHub Actions sends this file to `docker compose exec -T app python -` over SSH.
Only a temporary registry/vault is written; the portal registry and user notes
are never changed by this export. GitHub merges successful sources separately.
"""
import argparse
import hashlib
import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

from clinical_guidelines import (
    CONNECT_TIMEOUT_EXTRA_BACKOFF,
    DEFAULT_COLLECTION_BUDGET_SECONDS,
    MINZDRAV_CONNECT_TIMEOUT,
    MINZDRAV_READ_TIMEOUT,
    SNAPSHOT_SCHEMA_VERSION,
    SourceDeferredError,
    _canonical_hash,
    sleep_within_budget,
)
from scripts import sync_clinical_guidelines_vault as collector


def _module_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _collector_identity() -> dict:
    clinical = Path(__import__("clinical_guidelines").__file__).resolve()
    vault = Path(collector.__file__).resolve()
    export = Path(__file__).resolve() if "__file__" in globals() else None
    modules = {
        "clinical_guidelines": _module_sha(clinical),
        "sync_clinical_guidelines_vault": _module_sha(vault),
    }
    if export is not None and export.exists():
        modules["export_remote_clinical_guidelines"] = _module_sha(export)
    digest = hashlib.sha256(
        json.dumps(modules, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {"collector_sha": digest, "module_sha256": modules}


def export_snapshot(pages=5, full=False, budget_seconds=None, run_id=None):
    budget_seconds = DEFAULT_COLLECTION_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    run_id = run_id or os.environ.get("CLINICAL_GUIDELINES_RUN_ID") or str(uuid.uuid4())
    collected_at = datetime.now(timezone.utc).isoformat()
    identity = _collector_identity()
    coverage_mode = "full" if full else "limited"
    budget_deadline = time.monotonic() + max(1, int(budget_seconds))

    with tempfile.TemporaryDirectory(prefix="medical-source-export-") as temporary:
        root = Path(temporary)
        original_registry, original_vault = collector.REGISTRY_PATH, collector.VAULT_DIR
        original_fetch = collector.fetch_minzdrav_page
        try:
            collector.REGISTRY_PATH = root / "registry.json"
            collector.VAULT_DIR = root / "vault"
            # requests.post открывает отдельное TCP/TLS-соединение для каждой
            # страницы. На нестабильном API первая страница проходила, а новое
            # соединение второй истекало. Одна Session сохраняет keep-alive.
            with requests.Session() as session:
                def fetch_page(**kwargs):
                    attempts = 0
                    last_connect_timeout = False
                    page_attempt_log = kwargs.pop("attempt_log", None)
                    kwargs.setdefault("budget_deadline", budget_deadline)

                    def post(url, **options):
                        nonlocal attempts, last_connect_timeout
                        attempts += 1
                        if attempts == 3 and last_connect_timeout:
                            # Пауза после второго ConnectTimeout остаётся в бюджете запуска.
                            sleep_within_budget(CONNECT_TIMEOUT_EXTRA_BACKOFF, budget_deadline)
                        last_connect_timeout = False
                        try:
                            return session.post(url, **options)
                        except requests.ConnectTimeout:
                            last_connect_timeout = True
                            raise

                    # The workflow can reach the VPS before its new image is deployed.
                    return original_fetch(
                        **kwargs,
                        request_post=post,
                        timeout=(MINZDRAV_CONNECT_TIMEOUT, MINZDRAV_READ_TIMEOUT),
                        attempt_log=page_attempt_log,
                    )

                collector.fetch_minzdrav_page = fetch_page
                result = collector.sync(
                    pages,
                    full,
                    budget_deadline=budget_deadline,
                    collector_sha=identity["collector_sha"],
                    coverage_mode=coverage_mode,
                )
            items = json.loads(collector.REGISTRY_PATH.read_text(encoding="utf-8"))["items"]
        finally:
            collector.REGISTRY_PATH, collector.VAULT_DIR = original_registry, original_vault
            collector.fetch_minzdrav_page = original_fetch

    content_sha256 = _canonical_hash({"items": items, "result_sources": result.get("sources", {})})
    snapshot = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "run_id": run_id,
        "collected_at": collected_at,
        "collector_sha": identity["collector_sha"],
        "module_sha256": identity["module_sha256"],
        "coverage": {"mode": coverage_mode, "pages": None if full else pages},
        "content_sha256": content_sha256,
        "result": result,
        "items": items,
        "collection_location": "portal-vps",
    }
    return snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--budget-seconds", type=int, default=DEFAULT_COLLECTION_BUDGET_SECONDS)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()
    print(
        json.dumps(
            export_snapshot(max(1, args.pages), args.full, args.budget_seconds, args.run_id),
            ensure_ascii=False,
        )
    )
