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


def test_shared_fetcher_keeps_yahoo_index_data_and_omits_conflicted_symbols(monkeypatch):
    index = pd.date_range("2026-12-01", periods=3, freq="B")
    good = pd.DataFrame({"Close": [10, 11, 12], "Adj Close": [9, 10, 11]}, index=index)
    conflicted = good.copy()
    conflicted.attrs["market_data_conflicts"] = [{"date": "2026-12-03"}]
    monkeypatch.setattr(market_cache, "get_yf_market_histories",
                        lambda symbols: {"^GSPC": good, "^VIX": conflicted})

    result = build_shared_market_snapshot_fetcher()(["^GSPC", "^VIX"])

    assert "^GSPC" in result.columns.get_level_values(0)
    assert "^VIX" not in result.columns.get_level_values(0)
    assert result["^GSPC"]["Adj Close"].iloc[-1] == 11
    assert result.attrs["trading_radar_market_symbols_rejected"] == [
        ("^VIX", "SOURCE_CONFLICT")
    ]


def test_alpaca_panel_missing_adjusted_data_is_not_filled_from_yahoo(monkeypatch):
    index = pd.date_range("2026-12-01", periods=3, freq="B")
    raw_only = pd.DataFrame({"Close": [10, 11, 12]}, index=index)
    monkeypatch.setattr(market_cache, "get_yf_market_histories", lambda _symbols: {"XLE": raw_only})
    class EmptyClient:
        def get_stock_bars(self, _request):
            return type("Response", (), {"df": pd.DataFrame()})()
    result = build_shared_market_snapshot_fetcher(
        alpaca_client=EmptyClient(), alpaca_request_factory=lambda **kwargs: kwargs
    )(["XLE"])
    assert "XLE" not in result.columns.get_level_values(0)
    assert ("XLE", "ALPACA_PANEL_EMPTY") in result.attrs["trading_radar_market_symbols_rejected"]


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


def test_shared_fetcher_bundle_exposes_one_canonical_mixed_provider_fetcher(monkeypatch):
    from trading_radar_shared_market import build_shared_market_snapshot_fetchers
    calls = []
    frame = pd.DataFrame({"Close": [1.0], "Adj Close": [0.9]})
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories",
        lambda symbols: (calls.append(symbols) or {symbol: frame for symbol in symbols}),
    )
    import trading_radar_shared_market as shared_market
    monkeypatch.setattr(shared_market, "_fetch_fred_sp500_close", lambda: pd.Series(dtype=float))
    class FakeClient:
        def get_stock_bars(self, request):
            return type("Response", (), {"df": pd.DataFrame()})()
    fetchers = build_shared_market_snapshot_fetchers()
    assert set(fetchers) == {"fetcher"}
    result = fetchers["fetcher"](["^GSPC"])
    assert ("Close", "^GSPC") in result.columns or ("^GSPC", "Close") in result.columns
    assert calls == [["^GSPC", "^SPX"]]


def test_alpaca_panel_requests_all_symbols_once_and_preserves_adjusted_close():
    from trading_radar_shared_market import _fetch_alpaca_adjusted_panel, ALPACA_ADJUSTED_PANEL_SYMBOLS
    import pandas as pd
    idx = pd.date_range("2026-01-01", periods=3, freq="B")
    rows = []
    for symbol in ALPACA_ADJUSTED_PANEL_SYMBOLS:
        for date, close in zip(idx, [100.0, 101.0, 102.0]):
            rows.append((symbol, date, close))
    bars = pd.DataFrame(rows, columns=["symbol", "timestamp", "close"]).set_index(["symbol", "timestamp"])
    class Client:
        def __init__(self): self.calls = []
        def get_stock_bars(self, request):
            self.calls.append(request)
            return type("Response", (), {"df": bars})()
    client = Client()
    request_args = []
    accepted, rejected = _fetch_alpaca_adjusted_panel(
        ALPACA_ADJUSTED_PANEL_SYMBOLS, client=client,
        request_factory=lambda **kwargs: (request_args.append(kwargs) or kwargs),
    )
    assert len(client.calls) == 1
    assert request_args[0]["symbol_or_symbols"] == list(ALPACA_ADJUSTED_PANEL_SYMBOLS)
    assert set(accepted) == set(ALPACA_ADJUSTED_PANEL_SYMBOLS)
    assert not rejected
    assert all(list(frame.columns) == ["Adj Close"] for frame in accepted.values())
    assert accepted["XLC"]["Adj Close"].iloc[-1] == 102.0


def test_alpaca_default_request_uses_all_adjustment_and_free_iex_feed(monkeypatch):
    import os
    import sys
    import types
    from trading_radar_shared_market import _fetch_alpaca_adjusted_panel

    monkeypatch.setenv("ALPACA_KEY", "test-key")
    monkeypatch.setenv("ALPACA_SECRET", "test-secret")
    index = pd.date_range("2026-12-01", periods=2, freq="B")
    bars = pd.DataFrame(
        [(symbol, date, 100.0 + i) for symbol in ("SPY",) for i, date in enumerate(index)],
        columns=["symbol", "timestamp", "close"],
    ).set_index(["symbol", "timestamp"])
    captured = {}
    class FakeRequest:
        def __init__(self, **kwargs): captured.update(kwargs)
    class FakeClient:
        def __init__(self, key, secret):
            assert key == "test-key" and secret == "test-secret"
        def get_stock_bars(self, _request):
            return type("Response", (), {"df": bars})()
    adjustment = types.SimpleNamespace(ALL="all")
    feed = types.SimpleNamespace(IEX="iex")
    timeframe = types.SimpleNamespace(Day="1Day")
    modules = {
        "alpaca": types.ModuleType("alpaca"),
        "alpaca.data": types.ModuleType("alpaca.data"),
        "alpaca.data.enums": types.SimpleNamespace(Adjustment=adjustment, DataFeed=feed),
        "alpaca.data.requests": types.SimpleNamespace(StockBarsRequest=FakeRequest),
        "alpaca.data.timeframe": types.SimpleNamespace(TimeFrame=timeframe),
        "alpaca.data.historical": types.SimpleNamespace(StockHistoricalDataClient=FakeClient),
    }
    for name, module in modules.items(): monkeypatch.setitem(sys.modules, name, module)
    accepted, rejected = _fetch_alpaca_adjusted_panel(["SPY"])
    assert not rejected
    assert list(accepted["SPY"].columns) == ["Adj Close"]
    assert captured["adjustment"] == "all"
    assert captured["feed"] == "iex"
    assert captured["timeframe"] == "1Day"


def test_alpaca_panel_missing_credentials_fails_closed(monkeypatch):
    from trading_radar_shared_market import _fetch_alpaca_adjusted_panel
    monkeypatch.delenv("ALPACA_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET", raising=False)
    accepted, rejected = _fetch_alpaca_adjusted_panel(["SPY", "XLB"])
    assert accepted == {}
    assert rejected == [
        ("SPY", "ALPACA_CREDENTIALS_MISSING"),
        ("XLB", "ALPACA_CREDENTIALS_MISSING"),
    ]


def test_sp500_quality_conflict_reason_is_preserved_in_shared_market_rejection(monkeypatch):
    blocked = pd.DataFrame()
    blocked.attrs["market_data_conflicts"] = [{"date": "2026-12-23"}]
    blocked.attrs["ohlcv_quality"] = {"reason_codes": ["YF_SOURCE_CLOSE_CONFLICT"]}
    monkeypatch.setattr(market_cache, "get_yf_market_histories", lambda symbols: {"^GSPC": blocked})
    import trading_radar_shared_market as shared_market
    monkeypatch.setattr(shared_market, "_fetch_fred_sp500_close", lambda: pd.Series(dtype=float))
    result = build_shared_market_snapshot_fetcher()(["^GSPC"])
    assert result.empty
    assert result.attrs["trading_radar_market_symbols_rejected"] == [
        ("^GSPC", "YF_SOURCE_CLOSE_CONFLICT")
    ]


def test_shared_fetcher_normalizes_mixed_timezone_daily_session_labels(monkeypatch):
    """Yahoo-naive and Alpaca-aware daily labels must join on the same session."""
    from trading_radar_shared_market import ALPACA_ADJUSTED_PANEL_SYMBOLS

    yahoo_index = pd.DatetimeIndex(["2026-12-22", "2026-12-23"])
    yahoo = pd.DataFrame(
        {"Open": [10.0, 11.0], "High": [11.0, 12.0], "Low": [9.0, 10.0],
         "Close": [10.5, 11.5], "Adj Close": [10.5, 11.5]},
        index=yahoo_index,
    )
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories", lambda _symbols: {"^VIX": yahoo}
    )

    class Client:
        def get_stock_bars(self, _request):
            index = pd.MultiIndex.from_product(
                [["SPY"], pd.DatetimeIndex(["2026-12-22", "2026-12-23"], tz="UTC")],
                names=["symbol", "timestamp"],
            )
            bars = pd.DataFrame({"close": [500.0, 501.0]}, index=index)
            return type("Response", (), {"df": bars})()

    result = build_shared_market_snapshot_fetcher(
        alpaca_client=Client(), alpaca_request_factory=lambda **kwargs: kwargs
    )(["^VIX", "SPY"])

    assert not result.empty
    assert result.index.tz is None
    assert list(result.index) == list(yahoo_index)
    assert result["^VIX"]["Close"].tolist() == [10.5, 11.5]
    assert result["SPY"]["Adj Close"].tolist() == [500.0, 501.0]
    assert result.attrs["trading_radar_market_symbols_rejected"] == []


def test_shared_fetcher_rejects_duplicate_daily_session_labels_after_timezone_normalization(monkeypatch):
    yahoo = pd.DataFrame(
        {"Close": [10.0, 11.0], "Adj Close": [10.0, 11.0]},
        index=pd.DatetimeIndex(["2026-12-22 00:00", "2026-12-22 12:00"], tz="UTC"),
    )
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories", lambda _symbols: {"^VIX": yahoo}
    )
    result = build_shared_market_snapshot_fetcher()(["^VIX"])
    assert result.empty
    assert result.attrs["trading_radar_market_symbols_rejected"] == [
        ("^VIX", "INVALID_DAILY_SESSION_INDEX:ValueError")
    ]


def test_shared_market_panel_is_frozen_in_registry_and_reused_without_provider_pull(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite"))
    index = pd.date_range("2026-12-21", periods=3, freq="B")
    yahoo = pd.DataFrame(
        {"Close": [100.0, 101.0, 102.0], "Adj Close": [99.0, 100.0, 101.0]},
        index=index,
    )
    calls = []
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories",
        lambda symbols: (calls.append(list(symbols)) or {"^GSPC": yahoo.copy()}),
    )

    first = build_shared_market_snapshot_fetcher()(["^GSPC"])
    second = build_shared_market_snapshot_fetcher()(["^GSPC"])

    assert calls == [["^GSPC", "^SPX"]]
    assert isinstance(first.columns, pd.MultiIndex)
    assert isinstance(second.columns, pd.MultiIndex)
    assert second["^GSPC"]["Close"].tolist() == [100.0, 101.0, 102.0]
    assert second.attrs["trading_radar_market_symbols_accepted"] == ["^GSPC"]


def test_alpaca_registry_preserves_feed_timestamps_and_run_provenance(tmp_path, monkeypatch):
    from trading_radar_shared_market import _fetch_alpaca_adjusted_panel
    from trading_radar_data_registry import TradingRadarDataRegistry

    monkeypatch.setenv("TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite"))
    monkeypatch.setenv("GITHUB_RUN_ID", "run-1473-test")
    index = pd.date_range("2026-12-21", periods=3, freq="B")
    bars = pd.DataFrame(
        [("SPY", date, 500.0 + offset) for offset, date in enumerate(index)],
        columns=["symbol", "timestamp", "close"],
    ).set_index(["symbol", "timestamp"])

    class Client:
        def get_stock_bars(self, _request):
            return type("Response", (), {"df": bars})()

    accepted, rejected = _fetch_alpaca_adjusted_panel(
        ["SPY"], client=Client(), request_factory=lambda **kwargs: kwargs
    )
    assert not rejected
    registry = TradingRadarDataRegistry(tmp_path / "registry.sqlite")
    record = registry.get("trading_radar:alpaca_adjusted:SPY:ALL:IEX")
    assert record["metadata"]["run_id"] == "run-1473-test"
    assert record["metadata"]["source_retrieved_at_utc"]
    assert record["metadata"]["source_observation_timestamp"].startswith("2026-12-23")

    restored, restored_rejected = _fetch_alpaca_adjusted_panel(["SPY"])
    assert not restored_rejected
    assert restored["SPY"].attrs["source_provider"] == "Alpaca"
    assert restored["SPY"].attrs["source_retrieved_at_utc"] == record["metadata"]["source_retrieved_at_utc"]


def test_shared_market_registry_never_reuses_another_workflow_runs_panel(tmp_path, monkeypatch):
    import pytest
    from trading_radar_data_registry import TradingRadarDataRegistry

    registry_path = tmp_path / "registry.sqlite"
    monkeypatch.setenv("TRADING_RADAR_DATA_REGISTRY_PATH", str(registry_path))
    monkeypatch.setenv("GITHUB_RUN_ID", "current-run")
    index = pd.date_range("2026-12-21", periods=2, freq="B")
    frame = pd.DataFrame(
        {("^GSPC", "Close"): [100.0, 101.0]}, index=index
    )
    registry = TradingRadarDataRegistry(registry_path)
    registry.record_frame(
        "trading_radar:shared_market_snapshot:^GSPC", frame,
        source="Yahoo Finance", series_id="TRADING_RADAR_SHARED_MARKET_PANEL",
        metadata={
            "run_id": "previous-run", "requested_symbols": ["^GSPC"],
            "accepted_symbols": ["^GSPC"], "rejected_symbols": [],
            "columns_multiindex": True, "columns": [["^GSPC", "Close"]],
        },
    )
    monkeypatch.setattr(
        market_cache, "get_yf_market_histories",
        lambda _symbols: (_ for _ in ()).throw(AssertionError("cross-run cache must not trigger a provider fallback")),
    )

    with pytest.raises(RuntimeError, match="gehört nicht zu diesem Workflow-Run"):
        build_shared_market_snapshot_fetcher()(["^GSPC"])
