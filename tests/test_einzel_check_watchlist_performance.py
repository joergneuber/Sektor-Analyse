from __future__ import annotations

import ast
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "einzel_check.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _function(name):
    return next(
        node for node in TREE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    )


def _exec_function(name, namespace):
    node = _function(name)
    module = ast.Module(body=[node], type_ignores=[])
    exec(compile(module, str(ROOT / "einzel_check.py"), "exec"), namespace)
    return namespace[name]


def test_company_name_uses_project_mapping_before_persistent_lookup():
    calls = []
    namespace = {
        "NAME_CACHE": {},
        "NAME_HINWEIS": {"BMY": "Bristol-Myers Squibb Company"},
        "_hole_firma_name": lambda ticker: calls.append(ticker) or "Resolved Company Ltd.",
    }
    resolve = _exec_function("ermittle_firmennamen", namespace)

    assert resolve("BMY") == "Bristol-Myers Squibb Company"
    assert resolve("NEWCO") == "Resolved Company Ltd."
    assert resolve("NEWCO") == "Resolved Company Ltd."
    assert calls == ["NEWCO"]


def test_company_name_missing_is_explicitly_delegated_to_persistent_resolver():
    calls = []
    namespace = {
        "NAME_CACHE": {},
        "NAME_HINWEIS": {},
        "_hole_firma_name": lambda ticker: calls.append(ticker) or ticker,
    }
    resolve = _exec_function("ermittle_firmennamen", namespace)

    assert resolve("UNKNOWN") == "UNKNOWN"
    assert calls == ["UNKNOWN"]
    # No local silent fallback: unresolved state is supplied by the
    # persistent resolver, which logs and stores the negative-cache result.
    assert namespace["NAME_CACHE"]["UNKNOWN"] == "UNKNOWN"


def test_us_batch_miss_is_not_routed_to_per_ticker_alpaca_fallback():
    assert 'trendfolge_daten_us.get(ticker, pd.DataFrame())' in SOURCE
    assert 'if "." not in ticker and ticker not in KRYPTOTICKER' in SOURCE


def test_sector_etf_uses_shared_market_cache_and_process_cache():
    source = ast.unparse(_function("hole_sektor_etf_5t"))
    assert "get_yf_history" in source
    assert "SEKTOR_ETF_CACHE" in source


def test_trendfolge_receives_prefetched_data_copy():
    source = ast.unparse(_function("_trendfolge_einzelcheck"))
    assert "data.copy()" in source
    assert "analyze_a_setup_eu" in source
    assert "analyze_a_setup" in source
