from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _bars(closes, dates):
    return pd.DataFrame(
        {
            "Open": [value - 2 for value in closes],
            "High": [value + 3 for value in closes],
            "Low": [value - 4 for value in closes],
            "Close": closes,
            "Volume": [1000] * len(closes),
        },
        index=pd.to_datetime(dates),
    )


def test_sp500_primary_preferred_and_fallback_selected_per_day():
    from trading_radar_shared_market import _resolve_sp500_daily_history

    dates = ["2026-12-21", "2026-12-22", "2026-12-23"]
    primary = _bars([7000.0, 7100.0], dates[:2])
    fallback = _bars([7000.0, 7100.0, 7300.0], dates)

    result = _resolve_sp500_daily_history(primary, fallback, fred_close=pd.Series(dtype=float))

    assert list(result.index.strftime("%Y-%m-%d")) == dates
    assert result.loc[pd.Timestamp("2026-12-21"), "Close"] == 7000.0
    assert result.loc[pd.Timestamp("2026-12-22"), "Close"] == 7100.0
    assert result.loc[pd.Timestamp("2026-12-23"), "Close"] == 7300.0
    assert result.attrs["sp500_source_by_date"] == {
        "2026-12-21": "^GSPC",
        "2026-12-22": "^GSPC",
        "2026-12-23": "^SPX",
    }
    assert result.attrs["sp500_fallback_dates"] == ["2026-12-23"]


def test_sp500_conflict_resolved_by_fred_only_when_exactly_one_matches():
    from trading_radar_shared_market import _resolve_sp500_daily_history

    date = "2026-12-23"
    primary = _bars([7378.44], [date])
    fallback = _bars([6974.08], [date])
    fred = pd.Series([7378.44], index=pd.to_datetime([date]))

    result = _resolve_sp500_daily_history(primary, fallback, fred_close=fred)

    assert len(result) == 1
    assert float(result.iloc[0]["Close"]) == 7378.44
    assert result.attrs["sp500_source_by_date"][date] == "^GSPC"
    assert result.attrs["sp500_fred_checks"][date] == "RESOLVED"


def test_sp500_unresolved_dual_source_conflict_is_not_guessed():
    from trading_radar_shared_market import _resolve_sp500_daily_history

    date = "2026-12-23"
    primary = _bars([7378.44], [date])
    fallback = _bars([6974.08], [date])

    result = _resolve_sp500_daily_history(primary, fallback, fred_close=pd.Series(dtype=float))

    assert result.empty
    assert result.attrs["sp500_unresolved_conflict_dates"] == [date]


def test_sp500_invalid_primary_uses_valid_fallback():
    from trading_radar_shared_market import _resolve_sp500_daily_history

    date = "2026-12-23"
    primary = _bars([7378.44], [date])
    primary.loc[pd.Timestamp(date), "High"] = 1.0
    fallback = _bars([7378.40], [date])

    result = _resolve_sp500_daily_history(primary, fallback, fred_close=pd.Series(dtype=float))

    assert len(result) == 1
    assert float(result.iloc[0]["Close"]) == 7378.40
    assert result.attrs["sp500_source_by_date"][date] == "^SPX"


def test_fred_control_failure_is_optional(monkeypatch):
    from trading_radar_shared_market import _fetch_fred_sp500_close

    class BrokenResponse:
        def __enter__(self):
            raise TimeoutError("offline")
        def __exit__(self, *_args):
            return False

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: BrokenResponse())
    result = _fetch_fred_sp500_close()
    assert result.empty


def test_fred_mismatch_is_recorded_but_not_a_mandatory_run_blocker():
    from trading_radar_shared_market import _resolve_sp500_daily_history

    date = "2026-12-23"
    primary = _bars([7378.44], [date])
    fallback = _bars([7378.44], [date])
    fred = pd.Series([7377.00], index=pd.to_datetime([date]))

    result = _resolve_sp500_daily_history(primary, fallback, fred_close=fred)

    assert len(result) == 1
    assert result.attrs["sp500_fred_control"] == "AVAILABLE"
    assert result.attrs["sp500_fred_mismatch_dates"] == [date]
    assert result.attrs["sp500_source_by_date"][date] == "^GSPC"


def test_fred_control_parses_available_daily_close_observations(monkeypatch):
    import io
    import urllib.request
    from trading_radar_shared_market import _fetch_fred_sp500_close

    payload = b"observation_date,SP500\n2026-12-22,7318.07\n2026-12-23,.\n"
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(payload))
    result = _fetch_fred_sp500_close()
    assert result.loc[pd.Timestamp("2026-12-22")] == 7318.07
    assert pd.Timestamp("2026-12-23") not in result.index


def test_shared_snapshot_publishes_only_canonical_gspc_with_daily_source_provenance(monkeypatch):
    import market_cache
    import trading_radar_shared_market as shared_market
    import trading_radar_data_registry

    dates = ["2026-12-22", "2026-12-23"]
    primary = _bars([7318.07], dates[:1])
    fallback = _bars([7318.07, 7378.44], dates)
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories",
        lambda _symbols: {"^GSPC": primary.copy(), "^SPX": fallback.copy()},
    )
    monkeypatch.setattr(shared_market, "_fetch_fred_sp500_close", lambda: pd.Series(dtype=float))
    monkeypatch.setattr(trading_radar_data_registry, "get_registry", lambda: None)

    result = shared_market.build_shared_market_snapshot_fetcher()(["^GSPC"])

    assert ("^GSPC", "Close") in result.columns
    assert not any(isinstance(column, tuple) and column[0] == "^SPX" for column in result.columns)
    metadata = result.attrs["trading_radar_source_metadata_by_symbol"]["^GSPC"]
    assert metadata["sp500_source_by_date"] == {
        "2026-12-22": "^GSPC",
        "2026-12-23": "^SPX",
    }
    assert metadata["sp500_fallback_dates"] == ["2026-12-23"]
