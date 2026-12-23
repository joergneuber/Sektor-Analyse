from __future__ import annotations

import pandas as pd

import market_cache
from trading_radar_shared_market import build_shared_market_snapshot_fetcher


def test_market_cache_market_api_bypasses_ohlcv_persistence_and_quality_gate(monkeypatch):
    index = pd.date_range("2026-12-01", periods=3, freq="B")
    frame = pd.DataFrame({"Open": [1, 2, 3], "High": [2, 3, 4], "Low": [0, 1, 2],
                          "Close": [1.5, 2.5, 3.5], "Adj Close": [1.4, 2.4, 3.4],
                          "Volume": [10, 10, 10]}, index=index)
    calls = []
    monkeypatch.setattr(market_cache, "_get_yf_histories_raw",
                        lambda tickers, **kwargs: (calls.append((tickers, kwargs)) or {"SPY": frame.copy()}))
    monkeypatch.setattr(market_cache, "_quality_checked_histories",
                        lambda *_: (_ for _ in ()).throw(AssertionError("OHLCV gate must not run")))
    monkeypatch.setattr(market_cache, "_get_entry", lambda _key: {"saved_at": 123.0})

    result = market_cache.get_yf_market_histories(["SPY"])

    assert list(result) == ["SPY"]
    assert calls == [(["SPY"], {"include_persistent_ohlcv": False})]
    assert result["SPY"].attrs["market_cache_source"] == "Yahoo Finance shared market_cache"
    assert result["SPY"].attrs["market_cache_saved_at"] == 123.0
    assert "Adj Close" in result["SPY"].columns


def test_shared_fetcher_keeps_adjusted_close_and_omits_conflicted_or_missing_symbols(monkeypatch):
    index = pd.date_range("2026-12-01", periods=3, freq="B")
    good = pd.DataFrame({"Close": [10, 11, 12], "Adj Close": [9, 10, 11]}, index=index)
    conflicted = good.copy()
    conflicted.attrs["market_data_conflicts"] = [{"date": "2026-12-03"}]
    monkeypatch.setattr(market_cache, "get_yf_market_histories",
                        lambda symbols: {"SPY": good, "XLE": conflicted})

    result = build_shared_market_snapshot_fetcher()(["SPY", "XLE", "XLF"])

    assert "SPY" in result.columns.get_level_values(0)
    assert "XLE" not in result.columns.get_level_values(0)
    assert "XLF" not in result.columns.get_level_values(0)
    assert result["SPY"]["Adj Close"].iloc[-1] == 11
    assert result.attrs["trading_radar_market_symbols_rejected"] == [
        ("XLE", "SOURCE_CONFLICT"), ("XLF", "NO_DATA")
    ]


def test_shared_fetcher_never_synthesizes_adjusted_close_from_raw_close(monkeypatch):
    index = pd.date_range("2026-12-01", periods=3, freq="B")
    raw_only = pd.DataFrame({"Close": [10, 11, 12]}, index=index)
    monkeypatch.setattr(market_cache, "get_yf_market_histories", lambda _symbols: {"XLE": raw_only})

    result = build_shared_market_snapshot_fetcher()(["XLE"])

    assert "XLE" in result.columns.get_level_values(0)
    assert "Adj Close" not in result["XLE"].columns


def test_market_api_stale_refresh_stays_on_raw_market_path_not_ohlcv_gate(monkeypatch):
    old_index = pd.date_range("2020-01-01", periods=2, freq="B")
    fresh_index = pd.date_range("2026-12-21", periods=2, freq="B")
    old = pd.DataFrame({"Close": [10.0, 11.0], "Adj Close": [9.0, 10.0]}, index=old_index)
    fresh = pd.DataFrame({"Close": [12.0, 13.0], "Adj Close": [11.0, 12.0]}, index=fresh_index)
    monkeypatch.setattr(market_cache, "_load_cache", lambda: {"entries": {}})
    monkeypatch.setattr(market_cache, "_get_entry", lambda _key: {"payload": old.to_json(orient="split", date_format="iso"), "saved_at": 1})
    monkeypatch.setattr(market_cache, "_load_persistent_historical",
                        lambda *_: (_ for _ in ()).throw(AssertionError("SQLite OHLCV must not be read")))
    calls = []
    monkeypatch.setattr(market_cache, "_get_yf_history_raw",
                        lambda ticker, **kwargs: (calls.append((ticker, kwargs)) or fresh.copy()))
    monkeypatch.setattr(market_cache, "get_yf_history",
                        lambda *_: (_ for _ in ()).throw(AssertionError("OHLCV gate must not run")))
    monkeypatch.setattr(market_cache, "_cached_yf_conflicts", lambda _ticker: [])

    result = market_cache.get_yf_market_histories(["SPY"])

    assert result["SPY"].index.max() == fresh_index.max()
    assert calls == [("SPY", {"include_persistent_ohlcv": False})]


def test_shared_fetcher_bundle_uses_shared_cache_for_long_recent_and_adjusted_history(monkeypatch):
    from trading_radar_shared_market import build_shared_market_snapshot_fetchers
    calls = []
    monkeypatch.setattr(market_cache, "get_yf_market_histories", lambda symbols: (calls.append(("long", symbols)) or {symbols[0]: pd.DataFrame({"Close": [1.0]})}))
    monkeypatch.setattr(market_cache, "get_yf_recent_market_history", lambda symbol: (calls.append(("recent", symbol)) or pd.DataFrame({"Close": [1.0]})))
    monkeypatch.setattr(market_cache, "get_yf_adjusted_market_history", lambda symbol: (calls.append(("adjusted", symbol)) or pd.DataFrame({"Close": [1.0]})))

    fetchers = build_shared_market_snapshot_fetchers()
    assert set(fetchers) == {"fetcher", "history_fetcher", "recent_history_fetcher", "adjusted_history_fetcher", "alpaca_history_fetcher"}
    fetchers["history_fetcher"]("SPY")
    fetchers["recent_history_fetcher"]("SPY")
    fetchers["adjusted_history_fetcher"]("SPY")
    assert calls == [("long", ["SPY"]), ("recent", "SPY"), ("adjusted", "SPY")]
