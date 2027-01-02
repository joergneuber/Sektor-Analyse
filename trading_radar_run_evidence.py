"""Run-wide Trading Radar source, coverage and risk evidence.

The evidence is deliberately conservative: AVAILABLE means every required source
category was identified. Missing categories are reported separately and cannot
be hidden by finding a portfolio file alone.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path.cwd()
START_FILE = ROOT / "trading_radar_run_evidence_start.json"
END_FILE = ROOT / "trading_radar_run_evidence_end.json"
SUMMARY_FILE = ROOT / "trading_radar_run_evidence.json"

# Workflow-owned paths and known data contracts; additional files are discovered
# by both name and content, across supported production formats.
PORTFOLIO_PATHS = (
    "Offene_Positionen.csv",
    "Offene_Positionen_Check.csv",
    "Offene_Positionen_Check.xlsx",
    "Geschlossene Positionen_Initialbestand.csv",
    "Geschlossene Positionen_Tab2.csv",
)
EVENT_PATHS = (
    "fomc_termine.json",
    "forexfactory_events.json",
    "forexfactory_calendar.json",
    "event_calendar.json",
)
SUPPORTED = {".csv", ".tsv", ".json", ".xlsx", ".xls", ".txt", ".md", ".sqlite", ".db"}


# Runtime inventory is descriptive audit data. Missing distributions never alter
# the report gate or the business status.
RUNTIME_DISTRIBUTIONS = (
    "exchange-calendars",
    "pandas",
    "numpy",
    "yfinance",
    "google-genai",
    "google-api-python-client",
    "google-auth",
    "google-auth-oauthlib",
    "google-auth-httplib2",
    "requests",
    "openpyxl",
    "lxml",
    "xlrd",
    "cme-fedwatch",
    "alpaca-py",
    "groq",
    "scipy",
    "scikit-learn",
)

# Exact workflow step names are the stable join key returned by the GitHub Jobs
# API. The workflow file itself is SHA-256 fingerprinted in run_identity, so an
# unmapped step is still tied to an immutable workflow definition.
WORKFLOW_COMPONENT_FILES = {
    "Run-Datenregister fuer Produktionsdatenpfad aktivieren": (".github/workflows/main.yml",),
    "Trading-Radar-Thesenregister bei Bedarf aus Artifact wiederherstellen": ("trading_radar_thesen_persistence.py",),
    "Erfolgreichen Tageslauf prüfen": (".github/workflows/main.yml",),
    "Trading-Radar Regression-Freigabe fuer diesen Commit pruefen": (".github/workflows/main.yml",),
    "Trading-Radar Regression-Freigabe fuer diesen Commit pruefen": (".github/workflows/main.yml",),
    "Abhängigkeiten installieren": (".github/workflows/main.yml",),
    "Alpaca-Split-Adjustment-Vertrag pruefen": (
        "tests/test_alpaca_split_adjustment_contract.py",
        "trading_radar_market_first.py",
        "trading_radar_shared_market.py",
    ),
    "Trading-Radar Datenvertrag Regressionstest": (
        "tests/test_trading_radar_data_contract.py",
        "Trading_Radar_Alleinauswertung.py",
        "trading_radar_quality_repairs.py",
        ".github/workflows/main.yml",
    ),
    "Trading-Radar Markt-First-Qualitätsregression": (
        "tests/test_trading_radar_market_first.py",
        "tests/test_trading_radar_market_first_prompt.py",
        "tests/test_trading_radar_production_market_first_integration.py",
        "trading_radar_market_first.py",
        "trading_radar_quality_repairs.py",
    ),
    "Trading-Radar technische Fehlerkette – Pflicht-Integrationstest": (
        "tests/test_trading_radar_failure_chain_integration.py",
        "tests/test_trading_radar_release_contract.py",
    ),
    "Historische OHLCV-Datenbank und dynamisches Universum aus Dauerarchiv wiederherstellen": (
        "ohlcv_release_bundle.py",
        "scripts/restore_ohlcv_release_bundle.sh",
        ".github/workflows/main.yml",
    ),
    "OHLCV Pending-Queues aus Einzel-Checks importieren": ("historical_ohlcv_pending_queue.py",),
    "Historische OHLCV-Datenbank aktualisieren": ("historical_ohlcv.py",),
    "Historische OHLCV Coverage prüfen": ("historical_ohlcv.py",),
    "Gemeinsamen Marktdaten-Cache initialisieren": (".github/workflows/main.yml",),
    "Technische Positionen nach finaler OHLCV-Synchronisierung neu berechnen": (
        "offene_positionen_check.py",
        ".github/workflows/main.yml",
    ),
    "Historische OHLCV Regressionstests": (
        "tests/test_historical_ohlcv.py",
        "tests/test_historical_ohlcv_pending_queue.py",
        "tests/test_offene_positionen_check_history_source.py",
        "tests/test_ohlcv_release_bundle.py",
        "tests/test_ohlcv_release_consumers.py",
        "tests/test_workflow_dynamic_universe.py",
    ),
    "GDELT GKG Runner-Test": ("tests/test_gdelt_gkg_runner.py",),
    "LME Quellen Runner-Test": ("tests/test_lme_sources_runner.py",),
    "Makro-Architektur Regressionstest": ("tests/test_macro_architecture.py",),
    "ForexFactory Produktions-Normalizer Regressionstest": ("tests/test_forexfactory_production.py",),
    "Trading-Radar Snapshot-/Risiko-Regressionstest": (
        "tests/test_trading_radar_run_evidence.py",
        "tests/test_trading_radar_report_gate.py",
        "trading_radar_run_evidence.py",
        "trading_radar_report_gate.py",
    ),
    "Trading-Radar Live-Markt-Konsistenz – Pflicht-Regression vor Hauptlauf": (
        "tests/test_trading_radar_live_snapshot_delta_repair.py",
        "tests/test_trading_radar_live_market_consistency_gate.py",
    ),
    "Altes Makro-Briefing vor Tageslauf entfernen": (".github/workflows/main.yml",),
    "Gemeinsamen Marktdaten-Cache diagnostizieren": (".github/workflows/main.yml",),
    "Cache-Diagnose": (".github/workflows/main.yml",),
    "Altes Struktur-Trend-Briefing entfernen": (".github/workflows/main.yml",),
    "Struktur-Trends Cache speichern": (".github/workflows/main.yml",),
    "Struktur-Trend-Briefing bei C-Fehler entfernen": (".github/workflows/main.yml",),
    "YouTube-Briefings bei Vorbereitungsfehler entfernen": (".github/workflows/main.yml",),
    "Trading-Radar-Laufmarker setzen": (".github/workflows/main.yml",),
    "Warnung bei nicht gespeichertem Gemini Resume": (".github/workflows/main.yml",),
    "YouTube-Marktquellen State bestätigen": ("youtube_market_sources.py",),
    "Trading-Radar Portfolio-/Risiko-Snapshot Start": ("trading_radar_run_evidence.py",),
    "Offene Positionen aktualisieren": ("positionen_tracker.py",),
    "Offene Positionen ins historische OHLCV-Universum übernehmen": ("historical_ohlcv.py",),
    "Offene Positionen + Check erstellen und in Drive aktualisieren": ("offene_positionen_check.py",),
    "Offene OHLCV-Historien abschliessend qualitaetspruefen": ("historical_ohlcv.py",),
    "Live-Benchmark gegen MSCI World aktualisieren": ("performance_benchmark.py",),
    "Einzel-Check-Beobachtungsliste aus Drive laden": ("beobachtungsliste_sync.py",),
    "Beobachtungsliste täglich erneut prüfen": ("einzel_check.py",),
    "Letzten HEBELTRADER-Einzelcheck aus Drive laden": ("hebeltrader_sync.py",),
    "Analyse ausführen": ("analyse.py",),
    "Trendwende-Scan ausführen": ("trendwende_scanner.py",),
    "Edelmetalle-Scan ausführen": ("edelmetalle_scanner.py",),
    "Short-Scan nachholen falls heute nicht gelaufen": ("short_scan_catchup.py",),
    "Langfrist-Scan nachholen falls diese Woche nicht gelaufen": ("langfrist_scan_catchup.py",),
    "Makro-Datenpaket erstellen": ("makro_szenario.py",),
    "Struktur-Trends aktualisieren": ("struktur_trends.py",),
    "Externe YouTube-Marktquellen vorbereiten": ("youtube_market_sources.py",),
    "Gemini Chunking/Resume Regressionstest": ("tests/test_gemini_chunking_reparatur.py",),
    "Gemini Status-/Versand-Regressionstest": ("tests/test_gemini_status_delivery.py",),
    "OHLCV Pending-Queues nach Scannerläufen erneut importieren": ("historical_ohlcv_pending_queue.py",),
    "Finale OHLCV-Synchronisierung, Coverage und Positionsprüfung": ("historical_ohlcv.py",),
    "Finale OHLCV-Datenbank und Universum atomar im Dauerarchiv sichern und verifizieren": ("ohlcv_release_bundle.py", "scripts/get_gh_release_assets.sh", "scripts/restore_ohlcv_release_bundle.sh"),
    "Trading-Radar erstellen": (
        "Trading_Radar_Alleinauswertung.py",
        "trading_radar_five_part.py",
        "trading_radar_market_first.py",
        "trading_radar_neuauswertung.py",
        "trading_radar_quality_repairs.py",
        "trading_radar_report_gate.py",
        "trading_radar_shared_market.py",
        "trading_radar_gemini_capture.py",
        "market_cache.py",
    ),
    "ChatGPT-Fallback-Paket erzeugen": ("chatgpt_fallback_paket.py",),
    "Trading-Radar-Thesenregister-Snapshot und Integritaetsmanifest pruefen": ("trading_radar_thesen_persistence.py",),
    "Trading-Radar Portfolio-/Risiko-Snapshot Ende": ("trading_radar_run_evidence.py",),
    "Neue Trading-Radar technisch gültig und frisch verifizieren": ("trading_radar_report_gate.py",),
    "Trading-Radar Evidence nach Report-Gate finalisieren": ("trading_radar_run_evidence.py",),
    "Trading-Radar Evidence final validieren": ("trading_radar_run_evidence.py",),
    "Trading-Radar Diagnosepaket vorbereiten": (".github/workflows/main.yml",),
    "Trading-Radar Diagnosepaket als Artifact sichern": (".github/workflows/main.yml",),
    "Daten hochladen": ("upload_to_drive.py",),
    "Trading-Radar per E-Mail versenden (FINAL oder klar markiertes NICHT_FINAL)": ("send_mail.py",),
    "Technischen Gemini-Fallback per E-Mail melden": (".github/workflows/main.yml",),
}

WORKFLOW_ACTION_REFS = {
    "Code auschecken": "actions/checkout@v5",
    "Trading-Radar-Thesenregister wiederherstellen (Actions-Cache)": "actions/cache/restore@v5",
    "Firmennamen-Cache wiederherstellen": "actions/cache/restore@v5",
    "Python einrichten": "actions/setup-python@v6",
    "BTC 50W-SMA State wiederherstellen": "actions/cache/restore@v5",
    "Firmennamen-Cache dauerhaft speichern": "actions/cache/save@v5",
    "BTC 50W-SMA State speichern": "actions/cache/save@v5",
    "Persistenten Makro-Cache wiederherstellen": "actions/cache/restore@v5",
    "Aktuelles Makro-Briefing als Run-Artefakt sichern": "actions/upload-artifact@v6",
    "Persistenten Makro-Cache explizit speichern": "actions/cache/save@v5",
    "Bitcoin Trading DE State wiederherstellen": "actions/cache/restore@v5",
    "Gold/Silber YouTube State wiederherstellen": "actions/cache/restore@v5",
    "YouTube-Transcript-Cache wiederherstellen": "actions/cache/restore@v5",
    "YouTube-Discovery-State unabhängig vom Report-Gate sichern": "actions/cache/save@v5",
    "Gold/Silber-Discovery-State unabhängig vom Report-Gate sichern": "actions/cache/save@v5",
    "YouTube-Transcript-Cache nach Abruf speichern": "actions/cache/save@v5",
    "Gemini Split Resume wiederherstellen": "actions/cache/restore@v5",
    "Trading-Radar-Thesenregister dauerhaft im Actions-Cache sichern": "actions/cache/save@v5",
    "Trading-Radar-Thesenregister als Run-Artifact archivieren": "actions/upload-artifact@v6",
    "Gemini Split Resume nach Lauf sichern": "actions/cache/save@v5",
    "ChatGPT-Fallback-Paket als Artifact sichern": "actions/upload-artifact@v6",
    "Trading-Radar-Laufbericht als Historien-Artifact sichern": "actions/upload-artifact@v6",
    "Gemini-Rohantworten und zusammengesetzten Bericht als Kurzzeit-Artifact sichern": "actions/upload-artifact@v6",
    "Bitcoin Trading DE State speichern": "actions/cache/save@v5",
    "Gold/Silber YouTube State speichern": "actions/cache/save@v5",
    "Trading-Radar Vorberichtvergleich-Diagnostik als Artifact sichern": "actions/upload-artifact@v6",
}

DIRECT_ENTRYPOINT_STEPS = {
    "Trading-Radar Portfolio-/Risiko-Snapshot Start",
    "Offene Positionen aktualisieren",
    "Offene Positionen ins historische OHLCV-Universum übernehmen",
    "Offene Positionen + Check erstellen und in Drive aktualisieren",
    "Live-Benchmark gegen MSCI World aktualisieren",
    "Einzel-Check-Beobachtungsliste aus Drive laden",
    "Beobachtungsliste täglich erneut prüfen",
    "Letzten HEBELTRADER-Einzelcheck aus Drive laden",
    "Analyse ausführen",
    "Trendwende-Scan ausführen",
    "Edelmetalle-Scan ausführen",
    "Short-Scan nachholen falls heute nicht gelaufen",
    "Langfrist-Scan nachholen falls diese Woche nicht gelaufen",
    "Makro-Datenpaket erstellen",
    "Struktur-Trends aktualisieren",
    "Externe YouTube-Marktquellen vorbereiten",
    "Gemini Chunking/Resume Regressionstest",
    "Gemini Status-/Versand-Regressionstest",
    "OHLCV Pending-Queues nach Scannerläufen erneut importieren",
    "Trading-Radar erstellen",
    "Trading-Radar-Thesenregister-Snapshot und Integritaetsmanifest pruefen",
    "Trading-Radar Portfolio-/Risiko-Snapshot Ende",
    "Trading-Radar Evidence nach Report-Gate finalisieren",
    "Trading-Radar Evidence final validieren",
    "Daten hochladen",
    "Trading-Radar per E-Mail versenden (FINAL oder klar markiertes NICHT_FINAL)",
}
CONDITIONAL_COMMAND_STEPS = {
    "ChatGPT-Fallback-Paket erzeugen",
    "Neue Trading-Radar technisch gültig und frisch verifizieren",
}
WORKFLOW_INFRASTRUCTURE_STEPS = {"Set up job", "Complete job"}
TRACE_FINALIZER_STEP_NAME = "Trading-Radar Execution-Trace abschließen"
TRACE_ARTIFACT_STEP_NAME = "Trading-Radar Laufnachweis als Artifact sichern"
GITHUB_JOBS_API_TIMEOUT_SECONDS = 20


def _dxy_validator_input_payload(root: Path | None = None) -> dict | None:
    """Load the exact final public five-section report and its DXY hash/occurrence audit."""
    directory = Path(root) if root is not None else ROOT
    input_path = directory / "trading_radar_dxy_validator_input.txt"
    audit_path = directory / "trading_radar_dxy_validator_input_audit.json"
    if not input_path.is_file() and not audit_path.is_file():
        return None
    missing = [
        name for name, path in (
            ("trading_radar_dxy_validator_input.txt", input_path),
            ("trading_radar_dxy_validator_input_audit.json", audit_path),
        ) if not path.is_file()
    ]
    if missing:
        return {
            "status": "INCOMPLETE",
            "missing_files": missing,
        }
    raw = input_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        input_text = raw.decode("utf-8")
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        return {
            "status": "INVALID",
            "byte_length": len(raw),
            "sha256": digest,
            "error_type": type(exc).__name__,
        }
    audit_hash = audit.get("sha256") if isinstance(audit, dict) else None
    audit_length = audit.get("byte_length") if isinstance(audit, dict) else None
    verified = audit_hash == digest and audit_length == len(raw)
    return {
        "status": "VERIFIED" if verified else "HASH_MISMATCH",
        "filename": input_path.name,
        "byte_length": len(raw),
        "sha256": digest,
        "audit": audit,
        "input_utf8": input_text,
    }

GITHUB_API_VERSION = "2026-03-10"


def _runtime_environment() -> dict:
    """Return selected installed distribution versions without importing them."""
    import platform
    import importlib.metadata

    distributions = {}
    for name in RUNTIME_DISTRIBUTIONS:
        try:
            version = importlib.metadata.version(name)
            distributions[name] = {"status": "INSTALLED", "version": version}
        except importlib.metadata.PackageNotFoundError:
            distributions[name] = {"status": "NOT_INSTALLED", "version": None}
        except Exception as exc:
            distributions[name] = {
                "status": "UNREADABLE",
                "version": None,
                "error_type": type(exc).__name__,
            }
    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "distributions": distributions,
    }


def _fetch_workflow_jobs() -> tuple[dict, str | None]:
    """Read the current run's latest-attempt job/step timeline from GitHub."""
    import urllib.error
    import urllib.parse
    import urllib.request

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    if not token:
        return {}, "TOKEN_MISSING"
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", repository) or not run_id.isdigit():
        return {}, "RUN_IDENTITY_MISSING"

    encoded_repository = urllib.parse.quote(repository, safe="/")
    url = (
        f"https://api.github.com/repos/{encoded_repository}/actions/runs/"
        f"{run_id}/jobs?filter=latest&per_page=100&page=1"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": "Neuber-Macro-Markets-Run-Evidence",
    }
    all_jobs = []
    page = 1
    try:
        while page <= 20:
            page_url = url.rsplit("page=", 1)[0] + f"page={page}"
            request = urllib.request.Request(page_url, headers=headers, method="GET")
            with urllib.request.urlopen(request, timeout=GITHUB_JOBS_API_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
            jobs = payload.get("jobs") if isinstance(payload, dict) else None
            if not isinstance(jobs, list):
                return {}, "API_RESPONSE_INVALID"
            all_jobs.extend(jobs)
            if len(jobs) < 100:
                break
            page += 1
        if not all_jobs:
            return {}, "JOBS_NOT_FOUND"
        return {"jobs": all_jobs, "api_filter": "latest", "pages_read": page}, None
    except urllib.error.HTTPError as exc:
        return {}, f"HTTP_{exc.code}"
    except urllib.error.URLError as exc:
        return {}, f"NETWORK_{type(exc.reason).__name__}"
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return {}, f"API_{type(exc).__name__}"


def _timestamp_duration(started_at, completed_at):
    if not started_at or not completed_at:
        return None
    try:
        started = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        completed = datetime.fromisoformat(str(completed_at).replace("Z", "+00:00"))
        return round(max(0.0, (completed - started).total_seconds()), 3)
    except (TypeError, ValueError):
        return None


def _build_component_trace(api_payload: dict, identity: dict) -> dict:
    """Normalize GitHub job steps into a run/attempt-bound execution trace."""
    expected_run_id = str(identity.get("workflow_run_id") or "")
    expected_attempt = str(identity.get("workflow_run_attempt") or "")
    expected_commit = str(identity.get("commit_sha") or "")
    jobs = api_payload.get("jobs") if isinstance(api_payload, dict) else None
    if not isinstance(jobs, list) or not jobs:
        return {
            "component_trace_schema_version": 1,
            "status": "INCOMPLETE",
            "reason": "JOBS_NOT_FOUND",
            "steps": [],
            "counts": {},
        }

    steps_out = []
    mismatches = []
    for job in jobs:
        if not isinstance(job, dict):
            mismatches.append("JOB_RECORD_INVALID")
            continue
        if str(job.get("run_id") or expected_run_id) != expected_run_id:
            mismatches.append("RUN_ID_MISMATCH")
            continue
        if job.get("head_sha") and str(job.get("head_sha")) != expected_commit:
            mismatches.append("COMMIT_MISMATCH")
            continue
        if job.get("run_attempt") is not None and str(job.get("run_attempt")) != expected_attempt:
            mismatches.append("ATTEMPT_MISMATCH")
            continue

        job_name = str(job.get("name") or "UNKNOWN_JOB")
        job_steps = job.get("steps") or []
        finalizer_numbers = [
            step.get("number")
            for step in job_steps
            if isinstance(step, dict)
            and step.get("name") == TRACE_FINALIZER_STEP_NAME
            and isinstance(step.get("number"), int)
        ]
        finalizer_number = min(finalizer_numbers) if finalizer_numbers else None
        if finalizer_number is None:
            mismatches.append("TRACE_FINALIZER_STEP_NOT_FOUND")
        for step in job_steps:
            if not isinstance(step, dict):
                mismatches.append("STEP_RECORD_INVALID")
                continue
            step_name = str(step.get("name") or "UNKNOWN_STEP")
            number = step.get("number")
            # The API can also return queued post-actions and "Complete job".
            # Use the running finalizer's step number as a hard observation
            # boundary so future steps cannot make a finished trace look open.
            if finalizer_number is not None and isinstance(number, int) and number >= finalizer_number:
                continue
            if finalizer_number is None and step.get("status") != "completed":
                continue
            if step_name in {TRACE_FINALIZER_STEP_NAME, TRACE_ARTIFACT_STEP_NAME}:
                continue
            component_paths = WORKFLOW_COMPONENT_FILES.get(step_name, ())
            action_ref = WORKFLOW_ACTION_REFS.get(step_name)
            component_files = []
            missing_files = []
            for relative in component_paths:
                path = ROOT / relative
                if not path.is_file():
                    missing_files.append(relative)
                    continue
                try:
                    worktree_blob = _git_value("hash-object", relative)
                    commit_blob = _git_value("rev-parse", f"HEAD:{relative}")
                    component_files.append({
                        "path": relative,
                        "size_bytes": path.stat().st_size,
                        "sha256": sha256(path),
                        "git_blob_sha": worktree_blob,
                        "git_commit_blob_sha": commit_blob,
                        "matches_commit_blob": (
                            worktree_blob == commit_blob if worktree_blob and commit_blob else None
                        ),
                    })
                except OSError:
                    missing_files.append(relative)

            started_at = step.get("started_at")
            completed_at = step.get("completed_at")
            steps_out.append({
                "job_id": job.get("id"),
                "job_name": job_name,
                "job_status": job.get("status"),
                "job_conclusion": job.get("conclusion"),
                "job_started_at_utc": job.get("started_at"),
                "job_completed_at_utc": job.get("completed_at"),
                "step_number": number,
                "component_id": f"step-{int(number):03d}" if isinstance(number, int) else "step-unknown",
                "component_name": step_name,
                "component_files": component_files,
                "missing_component_files": missing_files,
                "action_ref": action_ref,
                "mapping_status": "MAPPED" if component_paths and not missing_files else (
                    "PARTIAL" if component_paths else "ACTION_REF" if action_ref else
                    "JOB_INFRASTRUCTURE" if step_name in WORKFLOW_INFRASTRUCTURE_STEPS else
                    "WORKFLOW_STEP_ONLY"
                ),
                "source_mapping_basis": (
                    "DIRECT_ENTRYPOINT" if step_name in DIRECT_ENTRYPOINT_STEPS else
                    "CONDITIONAL_COMMAND" if step_name in CONDITIONAL_COMMAND_STEPS else
                    "WORKFLOW_INLINE_OR_DECLARED" if component_paths else
                    "ACTION_REF" if action_ref else
                    "GITHUB_RUNNER_INFRASTRUCTURE" if step_name in WORKFLOW_INFRASTRUCTURE_STEPS else
                    "WORKFLOW_STEP_IDENTITY_ONLY"
                ),
                "status": step.get("status"),
                "conclusion": step.get("conclusion"),
                "started_at_utc": started_at,
                "completed_at_utc": completed_at,
                "duration_seconds": _timestamp_duration(started_at, completed_at),
                "run_id": expected_run_id,
                "run_attempt": expected_attempt,
                "commit_sha": expected_commit,
                "workflow_sha256": (identity.get("source_file_hashes") or {}).get(".github/workflows/main.yml"),
            })

    identity_mismatches = [
        item for item in mismatches
        if item in {"RUN_ID_MISMATCH", "COMMIT_MISMATCH", "ATTEMPT_MISMATCH"}
    ]
    if identity_mismatches:
        return {
            "component_trace_schema_version": 1,
            "status": "IDENTITY_MISMATCH",
            "reason": sorted(set(identity_mismatches)),
            "steps": steps_out,
            "counts": {"steps": len(steps_out)},
        }

    completed = sum(1 for item in steps_out if item.get("status") == "completed")
    skipped = sum(1 for item in steps_out if item.get("conclusion") == "skipped")
    failed = sum(1 for item in steps_out if item.get("conclusion") in {
        "failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale"
    })
    unfinished = len(steps_out) - completed
    missing_timestamps = sum(
        1 for item in steps_out
        if item.get("status") == "completed"
        and item.get("conclusion") != "skipped"
        and (not item.get("started_at_utc") or not item.get("completed_at_utc"))
    )
    unmapped = sum(1 for item in steps_out if item.get("mapping_status") == "WORKFLOW_STEP_ONLY")
    partial = sum(1 for item in steps_out if item.get("mapping_status") == "PARTIAL")
    infrastructure = sum(1 for item in steps_out if item.get("mapping_status") == "JOB_INFRASTRUCTURE")
    mapped = sum(1 for item in steps_out if item.get("mapping_status") in {"MAPPED", "ACTION_REF", "JOB_INFRASTRUCTURE"})
    jobs_missing_finalizer = sum(1 for item in mismatches if item == "TRACE_FINALIZER_STEP_NOT_FOUND")
    record_errors = sum(
        1 for item in mismatches
        if item in {"JOB_RECORD_INVALID", "STEP_RECORD_INVALID"}
    )
    return {
        "component_trace_schema_version": 1,
        "status": "COMPLETE" if steps_out and unfinished == 0 and missing_timestamps == 0 and jobs_missing_finalizer == 0 and record_errors == 0 else "PARTIAL",
        "execution_outcome": "API_REPORTED_FAILURES" if failed else "NO_API_REPORTED_FAILURES",
        "conclusion_semantics": "GitHub Jobs API conclusion; continue-on-error kann die Schlussfolgerung beeinflussen.",
        "source_mapping_status": "COMPLETE" if unmapped == 0 and partial == 0 else "PARTIAL",
        "granularity": "GITHUB_ACTION_STEP",
        "scope": "Alle Workflow-Schritte vor dem Trace-Finalizer; keine Python-Funktionsprofilierung.",
        "excluded_steps": [TRACE_FINALIZER_STEP_NAME, TRACE_ARTIFACT_STEP_NAME],
        "source": "GitHub Actions Jobs API",
        "api_filter": api_payload.get("api_filter", "latest"),
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": expected_run_id,
        "run_attempt": expected_attempt,
        "commit_sha": expected_commit,
        "counts": {
            "steps": len(steps_out),
            "completed": completed,
            "skipped": skipped,
            "failed_or_cancelled": failed,
            "unfinished": unfinished,
            "missing_timestamps": missing_timestamps,
            "jobs_missing_trace_finalizer": jobs_missing_finalizer,
            "record_errors": record_errors,
            "mapped_or_action_ref_or_infrastructure": mapped,
            "job_infrastructure": infrastructure,
            "workflow_step_only": unmapped,
            "partially_mapped": partial,
        },
        "steps": steps_out,
    }


TRACE_POLL_ATTEMPTS = 5
TRACE_POLL_INTERVAL_SECONDS = 2.0


def finalize_workflow_trace() -> int:
    """Attach a stable read-only pre-finalizer timeline without changing gates.

    GitHub's Jobs API can briefly report an already-finished preceding step as
    in_progress while the current trace-finalizer step is running. Retry only
    that incomplete timeline; do not wait for the job itself to finish (which
    is impossible from inside the same job).
    """
    try:
        end = json.loads(END_FILE.read_text(encoding="utf-8"))
        summary = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"TRADING_RADAR_COMPONENT_TRACE=UNAVAILABLE | {type(exc).__name__}")
        return 0

    identity = end.get("run_identity") if isinstance(end, dict) else None
    if not isinstance(identity, dict):
        print("TRADING_RADAR_COMPONENT_TRACE=UNAVAILABLE | RUN_IDENTITY_MISSING")
        return 0

    payload, error = _fetch_workflow_jobs()
    candidate_trace = None
    if not error:
        for attempt in range(TRACE_POLL_ATTEMPTS):
            candidate_trace = _build_component_trace(payload, identity)
            counts = candidate_trace.get("counts") or {}
            retryable_partial = (
                candidate_trace.get("status") == "PARTIAL"
                and (
                    int(counts.get("unfinished", 0) or 0) > 0
                    or int(counts.get("missing_timestamps", 0) or 0) > 0
                    or int(counts.get("jobs_missing_trace_finalizer", 0) or 0) > 0
                )
            )
            if not retryable_partial:
                break
            if attempt + 1 >= TRACE_POLL_ATTEMPTS:
                break
            time.sleep(TRACE_POLL_INTERVAL_SECONDS)
            payload, error = _fetch_workflow_jobs()
            if error:
                break
    if error:
        trace = {
            "component_trace_schema_version": 1,
            "status": "UNAVAILABLE",
            "reason": error,
            "run_id": identity.get("workflow_run_id"),
            "run_attempt": identity.get("workflow_run_attempt"),
            "commit_sha": identity.get("commit_sha"),
            "steps": [],
            "counts": {},
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    else:
        trace = candidate_trace if candidate_trace is not None else _build_component_trace(payload, identity)

    # The exact final public five-section report is archived inside the already-uploaded
    # run-evidence artifact. The audit is generated only after public report read-back.
    dxy_validator_input = _dxy_validator_input_payload()
    if dxy_validator_input is not None:
        end["dxy_validator_input"] = dxy_validator_input
        summary["dxy_validator_input"] = dxy_validator_input
        if isinstance(summary.get("end"), dict):
            summary["end"]["dxy_validator_input"] = dxy_validator_input

    end["component_trace"] = trace
    summary["component_trace"] = trace
    if isinstance(summary.get("end"), dict):
        summary["end"]["component_trace"] = trace
    summary["run_identity"] = end.get("run_identity", {})
    try:
        END_FILE.write_text(json.dumps(end, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        SUMMARY_FILE.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"TRADING_RADAR_COMPONENT_TRACE=PERSIST_FAILED | {type(exc).__name__}")
        return 0
    print(f"TRADING_RADAR_COMPONENT_TRACE={trace.get('status', 'UNKNOWN')}")
    counts = trace.get("counts") or {}
    print(
        "TRADING_RADAR_COMPONENT_TRACE_COUNTS="
        + json.dumps(counts, ensure_ascii=False, sort_keys=True)
    )
    # Telemetry is deliberately non-gating: no report, market or trading status
    # is changed when the GitHub Jobs API is unavailable or incomplete.
    return 0


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _read_text(path: Path, limit: int = 1_000_000) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")[:limit]
    except (OSError, UnicodeError):
        return ""


def _csv_dialect(sample: str):
    """Choose the dominant delimiter from the header before sniffing body text.

    Company names often contain commas, so csv.Sniffer can misclassify a
    semicolon-delimited export as comma-delimited. Header frequency is a more
    stable signal for these project exports.
    """
    first_line = sample.splitlines()[0] if sample.splitlines() else sample
    candidates = [",", ";", "\t", "|"]
    counts = {delimiter: first_line.count(delimiter) for delimiter in candidates}
    delimiter = max(candidates, key=lambda item: counts[item])
    if counts[delimiter] > 0:
        return csv.excel_tab if delimiter == "\t" else type("Dialect", (csv.Dialect,), {
            "delimiter": delimiter, "quotechar": '"', "doublequote": True,
            "skipinitialspace": False, "lineterminator": "\r\n", "quoting": csv.QUOTE_MINIMAL,
            "strict": False,
        })
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _csv_metadata(path: Path) -> dict:
    result = {"row_count": None, "columns": [], "read_error": None}
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            sample = handle.read(8192)
            handle.seek(0)
            dialect = _csv_dialect(sample)
            reader = csv.DictReader(handle, dialect=dialect)
            result["columns"] = [str(x).strip() for x in (reader.fieldnames or [])]
            result["row_count"] = sum(1 for _ in reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        result["read_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _metadata(path: Path) -> dict:
    stat = path.stat()
    item = {
        "path": _safe_relative(path),
        "format": path.suffix.lower().lstrip(".") or "no-extension",
        "size_bytes": stat.st_size,
        "mtime_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        "sha256": sha256(path),
        "row_count": None,
        "columns": [],
        "read_error": None,
    }
    if path.suffix.lower() in {".csv", ".tsv"}:
        item.update(_csv_metadata(path))
    elif path.suffix.lower() == ".json":
        try:
            # Parse the complete file. _read_text intentionally caps ordinary
            # text scans, but applying that cap to JSON creates false corruption
            # reports whenever a valid cache exceeds one megabyte.
            with path.open("r", encoding="utf-8-sig") as handle:
                parsed = json.load(handle)
            item["json_top_level_type"] = type(parsed).__name__
            if isinstance(parsed, list):
                item["row_count"] = len(parsed)
            elif isinstance(parsed, dict):
                item["json_top_level_keys"] = sorted(str(k) for k in parsed.keys())[:100]
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
            item["read_error"] = f"{type(exc).__name__}: {exc}"
    elif path.suffix.lower() in {".xlsx", ".xls"}:
        # Do not require spreadsheet libraries for evidence collection; record
        # format/hash/path and let coverage state that row-level parsing is absent.
        item["row_count"] = None
        item["read_error"] = "Spreadsheet metadata only; row-level parser not configured"
    return item


def _all_files() -> list[Path]:
    excluded = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache"}
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            continue
        if any(part in excluded for part in path.parts):
            continue
        if path.name in {"trading_radar_run_evidence_start.json",
                         "trading_radar_run_evidence_end.json",
                         "trading_radar_run_evidence.json"}:
            continue
        files.append(path)
    return sorted(files)


def _classify(path: Path, meta: dict, text: str) -> set[str]:
    name = path.name.casefold()
    low = text.casefold()
    categories = set()
    columns = " ".join(meta.get("columns", [])).casefold()

    # Portfolio is based on explicit position/portfolio schema, not any CSV.
    portfolio_name = any(token in name for token in (
        "offene_position", "offene position", "geschlossene position", "portfolio_snapshot",
        "portfolio_positions", "positionsbestand",
    ))
    portfolio_columns = (
        ("ticker" in columns or "symbol" in columns)
        and any(k in columns for k in ("einstieg", "einstiegskurs", "entry", "entry_price"))
        and any(k in columns for k in ("stop", "stop_loss", "stop-loss"))
    )
    if portfolio_name or portfolio_columns:
        categories.add("portfolio")

    candidate_name = any(token in name for token in (
        "kandidat", "candidate", "scanner", "trendwende", "edelmetalle",
        "short_scan", "short_setups", "langfrist_scan", "langfrist_bewertung",
        "setups(", "trading_radar",
    ))
    candidate_content = (
        ("technische kandidaten" in low or "jetzt technisch prüfen" in low
         or "crv" in columns and ("trigger" in columns or "einstieg" in columns))
    )
    # General project documentation mentioning a candidate is not sufficient:
    # require a report/source file or a scanner/candidate-like path.
    if candidate_name and (path.suffix.lower() in {".csv", ".tsv", ".json", ".xlsx", ".xls", ".txt", ".md"}):
        if ("test_" not in name and "readme" not in name and "forensik" not in name
                and "manifest" not in name):
            categories.add("candidates")
    if candidate_content:
        categories.add("candidates")

    event_name = any(token in name for token in (
        "event", "ereignis", "kalender", "fomc", "forexfactory", "gdelt",
    ))
    event_content = path.suffix.lower() == ".json" and (
        any(token in low for token in (
            '"event_date"', '"scheduled_event"', '"release_date"', '"event_time"',
            '"consensus"', '"previous"', '"actual"', '"country"',
        ))
    )
    if event_name or event_content:
        if "test_" not in name and "readme" not in name and "forensik" not in name:
            categories.add("events")
    return categories


def _git_value(*args: str) -> str | None:
    try:
        value = subprocess.check_output(
            ["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()
        return value or None
    except (OSError, subprocess.CalledProcessError):
        return None


def _run_identity() -> dict:
    commit = os.environ.get("GITHUB_SHA") or _git_value("rev-parse", "HEAD")
    return {
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "ref": os.environ.get("GITHUB_REF"),
        "commit_sha": commit,
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "workflow_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "workflow_name": os.environ.get("GITHUB_WORKFLOW"),
        "runtime_environment": _runtime_environment(),
        "source_file_hashes": {
            name: sha256(ROOT / name)
            for name in (
                "Trading_Radar_Alleinauswertung.py",
                "trading_radar_neuauswertung.py",
                "trading_radar_report_gate.py",
                "trading_radar_market_first.py",
                "trading_radar_quality_repairs.py",
                "trading_radar_shared_market.py",
                "trading_radar_five_part.py",
                "market_cache.py",
                "trading_radar_run_evidence.py",
                "trading_radar_thesen.py",
                "tests/test_trading_radar_data_contract.py",
                "tests/test_trading_radar_market_first.py",
                "tests/test_trading_radar_run_evidence.py",
                "trading_radar_portfolio_performance.py",
                "trading_radar_thesen_persistence.py",
                "trading_radar_placeholders.py",
                "trade_story_universum.py",
                "quellenwert_vertrag.py",
                "makro_szenario.py",
                "positionen_tracker.py",
                "offene_positionen_check.py",
                "performance_benchmark.py",
                "beobachtungsliste_sync.py",
                "hebeltrader_sync.py",
                "analyse.py",
                "trendwende_scanner.py",
                "edelmetalle_scanner.py",
                "short_scan_catchup.py",
                "langfrist_scan_catchup.py",
                "struktur_trends.py",
                "youtube_market_sources.py",
                "chatgpt_fallback_paket.py",
                "upload_to_drive.py",
                "send_mail.py",
                "historical_ohlcv.py",
                "historical_ohlcv_pending_queue.py",
                "einzel_check.py",
                "ohlcv_release_bundle.py",
                "scripts/get_gh_release_assets.sh",
                "scripts/restore_ohlcv_release_bundle.sh",
                ".github/workflows/main.yml",
                ".github/workflows/einzel_check.yml",
            )
            if (ROOT / name).is_file()
        },
        "gate_results": {
            key: os.environ.get(key)
            for key in (
                "TRADING_RADAR_CONTRACT_OUTCOME",
                "TRADING_RADAR_STEP_OUTCOME",
                "TRADING_RADAR_OHLCV_PERSISTENCE_GATE",
                "TRADING_RADAR_OHLCV_QUEUE_GATE",
                "TRADING_RADAR_MARKET_FIRST_GATE",
                "TRADING_RADAR_REPORT_GATE",
                "TRADING_RADAR_REPORT_GATE_OUTCOME",
                "TRADING_RADAR_FACHLICH_FINAL",
                "TRADING_RADAR_REPORT_GATE",
                "TRADING_RADAR_REPORT_GATE_OUTCOME",
            )
            if os.environ.get(key) is not None
        },
    }


def collect_snapshot(phase: str) -> dict:
    files = _all_files()
    entries = []
    for path in files:
        try:
            meta = _metadata(path)
        except OSError:
            continue
        text = _read_text(path)
        categories = sorted(_classify(path, meta, text))
        meta["categories"] = categories
        entries.append(meta)

    category_paths = {
        category: [item["path"] for item in entries if category in item["categories"]]
        for category in ("portfolio", "candidates", "events")
    }
    # Portfolio category requires the active backend portfolio source. Candidate
    # and event categories require at least one source each. Coverage is explicit.
    portfolio_found = any(Path(p).name.casefold() == "offene_positionen.csv" for p in category_paths["portfolio"])
    coverage = {
        "portfolio": {
            "status": "AVAILABLE" if portfolio_found else "MISSING",
            "required": ["Offene_Positionen.csv"],
            "found": category_paths["portfolio"],
            "complete": portfolio_found,
        },
        "candidates": {
            "status": "AVAILABLE" if category_paths["candidates"] else "MISSING",
            "required": ["mindestens eine Kandidaten-/Scannerquelle oder aktueller Trading-Radar-Bericht"],
            "found": category_paths["candidates"],
            "complete": bool(category_paths["candidates"]),
        },
        "events": {
            "status": "AVAILABLE" if category_paths["events"] else "MISSING",
            "required": ["mindestens eine Ereignis-/Kalenderquelle"],
            "found": category_paths["events"],
            "complete": bool(category_paths["events"]),
        },
    }
    all_complete = all(item["complete"] for item in coverage.values())
    baseline_complete = coverage["portfolio"]["complete"] and coverage["events"]["complete"]
    # B36: monetary risk calculation is intentionally not part of run evidence.
    risk = []
    production_io_contract = {
        "portfolio_inputs": [
            "Offene_Positionen.csv (positionen_tracker.py / analyse.py)",
            "Google Drive spreadsheet: Offene_Positionen (positionen_tracker.py)",
            "Geschlossene Positionen_Initialbestand.csv (offene_positionen_check.py)",
        ],
        "portfolio_outputs": [
            "Offene Positionen+Check.csv (offene_positionen_check.py)",
            "Geschlossene Positionen.csv (offene_positionen_check.py)",
            "Drive sheet: Offene Positionen+Check",
        ],
        "candidate_inputs_and_outputs": [
            "Setups(<Datum>).csv / Briefing(<Datum>).txt (analyse.py / Trading_Radar_Alleinauswertung.py)",
            "Trendwende_Setups(<Datum>).csv / Trendwende_Briefing(<Datum>).txt (trendwende_scanner.py)",
            "Edelmetalle_Setups(<Datum>).csv / Edelmetalle_Briefing(<Datum>).txt (edelmetalle_scanner.py)",
            "Short_Setups(<Datum>).csv / Short_Briefing(<Datum>).txt (short_scanner.py)",
            "Langfrist_Bewertung(<Datum>).csv / Langfrist_Briefing(<Datum>).txt (langfrist_scanner.py)",
            "Auswertung(<Datum>).txt (Trading_Radar_Alleinauswertung.py)",
        ],
        "event_inputs_and_caches": [
            "fomc_termine.json (analyse.py)",
            ".macro_cache/forexfactory_calendar.json (makro_szenario.py)",
            ".macro_cache/geo_news_cache.json (makro_szenario.py)",
            "GDELT / LME runner outputs where emitted by their source modules",
        ],
        "supported_inventory_formats": sorted(SUPPORTED),
    }
    return {
        "schema_version": 3,
        "phase": phase,
        "run_identity": _run_identity(),
        "production_io_contract": production_io_contract,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "root": ".",
        "overall_status": "AVAILABLE" if all_complete else ("BASELINE_CAPTURED" if phase == "start" and baseline_complete else "INCOMPLETE"),
        "coverage_complete": all_complete,
        "baseline_coverage_complete": baseline_complete,
        "coverage": coverage,
        "source_count": len(entries),
        "sources": entries,
        "risk": risk,
        "limitations": [
            "AVAILABLE requires portfolio, candidate and event coverage to be complete.",
            "Spreadsheet files are fingerprinted but not row-count parsed.",
            "B36: monetary risk calculations and assumed position quantities are intentionally excluded from run evidence.",
        ],
    }


def finalize_gate_result() -> int:
    try:
        end = json.loads(END_FILE.read_text(encoding="utf-8"))
        summary = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"TRADING_RADAR_EVIDENCE_FINALIZE=FAIL | {exc}", file=sys.stderr)
        return 1
    result = os.environ.get("TRADING_RADAR_REPORT_GATE", "").strip().casefold()
    final_status = os.environ.get("TRADING_RADAR_FACHLICH_FINAL", "").strip()
    if result not in {"success", "failure", "cancelled", "skipped"}:
        result = "missing"
    status = "PASS" if result == "success" else "FAIL"
    for payload in (end, summary.get("end", {})):
        identity = payload.setdefault("run_identity", {})
        gates = identity.setdefault("gate_results", {})
        for key in (
            "TRADING_RADAR_CONTRACT_OUTCOME",
            "TRADING_RADAR_STEP_OUTCOME",
            "TRADING_RADAR_OHLCV_PERSISTENCE_GATE",
            "TRADING_RADAR_OHLCV_QUEUE_GATE",
            "TRADING_RADAR_MARKET_FIRST_GATE",
        ):
            value = os.environ.get(key)
            if value is not None and value.strip():
                gates[key] = value.strip()
        gates["TRADING_RADAR_REPORT_GATE"] = status
        gates["TRADING_RADAR_REPORT_GATE_OUTCOME"] = result
        if final_status in {"FINAL", "NICHT_FINAL"}:
            gates["TRADING_RADAR_FACHLICH_FINAL"] = final_status
    summary["run_identity"] = end.get("run_identity", {})
    END_FILE.write_text(json.dumps(end, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    SUMMARY_FILE.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"TRADING_RADAR_REPORT_GATE={status}")
    return 0



def validate_final_evidence() -> int:
    """Validate the final run-evidence artifact after the report-gate result is attached."""
    try:
        end = json.loads(END_FILE.read_text(encoding="utf-8"))
        summary = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | {exc}", file=sys.stderr)
        return 1
    identity = end.get("run_identity") if isinstance(end, dict) else None
    if not isinstance(identity, dict):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | run_identity fehlt", file=sys.stderr)
        return 1
    # A run identity is useful only when it identifies one immutable GitHub
    # checkout and one workflow execution. Empty-but-equal values are not proof.
    identity_fields = ("repository", "ref", "commit_sha", "workflow_run_id", "workflow_run_attempt")
    missing_identity = [key for key in identity_fields if not str(identity.get(key) or "").strip()]
    if missing_identity:
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Laufidentität unvollständig: " + ", ".join(missing_identity), file=sys.stderr)
        return 1
    if not re.fullmatch(r"[0-9a-f]{40,64}", str(identity.get("commit_sha") or ""), re.I):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Commit-SHA fehlt oder ist ungültig", file=sys.stderr)
        return 1
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", str(identity.get("repository") or "")):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Repository-Identität ist ungültig", file=sys.stderr)
        return 1
    if not re.fullmatch(r"[0-9]+", str(identity.get("workflow_run_id") or "")) or not re.fullmatch(r"[0-9]+", str(identity.get("workflow_run_attempt") or "")):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Workflow-Run-ID/Attempt ist ungültig", file=sys.stderr)
        return 1
    gates = identity.get("gate_results") or {}
    required = (
        "TRADING_RADAR_CONTRACT_OUTCOME", "TRADING_RADAR_STEP_OUTCOME",
        "TRADING_RADAR_OHLCV_PERSISTENCE_GATE", "TRADING_RADAR_OHLCV_QUEUE_GATE",
        "TRADING_RADAR_MARKET_FIRST_GATE",
        "TRADING_RADAR_REPORT_GATE", "TRADING_RADAR_REPORT_GATE_OUTCOME",
        "TRADING_RADAR_FACHLICH_FINAL",
    )
    missing = [key for key in required if not gates.get(key)]
    if missing:
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Gate-Ergebnisse fehlen: " + ", ".join(missing), file=sys.stderr)
        return 1
    # A failed report gate is a valid recorded outcome for a NICHT_FINAL run.
    # Evidence validation verifies completeness and truthful status; it must not
    # require a failed quality gate to be rewritten as success.
    report_gate_passed = (
        gates["TRADING_RADAR_REPORT_GATE"] == "PASS"
        and gates["TRADING_RADAR_REPORT_GATE_OUTCOME"] == "success"
    )
    report_gate_failed = (
        gates["TRADING_RADAR_REPORT_GATE"] == "FAIL"
        and gates["TRADING_RADAR_REPORT_GATE_OUTCOME"] in {"failure", "cancelled", "skipped"}
    )
    if not (report_gate_passed or (
        report_gate_failed and gates["TRADING_RADAR_FACHLICH_FINAL"] == "NICHT_FINAL"
    )):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Report-Gate-Ausgang widerspricht Fachstatus", file=sys.stderr)
        return 1
    if gates["TRADING_RADAR_FACHLICH_FINAL"] == "FINAL":
        expected = {
            "TRADING_RADAR_CONTRACT_OUTCOME": "success",
            "TRADING_RADAR_STEP_OUTCOME": "success",
            "TRADING_RADAR_OHLCV_PERSISTENCE_GATE": "PASS",
            "TRADING_RADAR_OHLCV_QUEUE_GATE": "PASS",
            "TRADING_RADAR_MARKET_FIRST_GATE": "PASS",
        }
        failed = [key for key, value in expected.items() if gates.get(key) != value]
        if failed:
            print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | FINAL trotz fehlgeschlagener Gates: " + ", ".join(failed), file=sys.stderr)
            return 1
    start = summary.get("start") if isinstance(summary, dict) else None
    end_payload = summary.get("end") if isinstance(summary, dict) else None
    if not isinstance(start, dict) or not isinstance(end_payload, dict):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Start-/End-Snapshot fehlt", file=sys.stderr)
        return 1
    start_id = start.get("run_identity") or {}
    end_id = end_payload.get("run_identity") or {}
    summary_identity = summary.get("run_identity") or {}
    if summary_identity != identity or end_id.get("gate_results") != gates:
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Zusammenfassender Laufnachweis widerspricht End-Snapshot/Gate-Ergebnis", file=sys.stderr)
        return 1
    if any(
        start_id.get(key) != identity.get(key) or end_id.get(key) != identity.get(key)
        for key in ("repository", "ref", "commit_sha", "workflow_run_id", "workflow_run_attempt")
    ):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Start/End/Gate-Nachweis nicht demselben Lauf zugeordnet", file=sys.stderr)
        return 1
    required_source_files = {
        "Trading_Radar_Alleinauswertung.py", "trading_radar_neuauswertung.py",
        "trading_radar_report_gate.py", "trading_radar_market_first.py",
        "trading_radar_quality_repairs.py", "trading_radar_shared_market.py",
        "trading_radar_five_part.py", "market_cache.py",
        "tests/test_trading_radar_data_contract.py",
        "tests/test_trading_radar_market_first.py",
        "tests/test_trading_radar_run_evidence.py",
        "trading_radar_run_evidence.py", "trading_radar_thesen.py",
        "trading_radar_portfolio_performance.py", "offene_positionen_check.py",
        "historical_ohlcv.py", "historical_ohlcv_pending_queue.py", "einzel_check.py",
        "ohlcv_release_bundle.py", "scripts/get_gh_release_assets.sh",
        "scripts/restore_ohlcv_release_bundle.sh",
        ".github/workflows/main.yml", ".github/workflows/einzel_check.yml",
    }
    end_code_hashes = identity.get("source_file_hashes")
    start_code_hashes = start_id.get("source_file_hashes")
    if not isinstance(end_code_hashes, dict) or not required_source_files.issubset(end_code_hashes):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Quellcode-Hashes unvollständig", file=sys.stderr)
        return 1
    if not isinstance(start_code_hashes, dict) or start_code_hashes != end_code_hashes:
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Quellcode-Hashes zwischen Start und Ende weichen ab", file=sys.stderr)
        return 1
    if any(not re.fullmatch(r"[0-9a-f]{64}", str(end_code_hashes.get(name) or ""), re.I) for name in required_source_files):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | mindestens ein Quellcode-Hash ist ungültig", file=sys.stderr)
        return 1
    sources = end_payload.get("sources")
    if not isinstance(sources, list) or not sources or any(
        not isinstance(item, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256") or ""), re.I)
        for item in sources
    ):
        print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=FAIL | Eingabedaten-Hashes fehlen", file=sys.stderr)
        return 1
    print("TRADING_RADAR_EVIDENCE_FINAL_CHECK=PASS | Run-ID, Commit, Quellen-Hashes und sämtliche Gate-Ergebnisse sind verknüpft")
    return 0


def run(phase: str) -> int:
    snapshot = collect_snapshot(phase)
    target = START_FILE if phase == "start" else END_FILE
    target.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if phase == "end":
        summary = {"schema_version": 3, "start": None, "end": snapshot,
                   "run_identity": snapshot.get("run_identity", {})}
        try:
            start = json.loads(START_FILE.read_text(encoding="utf-8"))
            summary["start"] = start
        except (OSError, json.JSONDecodeError):
            summary["start_error"] = "Start-Snapshot fehlt oder ist unlesbar."
            summary["overall_status"] = "INCOMPLETE"
        else:
            # The start snapshot is intentionally before scanners/report generation:
            # it must establish the portfolio baseline and event source, while the
            # end snapshot must have all three categories. A missing start candidate
            # source is therefore visible but does not make a successful end-to-end
            # inventory mathematically impossible.
            summary["overall_status"] = (
                "AVAILABLE"
                if start.get("baseline_coverage_complete") is True
                and snapshot.get("coverage_complete") is True
                else "INCOMPLETE"
            )
            summary["coverage_complete"] = summary["overall_status"] == "AVAILABLE"
            summary["source_changes"] = {
                phase_name: {
                    "added": sorted(set(snapshot["coverage"][phase_name]["found"]) - set(start["coverage"][phase_name]["found"])),
                    "removed": sorted(set(start["coverage"][phase_name]["found"]) - set(snapshot["coverage"][phase_name]["found"])),
                }
                for phase_name in ("portfolio", "candidates", "events")
            }
        SUMMARY_FILE.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"TRADING_RADAR_EVIDENCE_PHASE={phase}")
    print(f"TRADING_RADAR_EVIDENCE_STATUS={snapshot['overall_status']}")
    for category, detail in snapshot["coverage"].items():
        print(f"COVERAGE_{category.upper()}={detail['status']} | sources={len(detail['found'])}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "trace-finalize":
        raise SystemExit(finalize_workflow_trace())
    if len(sys.argv) == 2 and sys.argv[1] == "gate-result":
        raise SystemExit(finalize_gate_result())
    if len(sys.argv) == 2 and sys.argv[1] == "validate-final":
        raise SystemExit(validate_final_evidence())
    if len(sys.argv) != 2 or sys.argv[1] not in {"start", "end"}:
        print("Usage: python trading_radar_run_evidence.py start|end|gate-result|validate-final|trace-finalize", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(run(sys.argv[1]))
