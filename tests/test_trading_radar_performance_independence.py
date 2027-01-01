from datetime import date
import sys
import types

import pandas as pd

sys.modules.setdefault('yfinance', types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame()))
from performance_benchmark import _standalone_benchmark_return
from trading_radar_portfolio_performance import calculate_portfolio_performance


def test_portfolio_return_does_not_require_ohlcv_history_for_position(tmp_path):
    source = tmp_path / "Offene Positionen+Check.csv"
    source.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Aktueller_Kurs;Status\n"
        "PPFD.SG;Long;01.12.2026;57.20;38.61;Offen\n",
        encoding="utf-8",
    )
    result = calculate_portfolio_performance([source])
    assert result["status"] == "AVAILABLE"
    assert result["trade_count"] == 1
    assert result["technical_history_required"] is False
    assert round(result["portfolio_total_pct"], 2) == -32.50


def test_standalone_benchmark_return_survives_missing_system_instrument_history():
    benchmark = pd.Series(
        [100.0, 110.0],
        index=pd.to_datetime(["2026-08-07", "2027-01-01"]),
        dtype=float,
    )
    benchmark.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}
    value, start_date, end_date, status = _standalone_benchmark_return(
        benchmark, date(2026, 8, 7), date(2027, 1, 1)
    )
    assert status == "AVAILABLE"
    assert abs(value - 10.0) < 1e-9
    assert start_date == date(2026, 8, 7)
    assert end_date == date(2027, 1, 1)


def test_standalone_benchmark_return_fails_closed_without_benchmark_quality():
    benchmark = pd.Series(
        [100.0, 110.0],
        index=pd.to_datetime(["2026-08-07", "2027-01-01"]),
        dtype=float,
    )
    benchmark.attrs["ohlcv_quality"] = {"quality_status": "FAIL", "reason_codes": ["SOURCE_CONFLICT"]}
    value, start_date, end_date, status = _standalone_benchmark_return(
        benchmark, date(2026, 8, 7), date(2027, 1, 1)
    )
    assert value is None
    assert status == "FAIL"
