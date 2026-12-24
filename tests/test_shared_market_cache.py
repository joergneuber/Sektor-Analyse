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


def test_overlapping_yahoo_close_conflict_blocks_ticker_and_is_shared_to_batch(
    tmp_path, monkeypatch
):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    dates_max = pd.to_datetime(["2026-12-04", "2026-12-07"])
    dates_recent = pd.to_datetime(["2026-12-07", "2026-12-08"])
    max_frame = pd.DataFrame(
        {"Open": [44.0, 45.0], "High": [46.0, 47.0], "Low": [43.0, 44.0],
         "Close": [45.683, 45.890], "Volume": [100, 110]},
        index=dates_max,
    )
    recent_frame = pd.DataFrame(
        {"Open": [44.0, 45.0], "High": [46.0, 47.0], "Low": [43.0, 44.0],
         "Close": [44.634, 45.370], "Volume": [100, 110]},
        index=dates_recent,
    )
    mc.get_or_fetch_dataframe("yf:SI=F", lambda: max_frame)
    mc.get_or_fetch_dataframe("yf:SI=F:recent5d", lambda: recent_frame)

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker
        def history(self, period):
            return max_frame if period == "max" else recent_frame

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))

    single = mc.get_yf_history("SI=F")
    assert single.empty
    quality = single.attrs["ohlcv_quality"]
    assert quality["quality_status"] == "INCOMPLETE"
    assert quality["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]
    assert quality["market_data_conflicts"] == [{
        "date": "2026-12-07", "max_close": 45.89, "recent5d_close": 44.634
    }]

    # A later recent response without overlapping dates cannot silently clear
    # the previously recorded conflict.
    no_overlap = pd.DataFrame(
        {"Open": [46.0, 47.0], "High": [48.0, 49.0], "Low": [45.0, 46.0],
         "Close": [46.5, 47.5], "Volume": [120, 130]},
        index=pd.to_datetime(["2026-12-08", "2026-12-09"]),
    )
    cache_data = mc._load_cache()
    cache_data["entries"]["yf:SI=F:recent5d"]["payload"] = no_overlap.to_json(
        orient="split", date_format="iso"
    )
    mc._save_cache(cache_data)
    raw_after_no_overlap = mc._get_yf_history_raw("SI=F")
    assert raw_after_no_overlap.attrs["market_data_conflicts"] == quality["market_data_conflicts"]

    # The next process consumes the shared entry; it must inherit the block,
    # even when the marker's normal dataframe TTL expired and the persistent
    # OHLCV source would otherwise take precedence.
    cache_data = mc._load_cache()
    cache_data["entries"]["yf:SI=F"]["saved_at"] = 0
    mc._save_cache(cache_data)
    monkeypatch.setattr(mc, "_load_persistent_historical", lambda ticker: max_frame)
    batch = mc.get_yf_histories(["SI=F"])
    assert "SI=F" in batch
    assert batch["SI=F"].empty
    assert batch["SI=F"].attrs["ohlcv_quality"]["reason_codes"] == [
        "YF_SOURCE_CLOSE_CONFLICT"
    ]


def test_consistent_overlap_still_merges_only_newer_recent_rows(tmp_path, monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")

    dates_max = pd.to_datetime(["2026-12-04", "2026-12-07"])
    dates_recent = pd.to_datetime(["2026-12-07", "2026-12-08"])
    max_frame = pd.DataFrame(
        {"Open": [44.0, 45.0], "High": [46.0, 47.0], "Low": [43.0, 44.0],
         "Close": [45.683, 45.890], "Volume": [100, 110]},
        index=dates_max,
    )
    recent_frame = pd.DataFrame(
        {"Open": [45.0, 46.0], "High": [47.0, 48.0], "Low": [44.0, 45.0],
         "Close": [45.890, 45.370], "Volume": [110, 120]},
        index=dates_recent,
    )
    mc.get_or_fetch_dataframe("yf:SI=F", lambda: max_frame)
    mc.get_or_fetch_dataframe("yf:SI=F:recent5d", lambda: recent_frame)

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker
        def history(self, period):
            return max_frame if period == "max" else recent_frame

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    out = mc.get_yf_history("SI=F")
    assert not out.empty
    assert float(out.loc[pd.Timestamp("2026-12-07"), "Close"]) == 45.890
    assert float(out.loc[pd.Timestamp("2026-12-08"), "Close"]) == 45.370
    assert not out.attrs.get("market_data_conflicts")


def test_macro_conflict_marker_short_circuits_before_stale_cache_fallback():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    start = source.index("for name, ticker, data_type in non_lme:")
    block = source[start:source.index("# LME ist ein eigener Datenblock", start)]
    conflict_check = block.index("if market_conflicts:")
    conflict_continue = block.index("continue", conflict_check)
    stale_fallback = block.index("if close.empty:")
    assert conflict_check < conflict_continue < stale_fallback
    assert "kein Makro-Cache-Fallback" in block[conflict_check:conflict_continue]


def _prime_si_conflict(monkeypatch, tmp_path):
    import market_cache as mc
    mc = importlib.reload(mc)
    _freeze_cache_cutoff(mc, monkeypatch)
    monkeypatch.setattr(mc, "CACHE_FILE", tmp_path / "market_cache.json")
    monkeypatch.setattr(mc, "LOCK_FILE", tmp_path / "market_cache.json.lock")
    dates_max = pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09"])
    dates_recent = pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"])
    max_frame = pd.DataFrame(
        {"Open": [1.0] * 3, "High": [2.0] * 3, "Low": [0.0] * 3,
         "Close": [45.890, 46.0, 47.0], "Volume": [100] * 3},
        index=dates_max,
    )
    recent_conflict = pd.DataFrame(
        {"Open": [1.0] * 4, "High": [2.0] * 4, "Low": [0.0] * 4,
         "Close": [44.634, 46.0, 47.0, 48.0], "Volume": [100] * 4},
        index=dates_recent,
    )

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, period):
            return max_frame if period == "max" else recent_conflict

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    mc.get_or_fetch_dataframe("yf:SI=F", lambda: max_frame)
    mc.get_or_fetch_dataframe("yf:SI=F:recent5d", lambda: recent_conflict)
    blocked = mc.get_yf_history("SI=F")
    assert blocked.empty
    return mc, max_frame, recent_conflict


def _replace_recent_cache(mc, frame):
    cache = mc._load_cache()
    entry = cache["entries"]["yf:SI=F:recent5d"]
    entry["payload"] = frame.to_json(orient="split", date_format="iso")
    entry["saved_at"] = 0
    mc._save_cache(cache)


def _set_fake_yahoo_recent(monkeypatch, max_frame, recent_frame):
    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, period):
            return max_frame if period == "max" else recent_frame

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))


def test_old_conflict_is_not_cleared_by_a_different_consistent_overlap(tmp_path, monkeypatch):
    mc, max_frame, _ = _prime_si_conflict(monkeypatch=monkeypatch, tmp_path=tmp_path)
    conflict = mc._cached_yf_conflicts("SI=F")
    assert [item["date"] for item in conflict] == ["2026-12-07"]

    # 07.12 is absent from the refreshed 5d response. Agreement on 08./09.12
    # cannot prove that the original 07.12 disagreement has been resolved.
    partial = max_frame.loc[pd.to_datetime(["2026-12-08", "2026-12-09"])].copy()
    partial.loc[pd.Timestamp("2026-12-09"), "Close"] = 47.0
    partial = pd.concat([
        partial,
        pd.DataFrame(
            {"Open": [1.0], "High": [2.0], "Low": [0.0], "Close": [48.0], "Volume": [100]},
            index=pd.to_datetime(["2026-12-10"]),
        ),
    ])
    _replace_recent_cache(mc, partial)
    _set_fake_yahoo_recent(monkeypatch, max_frame, partial)
    raw = mc._get_yf_history_raw("SI=F")
    assert raw.attrs["market_data_conflicts"] == conflict
    assert mc._cached_yf_conflicts("SI=F") == conflict


def test_prior_conflict_clears_only_when_same_date_is_reverified_and_matches(tmp_path, monkeypatch):
    mc, max_frame, _ = _prime_si_conflict(monkeypatch=monkeypatch, tmp_path=tmp_path)
    corrected = max_frame.copy()
    corrected.loc[pd.Timestamp("2026-12-07"), "Close"] = 45.890
    corrected.loc[pd.Timestamp("2026-12-10"), "Close"] = 48.0
    _replace_recent_cache(mc, corrected)
    _set_fake_yahoo_recent(monkeypatch, max_frame, corrected)

    out = mc._get_yf_history_raw("SI=F")
    assert not out.empty
    assert not out.attrs.get("market_data_conflicts")
    assert mc._cached_yf_conflicts("SI=F") == []


def test_shared_batch_revalidates_existing_conflict_instead_of_blocking_forever(tmp_path, monkeypatch):
    mc, max_frame, _ = _prime_si_conflict(monkeypatch=monkeypatch, tmp_path=tmp_path)
    corrected = max_frame.copy()
    corrected.loc[pd.Timestamp("2026-12-07"), "Close"] = 45.890
    corrected.loc[pd.Timestamp("2026-12-10"), "Close"] = 48.0
    _replace_recent_cache(mc, corrected)
    _set_fake_yahoo_recent(monkeypatch, max_frame, corrected)
    monkeypatch.setattr(
        mc, "_quality_checked_frame",
        lambda ticker, frame, **kwargs: frame.copy(),
    )

    out = mc.get_yf_histories(["SI=F"])
    assert "SI=F" in out
    assert not out["SI=F"].empty
    assert not out["SI=F"].attrs.get("market_data_conflicts")
    assert mc._cached_yf_conflicts("SI=F") == []


def test_exsa_direct_fallback_cannot_bypass_yahoo_source_conflict(monkeypatch):
    import market_cache as mc
    mc = importlib.reload(mc)
    conflict = [{"date": "2026-12-07", "max_close": 45.89, "recent5d_close": 44.634}]
    raw = pd.DataFrame()
    raw.attrs["market_data_conflicts"] = conflict
    monkeypatch.setattr(mc, "_get_yf_history_raw", lambda ticker: raw)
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


def test_conflict_remains_blocked_if_cache_lock_prevents_marker_clear(tmp_path, monkeypatch):
    mc, max_frame, _ = _prime_si_conflict(monkeypatch=monkeypatch, tmp_path=tmp_path)
    corrected = max_frame.copy()
    corrected.loc[pd.Timestamp("2026-12-07"), "Close"] = 45.890
    corrected.loc[pd.Timestamp("2026-12-10"), "Close"] = 48.0
    _replace_recent_cache(mc, corrected)
    _set_fake_yahoo_recent(monkeypatch, max_frame, corrected)
    monkeypatch.setattr(mc, "_acquire_lock", lambda: False)

    raw = mc._get_yf_history_raw("SI=F")
    assert raw.attrs["market_data_conflicts"] == mc._cached_yf_conflicts("SI=F")


def test_new_conflict_does_not_discard_an_older_unverified_conflict(tmp_path, monkeypatch):
    mc, max_frame, _ = _prime_si_conflict(monkeypatch=monkeypatch, tmp_path=tmp_path)
    recent_with_new_conflict = pd.DataFrame(
        {
            "Open": [1.0, 1.0, 1.0],
            "High": [2.0, 2.0, 2.0],
            "Low": [0.0, 0.0, 0.0],
            "Close": [46.5, 47.0, 48.0],
            "Volume": [100, 100, 100],
        },
        index=pd.to_datetime(["2026-12-08", "2026-12-09", "2026-12-10"]),
    )
    _replace_recent_cache(mc, recent_with_new_conflict)
    _set_fake_yahoo_recent(monkeypatch, max_frame, recent_with_new_conflict)

    raw = mc._get_yf_history_raw("SI=F")
    conflicts = raw.attrs["market_data_conflicts"]
    assert {item["date"] for item in conflicts} == {"2026-12-07", "2026-12-08"}
    assert mc._cached_yf_conflicts("SI=F") == conflicts


def test_sp500_uses_one_canonical_yahoo_max_request(monkeypatch):
    import sys
    import types
    import pandas as pd
    import market_cache as mc

    calls = []
    idx = pd.date_range("2026-12-21", periods=3, freq="B")
    frame = pd.DataFrame(
        {"Open": [1.0, 2.0, 3.0], "High": [1.1, 2.1, 3.1],
         "Low": [0.9, 1.9, 2.9], "Close": [1.0, 2.0, 3.0],
         "Volume": [10, 20, 30]}, index=idx
    )

    class FakeTicker:
        def __init__(self, symbol):
            assert symbol == "^GSPC"

        def history(self, **kwargs):
            calls.append(kwargs)
            return frame.copy()

    monkeypatch.setitem(
        sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker)
    )
    monkeypatch.setattr(mc, "_load_persistent_historical",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("persistent DB used")))
    monkeypatch.setattr(mc, "get_or_fetch_dataframe",
                        lambda _key, fetcher: fetcher())
    monkeypatch.setattr(mc, "_clear_yf_cache_conflict", lambda _ticker: True)

    result = mc._get_yf_history_raw("^GSPC")
    assert not result.empty
    assert len(calls) == 1
    assert calls[0]["period"] == "max"
    assert calls[0]["interval"] == "1d"
    assert calls[0]["auto_adjust"] is False
