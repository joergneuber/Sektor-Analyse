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


def test_non_cancelled_latest_main_run_without_artifact_is_returned_without_fallback():
    latest_failed = _run(1484, "2026-12-29T04:20:26Z", conclusion="failure")
    previous_report = _run(1483, "2026-12-28T20:18:31Z", conclusion="success")
    payload = {"workflow_runs": [latest_failed, previous_report]}
    artifacts = {
        1484: {"artifacts": []},
        1483: {"artifacts": [
            {"id": 18092031745, "name": "trading-radar-NICHT_FINAL-1483", "expired": False}
        ]},
    }
    latest, selected, artifact = _MODULE.select_latest_report_run(payload, artifacts)
    assert latest["id"] == 1484
    assert selected["id"] == 1484
    assert artifact is None


def test_main_skips_cancelled_run_without_artifact_and_marks_previous_report_stale(
    monkeypatch, tmp_path
):
    latest_cancelled = _run(
        52900499151, "2026-12-31T04:20:27Z", conclusion="cancelled"
    )
    previous = _run(
        52899990000, "2026-12-31T03:00:00Z", conclusion="success"
    )
    payload = {"workflow_runs": [latest_cancelled, previous]}
    calls = []

    def fake_api(endpoint):
        calls.append(endpoint)
        if endpoint.endswith("/runs?branch=main&per_page=100"):
            return payload
        if endpoint.endswith("/runs/52900499151/artifacts?per_page=100"):
            return {"artifacts": []}
        if endpoint.endswith("/runs/52899990000/artifacts?per_page=100"):
            return {"artifacts": [{
                "id": 9001,
                "name": "trading-radar-FINAL-52899990000",
                "expired": False,
                "digest": "sha256:abc",
            }]}
        raise AssertionError(f"Unexpected API endpoint: {endpoint}")

    output = tmp_path / "github-output.txt"
    monkeypatch.setattr(_MODULE, "_gh_api", fake_api)
    monkeypatch.setenv("GITHUB_REPOSITORY", "joergneuber/Sektor-Analyse")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_SHA", "sha-current")

    assert _MODULE.main() == 0
    values = dict(
        line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()
    )
    assert values["run_id"] == "52899990000"
    assert values["report_is_current"] == "false"
    assert values["run_commit"] == "sha-52899990000"
    assert calls == [
        "repos/joergneuber/Sektor-Analyse/actions/workflows/main.yml/runs?branch=main&per_page=100",
        "repos/joergneuber/Sektor-Analyse/actions/runs/52900499151/artifacts?per_page=100",
        "repos/joergneuber/Sektor-Analyse/actions/runs/52899990000/artifacts?per_page=100",
    ]


def test_main_accepts_stale_latest_run_without_report_as_not_applicable(
    monkeypatch, tmp_path
):
    latest_failed = _run(53100000000, "2027-01-01T04:20:27Z", conclusion="failure")
    older_with_report = _run(53090000000, "2026-12-31T23:00:00Z", conclusion="success")
    payload = {"workflow_runs": [latest_failed, older_with_report]}
    calls = []

    def fake_api(endpoint):
        calls.append(endpoint)
        if endpoint.endswith("/runs?branch=main&per_page=100"):
            return payload
        if endpoint.endswith("/runs/53100000000/artifacts?per_page=100"):
            return {"artifacts": []}
        raise AssertionError("A stale missing report must not trigger an older-run fallback")

    output = tmp_path / "github-output.txt"
    monkeypatch.setattr(_MODULE, "_gh_api", fake_api)
    monkeypatch.setenv("GITHUB_REPOSITORY", "joergneuber/Sektor-Analyse")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_SHA", "sha-current-code")

    assert _MODULE.main() == 0
    values = dict(
        line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()
    )
    assert values["run_id"] == "53100000000"
    assert values["run_commit"] == "sha-53100000000"
    assert values["report_is_current"] == "false"
    assert values["artifact_id"] == ""
    assert values["artifact_name"] == ""
    assert values["artifact_digest"] == "unavailable"
    assert calls == [
        "repos/joergneuber/Sektor-Analyse/actions/workflows/main.yml/runs?branch=main&per_page=100",
        "repos/joergneuber/Sektor-Analyse/actions/runs/53100000000/artifacts?per_page=100",
    ]


def test_main_does_not_search_past_first_non_cancelled_run_without_artifact(
    monkeypatch, tmp_path
):
    latest_cancelled = _run(
        52900499151, "2026-12-31T04:20:27Z", conclusion="cancelled"
    )
    latest_non_cancelled = _run(
        52899990000, "2026-12-31T03:00:00Z", conclusion="failure"
    )
    older_with_report = _run(
        52890000000, "2026-12-30T20:00:00Z", conclusion="success"
    )
    payload = {"workflow_runs": [
        latest_cancelled, latest_non_cancelled, older_with_report
    ]}
    calls = []

    def fake_api(endpoint):
        calls.append(endpoint)
        if endpoint.endswith("/runs?branch=main&per_page=100"):
            return payload
        if endpoint.endswith("/runs/52900499151/artifacts?per_page=100"):
            return {"artifacts": []}
        if endpoint.endswith("/runs/52899990000/artifacts?per_page=100"):
            return {"artifacts": []}
        raise AssertionError("Older artifact must not be queried")

    output = tmp_path / "github-output.txt"
    monkeypatch.setattr(_MODULE, "_gh_api", fake_api)
    monkeypatch.setenv("GITHUB_REPOSITORY", "joergneuber/Sektor-Analyse")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_SHA", "sha-52899990000")

    assert _MODULE.main() == 1
    assert not output.exists()
    assert len(calls) == 3
