"""Isolated regression tests for static FOMC schedule loading and yfinance earnings dates."""
import ast
import datetime as real_datetime
import json
import os
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _load_analyse_functions(*names, namespace=None):
    source = (ROOT / "analyse.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(ROOT / "analyse.py"))
    selected = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert {node.name for node in selected} == set(names)
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    env = dict(namespace or {})
    exec(compile(module, str(ROOT / "analyse.py"), "exec"), env)
    return env


def test_analyse_fomc_loader_uses_module_directory_not_process_cwd(tmp_path, monkeypatch):
    module_dir = tmp_path / "module"
    other_dir = tmp_path / "elsewhere"
    module_dir.mkdir()
    other_dir.mkdir()
    (module_dir / "fomc_termine.json").write_text(
        json.dumps({"termine": ["2027-11-17", "2027-01-27", "2027-11-17"]}),
        encoding="utf-8",
    )
    fake_module = module_dir / "analyse.py"
    fake_module.write_text("# test fixture", encoding="utf-8")
    env = _load_analyse_functions(
        "_lade_fomc_termine",
        namespace={"os": os, "json": json, "datetime": real_datetime, "__file__": str(fake_module)},
    )
    monkeypatch.chdir(other_dir)
    assert env["_lade_fomc_termine"]() == [
        real_datetime.date(2027, 1, 27), real_datetime.date(2027, 11, 17)
    ]


def test_fomc_countdown_uses_the_shared_multi_year_schedule():
    class FrozenDate(real_datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 10)

    env = _load_analyse_functions(
        "get_fomc_countdown",
        namespace={
            "datetime": SimpleNamespace(date=FrozenDate),
            "FOMC_TERMINE": [FrozenDate(2027, 1, 27)],
        },
    )
    assert env["get_fomc_countdown"]() == "FOMC-Sitzung: in 48 Tag(en) (27.01.2027)"


def test_earnings_warning_selects_earliest_future_date_not_provider_first_item():
    class FrozenDate(real_datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 29)

    class FakeTicker:
        calendar = {"Earnings Date": [
            real_datetime.datetime(2026, 12, 5), "2026-11-20", "2026-12-02",
            "2026-12-02", None, "invalid"
        ]}

    env = _load_analyse_functions(
        "get_earnings_warnung",
        namespace={
            "datetime": SimpleNamespace(date=FrozenDate, datetime=real_datetime.datetime),
            "yf": SimpleNamespace(Ticker=lambda _ticker: FakeTicker()),
            "ist_nicht_aktien_instrument": lambda _ticker: False,
            "print": lambda *_args, **_kwargs: None,
        },
    )
    assert env["get_earnings_warnung"]("TEST", warn_tage=7) == "⚠ Earnings in 3 Tagen (02.12.2026)"


def test_earnings_warning_ignores_past_or_malformed_dates_without_false_alert():
    class FrozenDate(real_datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 29)

    class FakeTicker:
        calendar = {"Earnings Date": ["2026-11-28", "invalid", None]}

    env = _load_analyse_functions(
        "get_earnings_warnung",
        namespace={
            "datetime": SimpleNamespace(date=FrozenDate, datetime=real_datetime.datetime),
            "yf": SimpleNamespace(Ticker=lambda _ticker: FakeTicker()),
            "ist_nicht_aktien_instrument": lambda _ticker: False,
            "print": lambda *_args, **_kwargs: None,
        },
    )
    assert env["get_earnings_warnung"]("TEST", warn_tage=7) is None


def test_legacy_fomc_termine_2026_alias_keeps_2026_only_semantics():
    source = (ROOT / "analyse.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(ROOT / "analyse.py"))
    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "FOMC_TERMINE_2026" for target in node.targets)
    )
    module = ast.Module(body=[assignment], type_ignores=[])
    ast.fix_missing_locations(module)
    env = {
        "FOMC_TERMINE": [
            real_datetime.date(2026, 12, 9),
            real_datetime.date(2027, 1, 27),
            real_datetime.date(2028, 1, 26),
        ]
    }
    exec(compile(module, str(ROOT / "analyse.py"), "exec"), env)
    assert env["FOMC_TERMINE_2026"] == [real_datetime.date(2026, 12, 9)]
