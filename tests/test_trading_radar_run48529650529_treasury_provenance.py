"""Regression tests for the 2026-12-10 Treasury provenance failure."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


radar = _load_module("radar_run48529650529_prod", ROOT / "Trading_Radar_Alleinauswertung.py")
gate = _load_module("radar_run48529650529_gate", ROOT / "trading_radar_report_gate.py")
fixture_module = _load_module(
    "radar_run48529650529_gate_fixtures", ROOT / "tests" / "test_trading_radar_report_gate.py"
)

REPORT_LINE = (
    "Zinsen/Renditen: US-10J-Rendite (^TNX): 4.94% "
    "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-10T12:07:44+00:00; "
    "Datenstichtag: 2026-12-09; Einheit: %; Verzögerung: Tages-Schlusskurs) "
    "| Quelldatei: Makro_Briefing(2026-12-10).txt; "
    "US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 5.00% "
    "(Quelle: Yahoo Finance (US 10Y Treasury Yield (^TNX)); "
    "Abrufzeit: 2026-12-09T08:54:24+00:00; Datenstichtag: 2026-12-08; "
    "Einheit: %; Verzögerung: Tages-Schlusskurs); "
    "US 10Y Treasury: 5.0100 % (Quelle: FRED DGS10; Datenstichtag: 2026-12-08); "
    "Realzins 10Y TIPS: 2.9000 % (Datenstand: 2026-12-04); "
    "Fed Funds Effective Rate: 3.8900 % (Datenstand: 2026-12-04)."
)

MACRO_LINE = (
    "US 10Y Treasury: 5.01 | Datenstand=2026-12-08 | STATUS=REAL | "
    "SOURCE=FRED DGS10 (https://api.stlouisfed.org/fred/series/observations) | "
    "SERIES_ID=DGS10 | INSTRUMENT=US10Y_NOMINAL | "
    "RETRIEVED_AT=2026-12-10T11:22:05+00:00 | DELAY_DAYS=2 | UNIT=%"
)


def _report_with_observation(line: str) -> str:
    report = fixture_module.report_fixture()
    old_line = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    assert old_line in report
    return report.replace(old_line, line, 1)


def _zinsen_line(text: str) -> str:
    return next(line for line in text.splitlines() if line.startswith("Zinsen/Renditen:"))


def test_run48529650529_artifact_replay_publishes_only_newest_canonical_observation():
    stale_diagnostic = (
        " | Treasury-Provenienzprüfung: "
        "MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR"
    )
    report_line = REPORT_LINE.rstrip(".") + stale_diagnostic + "."
    report = _report_with_observation(report_line)
    fixed = radar._trading_radar_treasury_provenienz_ergänzen(report, MACRO_LINE)
    line = _zinsen_line(fixed)

    records = gate._us10y_observation_records(line)
    assert [str(value) for value, _ in records] == ["4.94"]
    assert all(gate._treasury_observation_has_complete_provenance(record) for _, record in records)

    assert "US-10J-Rendite (^TNX): 4.94%" in line
    assert "Quelle: Yahoo Finance (^TNX)" in line
    assert "Datenstichtag: 2026-12-09" in line
    assert "5.00%" not in line
    assert "5.0100%" not in line
    assert "FRED DGS10" not in line
    assert "Treasury-Provenienzprüfung: MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR" not in line
    assert "Treasury-Provenienzprüfung: MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR" not in fixed

    errors = gate.validate_report(fixed)
    assert not any(error.startswith("M-07:") for error in errors), errors
    assert errors == []

    # Running the production enrichment twice must not alter the result.
    assert radar._trading_radar_treasury_provenienz_ergänzen(fixed, MACRO_LINE) == fixed


def test_run48529650529_rejects_dfii10_and_keeps_valid_yahoo_as_canonical():
    bad_line = REPORT_LINE.replace("FRED DGS10", "FRED DFII10")
    bad_report = _report_with_observation(bad_line)
    bad_macro = MACRO_LINE.replace("FRED DGS10", "FRED DFII10").replace(
        "SERIES_ID=DGS10", "SERIES_ID=DFII10"
    )

    fixed = radar._trading_radar_treasury_provenienz_ergänzen(bad_report, bad_macro)
    line = _zinsen_line(fixed)
    records = gate._us10y_observation_records(line)

    assert [str(value) for value, _ in records] == ["4.94"]
    assert "US-10J-Rendite (^TNX): 4.94%" in line
    assert "FRED DFII10" not in line
    assert not any(error.startswith("M-07:") for error in gate.validate_report(fixed))

    repeated = radar._trading_radar_treasury_provenienz_ergänzen(fixed, bad_macro)
    assert repeated == fixed


def test_malformed_fred_provenance_does_not_displace_valid_newer_yahoo():
    invalid_macro_records = (
        MACRO_LINE.replace(
            "RETRIEVED_AT=2026-12-10T11:22:05+00:00",
            "RETRIEVED_AT=not-a-timestamp",
        ),
        MACRO_LINE.replace(
            "Datenstand=2026-12-08",
            "Datenstand=2026-12-08-not-a-date",
        ),
        MACRO_LINE.replace("DELAY_DAYS=2", "DELAY_DAYS=unbekannt"),
    )
    for invalid_macro in invalid_macro_records:
        report = _report_with_observation(REPORT_LINE)
        fixed = radar._trading_radar_treasury_provenienz_ergänzen(
            report, invalid_macro
        )
        line = _zinsen_line(fixed)
        records = gate._us10y_observation_records(line)

        assert [str(value) for value, _ in records] == ["4.94"]
        assert "US-10J-Rendite (^TNX): 4.94%" in line
        assert "FRED DGS10" not in line
        assert not any(error.startswith("M-07:") for error in gate.validate_report(fixed))
        assert radar._trading_radar_treasury_provenienz_ergänzen(
            fixed, invalid_macro
        ) == fixed


def test_older_complete_abbreviated_dgs10_is_not_published_beside_newer_yahoo():
    complete_abbreviated = REPORT_LINE.replace(
        "US 10Y Treasury: 5.0100 % (Quelle: FRED DGS10; Datenstichtag: 2026-12-08)",
        "US 10Y Treasury: 5.0100 % (Quelle: FRED DGS10; "
        "Abrufzeit: 2026-12-10T11:22:05+00:00; Datenstichtag: 2026-12-08; "
        "Einheit: %; Verzögerung: 2 Kalendertage)",
    )
    report = _report_with_observation(complete_abbreviated)
    fixed = radar._trading_radar_treasury_provenienz_ergänzen(report, MACRO_LINE)
    line = _zinsen_line(fixed)

    assert "US-10J-Rendite (^TNX): 4.94%" in line
    assert "FRED DGS10" not in line
    assert "5.0100%" not in line
    records = gate._us10y_observation_records(line)
    assert [str(value) for value, _ in records] == ["4.94"]
    assert not any(error.startswith("M-07:") for error in gate.validate_report(fixed))
    assert radar._trading_radar_treasury_provenienz_ergänzen(fixed, MACRO_LINE) == fixed


def test_conflicting_older_provider_label_does_not_replace_newer_canonical_yahoo():
    conflicting_line = REPORT_LINE.replace(
        "Quelle: FRED DGS10; Datenstichtag: 2026-12-08",
        "Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-08",
    )
    report = _report_with_observation(conflicting_line)
    fixed = radar._trading_radar_treasury_provenienz_ergänzen(report, MACRO_LINE)
    line = _zinsen_line(fixed)

    assert "US-10J-Rendite (^TNX): 4.94%" in line
    assert "5.0100%" not in line
    assert "Datenstichtag: 2026-12-09" in line
    records = gate._us10y_observation_records(line)
    assert [str(value) for value, _ in records] == ["4.94"]
    assert not any(error.startswith("M-07:") for error in gate.validate_report(fixed))
