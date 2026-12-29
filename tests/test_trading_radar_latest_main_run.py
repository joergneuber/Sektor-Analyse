from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "trading_radar_latest_main_run.py"
_SPEC = importlib.util.spec_from_file_location("trading_radar_latest_main_run", _MODULE_PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_MODULE)


def _run(run_id, created_at, *, branch="main", path=".github/workflows/main.yml", status="completed", conclusion="success"):
    return {
        "id": run_id,
        "run_number": run_id,
        "created_at": created_at,
        "head_branch": branch,
        "path": path,
        "status": status,
        "conclusion": conclusion,
        "head_sha": f"sha-{run_id}",
    }


def test_selects_latest_main_run_independent_of_status_and_conclusion():
    payload = {"workflow_runs": [
        _run(10, "2026-12-20T08:00:00Z", conclusion="success"),
        _run(11, "2026-12-20T08:05:00Z", status="in_progress", conclusion=None),
        _run(12, "2026-12-20T08:04:00Z", conclusion="failure"),
    ]}
    selected = _MODULE.select_latest_main_run(payload)
    assert selected["id"] == 11
    assert selected["status"] == "in_progress"
    assert selected["conclusion"] is None


def test_ignores_runs_from_other_branches_and_workflows():
    payload = {"workflow_runs": [
        _run(20, "2026-12-20T09:00:00Z", branch="feature"),
        _run(21, "2026-12-20T09:01:00Z", path=".github/workflows/test-gemini-auswertung.yml"),
        _run(19, "2026-12-20T08:59:00Z"),
    ]}
    assert _MODULE.select_latest_main_run(payload)["id"] == 19


def test_fails_when_no_main_run_exists():
    try:
        _MODULE.select_latest_main_run({"workflow_runs": []})
    except _MODULE.SelectionError as exc:
        assert "Kein Hauptlauf" in str(exc)
    else:
        raise AssertionError("Missing main run must fail closed")


def test_production_report_is_applicable_only_to_the_exact_tested_commit():
    current = _run(22, "2026-12-21T21:00:00Z")
    assert _MODULE.report_matches_commit(current, "sha-22") is True
    assert _MODULE.report_matches_commit(current, "sha-21") is False
    assert _MODULE.report_matches_commit(current, "") is False
    assert _MODULE.report_matches_commit({**current, "head_sha": ""}, "sha-22") is False


def test_selects_report_artifact_for_the_exact_run_regardless_of_run_outcome():
    artifacts = {"artifacts": [
        {"id": 101, "name": "trading-radar-NICHT_FINAL-42", "expired": False, "digest": "sha256:abc"},
        {"id": 102, "name": "trading-radar-run-evidence-42", "expired": False},
        {"id": 103, "name": "trading-radar-FINAL-41", "expired": False},
    ]}
    assert _MODULE.select_report_artifact(artifacts, 42)["id"] == 101


def test_missing_or_expired_report_for_selected_run_fails_closed():
    artifacts = {"artifacts": [
        {"id": 201, "name": "trading-radar-FINAL-41", "expired": False},
        {"id": 202, "name": "trading-radar-NICHT_FINAL-42", "expired": True},
    ]}
    try:
        _MODULE.select_report_artifact(artifacts, 42)
    except _MODULE.SelectionError as exc:
        assert "kein verfügbares" in str(exc)
        assert "kein älterer Lauf" in str(exc)
    else:
        raise AssertionError("Missing latest report must fail closed")


def test_ambiguous_report_artifacts_for_same_run_fail_closed():
    artifacts = {"artifacts": [
        {"id": 301, "name": "trading-radar-FINAL-42", "expired": False},
        {"id": 302, "name": "trading-radar-NICHT_FINAL-42", "expired": False},
    ]}
    try:
        _MODULE.select_report_artifact(artifacts, 42)
    except _MODULE.SelectionError as exc:
        assert "nicht eindeutig" in str(exc)
    else:
        raise AssertionError("Ambiguous artifacts must fail closed")


def test_regression_workflow_stays_manual_only_and_reads_cross_run_artifacts():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "test-gemini-auswertung.yml"
    ).read_text(encoding="utf-8")
    assert "workflow_dispatch:" in workflow
    assert "  push:" not in workflow
    assert "  pull_request:" not in workflow
    assert "workflow_run:" not in workflow
    assert "  actions: read" in workflow
    assert "actions/download-artifact@v4" in workflow
    assert "run-id: ${{ steps.latest-main-run.outputs.run_id }}" in workflow
    assert "python scripts/audit_trading_radar_report_artifact.py" in workflow
    assert workflow.count("ref: ${{ github.sha }}") == 2
    assert "report_is_current" in workflow
    assert "NOT_APPLICABLE_STALE" in workflow
    assert "if: ${{ steps.report-freshness.outputs.is_current == 'true' }}" in workflow
    assert 'if [ -z "$REPORT_COMMIT" ]' in workflow
    assert "Freigabeprüfung bricht fail-closed ab" in workflow


def test_cancelled_latest_main_run_without_artifact_uses_previous_report_as_stale():
    latest_cancelled = _run(1484, "2026-12-29T04:20:26Z", conclusion="cancelled")
    previous_report = _run(1483, "2026-12-28T20:18:31Z", conclusion="failure")
    payload = {"workflow_runs": [latest_cancelled, previous_report]}
    artifacts = {
        1483: {"artifacts": [
            {"id": 18092031745, "name": "trading-radar-NICHT_FINAL-1483", "expired": False}
        ]}
    }
    latest, selected, artifact = _MODULE.select_latest_report_run(payload, artifacts)
    assert latest["id"] == 1484
    assert selected["id"] == 1483
    assert artifact["id"] == 18092031745
    assert _MODULE.report_matches_commit(selected, "sha-1484") is False


def test_non_cancelled_latest_main_run_without_artifact_still_fails_closed():
    latest_failed = _run(1484, "2026-12-29T04:20:26Z", conclusion="failure")
    previous_report = _run(1483, "2026-12-28T20:18:31Z", conclusion="success")
    payload = {"workflow_runs": [latest_failed, previous_report]}
    artifacts = {
        1483: {"artifacts": [
            {"id": 18092031745, "name": "trading-radar-NICHT_FINAL-1483", "expired": False}
        ]}
    }
    try:
        _MODULE.select_latest_report_run(payload, artifacts)
    except _MODULE.SelectionError as exc:
        assert "kein verfügbares" in str(exc) or "fehlen Artefakt-Metadaten" in str(exc)
    else:
        raise AssertionError("A failed latest run without report must not silently fall back")
