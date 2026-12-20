from __future__ import annotations

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "audit_trading_radar_report_artifact.py"
_SPEC = importlib.util.spec_from_file_location("trading_radar_report_artifact_audit", _SCRIPT)
_MODULE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_MODULE)


def test_non_final_report_with_findings_completes_diagnostic_audit():
    exit_code, outcome = _MODULE.evaluate_audit_result(
        "NICHT_FINAL",
        ["DXY-Delta widerspricht Live-Snapshot", "Makro-Gate ist mehrdeutig"],
        [],
    )
    assert (exit_code, outcome) == (0, "COMPLETED_WITH_FINDINGS")


def test_non_final_report_without_findings_is_still_not_final():
    exit_code, outcome = _MODULE.evaluate_audit_result("NICHT_FINAL", [], [])
    assert (exit_code, outcome) == (0, "COMPLETED_NON_FINAL")


def test_non_final_report_does_not_hide_technical_audit_failure():
    exit_code, outcome = _MODULE.evaluate_audit_result(
        "NICHT_FINAL",
        ["DXY-Delta widerspricht Live-Snapshot"],
        ["Validator konnte nicht geladen werden"],
    )
    assert (exit_code, outcome) == (1, "FAIL")


def test_final_report_with_any_content_finding_is_a_completed_audit_not_a_pass():
    # The audit itself completed; the workflow's final quality gate must still
    # reject this report because report_findings is non-zero.
    exit_code, outcome = _MODULE.evaluate_audit_result(
        "FINAL",
        ["DXY-Delta widerspricht Live-Snapshot"],
        [],
    )
    assert (exit_code, outcome) == (0, "COMPLETED_WITH_FINDINGS")


def test_final_report_without_findings_passes():
    exit_code, outcome = _MODULE.evaluate_audit_result("FINAL", [], [])
    assert (exit_code, outcome) == (0, "PASS")


def test_unknown_report_status_fails_closed():
    exit_code, outcome = _MODULE.evaluate_audit_result("UNKNOWN", [], [])
    assert (exit_code, outcome) == (1, "FAIL")


def test_workflow_keeps_report_findings_as_a_separate_release_blocking_gate():
    workflow = (_ROOT / ".github" / "workflows" / "test-gemini-auswertung.yml").read_text(encoding="utf-8")
    assert "REPORT_STATUS: ${{ steps.dynamic-report-audit.outputs.report_status || 'UNKNOWN' }}" in workflow
    assert "REPORT_FINDINGS: ${{ steps.dynamic-report-audit.outputs.finding_count || '-1' }}" in workflow
    assert '"$REPORT_STATUS" = "FINAL"' in workflow
    assert '"$REPORT_FINDINGS" = "0"' in workflow
    assert '"$AUDIT_TECHNICAL_ERRORS" = "0"' in workflow
    assert "::error::Letzter Hauptlauf ist fachlich NICHT_FINAL" in workflow
