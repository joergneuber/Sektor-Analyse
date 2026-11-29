"""Regression: incomplete aggregate performance does not invalidate a complete Radar report."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from trading_radar_portfolio_performance import (
    calculate_portfolio_performance,
    format_performance_block,
)
from trading_radar_report_gate import validate_report


def _report_fixture_module():
    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("radar_report_gate_fixture_partial_perf", fixture_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_closed_average_is_reported_and_missing_open_quotes_do_not_block_final_report(tmp_path):
    open_path = tmp_path / "Offene Positionen+Check.csv"
    open_path.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Aktueller_Kurs;Status;OS_WKN;OS_Einstiegskurs;OS_Aktueller_Kurs\n"
        "OPENOS;Long;01.01.2026;100;150;Offen;AB1234;5.00;\n",
        encoding="utf-8",
    )
    tab2 = tmp_path / "Geschlossene Positionen_Tab2.csv"
    tab2.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Ausstiegsdatum;Ausstiegskurs;Status;Performance_Seit_Einstieg%\n"
        "CLOSED1;Long;01.01.2026;100;02.01.2026;110;Verkauft;10.00\n",
        encoding="utf-8",
    )

    performance = calculate_portfolio_performance(
        [open_path, tab2], authoritative_closed_source=tab2,
    )
    assert performance["status"] == "NOT_AVAILABLE"
    assert performance["portfolio_total_pct"] is None
    assert performance["closed_performance_status"] == "AVAILABLE"
    assert performance["closed_average_pct"] == 10.0

    report = _report_fixture_module().report_fixture(ohlcv_warning=True)
    original_fields = (
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung."
    )
    assert original_fields in report
    report = report.replace(original_fields, format_performance_block(performance))

    # The report's global FINAL marker remains valid: only the performance
    # aggregates are unavailable, while the closed Tab-2 average is explicit.
    assert "TRADING_RADAR_FACHLICH_FINAL=FINAL" in report
    assert "Portfolio-Gesamtperformance: NICHT VERFÜGBAR" in report
    assert "Ø Performance geschlossener Positionen: +10,00 %" in report
    assert validate_report(report) == []
