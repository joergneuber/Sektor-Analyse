"""Focused regressions for Trading-Radar finality, DXY parsing and Google 503 recovery."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import importlib.util
import sys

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
Phase: Mittlerer Zyklus
Übergang nach: Spätzyklus/Inflation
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


def test_workflow_marks_nicht_final_red_only_after_diagnostics_and_artifacts():
    workflow = (ROOT / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
    marker = workflow.index("- name: Trading-Radar NICHT_FINAL als roten Lauf markieren")
    artifact = workflow.index("- name: Trading-Radar Laufnachweis als Artifact sichern")
    assert marker > artifact
    marker_block = workflow[marker:]
    assert "always()" in marker_block
    exact_condition = (
        "if: ${{ always() && "
        "steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL == 'NICHT_FINAL' }}"
    )
    assert marker_block.splitlines()[1].strip() == exact_condition
    assert marker_block.count(exact_condition) == 1
    assert "echo \"::error::TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in marker_block
    assert "exit 1" in marker_block
    # No free-text/substring trigger: only the exact status output may fail the run.
    assert "contains(" not in marker_block
    assert "grep" not in marker_block
    # The existing report-check remains non-blocking until evidence and artifacts are saved.
    report_check = workflow[workflow.index("- name: Neue Trading-Radar technisch gültig und frisch verifizieren"):marker]
    assert "continue-on-error: true" in report_check


def test_macro_heading_with_mismatched_markdown_delimiters_is_not_rewritten():
    report = """1. Trading-Radar
**MAKROPHASE__
Status: ÜBERGANG
Phase: Mittlerer Zyklus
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


def test_correction_regression_is_a_mandatory_preflight_before_production():
    workflow = (ROOT / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
    regression_name = "- name: Trading-Radar Korrekturregression – Pflicht-Freigabeschranke"
    production_name = "- name: Trading-Radar erstellen"
    regression_index = workflow.index(regression_name)
    production_index = workflow.index(production_name)
    assert regression_index < production_index
    next_step = workflow.find("\n      - name:", regression_index + len(regression_name))
    regression_block = workflow[regression_index:next_step]
    assert "id: trading-radar-correction-regression" in regression_block
    assert "run: pytest -q tests/test_trading_radar_finality_503_and_red_marker.py" in regression_block
    assert "continue-on-error:" not in regression_block

def test_dxy_risk_observation_rejects_uup_mislabelled_as_dxy():
    report = _FIXTURE.report_fixture()
    report = report.replace("DXY: 100,00", "DXY (UUP): 100,00")
    errors = _GATE.validate_report(report)
    assert any("DXY" in error for error in errors), errors

