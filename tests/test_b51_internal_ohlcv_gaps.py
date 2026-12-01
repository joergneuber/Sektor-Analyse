from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import argrelextrema

ROOT = Path(__file__).resolve().parents[1]


def _functions(filename: str, names: set[str]):
    source_path = ROOT / filename
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    nodes = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    found = {node.name for node in nodes}
    assert found == names, f"{filename}: missing functions {sorted(names - found)}"
    namespace = {"pd": pd, "np": np, "argrelextrema": argrelextrema, "DIVERGENZ_FENSTER_TAGE": 40}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source_path), "exec"), namespace)
    return namespace


def _ohlcv(rows=300):
    index = pd.bdate_range("2025-01-01", periods=rows)
    close = np.linspace(100.0, 130.0, rows)
    return pd.DataFrame(
        {
            "Open": close - 0.2,
            "High": close + 1.0,
            "Low": close - 1.0,
            "Close": close,
            "Volume": np.full(rows, 1000.0),
        },
        index=index,
    )


def test_all_three_scanners_start_after_last_internal_ohlcv_exclusion():
    for filename in ("analyse.py", "trendwende_scanner.py", "short_scanner.py"):
        helper = _functions(filename, {"_letzter_kontiguierlicher_ohlcv_abschnitt"})[
            "_letzter_kontiguierlicher_ohlcv_abschnitt"
        ]
        frame = _ohlcv()
        frame.iloc[210, frame.columns.get_loc("Close")] = np.nan
        result = helper(frame)
        assert len(result) == len(frame) - 211
        assert result.index[0] == frame.index[211]
        assert result.notna().all().all()
        frame.iloc[-1, frame.columns.get_loc("Low")] = np.nan
        assert helper(frame).empty


def test_volume_gap_resets_segment_but_volume_free_instrument_is_allowed():
    helper = _functions("analyse.py", {"_letzter_kontiguierlicher_ohlcv_abschnitt"})[
        "_letzter_kontiguierlicher_ohlcv_abschnitt"
    ]
    frame = _ohlcv()
    frame.iloc[220, frame.columns.get_loc("Volume")] = np.nan
    assert len(helper(frame)) == len(frame) - 221
    frame["Volume"] = np.nan
    assert len(helper(frame)) == len(frame)


def test_short_atr_fails_closed_when_any_ohlc_gap_exists():
    namespace = _functions("short_scanner.py", {"berechne_atr14"})
    frame = _ohlcv(40)
    assert namespace["berechne_atr14"](frame) is not None
    frame.iloc[20, frame.columns.get_loc("Close")] = np.nan
    assert namespace["berechne_atr14"](frame) is None


def test_short_fibonacci_and_swing_lows_do_not_skip_nan_rows():
    namespace = _functions(
        "short_scanner.py", {"get_fib_levels_short", "get_swing_lows_below"}
    )
    frame = _ohlcv(140)
    assert all(value is not None for value in namespace["get_fib_levels_short"](frame))
    assert isinstance(namespace["get_swing_lows_below"](frame, 120.0), list)
    frame.iloc[-10, frame.columns.get_loc("Low")] = np.nan
    assert namespace["get_fib_levels_short"](frame) == (None, None)
    assert namespace["get_swing_lows_below"](frame, 120.0) == []


def test_long_fibonacci_and_trendline_fail_closed_on_gaps_in_their_windows():
    namespace = _functions("analyse.py", {"get_fib_levels", "check_trendline_breakout"})
    frame = _ohlcv(180)
    frame["Volume"] = 1000.0
    frame["Vol_SMA20"] = 900.0
    assert all(value is not None for value in namespace["get_fib_levels"](frame))
    frame.iloc[-20, frame.columns.get_loc("High")] = np.nan
    assert namespace["get_fib_levels"](frame) == (None, None)
    assert namespace["check_trendline_breakout"](frame)[0] is False


def test_signal_entrypoints_apply_contiguous_history_before_indicators():
    expectations = {
        "analyse.py": {"analyze_a_setup", "analyze_a_setup_eu"},
        "trendwende_scanner.py": {"_pruefe_trendwende"},
        "short_scanner.py": {"_pruefe_short_setup"},
    }
    for filename, names in expectations.items():
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
        for function in (
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in names
        ):
            calls = [
                node for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_letzter_kontiguierlicher_ohlcv_abschnitt"
            ]
            assert calls, f"{filename}:{function.name} bypasses B51 contiguous-history guard"


def test_trendwende_divergence_and_swing_detection_fail_closed_on_window_gaps():
    namespace = _functions(
        "trendwende_scanner.py",
        {"check_rsi_divergence_recent", "get_swing_highs_above"},
    )
    namespace["DIVERGENZ_FENSTER_TAGE"] = 40
    frame = _ohlcv(100)
    frame["RSI"] = np.linspace(35.0, 60.0, len(frame))
    assert isinstance(namespace["check_rsi_divergence_recent"](frame), bool)
    assert isinstance(namespace["get_swing_highs_above"](frame, 100.0), list)
    frame.iloc[-5, frame.columns.get_loc("Close")] = np.nan
    frame.iloc[-5, frame.columns.get_loc("High")] = np.nan
    assert namespace["check_rsi_divergence_recent"](frame) is False
    assert namespace["get_swing_highs_above"](frame, 100.0) == []


def test_existing_minimum_history_guards_are_not_changed():
    expectations = {
        "analyse.py": {"analyze_a_setup", "analyze_a_setup_eu"},
        "trendwende_scanner.py": {"_pruefe_trendwende"},
        "short_scanner.py": {"_pruefe_short_setup"},
    }
    for filename, names in expectations.items():
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
        functions = {
            node.name: node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in names
        }
        assert set(functions) == names
        for name, function in functions.items():
            expected_minimum = 15 if filename == "analyse.py" else 60
            has_existing_guard = any(
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Call)
                and isinstance(node.left.func, ast.Name)
                and node.left.func.id == "len"
                and isinstance(node.comparators[0], ast.Constant)
                and node.comparators[0].value == expected_minimum
                for node in ast.walk(function)
                if isinstance(node, ast.Compare) and node.comparators
            )
            assert has_existing_guard, f"{filename}:{name} changed its existing minimum-history rule"


def test_contiguous_history_guard_handles_leading_consecutive_and_missing_ohlc_columns():
    helper = _functions("analyse.py", {"_letzter_kontiguierlicher_ohlcv_abschnitt"})[
        "_letzter_kontiguierlicher_ohlcv_abschnitt"
    ]
    frame = _ohlcv(30)
    frame.iloc[0, frame.columns.get_loc("Close")] = np.nan
    frame.iloc[12:14, frame.columns.get_loc("High")] = np.nan
    result = helper(frame)
    assert len(result) == len(frame) - 14
    assert result.index[0] == frame.index[14]
    assert result.notna().all().all()
    assert helper(frame.drop(columns=["Open"])).empty


def test_non_numeric_volume_values_are_not_mistaken_for_volume_free_data():
    for filename in ("analyse.py", "trendwende_scanner.py", "short_scanner.py"):
        helper = _functions(filename, {"_letzter_kontiguierlicher_ohlcv_abschnitt"})[
            "_letzter_kontiguierlicher_ohlcv_abschnitt"
        ]
        frame = _ohlcv(30)
        frame["Volume"] = "unbekannt"
        assert helper(frame).empty
        frame["Volume"] = np.nan
        assert len(helper(frame)) == len(frame)
