"""Focused regressions for Trading-Radar finality, DXY parsing and Google 503 recovery."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import importlib.util
import os
import subprocess
import sys
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import Trading_Radar_Alleinauswertung as radar
from trading_radar_neuauswertung import (
    normalize_market_first_report_structure,
    validate_macro_phase_block,
)

_GATE_SPEC = importlib.util.spec_from_file_location(
    "trading_radar_gate_for_503_regression", ROOT / "trading_radar_report_gate.py"
)
_GATE = importlib.util.module_from_spec(_GATE_SPEC)
_GATE_SPEC.loader.exec_module(_GATE)

_FIXTURE_SPEC = importlib.util.spec_from_file_location(
    "trading_radar_gate_fixture_for_503_regression",
    ROOT / "tests" / "test_trading_radar_report_gate.py",
)
_FIXTURE = importlib.util.module_from_spec(_FIXTURE_SPEC)
_FIXTURE_SPEC.loader.exec_module(_FIXTURE)


class HttpStatusError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.resp = SimpleNamespace(status=status)


class SequenceRequest:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def execute(self):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_bold_macro_heading_is_canonicalized_without_changing_phase_fields():
    report = """1. Trading-Radar
**MAKROPHASE**
Status: ÜBERGANG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach: Hochkonjunktur
Kurzbegründung: ISM signalisiert Expansion und Realzinsen sind erhöht.
Stützende Evidenz: ISM Manufacturing PMI 55.4; Realzins 2.80 Prozent.
Gegenbelege: Keine belastbaren Gegenbelege für den expansiven Status.
Datenlücken und Revisionen: Keine bekannt.
Makro-Gate: FREIGEGEBEN

2. Thesen-Update
"""
    normalized = normalize_market_first_report_structure(report)
    assert "### MAKROPHASE\n" in normalized
    assert "**MAKROPHASE**" not in normalized
    section = normalized.split("1. Trading-Radar", 1)[1].split("2. Thesen-Update", 1)[0]
    assert validate_macro_phase_block(section) == []


def test_dxy_risk_observation_accepts_yahoo_ticker_in_parentheses():
    report = _FIXTURE.report_fixture()
    report = report.replace("DXY: 100,00", "DXY (DX-Y.NYB): 100,00")
    errors = _GATE.validate_report(report)
    assert not [
        error for error in errors
        if "DXY" in error or "Dollarproxy" in error or "Dollar-Proxy" in error
    ], errors


def test_google_api_503_is_retried_and_successful_result_is_returned():
    request = SequenceRequest([HttpStatusError(503), HttpStatusError(503), {"values": [["ok"]]}])
    with patch.object(radar.time, "sleep") as sleep:
        result = radar._execute_google_api_request_with_retry(request, context="Tab 2")
    assert result == {"values": [["ok"]]}
    assert request.calls == 3
    assert [call.args[0] for call in sleep.call_args_list] == [5.0, 15.0]


def test_google_api_non_transient_error_is_not_retried():
    request = SequenceRequest([HttpStatusError(400), {"unused": True}])
    with patch.object(radar.time, "sleep") as sleep:
        try:
            radar._execute_google_api_request_with_retry(request, context="Tab 2")
        except HttpStatusError as exc:
            assert exc.resp.status == 400
        else:
            raise AssertionError("HTTP 400 must be propagated")
    assert request.calls == 1
    sleep.assert_not_called()


def test_google_api_503_retry_is_bounded_and_propagates_after_final_attempt():
    request = SequenceRequest([HttpStatusError(503) for _ in range(4)])
    with patch.object(radar.time, "sleep") as sleep:
        try:
            radar._execute_google_api_request_with_retry(request, context="Tab 2")
        except HttpStatusError as exc:
            assert exc.resp.status == 503
        else:
            raise AssertionError("Exhausted HTTP 503 retries must fail closed")
    assert request.calls == 4
    assert [call.args[0] for call in sleep.call_args_list] == [5.0, 15.0, 30.0]


def test_workflow_keeps_report_gate_and_evidence_order_fail_closed():
    workflow = (ROOT / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")

    def step_block(step_name):
        marker = f"- name: {step_name}"
        start = workflow.index(marker)
        end = workflow.find("\n      - name:", start + len(marker))
        assert end != -1, f"Workflow step has no following boundary: {step_name}"
        return start, workflow[start:end]

    snapshot, snapshot_block = step_block("Trading-Radar Portfolio-/Risiko-Snapshot Ende")
    report_check, report_block = step_block(
        "Neue Trading-Radar technisch gültig und frisch verifizieren"
    )
    evidence_gate_result, evidence_gate_block = step_block(
        "Trading-Radar Evidence nach Report-Gate finalisieren"
    )
    evidence_final, evidence_final_block = step_block(
        "Trading-Radar Evidence final validieren"
    )
    artifact, artifact_block = step_block(
        "Trading-Radar-Laufbericht als Historien-Artifact sichern"
    )

    assert snapshot < report_check < evidence_gate_result < evidence_final < artifact
    assert "if: ${{ always() }}" in snapshot_block
    assert "python trading_radar_run_evidence.py end" in snapshot_block

    assert "id: trading-radar-report-check" in report_block
    assert "if: always()" in report_block
    # Keep the report check non-blocking so all diagnostics and artifacts run.
    assert "continue-on-error: true" in report_block
    assert 'echo "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL"' in report_block
    assert "python trading_radar_report_gate.py" in report_block
    # A failed report gate must downgrade the report itself, verify one
    # unambiguous NICHT_FINAL marker, and keep the report explicitly non-final.
    assert "if ! python trading_radar_report_gate.py" in report_block
    assert "sed -i 's/^TRADING_RADAR_FACHLICH_FINAL=FINAL$/TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL/'" in report_block
    assert "report_status_count" in report_block
    assert "grep -qx 'TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL'" in report_block
    assert 'echo "TRADING_RADAR_REPORT_MAIL_ELIGIBLE=true" >> "$GITHUB_OUTPUT"' in report_block

    assert "if: ${{ always() && hashFiles('trading_radar_run_evidence_start.json') != '' && hashFiles('trading_radar_run_evidence_end.json') != '' }}" in evidence_gate_block
    assert "python trading_radar_run_evidence.py gate-result" in evidence_gate_block
    assert "continue-on-error:" not in evidence_gate_block
    assert "steps.trading-radar-report-check.outcome" in evidence_gate_block
    assert "outputs.TRADING_RADAR_FACHLICH_FINAL || 'NICHT_FINAL'" in evidence_gate_block
    assert "id: trading-radar-evidence-final" in evidence_final_block
    assert "if: ${{ always() && hashFiles('trading_radar_run_evidence_end.json') != '' }}" in evidence_final_block
    assert "python trading_radar_run_evidence.py validate-final" in evidence_final_block
    assert "continue-on-error:" not in evidence_final_block

    # The report artifact is audit history, not a publication gate: it must
    # still be retained for a technically generated NICHT_FINAL report.
    assert "if: ${{ always() && steps.trading-radar.outputs.status == 'SUCCESS' && steps.trading-radar.outputs.report_path != '' }}" in artifact_block
    assert "outputs.TRADING_RADAR_FACHLICH_FINAL || 'NICHT_FINAL'" in artifact_block
    assert "path: ${{ steps.trading-radar.outputs.report_path }}" in artifact_block
    assert "github.run_id" in artifact_block
    assert "retention-days: 90" in artifact_block

    _, drive_block = step_block("Daten hochladen")
    assert "steps.trading-radar-report-check.outcome == 'success'" in drive_block
    assert "outputs.TRADING_RADAR_FACHLICH_FINAL == 'FINAL'" in drive_block

    final_job_gate = workflow.index(
        "- name: Trading-Radar fachliche Finalität als Jobstatus erzwingen"
    )
    assert final_job_gate > workflow.index(
        "- name: Trading-Radar Laufnachweis als Artifact sichern"
    )
    final_block = workflow[final_job_gate:]
    assert "if: ${{ always() }}" in final_block
    assert "TRADING_RADAR_REPORT_CHECK_OUTCOME" in final_block
    assert '"$TRADING_RADAR_FACHLICH_FINAL" != "FINAL"' in final_block
    assert '"$TRADING_RADAR_REPORT_CHECK_OUTCOME" != "success"' in final_block
    assert '"$TRADING_RADAR_EVIDENCE_OUTCOME" != "success"' in final_block
    assert "exit 1" in final_block


def test_macro_heading_with_mismatched_markdown_delimiters_is_not_rewritten():
    report = """1. Trading-Radar
**MAKROPHASE__
Status: ÜBERGANG
Phase: Aufschwung
Sonderzustand: KEINER
2. Thesen-Update
"""
    normalized = normalize_market_first_report_structure(report)
    assert "**MAKROPHASE__" in normalized
    assert "### MAKROPHASE" not in normalized


def test_dxy_risk_observation_rejects_unknown_parenthetical_ticker():
    report = _FIXTURE.report_fixture()
    report = report.replace("DXY: 100,00", "DXY (UNKNOWN): 100,00")
    errors = _GATE.validate_report(report)
    assert any("DXY" in error for error in errors), errors


def test_trading_radar_data_contract_is_a_mandatory_preflight_before_production():
    workflow = (ROOT / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
    regression_name = "- name: Trading-Radar Datenvertrag Regressionstest"
    production_name = "- name: Trading-Radar erstellen"
    regression_index = workflow.index(regression_name)
    production_index = workflow.index(production_name)
    assert regression_index < production_index

    next_step = workflow.find("\n      - name:", regression_index + len(regression_name))
    assert next_step != -1, "Data-contract preflight has no following workflow-step boundary"
    regression_block = workflow[regression_index:next_step]
    assert "id: trading-radar-contract" in regression_block
    assert 'run: python -m unittest discover -s tests -p "test_trading_radar_data_contract.py"' in regression_block
    assert "continue-on-error:" not in regression_block
    assert "if:" not in regression_block


def test_dxy_risk_observation_rejects_uup_mislabelled_as_dxy():
    report = _FIXTURE.report_fixture()
    report = report.replace("DXY: 100,00", "DXY (UUP): 100,00")
    errors = _GATE.validate_report(report)
    assert any("DXY" in error for error in errors), errors



def test_final_job_gate_runs_after_diagnostics_and_only_greenlights_final_reports():
    workflow = yaml.load(
        (ROOT / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    steps = workflow["jobs"]["run-scripts"]["steps"]
    gate_name = "Trading-Radar fachliche Finalität als Jobstatus erzwingen"
    gate_positions = [i for i, step in enumerate(steps) if step.get("name") == gate_name]
    assert len(gate_positions) == 1
    gate_index = gate_positions[0]
    assert gate_index == len(steps) - 1, "Finality gate must be the final workflow step"
    assert steps[gate_index].get("if") == "${{ always() }}"
    command = steps[gate_index]["run"]

    def run_gate(*, check="failure", final="NICHT_FINAL", report="success", evidence="success"):
        env = os.environ.copy()
        env.update({
            "TRADING_RADAR_REPORT_CHECK_OUTCOME": check,
            "TRADING_RADAR_FACHLICH_FINAL": final,
            "TRADING_RADAR_REPORT_OUTCOME": report,
            "TRADING_RADAR_EVIDENCE_OUTCOME": evidence,
            "TRADING_RADAR_DATA_REGISTRY_OUTCOME": "success",
            "TRADING_RADAR_ARCHIVE_BUILD_OUTCOME": "success",
            "TRADING_RADAR_ARCHIVE_ARTIFACT_OUTCOME": "success",
            "TRADING_RADAR_ARCHIVE_DRIVE_OUTCOME": "success",
        })
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", command],
            env=env, text=True, capture_output=True, check=False,
        )

    failed = run_gate()
    assert failed.returncode == 1
    assert "TRADING_RADAR_FINAL_JOB_GATE" in failed.stdout
    assert "::error::" in failed.stdout

    passed = run_gate(check="success", final="FINAL", report="success", evidence="success")
    assert passed.returncode == 0
    assert "TRADING_RADAR_FINAL_JOB_GATE=PASS" in passed.stdout

    missing_evidence = run_gate(check="success", final="FINAL", report="success", evidence="skipped")
    assert missing_evidence.returncode == 1


def test_m02_rejects_uup_mislabelled_as_dxy_even_when_valid_dxy_is_also_present():
    report = _FIXTURE.report_fixture()
    report = report.replace(
        "DXY: 100,00",
        "DXY (UUP): 99,00; DXY: 100,00",
    )
    errors = _GATE.validate_report(report)
    assert any(
        "unzulässigen Ticker/Proxy UUP" in error for error in errors
    ), errors
