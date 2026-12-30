"""Regression tests fuer den prozessuebergreifenden Markt-Daten-Cache."""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _freeze_cache_cutoff(mc, monkeypatch):
    original = mc._quality_checked_frame
    def deterministic(ticker, frame, **kwargs):
        as_of = pd.Timestamp(frame.index.max()).tz_localize("UTC") + pd.Timedelta(days=1, hours=12)
        return original(ticker, frame, as_of=as_of, **kwargs)
    monkeypatch.setattr(mc, "_quality_checked_frame", deterministic)


def test_shared_batch_reuses_existing_cache(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    index = pd.date_range("2026-09-01", periods=2, freq="D")
    cached = pd.DataFrame({"Open": [99.0, 100.0], "High": [101.0, 102.0],
                           "Low": [98.0, 99.0], "Close": [100.0, 101.0],
                           "Volume": [10, 11]}, index=index)
    mc.get_or_fetch_dataframe("yf:CL=F", lambda: cached)

    calls = []
    fake_yf = types.SimpleNamespace(download=lambda *args, **kwargs: calls.append((args, kwargs)) or cached)
    monkeypatch.setitem(sys.modules, "yfinance", fake_yf)

    out = mc.get_yf_histories(["CL=F"])
    assert "CL=F" in out
    assert float(out["CL=F"]["Close"].iloc[-1]) == 101.0
    assert calls == []


def test_shared_batch_downloads_only_missing_tickers(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    index = pd.date_range("2026-09-01", periods=2, freq="D")
    a = pd.DataFrame({"Open": [1, 2], "High": [2, 3], "Low": [1, 1.5], "Close": [1.5, 2.5], "Volume": [10, 11]}, index=index)
    b = pd.DataFrame({"Open": [10, 20], "High": [20, 30], "Low": [9, 19], "Close": [15, 25], "Volume": [12, 13]}, index=index)
    mc.get_or_fetch_dataframe("yf:CL=F", lambda: a)

    calls = []
    def fake_download(tickers, **kwargs):
        calls.append((list(tickers), kwargs))
        fields = ["Open", "High", "Low", "Close", "Volume"]
        cols = pd.MultiIndex.from_product([fields, ["GC=F"]])
        values = [[13, 14, 12, 13.5, 100], [24, 26, 23, 25, 110]]
        return pd.DataFrame(values, index=index, columns=cols)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=fake_download))

    out = mc.get_yf_histories(["CL=F", "GC=F"])
    assert set(out) == {"CL=F", "GC=F"}
    assert float(out["CL=F"]["Close"].iloc[-1]) == 2.5
    assert float(out["GC=F"]["Close"].iloc[-1]) == 25.0
    assert list(out["GC=F"].columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert len(calls) == 1
    assert calls[0][0] == ["GC=F"]
    assert calls[0][1]["period"] == "max"


def test_macro_uses_shared_market_cache():
    text = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    assert "from market_cache import get_yf_histories" in text
    block = text[text.index("def market_snapshots_parallel():"):text.index("def ", text.index("def market_snapshots_parallel():") + 5)]
    assert "get_yf_histories(tickers)" in block
    assert "yf.download(" not in block


def test_macro_preserves_weekend_real_cached_provenance():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8-sig")
    start = source.index("def market_snapshots_parallel")
    active = source[start:]
    assert 'weekend_closed = today.weekday() >= 5 and ticker not in {"BTC-USD", "ETH-USD"}' in active
    assert 'close, provenance = macro_cached, "REAL_CACHED"' in active
    assert 'if weekend_closed and macro_cache_ok:' in active
    assert 'provenance = "REAL"' in active


def test_recent5d_cache_is_ignored_by_canonical_max_only_history(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    index_old = pd.date_range("2026-09-01", periods=2, freq="D")
    index_recent = pd.date_range("2026-09-01", periods=3, freq="D")
    old = pd.DataFrame({"Open": [1, 2], "High": [2, 3], "Low": [1, 1.5], "Close": [1.5, 2.5], "Volume": [10, 11]}, index=index_old)
    recent = pd.DataFrame({"Open": [1, 2, 3], "High": [2, 3, 4], "Low": [1, 1.5, 2.5], "Close": [1.5, 2.5, 3.5], "Volume": [10, 11, 12]}, index=index_recent)
    mc.get_or_fetch_dataframe("yf:CL=F", lambda: old)
    mc.get_or_fetch_dataframe("yf:CL=F:recent5d", lambda: recent)

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, period):
            return old if period == "max" else recent

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))

    out = mc.get_yf_history("CL=F")
    assert float(out["Close"].iloc[-1]) == 2.5

    refreshed = mc._get_entry("yf:CL=F")
    assert refreshed is not None
    cached = pd.read_json(__import__("io").StringIO(refreshed["payload"]), orient="split")
    assert float(cached["Close"].iloc[-1]) == 2.5


def test_market_batch_does_not_replace_canonical_max_cache_with_recent_endpoint(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    old_index = pd.date_range("2026-09-10", periods=2, freq="B")
    fresh_index = pd.date_range("2026-09-10", periods=5, freq="B")
    old = pd.DataFrame({"Open": [99.0, 100.0], "High": [101.0, 102.0],
                        "Low": [98.0, 99.0], "Close": [100.0, 101.0],
                        "Volume": [10, 11]}, index=old_index)
    fresh = pd.DataFrame({"Open": [99.0, 100.0, 101.0, 102.0, 103.0],
                          "High": [101.0, 102.0, 103.0, 104.0, 105.0],
                          "Low": [98.0, 99.0, 100.0, 101.0, 102.0],
                          "Close": [100.0, 101.0, 102.0, 103.0, 104.0],
                          "Volume": [10, 11, 12, 13, 14]}, index=fresh_index)
    mc.get_or_fetch_dataframe("yf:AAPL", lambda: old)

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker
        def history(self, period):
            return fresh if period == "max" else fresh

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    out = mc.get_yf_histories(["AAPL"])
    assert float(out["AAPL"]["Close"].iloc[-1]) == 101.0



def test_lsug_market_cache_requests_structural_gate_without_synthetic_lsug_history(monkeypatch):
    import market_cache as mc
    import ohlcv_quality_gate as qg
    from types import SimpleNamespace
    mc = importlib.reload(mc)

    captured = {}
    def fake_gate(frame, ticker, **kwargs):
        captured["ticker"] = ticker
        captured.update(kwargs)
        quality = SimpleNamespace(
            quality_status="INCOMPLETE",
            reason_codes=("LAST_3_EXPECTED_BARS_INVALID",),
            to_dict=lambda: {
                "ticker": ticker, "quality_status": "INCOMPLETE",
                "reason_codes": ["LAST_3_EXPECTED_BARS_INVALID"],
            },
        )
        return frame, quality

    monkeypatch.setattr(qg, "apply_ohlcv_quality_gate", fake_gate)
    index = pd.to_datetime(["2026-12-03", "2026-12-04"])
    frame = pd.DataFrame({
        "Open": [2.4, 2.4], "High": [2.4, 2.4], "Low": [2.4, 2.4],
        "Close": [2.4, 2.4], "Volume": [100, 200],
    }, index=index)
    checked = mc._quality_checked_frame("LSUG.MI", frame, as_of="2026-12-05T12:00:00Z")
    assert captured["ticker"] == "LSUG.MI"
    assert captured["require_structure"] is True
    assert checked.empty
    assert checked.attrs["ohlcv_quality"]["quality_status"] == "INCOMPLETE"


def test_lsug_get_yf_history_enforces_three_latest_expected_sessions(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)

    # Synthetic LSUG-only target fixture: two completed sessions, no invented 02.12 bar.
    frame = pd.DataFrame(
        {
            "Open": [2.40, 2.40],
            "High": [2.40, 2.42],
            "Low": [2.39, 2.38],
            "Close": [2.40, 2.42],
            "Volume": [100.0, 200.0],
        },
        index=pd.to_datetime(["2026-12-03", "2026-12-04"]),
    )
    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker, **kwargs: frame.copy())
    original_gate = mc._quality_checked_frame

    def fixed_as_of(ticker, raw, **kwargs):
        kwargs["as_of"] = pd.Timestamp("2026-12-05T23:59:00Z")
        return original_gate(ticker, raw, **kwargs)

    monkeypatch.setattr(mc, "_quality_checked_frame", fixed_as_of)
    checked = mc.get_yf_history("LSUG.MI")
    quality = checked.attrs.get("ohlcv_quality", {})
    assert checked.empty
    assert quality.get("quality_status") == "INCOMPLETE"
    assert "LAST_3_EXPECTED_BARS_INVALID" in quality.get("reason_codes", [])


def test_non_lsug_market_cache_keeps_default_structure_policy(monkeypatch):
    import market_cache as mc
    import ohlcv_quality_gate as qg
    from types import SimpleNamespace
    mc = importlib.reload(mc)

    captured = {}

    def fake_gate(frame, ticker, **kwargs):
        captured.update(kwargs)
        quality = SimpleNamespace(
            quality_status="PASS",
            reason_codes=(),
            to_dict=lambda: {"ticker": ticker, "quality_status": "PASS", "reason_codes": []},
        )
        return frame, quality

    monkeypatch.setattr(qg, "apply_ohlcv_quality_gate", fake_gate)
    frame = pd.DataFrame(
        {"Open":[10.,11.],"High":[11.,12.],"Low":[9.,10.],"Close":[10.,11.],"Volume":[100.,100.]},
        index=pd.to_datetime(["2026-12-03","2026-12-04"]),
    )
    checked = mc._quality_checked_frame("SYNTH_CTRL_ETC.MI", frame, as_of="2026-12-05T12:00:00Z")
    assert not checked.empty
    assert captured["require_structure"] is False


def test_yahoo_max_history_is_not_compared_with_recent5d_cache(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")
    dates = pd.to_datetime(["2026-12-04", "2026-12-07"])
    max_frame = pd.DataFrame(
        {"Open": [44.0, 45.0], "High": [46.0, 47.0], "Low": [43.0, 44.0],
         "Close": [45.683, 45.890], "Volume": [100, 110]}, index=dates,
    )
    conflicting_recent = pd.DataFrame(
        {"Open": [44.0, 45.0], "High": [46.0, 47.0], "Low": [43.0, 44.0],
         "Close": [44.634, 45.370], "Volume": [100, 110]}, index=dates,
    )
    mc.get_or_fetch_dataframe("yf:SI=F", lambda: max_frame)
    mc.get_or_fetch_dataframe("yf:SI=F:recent5d", lambda: conflicting_recent)
    monkeypatch.setattr(mc, "_load_persistent_historical", lambda _ticker, **kwargs: pd.DataFrame())

    class FakeTicker:
        def __init__(self, _ticker):
            pass
        def history(self, **kwargs):
            raise AssertionError(f"Unexpected second Yahoo request: {kwargs}")

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    out = mc.get_yf_history("SI=F")
    assert not out.empty
    assert float(out.iloc[-1]["Close"]) == 45.890
    assert not out.attrs.get("market_data_conflicts")


def test_legacy_max_5d_conflict_marker_is_cleared_by_single_source_contract(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")
    frame = pd.DataFrame(
        {"Open": [1.0, 2.0], "High": [2.0, 3.0], "Low": [0.0, 1.0],
         "Close": [1.5, 2.5], "Volume": [10, 20]},
        index=pd.to_datetime(["2026-12-04", "2026-12-07"]),
    )
    mc.get_or_fetch_dataframe("yf:SI=F", lambda: frame)
    cache = mc._load_cache()
    cache["entries"]["yf:SI=F"]["market_data_conflicts"] = [
        {"date": "2026-12-07", "max_close": 2.5, "recent5d_close": 2.4}
    ]
    mc._save_cache(cache)
    monkeypatch.setattr(mc, "_load_persistent_historical", lambda _ticker, **kwargs: pd.DataFrame())
    monkeypatch.setattr(mc, "_clear_yf_cache_conflict", lambda _ticker: True)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace())
    raw = mc._get_yf_history_raw("SI=F")
    assert not raw.empty
    assert not raw.attrs.get("market_data_conflicts")


def test_exsa_direct_fallback_cannot_bypass_yahoo_source_conflict(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    conflict = [{"date": "2026-12-07", "max_close": 45.89, "recent5d_close": 44.634}]
    raw = pd.DataFrame()
    raw.attrs["market_data_conflicts"] = conflict
    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker, **kwargs: raw)
    fallback_calls = []
    monkeypatch.setattr(
        mc, "get_yf_history_from_yahoo",
        lambda *args, **kwargs: fallback_calls.append((args, kwargs)) or pd.DataFrame(
            {"Close": [100.0]}, index=pd.to_datetime(["2026-12-08"])
        ),
    )

    checked = mc.get_yf_history("EXSA.DE")
    assert checked.empty
    assert checked.attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]
    assert fallback_calls == []


def test_sp500_known_conflict_blocks_raw_history_without_yahoo_refresh(monkeypatch):
    import market_cache as mc

    calls = []
    monkeypatch.setattr(mc, "_cached_yf_conflicts", lambda _ticker: [])
    monkeypatch.setattr(
        mc, "get_or_fetch_dataframe",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("unresolved ^GSPC conflict must not be refreshed")
        ),
    )
    result = mc._get_yf_history_raw("^GSPC", include_persistent_ohlcv=False)
    assert result.empty
    assert result.attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]
    assert result.attrs["market_data_conflicts"][0]["status"] == "UNRESOLVED"
    assert calls == []


def test_trading_radar_market_history_uses_one_max_only_source(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    index = pd.date_range("2026-12-01", periods=3, freq="B")
    frame = pd.DataFrame(
        {"Open": [10.0, 11.0, 12.0], "High": [11.0, 12.0, 13.0],
         "Low": [9.0, 10.0, 11.0], "Close": [10.5, 11.5, 12.5],
         "Adj Close": [10.4, 11.4, 12.4], "Volume": [100, 110, 120]},
        index=index,
    )
    calls = []

    class FakeTicker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            calls.append(("history", self.symbol, kwargs))
            return frame

    def fake_download(*args, **kwargs):
        calls.append(("download", args, kwargs))
        fields = list(frame.columns)
        cols = pd.MultiIndex.from_product([fields, ["^GSPC", "XLE"]])
        data = {}
        for field in fields:
            for symbol in ("^GSPC", "XLE"):
                data[(field, symbol)] = frame[field].values
        return pd.DataFrame(data, index=index).reindex(columns=cols)

    monkeypatch.setitem(
        sys.modules, "yfinance",
        types.SimpleNamespace(Ticker=FakeTicker, download=fake_download),
    )

    result = mc.get_yf_market_histories(["^GSPC", "XLE"])
    assert set(result) == {"^GSPC", "XLE"}
    assert len(calls) == 1
    assert calls[0][0] == "download"
    assert calls[0][2]["period"] == "max"
    assert calls[0][2]["auto_adjust"] is False
    assert all("5d" not in str(call) and "6mo" not in str(call) for call in calls)
    assert "Adj Close" in result["XLE"].columns


def test_market_cache_v2_invalidates_legacy_max_5d_merged_cache():
    import market_cache as mc
    assert mc.CACHE_VERSION == 2


def test_sp500_legacy_max_5d_conflict_remains_fail_closed_in_market_snapshot(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")
    frame = pd.DataFrame(
        {"Open": [1.0, 2.0], "High": [2.0, 3.0], "Low": [0.0, 1.0],
         "Close": [1.5, 2.5], "Volume": [10, 20]},
        index=pd.to_datetime(["2026-12-04", "2026-12-07"]),
    )
    mc.get_or_fetch_dataframe("yf:^GSPC", lambda: frame)
    cache = mc._load_cache()
    conflict = [{"date": "2026-12-07", "max_close": 2.5, "recent5d_close": 2.4}]
    cache["entries"]["yf:^GSPC"]["market_data_conflicts"] = conflict
    mc._save_cache(cache)
    monkeypatch.setattr(mc, "_load_persistent_historical", lambda _ticker, **kwargs: pd.DataFrame())
    monkeypatch.setattr(mc, "_clear_yf_cache_conflict", lambda _ticker: True)
    result = mc.get_yf_market_histories(["^GSPC"])
    assert "^GSPC" in result
    assert result["^GSPC"].empty
    assert result["^GSPC"].attrs["market_data_conflicts"] == conflict
    assert result["^GSPC"].attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]


def test_sp500_raw_history_api_cannot_clear_known_conflict_with_max_only_refresh(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    conflict = [{"date": "2026-12-23", "max_close": 7301.33, "recent5d_close": 6974.08}]
    monkeypatch.setattr(mc, "_cached_yf_conflicts", lambda _ticker: conflict)
    raw = mc._get_yf_history_raw("^GSPC", include_persistent_ohlcv=False)
    assert raw.empty
    assert raw.attrs["market_data_conflicts"] == conflict
    assert raw.attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]


def test_sp500_known_conflict_is_durable_without_any_cache_marker(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")
    monkeypatch.setattr(mc, "_load_cache", lambda: {"version": mc.CACHE_VERSION, "entries": {}})
    monkeypatch.setattr(
        mc, "_get_yf_history_raw",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Yahoo fallback must not run")),
    )
    result = mc.get_yf_market_histories(["^GSPC"])
    blocked = result["^GSPC"]
    assert blocked.empty
    assert blocked.attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]
    conflict = blocked.attrs["market_data_conflicts"][0]
    assert conflict["reason_code"] == "YF_SOURCE_CLOSE_CONFLICT"
    assert conflict["status"] == "UNRESOLVED"
    assert conflict["policy"] == "FAIL_CLOSED"


def test_get_yf_history_forwards_explicit_strict_structure_policy(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    captured = {}
    frame = pd.DataFrame(
        {"Open": [10.0], "High": [11.0], "Low": [9.0], "Close": [10.5], "Volume": [100]},
        index=pd.to_datetime(["2026-12-04"]),
    )

    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker, **kwargs: frame.copy())

    def fake_quality(ticker, raw, **kwargs):
        captured["ticker"] = ticker
        captured.update(kwargs)
        return raw

    monkeypatch.setattr(mc, "_quality_checked_frame", fake_quality)
    result = mc.get_yf_history("AAPL", require_structure=True, window_sessions=252)
    assert not result.empty
    assert captured["ticker"] == "AAPL"
    assert captured["require_structure"] is True
    assert captured["window_sessions"] == 252


def test_get_yf_history_uses_windowed_persistent_history_and_one_quality_gate(tmp_path, monkeypatch):
    import market_cache as mc
    import historical_ohlcv as ho
    mc = importlib.reload(mc)

    db = tmp_path / "historical.sqlite"
    ho.init_db(db)
    index = pd.bdate_range("2025-01-02", periods=500)
    frame = pd.DataFrame(
        {
            "Open": [100.0] * len(index), "High": [102.0] * len(index),
            "Low": [99.0] * len(index), "Close": [101.0] * len(index),
            "Adj Close": [101.0] * len(index), "Volume": [1000.0] * len(index),
        },
        index=index,
    )
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            ho._upsert_frames(conn, {"AAPL": frame}, source="fixture")

    monkeypatch.setenv("NMM_USE_HISTORICAL_OHLCV", "1")
    monkeypatch.setenv("NMM_HISTORICAL_OHLCV_DB", str(db))
    monkeypatch.setitem(
        sys.modules, "yfinance",
        types.SimpleNamespace(Ticker=lambda _ticker: types.SimpleNamespace(
            history=lambda **kwargs: (_ for _ in ()).throw(AssertionError("Yahoo darf bei persistentem Treffer nicht aufgerufen werden"))
        )),
    )
    captured = {"quality_calls": 0}

    def fake_quality(ticker, raw, **kwargs):
        captured["quality_calls"] += 1
        captured["ticker"] = ticker
        captured["rows"] = len(raw)
        captured["raw_attrs"] = dict(raw.attrs)
        captured.update(kwargs)
        raw.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}
        return raw

    monkeypatch.setattr(mc, "_quality_checked_frame", fake_quality)
    result = mc.get_yf_history("AAPL", require_structure=True, window_sessions=60)

    assert not result.empty
    assert captured["quality_calls"] == 1
    assert captured["ticker"] == "AAPL"
    assert captured["require_structure"] is True
    assert captured["window_sessions"] == 60
    assert 60 <= captured["rows"] < 150
    assert captured["raw_attrs"]["history_load_mode"] == "RECENT_RAW_FOR_CENTRAL_QUALITY_GATE"
    assert captured["raw_attrs"]["history_lookback_calendar_days"] == 180


def test_exsa_direct_fallback_preserves_strict_structure_policy(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    primary = pd.DataFrame()
    primary.attrs["ohlcv_quality"] = {
        "quality_status": "INCOMPLETE", "reason_codes": ["LATEST_SESSION_MISSING"],
    }
    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker, **kwargs: primary.copy())
    calls = {}
    accepted = pd.DataFrame(
        {"Open": [10.0], "High": [11.0], "Low": [9.0], "Close": [10.5], "Volume": [100]},
        index=pd.to_datetime(["2026-12-04"]),
    )
    accepted.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}

    def fake_fallback(ticker, **kwargs):
        calls["ticker"] = ticker
        calls.update(kwargs)
        return accepted

    monkeypatch.setattr(mc, "get_yf_history_from_yahoo", fake_fallback)
    result = mc.get_yf_history("EXSA.DE", require_structure=True, window_sessions=252)
    assert result is accepted
    assert calls["ticker"] == "EXSA.DE"
    assert calls["require_structure"] is True
    assert calls["window_sessions"] == 252


def test_direct_yahoo_fallback_applies_requested_structure_policy(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    raw = pd.DataFrame(
        {"Open": [10.0], "High": [11.0], "Low": [9.0], "Close": [10.5], "Volume": [100]},
        index=pd.to_datetime(["2026-12-04"]),
    )
    fake_yf = types.SimpleNamespace(Ticker=lambda _ticker: types.SimpleNamespace(history=lambda **_kwargs: raw))
    monkeypatch.setitem(sys.modules, "yfinance", fake_yf)
    captured = {}

    def fake_quality(ticker, frame, **kwargs):
        captured["ticker"] = ticker
        captured.update(kwargs)
        frame.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}
        return frame

    monkeypatch.setattr(mc, "_quality_checked_frame", fake_quality)
    result = mc.get_yf_history_from_yahoo(
        "EXSA.DE", period="1y", require_structure=True, window_sessions=252,
    )
    assert not result.empty
    assert captured["require_structure"] is True
    assert captured["window_sessions"] == 252


def test_analyse_process_cache_uses_shared_persistent_history_and_returns_copies():
    source = (ROOT / "analyse.py").read_text(encoding="utf-8")
    start = source.index("def _hole_kursdaten_gecached(")
    end = source.index("def _index_performance(", start)
    block = source[start:end]
    assert "get_yf_history(ticker)" in block
    assert "_YF_HISTORY_CACHE[ticker] = get_yf_history(ticker)" in block
    assert "return _YF_HISTORY_CACHE[ticker].copy()" in block


def test_benchmark_snapshot_uses_the_same_analyse_market_cache_path():
    source = (ROOT / "benchmark_snapshot.py").read_text(encoding="utf-8")
    assert "from analyse import get_index_benchmark_yf" in source
    assert "_hole_kursdaten_gecached(\"BTC-USD\")" in source
    assert "yf.download(" not in source
