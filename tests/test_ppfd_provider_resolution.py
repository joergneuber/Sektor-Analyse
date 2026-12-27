import sys
import types

import pandas as pd
import pytest
import requests

# Keep the provider-function unit tests runnable in minimal environments where
# the production yfinance dependency is not installed. No Yahoo calls occur here.
try:
    import yfinance  # noqa: F401
except ModuleNotFoundError:
    yf_stub = types.ModuleType("yfinance")
    yf_stub.Ticker = lambda *_args, **_kwargs: None
    sys.modules["yfinance"] = yf_stub

import offene_positionen_check as positions


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def _valid_payload():
    return {
        "meta": {"symbol": "PPFD", "mic_code": "XSTU", "currency": "EUR",
                 "exchange_timezone": "Europe/Berlin"},
        "values": [
            {"datetime": "2026-12-21", "open": "36.00", "high": "37.00",
             "low": "35.50", "close": "36.50", "volume": "1000"},
            {"datetime": "2026-12-22", "open": "36.50", "high": "37.00",
             "low": "36.00", "close": "36.76", "volume": "1200"},
            {"datetime": "2026-12-23", "open": "36.37", "high": "37.38",
             "low": "36.31", "close": "37.38", "volume": "28827"},
        ],
    }


def test_ppfd_provider_retries_documented_exchange_qualified_symbol_after_404(monkeypatch):
    calls = []
    responses = [FakeResponse(404), FakeResponse(200, _valid_payload())]

    def fake_get(url, *, params, **kwargs):
        calls.append(dict(params))
        return responses.pop(0)

    monkeypatch.setenv("TWELVEDATA_API_KEY", "test-key")
    monkeypatch.setattr(positions.requests, "get", fake_get)
    monkeypatch.setattr(positions.time, "sleep", lambda *_: None)

    frame = positions._fetch_twelvedata_ppfd_history()

    assert len(calls) == 2
    assert calls[0]["symbol"] == "PPFD"
    assert calls[0]["mic_code"] == "XSTU"
    assert calls[1]["symbol"] == "PPFD:XSTU"
    assert "mic_code" not in calls[1]
    assert frame.index.max() == pd.Timestamp("2026-12-23")
    assert frame.attrs["history_source"] == "TwelveData:XSTU"
    assert frame.attrs["provider_metadata"]["mic_code"] == "XSTU"


def test_ppfd_provider_rejects_exchange_qualified_response_with_wrong_listing_metadata(monkeypatch):
    calls = []
    payload = _valid_payload()
    payload["meta"]["mic_code"] = "XETR"
    responses = [FakeResponse(404), FakeResponse(200, payload)]

    def fake_get(url, *, params, **kwargs):
        calls.append(dict(params))
        return responses.pop(0)

    monkeypatch.setenv("TWELVEDATA_API_KEY", "test-key")
    monkeypatch.setattr(positions.requests, "get", fake_get)

    with pytest.raises(RuntimeError, match="Metadaten stimmen nicht"):
        positions._fetch_twelvedata_ppfd_history()

    assert len(calls) == 2
    assert calls[1]["symbol"] == "PPFD:XSTU"
    assert "mic_code" not in calls[1]


def test_ppfd_provider_retries_exchange_qualified_symbol_after_api_level_not_found(monkeypatch):
    calls = []
    responses = [
        FakeResponse(200, {"status": "error", "code": 404, "message": "symbol not found"}),
        FakeResponse(200, _valid_payload()),
    ]

    def fake_get(url, *, params, **kwargs):
        calls.append(dict(params))
        return responses.pop(0)

    monkeypatch.setenv("TWELVEDATA_API_KEY", "test-key")
    monkeypatch.setattr(positions.requests, "get", fake_get)
    monkeypatch.setattr(positions.time, "sleep", lambda *_: None)

    frame = positions._fetch_twelvedata_ppfd_history()

    assert len(calls) == 2
    assert calls[0]["symbol"] == "PPFD"
    assert calls[1]["symbol"] == "PPFD:XSTU"
    assert "mic_code" not in calls[1]
    assert frame.attrs["provider_metadata"]["mic_code"] == "XSTU"
