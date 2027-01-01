"""Regression coverage for Run #1482 root-cause corrections."""
import datetime as dt
from pathlib import Path
import sys
import types

import pandas as pd


def _ensure_yfinance_importable():
    # The focused unit tests do not call Yahoo; production requirements install
    # yfinance, while the minimal local test container may not.
    if "yfinance" not in sys.modules:
        sys.modules["yfinance"] = types.SimpleNamespace(Ticker=lambda *_a, **_k: None)


def test_lme_target_uses_existing_xlon_calendar_for_christmas_2026():
    _ensure_yfinance_importable()
    import makro_szenario as macro

    assert macro._last_lme_session_on_or_before(dt.date(2026, 12, 25)) == dt.date(2026, 12, 24)
    assert macro._last_completed_business_day(dt.date(2026, 12, 26)) == dt.date(2026, 12, 24)


def test_lme_explicit_closed_date_is_normalized_to_last_real_session(monkeypatch):
    _ensure_yfinance_importable()
    import makro_szenario as macro

    # No provider call should be needed to establish the target date.
    assert macro._last_lme_session_on_or_before(dt.date(2026, 12, 25)) < dt.date(2026, 12, 25)


def test_unresolved_ohlcv_gap_details_keep_exact_dates_and_do_not_synthesize():
    import historical_ohlcv as history

    lines = history._format_unresolved_gap_details({
        "PPFD.SG": ["2026-12-24", "2026-12-23"],
    })
    assert len(lines) == 2
    assert "ticker=PPFD.SG date=2026-12-23 calendar=XFRA" in lines[0]
    assert "classification=UNRESOLVED_PROVIDER_OR_CALENDAR" in lines[0]
    assert "action=NO_SYNTHETIC_BAR" in lines[0]


def test_ppfd_raw_yahoo_diagnostics_preserve_timezone_normalized_date_coverage():
    _ensure_yfinance_importable()
    import offene_positionen_check as positions

    raw = pd.DataFrame(
        {"Close": [1.0, 2.0, 3.0]},
        index=pd.to_datetime(["2026-12-21", "2026-12-22", "2026-12-24"]),
    )
    diagnostics = positions._ppfd_yahoo_raw_diagnostics(raw, pd.Timestamp("2026-12-24"))
    assert diagnostics == {
        "raw_first_date": "2026-12-21",
        "raw_last_date": "2026-12-24",
        "raw_tail_dates": ["2026-12-21", "2026-12-22", "2026-12-24"],
        "expected_latest_completed_session": "2026-12-24",
    }


def test_final_technical_refresh_mode_is_local_only(monkeypatch, tmp_path):
    _ensure_yfinance_importable()
    import offene_positionen_check as positions

    source = tmp_path / "Offene_Positionen.csv"
    output = tmp_path / "Offene Positionen+Check.csv"
    source.write_text("Ticker;Status\\nPPFD.SG;Offen\\n", encoding="utf-8")
    calls = []

    def fake_run_local(input_file, output_csv, history_csv, include_history=True):
        calls.append((input_file, output_csv, history_csv, include_history))
        Path(output_csv).write_text("Ticker;Datenqualitaet\\nPPFD.SG;OK\\n", encoding="utf-8")
        return pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(positions, "INPUT_FILE", str(source))
    monkeypatch.setattr(positions, "OUTPUT_CSV", str(output))
    monkeypatch.setattr(positions, "run_local", fake_run_local)
    positions.technical_refresh_only()

    assert calls == [(str(source), str(output), positions.os.devnull, False)]
    assert output.is_file()
    assert output.read_text(encoding="utf-8").startswith("Ticker;")


def test_final_ohlcv_position_analysis_failure_is_a_hard_finding():
    from Trading_Radar_Alleinauswertung import _ohlcv_pre_scan_findings

    findings = _ohlcv_pre_scan_findings({
        "OHLCV_FINAL_POSITION_ANALYSIS": "failure",
    })
    assert any("Technische Positionsanalyse nach finaler OHLCV-Synchronisierung" in item for item in findings)


def test_final_marker_is_not_a_content_finding_when_report_is_already_nonfinal():
    import importlib.util
    import re
    from pathlib import Path
    from trading_radar_report_gate import validate_five_part_report

    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("report_gate_fixture_for_run1482", fixture_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.report_fixture().replace(
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
        "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL",
    )
    content_findings = validate_five_part_report(
        report, require_macro=True, require_final_marker=False
    )
    assert not any("Fachlich-FINAL-Gate" in item for item in content_findings)
    marker_findings = validate_five_part_report(
        report, require_macro=True, require_final_marker=True
    )
    assert any("Fachlich-FINAL-Gate" in item for item in marker_findings)


def test_workflow_rebuilds_technical_positions_after_final_sync_before_report():
    workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "main.yml"
    text = workflow.read_text(encoding="utf-8")
    sync = text.index("id: ohlcv-final-sync")
    refresh = text.index("id: ohlcv-final-position-analysis")
    report = text.index("run: python Trading_Radar_Alleinauswertung.py")
    assert sync < refresh < report
    assert "python offene_positionen_check.py --technical-refresh-only" in text
    assert "OHLCV_FINAL_POSITION_ANALYSIS:" in text


def test_pre_scan_position_history_failure_is_superseded_only_by_validated_exception_proof():
    from Trading_Radar_Alleinauswertung import _ohlcv_pre_scan_findings

    env = {
        "OHLCV_PRE_SCAN_UPDATE": "success",
        "OHLCV_PRE_SCAN_COVERAGE": "success",
        "OHLCV_PRE_SCAN_POSITION_SYNC": "success",
        "OHLCV_PRE_SCAN_POSITION_VERIFY": "failure",
        "OHLCV_FINAL_POSITION_ANALYSIS": "success",
    }
    findings = _ohlcv_pre_scan_findings(env)
    assert findings == ["OHLCV-Pre-Scan-Positionshistorien nicht erfolgreich: failure"]

    findings = _ohlcv_pre_scan_findings(env, validated_position_exceptions=True)
    assert findings == []


def test_validated_position_exception_never_supersedes_global_ohlcv_failures():
    from Trading_Radar_Alleinauswertung import _ohlcv_pre_scan_findings

    env = {
        "OHLCV_PRE_SCAN_UPDATE": "failure",
        "OHLCV_PRE_SCAN_COVERAGE": "success",
        "OHLCV_PRE_SCAN_POSITION_SYNC": "success",
        "OHLCV_PRE_SCAN_POSITION_VERIFY": "failure",
        "OHLCV_FINAL_POSITION_ANALYSIS": "success",
    }
    findings = _ohlcv_pre_scan_findings(env, validated_position_exceptions=True)
    assert findings == ["OHLCV-Pre-Scan-Datenbankupdate nicht erfolgreich: failure"]
