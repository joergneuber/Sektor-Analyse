"""Regression tests for source-bound Yahoo ^TNX / FRED DGS10 observations."""
import pandas as pd

from trading_radar_market_first import append_live_market_snapshot
from tests.test_m07_production_parser_boundary import production
from tests.test_trading_radar_report_gate import report_fixture
from trading_radar_report_gate import validate_report


COMBINED_RATES_LINE = (
    "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
    "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
    "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs) "
    "| Quelldatei: Makro_Briefing(2026-12-06).txt; "
    "US-10J-Rendite (US 10Y Treasury Yield (^TNX)): "
    "5.02% (Yahoo Finance Schlusskurs) / "
    "5.0800% (FRED DGS10, Datenstand 2026-12-03); "
    "Fed Funds Effective Rate 3.8900 %; US 2Y Treasury 4.7400 %; "
    "US 30Y Treasury 5.3100 %; Realzins 10Y TIPS 2.7800 %."
)


def _market_data():
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "DX=F", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV",
        "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range(end="2026-12-04", periods=100, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {
        (symbol, "Close"): [100.0 + i * 0.1 for i in range(len(index))]
        for symbol in symbols
    }
    values[("^VIX", "Close")] = [18.0 + i * 0.01 for i in range(len(index))]
    values[("DX-Y.NYB", "Close")] = [100.0 + i * 0.01 for i in range(len(index))]
    values[("DX=F", "Close")] = [100.0 + i * 0.01 for i in range(len(index))]
    values[("^TNX", "Close")] = [50.22] * len(index)
    return pd.DataFrame(values, index=index, columns=columns)


def _append_snapshot(report):
    return append_live_market_snapshot(
        report,
        fetcher=lambda _symbols: _market_data(),
        as_of_time="2026-12-06T22:00:00+00:00",
    )


def _fred_macro_text(retrieved_at="2026-12-06T16:00:00+00:00"):
    # Synthetic test fixture only; not a reconstruction of the missing Run-1379 file.
    return (
        "US 10Y Treasury: 5.0800 | Datenstand=2026-12-03 | STATUS=REAL_CACHED | "
        "SOURCE=FRED DGS10 "
        "(https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        f"RETRIEVED_AT={retrieved_at} | DELAY_DAYS=3 | UNIT=%"
    )


def _replace_rates_line(report, replacement):
    old = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    assert old in report
    return report.replace(old, replacement, 1)


def test_nested_nominal_series_alias_binds_fred_dgs10_value_and_provenance():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.00% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-08T18:52:39+00:00; "
        "Datenstichtag: 2026-12-07; Einheit: %; Verzögerung: Tages-Schlusskurs) "
        "| Quelldatei: Makro_Briefing(2026-12-08).txt; "
        "US-10J-Rendite (US 10Y Treasury Yield (US10Y_NOMINAL)): 5.0100 % "
        "(Quelle: FRED DGS10; Abrufzeit: 2026-12-08T18:25:32+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: 4 Tage); "
        "Fed Funds Effective Rate 3.8900 %; US 2Y Treasury 4.7900 %; "
        "US 30Y Treasury 5.3700 %; Realzins 10Y TIPS 2.9000 %.",
    )

    snapshot, findings = _append_snapshot(report)

    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" not in snapshot
    conflict = next(
        line for line in snapshot.splitlines()
        if "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line
        or "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line
    )
    assert "Makro-Wert: 5.0100%" in conflict
    assert "Quelle: FRED DGS10" in conflict
    assert "Abrufzeit: 2026-12-08T18:25:32+00:00" in conflict
    assert "Datenstichtag: 2026-12-04" in conflict
    assert "Einheit: %" in conflict
    assert "Verzögerung: 4 Tage" in conflict
    assert not [
        item for item in validate_report(snapshot)
        if item.startswith("M-07:")
    ]


def test_run1379_combined_yahoo_fred_row_keeps_values_and_provenance_separate():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        COMBINED_RATES_LINE,
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []

    conflict = next(
        line for line in snapshot.splitlines()
        if ("GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line)
    )
    assert "Makro-Wert: 5.0800%" in conflict
    assert "Makro-Wert: 5.0200%" not in snapshot
    assert any(item.startswith("M-07:") for item in validate_report(snapshot))
    assert "Live-Wert: 5.0220%" in conflict
    assert "5.02% (Quelle: Yahoo Finance (^TNX)" in snapshot
    assert "Yahoo Finance (^TNX)" not in conflict.split("Makro-Provenienz:", 1)[1].split("| Live-Wert:", 1)[0]

    enriched = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot,
        _fred_macro_text(),
        {"Makro": "Makro_Briefing(2026-12-06).txt"},
    )
    conflict = next(
        line for line in enriched.splitlines()
        if ("GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line)
    )
    assert "Makro-Wert: 5.0800%" in conflict
    assert "Makro-Wert: 5.0200%" not in enriched
    assert "Quelle=FRED DGS10" in conflict
    assert "Abrufzeit=2026-12-06T16:00:00+00:00" in conflict
    assert "Datenstichtag=2026-12-03" in conflict
    assert "Einheit=%" in conflict
    assert "Verzögerung=3 Kalendertage" in conflict
    assert "Quelle: Yahoo Finance (^TNX)" in conflict
    assert "5.02% (Quelle: Yahoo Finance (^TNX)" in enriched
    assert not [item for item in validate_report(enriched) if item.startswith("M-07:")]


def test_treasury_enrichment_precedes_snapshot_pairing_and_avoids_stale_yahoo_macro_record():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T18:21:22+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury bei 5.0800 % (Datenstichtag: 2026-12-03).",
    )

    # Production ordering: bind the FRED observation from the loaded macro file
    # before the live snapshot derives its macro/live comparison record.
    enriched = production._trading_radar_treasury_provenienz_ergänzen(
        report,
        _fred_macro_text(),
        {"Makro": "Makro_Briefing(2026-12-07).txt"},
    )
    snapshot, findings = _append_snapshot(enriched)

    assert findings == []
    observation_lines = [
        line for line in snapshot.splitlines()
        if "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line
        or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line
    ]
    assert len(observation_lines) == 1
    assert "Makro-Wert: 5.0800%" in observation_lines[0]
    assert "Makro-Wert: 5.0200%" not in observation_lines[0]
    assert "Quelle: FRED DGS10" in observation_lines[0]
    assert "Quelle: Yahoo Finance (^TNX)" in observation_lines[0]
    assert any(item.startswith("M-07:") for item in validate_report(snapshot)) is False


def test_run1379_missing_or_ambiguous_fred_provenance_remains_blocked():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        COMBINED_RATES_LINE,
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []

    # No loaded FRED record: the report must not borrow the Yahoo fields.
    missing = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot, "", {"Makro": "Makro_Briefing(2026-12-06).txt"}
    )
    assert "Makro-Wert: 5.0800%" in missing
    assert "Quelle: Yahoo Finance (^TNX)" not in next(
        line for line in missing.splitlines()
        if ("GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line)
    ).split("Makro-Provenienz:", 1)[1].split("| Live-Wert:", 1)[0]
    assert any(item.startswith("M-07:") for item in validate_report(missing))

    # Conflicting retrieval timestamps for the same FRED observation are ambiguous.
    ambiguous_macro = _fred_macro_text("2026-12-06T16:00:00+00:00") + "\n" + _fred_macro_text(
        "2026-12-06T16:05:00+00:00"
    )
    ambiguous = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot,
        ambiguous_macro,
        {"Makro": "Makro_Briefing(2026-12-06).txt"},
    )
    assert any(item.startswith("M-07:") for item in validate_report(ambiguous))


def test_unqualified_single_treasury_observation_keeps_legacy_behavior():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury bei 4.9800% "
        "(Quelle: NICHT VERFÜGBAR; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: NICHT VERFÜGBAR; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    conflict = next(
        line for line in snapshot.splitlines()
        if ("GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line)
    )
    assert "Makro-Wert: 4.9800%" in conflict
    assert "Makro-Wert: 5.0200%" not in conflict



def test_fred_identity_without_a_locally_bound_value_emits_open_conflict_record():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10 Datenstand 2026-12-03; FRED-Wert nicht eindeutig ausgewiesen.",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
    assert "Makro-Wert: 5.0200%" not in snapshot
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in snapshot
    assert "QUELLENKONFLIKT: OFFEN" in snapshot
    assert any(item.startswith("M-07:") for item in validate_report(snapshot))


def test_yahoo_tnx_only_observation_is_never_promoted_to_macro():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "5.02% (Quelle: Yahoo Finance (^TNX)" in snapshot
    assert "Makro-Wert: 5.0200%" not in snapshot
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in snapshot



def test_fred_identity_does_not_capture_a_nearby_unrelated_percentage():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10, CPI 3.10%.",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
    assert "Makro-Wert: 3.1000%" not in snapshot
    assert "Makro-Wert: 5.0200%" not in snapshot
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in snapshot
    assert "QUELLENKONFLIKT: OFFEN" in snapshot
    assert any(item.startswith("M-07:") for item in validate_report(snapshot))


def test_value_before_fred_identity_requires_treasury_context_not_another_metric():
    unrelated_values = (
        "CPI 3.10% (FRED DGS10, Datenstand 2026-12-03).",
        "Fed Funds Effective Rate 3.8900% (FRED DGS10, Datenstand 2026-12-03).",
    )
    for unrelated_value in unrelated_values:
        report = _replace_rates_line(
            report_fixture(ohlcv_warning=False),
            "Zinsen/Renditen: US 10Y Treasury Yield (^TNX): 5.02% "
            "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
            "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
            + unrelated_value,
        )
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        assert "Makro-Wert: 3.1000%" not in snapshot
        assert "Makro-Wert: 3.8900%" not in snapshot
        assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
        assert "QUELLENKONFLIKT: OFFEN" in snapshot
        assert any(item.startswith("M-07:") for item in validate_report(snapshot))

    # A value directly following an explicit US-10Y label remains supported.
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield (^TNX): "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "Makro-Wert: 5.0800%" in snapshot
    assert "Makro-Wert: 5.0200%" not in snapshot


def test_multiple_fred_bound_values_are_rejected_as_ambiguous():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield: 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03) / "
        "5.0900% (FRED DGS10, Datenstand 2026-12-02).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
    assert "mehrere Prozentwerte sind an FRED DGS10 gebunden" in snapshot
    assert "Makro-Wert: 5.0800%" not in snapshot
    assert "Makro-Wert: 5.0900%" not in snapshot
    assert "Makro-Wert: 5.0200%" not in snapshot
    assert "QUELLENKONFLIKT: OFFEN" in snapshot
    assert any(item.startswith("M-07:") for item in validate_report(snapshot))




def test_fred_value_after_separator_requires_us10y_context_before_slash():
    unrelated_rows = (
        "Zinsen/Renditen: CPI 3.10% / 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: CPI 3.10%; 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: CPI 3.10% | 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
    )
    for rates_line in unrelated_rows:
        report = _replace_rates_line(
            report_fixture(ohlcv_warning=False),
            rates_line,
        )
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        assert "Makro-Wert: 5.0800%" not in snapshot
        assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
        assert "QUELLENKONFLIKT: OFFEN" in snapshot
        assert any(item.startswith("M-07:") for item in validate_report(snapshot))


def test_explicit_fred_identity_colon_value_binding_remains_supported():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield: 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10: 5.0800%.",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    conflict = next(
        line for line in snapshot.splitlines()
        if "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line
        or "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line
    )
    assert "Makro-Wert: 5.0800%" in conflict
    assert "Makro-Wert: 5.0200%" not in snapshot

def test_fred_value_cannot_inherit_treasury_label_across_intervening_metric():
    unrelated_rows = (
        "Zinsen/Renditen: US 10Y Treasury: 5.02% / CPI 3.10% / "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury: 5.02%; CPI 3.10%; "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury: 5.02% | CPI 3.10% | "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury: 5.02% CPI 3.10% / "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury / CPI 3.10% / "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
    )
    for rates_line in unrelated_rows:
        report = _replace_rates_line(
            report_fixture(ohlcv_warning=False),
            rates_line,
        )
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        assert "Makro-Wert: 5.0800%" not in snapshot
        assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
        assert "QUELLENKONFLIKT: OFFEN" in snapshot
        assert any(item.startswith("M-07:") for item in validate_report(snapshot))



def test_every_fred_dgs10_identity_must_have_its_own_bound_value():
    ambiguous_rows = (
        "Zinsen/Renditen: FRED DGS10: 5.0800% (Datenstand 2026-12-03); "
        "CPI 3.10% / 5.0900% (FRED DGS10, Datenstand 2026-12-02).",
        "Zinsen/Renditen: FRED DGS10: 5.0800%; CPI 3.10%; "
        "FRED DGS10 ohne eindeutig gebundenen Wert.",
        "Zinsen/Renditen: 5.0800% (FRED DGS10; Zweitverweis FRED DGS10; "
        "Datenstand 2026-12-03).",
    )
    for rates_line in ambiguous_rows:
        report = _replace_rates_line(
            report_fixture(ohlcv_warning=False),
            rates_line,
        )
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
        assert "Makro-Wert: 5.0800%" not in snapshot
        assert "Makro-Wert: 5.0900%" not in snapshot
        assert "QUELLENKONFLIKT: OFFEN" in snapshot
        assert any(item.startswith("M-07:") for item in validate_report(snapshot))



def test_20261207_explicit_nominal_identity_between_fred_series_and_value_is_bound():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10 (US10Y_NOMINAL): 5.0800 % (Datenstand 2026-12-03).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" not in snapshot
    conflict = next(
        line for line in snapshot.splitlines()
        if "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line
        or "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line
    )
    assert "Makro-Wert: 5.0800%" in conflict

    enriched = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot,
        (
            # Synthetic cache fixture: proves value/identity matching and
            # provenance propagation; it is not asserted as the live run's
            # original retrieval timestamp.
            "US 10Y Treasury: 5.0800 | Datenstand=2026-12-03 | STATUS=REAL_CACHED | "
            "SOURCE=FRED DGS10 (https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
            "SERIES_ID=DGS10 | INSTRUMENT=US10Y_NOMINAL | "
            "RETRIEVED_AT=2026-12-07T06:35:00+00:00 | DELAY_DAYS=4 | UNIT=%"
        ),
        {"Makro": "Makro_Briefing(2026-12-07).txt"},
    )
    conflict = next(
        line for line in enriched.splitlines()
        if "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" in line
        or "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in line
    )
    for field in (
        "Makro-Wert: 5.0800%",
        "Quelle=FRED DGS10",
        "Abrufzeit=2026-12-07T06:35:00+00:00",
        "Datenstichtag=2026-12-03",
        "Einheit=%",
        "Verzögerung=4 Kalendertage",
    ):
        assert field in conflict, (field, conflict)
    errors = validate_report(enriched)
    assert not [item for item in errors if item.startswith("M-07:")], errors



def test_fred_dgs10_wrong_instrument_identity_remains_blocked():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10 (US10Y_REAL): 5.0800 % (Datenstand 2026-12-03).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
    assert "Makro-Wert: 5.0800%" not in snapshot
    assert "QUELLENKONFLIKT: OFFEN" in snapshot
    assert any(item.startswith("M-07:") for item in validate_report(snapshot))


RUN1382_MISLABELLED_SUMMARY = (
    "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
    "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T08:43:27+00:00; "
    "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs) "
    "| Quelldatei: Makro_Briefing(2026-12-07).txt; "
    "US-10J-Rendite (US 10Y Treasury Yield (^TNX)) bei 5.0800 % "
    "(Datenstand 2026-12-07); Realzins 10Y TIPS bei 2.7800 %; "
    "Fed Funds Effective Rate bei 3.8900 %."
)
RUN1382_FRED_YAHOO_CONFLICT = (
    "- GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN | "
    "Instrument: US-10Y Treasury | Makro-Wert: 5.0800% "
    "(Makro-Provenienz: Quelle=FRED DGS10 "
    "(https://api.stlouisfed.org/fred/series/observations); "
    "Abrufzeit=2026-12-07T08:16:53+00:00; Datenstichtag=2026-12-03; "
    "Einheit=%; Verzögerung=4 Kalendertage) | Live-Wert: 5.0220% "
    "(Quelle: Yahoo Finance (^TNX); Abrufzeit=2026-12-07T08:43:27+00:00; "
    "Datenstichtag=2026-12-04; Einheit=%; Verzögerung=Tages-Schlusskurs) | "
    "Beide Werte bleiben mit eigenem Datenstichtag und eigener Provenienz erhalten."
)


def test_run1382_mislabelled_tnx_summary_is_rebound_only_to_unique_fred_observation():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        RUN1382_MISLABELLED_SUMMARY,
    ) + "\n" + RUN1382_FRED_YAHOO_CONFLICT
    repaired = production._trading_radar_treasury_provenienz_ergänzen(
        report, "", {"Makro": "Makro_Briefing(2026-12-07).txt"}
    )
    rates = next(line for line in repaired.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "US-10J-Rendite (^TNX): 5.02%" in rates
    assert "Quelle: Yahoo Finance (^TNX)" in rates
    assert "Datenstichtag: 2026-12-04" in rates
    assert "US-10J-Rendite (FRED DGS10 / US10Y_NOMINAL)" in rates
    assert "US 10Y Treasury Yield (^TNX)" not in rates
    assert "5.0800 %" in rates
    assert "Quelle: FRED DGS10" in rates
    assert "Datenstichtag: 2026-12-03" in rates
    assert "Datenstand 2026-12-07" not in rates
    assert "MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR" not in rates
    errors = validate_report(repaired)
    assert not [item for item in errors if item.startswith("M-07:")], errors


def test_run1382_mislabelled_tnx_summary_fails_closed_without_unique_fred_provenance():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        RUN1382_MISLABELLED_SUMMARY,
    )
    unrepaired = production._trading_radar_treasury_provenienz_ergänzen(
        report, "", {"Makro": "Makro_Briefing(2026-12-07).txt"}
    )
    errors = validate_report(unrepaired)
    assert any(item.startswith("M-07:") for item in errors), errors
    assert "5.02% (Quelle: Yahoo Finance (^TNX)" in unrepaired


def test_duplicate_dgs10_date_source_note_is_removed_only_when_exactly_redundant():
    replacement = (
        "Zinsen/Renditen: US 10Y Treasury Yield (DGS10): 5.0100% "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage)."
    )
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False), replacement
    )
    duplicate_note = (
        "Der Gesamtmarkt notiert mit US 10Y Treasury Yield (DGS10) bei 5.0100 % "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage) "
        "(Datenstand 2026-12-04; Quelle: FRED US 10Y Treasury Yield (DGS10)) notiert."
    )
    report = report.replace(
        "\n2. Thesen-Update",
        "\n" + duplicate_note + "\n2. Thesen-Update",
        1,
    )

    repaired = production._trading_radar_treasury_provenienz_ergänzen(report)

    assert "(Datenstand 2026-12-04; Quelle: FRED US 10Y Treasury Yield (DGS10))" not in repaired
    assert "Datenstichtag: 2026-12-04" in repaired
    assert not [item for item in validate_report(repaired) if item.startswith("M-07:")]


def test_duplicate_dgs10_date_source_note_with_different_date_is_preserved():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield (DGS10): 5.0100% "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage).",
    )
    mismatched_note = (
        "Der Gesamtmarkt notiert mit US 10Y Treasury Yield (DGS10) bei 5.0100 % "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage) "
        "(Datenstand 2026-12-03; Quelle: FRED US 10Y Treasury Yield (DGS10)) notiert."
    )
    report = report.replace(
        "\n2. Thesen-Update",
        "\n" + mismatched_note + "\n2. Thesen-Update",
        1,
    )

    repaired = production._trading_radar_treasury_provenienz_ergänzen(report)

    assert "(Datenstand 2026-12-03; Quelle: FRED US 10Y Treasury Yield (DGS10))" in repaired
    assert any(item.startswith("M-07:") for item in validate_report(repaired))


def test_run48471198975_unprovenanced_model_live_value_is_removed_only_with_two_confirmed_sources():
    """The 2026-12-10 report's third, unprovenanced 10Y value is not an observation."""
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 4.94% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-10T05:07:13+00:00; "
        "Datenstichtag: 2026-12-09; Einheit: %; Verzögerung: Tages-Schlusskurs) | "
        "Quelldatei: Makro_Briefing(2026-12-10).txt; "
        "US 10Y Treasury (US10Y_NOMINAL) bei 5.0040 % "
        "(Quelle: NICHT VERFÜGBAR; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: NICHT VERFÜGBAR; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR) (Live-Wert) bzw. "
        "5.0100 % (Makro-Wert, FRED DGS10); Realzins 10Y TIPS bei 2.9000 %.",
    )
    macro = (
        "US 10Y Treasury: 5.0100 | Datenstand=2026-12-04 | STATUS=REAL_CACHED | "
        "SOURCE=FRED DGS10 (https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        "RETRIEVED_AT=2026-12-10T04:50:00+00:00 | DELAY_DAYS=6 | UNIT=%"
    )
    enriched = production._trading_radar_treasury_provenienz_ergänzen(
        report, macro, {"Makro": "Makro_Briefing(2026-12-10).txt"}
    )
    rates = next(line for line in enriched.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "5.0040" not in rates
    assert "US 10Y Treasury: 5.01%" in rates
    assert "US 10Y Treasury: 5.0100%" not in rates
    assert "Quelle: FRED DGS10" in rates
    assert "Abrufzeit: 2026-12-10T04:50:00+00:00" in rates
    assert "Datenstichtag: 2026-12-04" in rates
    assert "Einheit: %" in rates
    assert "Verzögerung: 6 Kalendertage" in rates

    # Repeat the complete production sequence five times against the report's
    # exact Yahoo close. The result must remain stable and M-07 must stay clear.
    data = _market_data()
    data[("^TNX", "Close")] = [49.37] * len(data.index)
    outputs = []
    for _ in range(5):
        repeated = production._trading_radar_treasury_provenienz_ergänzen(
            report, macro, {"Makro": "Makro_Briefing(2026-12-10).txt"}
        )
        snapshot, findings = append_live_market_snapshot(
            repeated,
            fetcher=lambda _symbols, frame=data: frame,
            as_of_time="2026-12-10T05:07:13+00:00",
        )
        assert findings == []
        assert not [item for item in validate_report(snapshot) if item.startswith("M-07:")]
        assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" in snapshot
        outputs.append(snapshot)
    assert len(set(outputs)) == 1

    # Without the original macro source record, the unprovenanced 5.0040 live
    # echo is removed. The report-claimed 5.0100 FRED number is retained only
    # as explicitly unverified text; it must not receive Yahoo provenance and
    # M-07 must continue to block the report.
    blocked = production._trading_radar_treasury_provenienz_ergänzen(
        report, "", {"Makro": "Makro_Briefing(2026-12-10).txt"}
    )
    blocked_rates = next(line for line in blocked.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "5.0040" not in blocked_rates
    assert "5.01%" in blocked_rates
    assert "5.0100%" not in blocked_rates
    assert "Original-Makro-Provenienz nicht verfügbar – nicht freigegeben" in blocked_rates
    assert "4.94% (Quelle: Yahoo Finance (^TNX)" in blocked_rates
    blocked_snapshot, blocked_findings = append_live_market_snapshot(
        blocked,
        fetcher=lambda _symbols, frame=data: frame,
        as_of_time="2026-12-10T05:07:13+00:00",
    )
    assert blocked_findings == []
    assert any(item.startswith("M-07:") for item in validate_report(blocked_snapshot))

    # A complete DGS10 record for a different numeric value must not be used
    # as a nearest-value substitute for the report's 5.0100 claim.
    mismatching_macro = (
        "US 10Y Treasury: 5.0200 | Datenstand=2026-12-04 | STATUS=REAL | "
        "SOURCE=FRED DGS10 "
        "(https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        "RETRIEVED_AT=2026-12-10T04:50:00+00:00 | DELAY_DAYS=6 | UNIT=%"
    )
    mismatched = production._trading_radar_treasury_provenienz_ergänzen(
        report, mismatching_macro, {"Makro": "Makro_Briefing(2026-12-10).txt"}
    )
    mismatched_rates = next(
        line for line in mismatched.splitlines() if line.startswith("Zinsen/Renditen:")
    )
    assert "5.0040" not in mismatched_rates
    assert "5.01%" in mismatched_rates
    assert "5.0100%" not in mismatched_rates
    assert "Original-Makro-Provenienz nicht verfügbar – nicht freigegeben" in mismatched_rates
    assert "5.0200%" not in mismatched_rates
