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


def test_recent5d_refresh_is_written_back_to_shared_ticker_cache(tmp_path, monkeypatch):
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
    assert float(out["Close"].iloc[-1]) == 3.5

    refreshed = mc._get_entry("yf:CL=F")
    assert refreshed is not None
    cached = pd.read_json(__import__("io").StringIO(refreshed["payload"]), orient="split")
    assert float(cached["Close"].iloc[-1]) == 3.5


def test_shared_batch_refreshes_lagging_cached_ticker(tmp_path, monkeypatch):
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
    assert float(out["AAPL"]["Close"].iloc[-1]) == 104.0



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
    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker: frame.copy())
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
