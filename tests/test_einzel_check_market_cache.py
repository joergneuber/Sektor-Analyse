from __future__ import annotations

import ast
import datetime
import sys
import types
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def _load_hole_kursdaten(monkeypatch, get_history):
    source = (ROOT / "einzel_check.py").read_text(encoding="utf-8")
    module = ast.parse(source)
    function = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "hole_kursdaten"
    )
    isolated = ast.Module(body=[function], type_ignores=[])

    class TechnischUngueltigerTickerError(ValueError):
        pass

    fake_market_cache = types.SimpleNamespace(get_yf_history=get_history)
    monkeypatch.setitem(sys.modules, "market_cache", fake_market_cache)
    namespace = {
        "datetime": datetime,
        "pd": pd,
        "TechnischUngueltigerTickerError": TechnischUngueltigerTickerError,
        "_ist_eindeutig_technisch_ungueltig": lambda exc: "delisted" in str(exc).lower(),
    }
    exec(compile(isolated, str(ROOT / "einzel_check.py"), "exec"), namespace)
    return namespace["hole_kursdaten"], TechnischUngueltigerTickerError


def _ohlcv_frame(rows=70):
    index = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=rows)
    values = [100.0 + i for i in range(rows)]
    return pd.DataFrame(
        {
            "Open": values,
            "High": [value + 1 for value in values],
            "Low": [value - 1 for value in values],
            "Close": values,
            "Volume": [1000] * rows,
        },
        index=index,
    )


def test_hole_kursdaten_uses_central_api_and_keeps_strict_policy(monkeypatch):
    calls = []
    frame = _ohlcv_frame()

    def fake_get_history(ticker, **kwargs):
        calls.append((ticker, kwargs))
        return frame.copy()

    hole_kursdaten, _ = _load_hole_kursdaten(monkeypatch, fake_get_history)
    result = hole_kursdaten("AAPL")
    assert calls == [("AAPL", {"require_structure": True, "window_sessions": 252})]
    assert len(result) >= 60
    assert result.index.max() == frame.index.max()


def test_hole_kursdaten_distinguishes_empty_provider_from_quality_block(monkeypatch):
    hole_kursdaten, _ = _load_hole_kursdaten(monkeypatch, lambda *_args, **_kwargs: pd.DataFrame())
    try:
        hole_kursdaten("AAPL")
    except RuntimeError as exc:
        assert "Yahoo lieferte vorübergehend keine Kursdaten" in str(exc)
    else:
        raise AssertionError("empty provider history must remain a temporary error")

    blocked = pd.DataFrame()
    blocked.attrs["ohlcv_quality"] = {
        "quality_status": "INCOMPLETE", "reason_codes": ["LAST_3_EXPECTED_BARS_INVALID"],
    }
    hole_kursdaten, _ = _load_hole_kursdaten(monkeypatch, lambda *_args, **_kwargs: blocked)
    assert hole_kursdaten("AAPL") is None


def test_hole_kursdaten_preserves_temporary_and_delisting_error_classification(monkeypatch):
    def temporary_error(*_args, **_kwargs):
        raise TimeoutError("provider timeout")

    hole_kursdaten, technical_error = _load_hole_kursdaten(monkeypatch, temporary_error)
    try:
        hole_kursdaten("AAPL")
    except RuntimeError as exc:
        assert "vorübergehend fehlgeschlagen" in str(exc)
    else:
        raise AssertionError("temporary provider error must be surfaced as RuntimeError")

    def delisted_error(*_args, **_kwargs):
        raise ValueError("symbol may be delisted")

    hole_kursdaten, technical_error = _load_hole_kursdaten(monkeypatch, delisted_error)
    try:
        hole_kursdaten("AAPL")
    except technical_error as exc:
        assert "mögliches Delisting" in str(exc)
    else:
        raise AssertionError("confirmed delisting must retain technical error classification")
