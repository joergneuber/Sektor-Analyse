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


def test_trendfolge_keeps_legacy_dispatch_without_prefetched_data():
    calls = []
    namespace = {
        "KRYPTOTICKER": frozenset({"BTC-USD", "ETH-USD"}),
        "analyze_a_setup": lambda *args: calls.append(("us", args)) or "US",
        "analyze_a_setup_eu": lambda *args: calls.append(("eu", args)) or "EU",
    }
    helper = _exec_function("_trendfolge_einzelcheck", namespace)

    assert helper("MSFT", "Technologie", False, "SPY", "EU") == "US"
    assert helper("SAP.DE", "Technologie", True, "SPY", "EU") == "EU"
    assert calls == [
        ("us", ("MSFT", "Technologie", "SPY")),
        ("eu", ("SAP.DE", "Technologie", "EU")),
    ]


def test_trendfolge_passes_a_copy_only_when_prefetched_data_exists():
    calls = []
    frame = pd.DataFrame({"Close": [100.0, 101.0]})
    namespace = {
        "KRYPTOTICKER": frozenset({"BTC-USD", "ETH-USD"}),
        "analyze_a_setup": lambda *args, **kwargs: calls.append(("us", args, kwargs)) or "US",
        "analyze_a_setup_eu": lambda *args, **kwargs: calls.append(("eu", args, kwargs)) or "EU",
    }
    helper = _exec_function("_trendfolge_einzelcheck", namespace)

    assert helper("MSFT", "Technologie", False, "SPY", "EU", data=frame) == "US"
    assert helper("SAP.DE", "Technologie", True, "SPY", "EU", data=frame) == "EU"
    assert [call[0] for call in calls] == ["us", "eu"]
    for _kind, _args, kwargs in calls:
        assert set(kwargs) == {"data"}
        assert kwargs["data"] is not frame
        pd.testing.assert_frame_equal(kwargs["data"], frame)
