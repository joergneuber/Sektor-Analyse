import sys
import types

import numpy as np
import pandas as pd
import pytest

# Keep the provider-function unit tests runnable in minimal environments where
# the production yfinance dependency is not installed. No Yahoo calls occur here.
try:
    import yfinance  # noqa: F401
except ModuleNotFoundError:
    yf_stub = types.ModuleType("yfinance")
    yf_stub.Ticker = lambda *_args, **_kwargs: None
    sys.modules["yfinance"] = yf_stub

import offene_positionen_check as positions


def _history(index=None):
    index = pd.date_range("2026-01-05", periods=100, freq="B", tz="Europe/Berlin") if index is None else index
    close = np.arange(100, 100 + len(index), dtype=float)
    return pd.DataFrame({
        "Open": close - 0.5, "High": close + 1.0, "Low": close - 1.0,
        "Close": close, "Adj Close": close, "Volume": 1000.0,
    }, index=index)


def _metadata(**overrides):
    result = {
        "symbol": "PPFD.SG", "exchange": "STU", "fullExchangeName": "Stuttgart",
        "currency": "EUR", "exchangeTimezoneName": "Europe/Berlin",
    }
    result.update(overrides)
    return result


def _set_yahoo_ticker(monkeypatch, factory):
    # Replace the complete dependency object. Other OHLCV tests may import the
    # module while yfinance is temporarily stubbed for download-only coverage.
    monkeypatch.setattr(positions, "yf", types.SimpleNamespace(Ticker=factory))


class FakeYahooTicker:
    def __init__(self, symbol, *, metadata=None, history=None):
        self.symbol = symbol
        self._metadata = _metadata() if metadata is None else metadata
        self._history = _history() if history is None else history
        self.history_kwargs = None

    def get_info(self):
        return self._metadata

    def history(self, **kwargs):
        self.history_kwargs = kwargs
        return self._history


def test_ppfd_uses_exact_yahoo_symbol_and_disables_repair(monkeypatch):
    instances = []

    def ticker_factory(symbol):
        item = FakeYahooTicker(symbol)
        instances.append(item)
        return item

    _set_yahoo_ticker(monkeypatch, ticker_factory)
    frame = positions._fetch_yahoo_ppfd_history()

    assert len(instances) == 1
    assert instances[0].symbol == "PPFD.SG"
    assert instances[0].history_kwargs == {
        "period": "max", "auto_adjust": False, "actions": False, "repair": False,
    }
    assert frame.attrs["history_source"] == "Yahoo:yfinance:PPFD.SG"
    assert frame.attrs["provider_metadata"]["currency"] == "EUR"
    assert frame.index.tz is None
    assert len(frame) == 100


@pytest.mark.parametrize("metadata", [
    _metadata(symbol="PPFD"),
    _metadata(exchange="XETR", fullExchangeName="Xetra"),
    _metadata(currency="USD"),
    _metadata(exchangeTimezoneName="America/New_York"),
    {},
])
def test_ppfd_rejects_wrong_or_missing_yahoo_listing_metadata(monkeypatch, metadata):
    _set_yahoo_ticker(
        monkeypatch, lambda _symbol: FakeYahooTicker(_symbol, metadata=metadata)
    )
    with pytest.raises(RuntimeError, match="Yahoo-PPFD-Metadaten"):
        positions._fetch_yahoo_ppfd_history()


def test_ppfd_rejects_timezone_naive_yahoo_bars(monkeypatch):
    raw = _history(pd.date_range("2026-01-05", periods=100, freq="B"))
    _set_yahoo_ticker(
        monkeypatch, lambda symbol: FakeYahooTicker(symbol, history=raw)
    )
    with pytest.raises(RuntimeError, match="timezone-naiv"):
        positions._fetch_yahoo_ppfd_history()


def test_ppfd_rejects_empty_yahoo_history(monkeypatch):
    _set_yahoo_ticker(
        monkeypatch, lambda symbol: FakeYahooTicker(symbol, history=pd.DataFrame())
    )
    with pytest.raises(RuntimeError, match="keine OHLCV-Bars"):
        positions._fetch_yahoo_ppfd_history()


def test_ppfd_sqlite_filter_rejects_twelvedata_and_unknown_sources():
    frame = _history()
    frame.attrs["history_sources"] = {
        frame.index[0].strftime("%Y-%m-%d"): "TwelveData:XSTU",
        frame.index[1].strftime("%Y-%m-%d"): "unknown-provider",
        frame.index[2].strftime("%Y-%m-%d"): "yfinance",
        **{stamp.strftime("%Y-%m-%d"): "Yahoo:yfinance:PPFD.SG" for stamp in frame.index[3:]},
    }
    result = positions._ppfd_db_yahoo_only(frame)
    assert len(result) == 97
    assert result.attrs["history_source"] == "historical_ohlcv.sqlite:Yahoo-verified"
    assert "TwelveData:XSTU" not in result.attrs["history_sources"].values()


def test_ppfd_fetch_history_uses_yahoo_before_sqlite_and_persists_exact_source(monkeypatch):
    raw = _history()
    raw.index = raw.index.tz_localize(None)
    partial_day = raw.iloc[[-1]].copy()
    partial_day.index = pd.DatetimeIndex(["2026-12-28"])
    raw = pd.concat([raw, partial_day])
    raw.attrs["history_source"] = "Yahoo:yfinance:PPFD.SG"
    raw.attrs["provider_metadata"] = _metadata()
    monkeypatch.setattr(positions, "_fetch_yahoo_ppfd_history", lambda: raw.copy())
    monkeypatch.setattr(
        "ohlcv_quality_gate._last_completed_session_date",
        lambda _ticker: "2026-12-23",
    )

    class Quality:
        def to_dict(self):
            return {
                "quality_status": "PASS", "reason_codes": [],
                "latest_bar_valid": True, "last_3_bars_valid": True,
            }

    monkeypatch.setattr(
        "ohlcv_quality_gate.apply_ohlcv_quality_gate",
        lambda data, *args, **kwargs: (data.copy(), Quality()),
    )
    monkeypatch.setattr(
        "ohlcv_quality_gate.historical_frame_as_of", lambda *_args: None,
    )
    monkeypatch.setattr(positions, "_quality_is_current_and_usable", lambda *_a, **_k: (True, ""))
    persisted = []
    monkeypatch.setattr(
        positions, "_persist_usable_provider_history",
        lambda ticker, frame, source: persisted.append((ticker, source)) or len(frame),
    )
    monkeypatch.setattr(
        "historical_ohlcv.load_history",
        lambda _ticker: (_ for _ in ()).throw(AssertionError("SQLite darf Yahoo-first nicht vorgehen.")),
    )

    result = positions.fetch_history("PPFD.SG", instrument_type="ETC")
    assert len(result) == 100
    assert pd.Timestamp("2026-12-28") not in result.index
    assert result.attrs["history_source"] == "Yahoo:yfinance:PPFD.SG"
    assert persisted == [("PPFD.SG", "Yahoo:yfinance:PPFD.SG")]


def test_ppfd_never_calls_twelvedata(monkeypatch):
    raw = _history()
    raw.index = raw.index.tz_localize(None)
    monkeypatch.setattr(positions, "_fetch_yahoo_ppfd_history", lambda: raw.copy())
    monkeypatch.setattr(
        "ohlcv_quality_gate._last_completed_session_date",
        lambda _ticker: raw.index.max().date().isoformat(),
    )
    monkeypatch.setattr(positions, "_persist_usable_provider_history", lambda *a: len(raw))
    monkeypatch.setattr(positions, "_quality_is_current_and_usable", lambda *a, **k: (True, ""))

    class Quality:
        def to_dict(self):
            return {"quality_status": "PASS", "latest_bar_valid": True,
                    "last_3_bars_valid": True, "reason_codes": []}

    monkeypatch.setattr(
        "ohlcv_quality_gate.apply_ohlcv_quality_gate", lambda data, *a, **k: (data.copy(), Quality())
    )
    monkeypatch.setattr(
        positions, "_fetch_twelvedata_ppfd_history",
        lambda: (_ for _ in ()).throw(AssertionError("Twelve Data darf nicht aufgerufen werden.")),
        raising=False,
    )
    result = positions.fetch_history("PPFD.SG")
    assert not result.empty


def test_ppfd_rejects_duplicate_yahoo_session_bars(monkeypatch):
    raw = _history()
    raw.index = pd.DatetimeIndex([raw.index[0] if i == 1 else stamp for i, stamp in enumerate(raw.index)])
    _set_yahoo_ticker(
        monkeypatch, lambda symbol: FakeYahooTicker(symbol, history=raw)
    )
    with pytest.raises(RuntimeError, match="doppelte Tagesbars"):
        positions._fetch_yahoo_ppfd_history()


def test_ppfd_rejects_yahoo_response_without_volume(monkeypatch):
    raw = _history().drop(columns=["Volume"])
    _set_yahoo_ticker(
        monkeypatch, lambda symbol: FakeYahooTicker(symbol, history=raw)
    )
    with pytest.raises(RuntimeError, match="vollstaendige OHLCV-Struktur"):
        positions._fetch_yahoo_ppfd_history()


def _install_pass_quality_gate(monkeypatch):
    class Quality:
        def to_dict(self):
            return {
                "quality_status": "PASS", "reason_codes": [],
                "latest_bar_valid": True, "last_3_bars_valid": True,
            }

    monkeypatch.setattr(
        "ohlcv_quality_gate.apply_ohlcv_quality_gate",
        lambda data, *args, **kwargs: (data.copy(), Quality()),
    )
    monkeypatch.setattr("ohlcv_quality_gate.historical_frame_as_of", lambda *_args: None)
    monkeypatch.setattr(positions, "_quality_is_current_and_usable", lambda *a, **k: (True, ""))


def test_ppfd_sqlite_fallback_requires_exact_verified_yahoo_provenance(monkeypatch):
    raw = _history()
    raw.attrs["history_sources"] = {
        stamp.strftime("%Y-%m-%d"): "Yahoo:yfinance:PPFD.SG" for stamp in raw.index
    }
    monkeypatch.setattr(
        positions, "_fetch_yahoo_ppfd_history",
        lambda: (_ for _ in ()).throw(RuntimeError("Yahoo temporarily unavailable")),
    )
    monkeypatch.setattr("historical_ohlcv.load_history", lambda _ticker: raw.copy())
    _install_pass_quality_gate(monkeypatch)

    result = positions.fetch_history("PPFD.SG")
    assert len(result) == 100
    assert result.attrs["history_source"] == "historical_ohlcv.sqlite:Yahoo-verified"


def test_ppfd_sqlite_fallback_rejects_twelvedata_and_unverified_legacy_sources(monkeypatch):
    raw = _history()
    raw.attrs["history_sources"] = {
        stamp.strftime("%Y-%m-%d"): "TwelveData:XSTU" for stamp in raw.index
    }
    monkeypatch.setattr(
        positions, "_fetch_yahoo_ppfd_history",
        lambda: (_ for _ in ()).throw(RuntimeError("Yahoo temporarily unavailable")),
    )
    monkeypatch.setattr("historical_ohlcv.load_history", lambda _ticker: raw.copy())
    _install_pass_quality_gate(monkeypatch)

    result = positions.fetch_history("PPFD.SG")
    assert result.empty
    assert "keine PPFD-Bars mit freigegebener Yahoo-Provenienz" in result.attrs["history_error"]
