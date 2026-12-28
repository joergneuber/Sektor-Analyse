"""Regression tests for source-bound Yahoo ^TNX / FRED DGS10 observations."""
import pandas as pd

from trading_radar_market_first import append_live_market_snapshot
from tests.test_m07_production_parser_boundary import production
from tests.test_trading_radar_report_gate import report_fixture
from trading_radar_report_gate import _us10y_observation_records, validate_report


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


def _append_snapshot(
    report, macro_text="", *, market_data=None,
    as_of_time="2026-12-06T22:00:00+00:00",
):
    snapshot, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _symbols: _market_data() if market_data is None else market_data,
        as_of_time=as_of_time,
    )
    # Mirror the production order: market snapshot first, then one canonical
    # source-bound US-10Y value in the final report.
    snapshot = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot,
        macro_text,
        {"Makro": "Makro_Briefing(2026-12-06).txt"},
    )
    return snapshot, findings


def _fred_macro_text(retrieved_at="2026-12-06T16:00:00+00:00"):
    # Synthetic test fixture only; not a reconstruction of the missing Run-1379 file.
    return (
        "US 10Y Treasury: 5.0800 | Datenstand=2026-12-03 | STATUS=REAL_CACHED | "
        "SOURCE=FRED DGS10 "
        "(https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        f"RETRIEVED_AT={retrieved_at} | DELAY_DAYS=3 | UNIT=%"
    )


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


def _replace_rates_line(report, replacement):
    old = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    assert old in report
    return report.replace(old, replacement, 1)


def _assert_single_canonical(report, expected_value, expected_source):
    rates = next(line for line in report.splitlines() if line.startswith("Zinsen/Renditen:"))
    records = _us10y_observation_records(rates)
    assert [str(value) for value, _ in records] == [str(expected_value)], rates
    assert expected_source in rates, rates
    assert not any(item.startswith("M-07:") for item in validate_report(report)), validate_report(report)
    assert "QUELLENKONFLIKT: OFFEN" not in report
    assert "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" not in report
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in report
    return rates


def test_nested_nominal_series_alias_publishes_only_newest_source_bound_observation():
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
    # The deterministic snapshot is produced after the report. Keep its
    # observation date aligned with the report's 2026-12-07 Yahoo observation;
    # the previous fixture incorrectly supplied a 2026-12-04 snapshot while
    # expecting a later model-authored value to outrank that authoritative feed.
    snapshot_data = _market_data()
    snapshot_data.index = pd.bdate_range(end="2026-12-07", periods=len(snapshot_data), freq="B", tz="UTC")
    snapshot_data[("^TNX", "Close")] = [50.0] * len(snapshot_data)
    snapshot, findings = _append_snapshot(
        report,
        _fred_macro_text(),
        market_data=snapshot_data,
        as_of_time="2026-12-08T22:00:00+00:00",
    )
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5", "Yahoo Finance (^TNX)")
    assert "Datenstichtag: 2026-12-07" in rates
    assert "5.0100" not in rates
    assert "FRED DGS10" not in rates
    assert "Fed Funds Effective Rate 3.8900 %" in snapshot
    assert "US 2Y Treasury 4.7900 %" in snapshot
    assert "US 30Y Treasury 5.3700 %" in snapshot


def test_run1379_combined_yahoo_fred_row_publishes_only_newest_yahoo_value():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        COMBINED_RATES_LINE,
    )
    snapshot, findings = _append_snapshot(report, _fred_macro_text())
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "5.0800" not in rates
    assert "Makro-Wert:" not in snapshot
    assert "Live-Wert:" not in snapshot


def test_newer_fred_dgs10_observation_does_not_replace_distinct_yahoo_tnx_instrument():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury bei 5.0800% (Quelle: FRED DGS10; Datenstichtag: 2026-12-05).",
    )
    newer_fred = (
        "US 10Y Treasury: 5.0800 | Datenstand=2026-12-05 | STATUS=REAL_CACHED | "
        "SOURCE=FRED DGS10 "
        "(https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        "SERIES_ID=DGS10 | INSTRUMENT=US10Y_NOMINAL | "
        "RETRIEVED_AT=2026-12-07T08:00:00+00:00 | DELAY_DAYS=2 | UNIT=%"
    )
    snapshot, findings = _append_snapshot(report, newer_fred)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates
    assert "Datenstichtag: 2026-12-04" in rates


def test_equal_observation_date_does_not_merge_fred_dgs10_into_yahoo_tnx():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury bei 5.0800% (Quelle: FRED DGS10; Datenstichtag: 2026-12-04).",
    )
    same_day_fred = _fred_macro_text().replace(
        "Datenstand=2026-12-03", "Datenstand=2026-12-04"
    )
    snapshot, findings = _append_snapshot(report, same_day_fred)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates


def test_treasury_enrichment_order_is_idempotent_and_does_not_publish_snapshot_pair():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T18:21:22+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury bei 5.0800 % (Datenstichtag: 2026-12-03).",
    )
    enriched = production._trading_radar_treasury_provenienz_ergänzen(
        report, _fred_macro_text(), {"Makro": "Makro_Briefing(2026-12-07).txt"}
    )
    snapshot, findings = _append_snapshot(enriched, _fred_macro_text())
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "5.0800" not in rates
    repeated = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot, _fred_macro_text(), {"Makro": "Makro_Briefing(2026-12-07).txt"}
    )
    assert repeated == snapshot


def test_missing_or_ambiguous_fred_metadata_uses_valid_yahoo_fallback():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        COMBINED_RATES_LINE,
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates

    # Conflicting retrieval times for the same FRED observation do not displace
    # a newer, fully sourced Yahoo close.
    ambiguous_macro = _fred_macro_text("2026-12-06T16:00:00+00:00") + "\n" + _fred_macro_text(
        "2026-12-06T16:05:00+00:00"
    )
    ambiguous = production._trading_radar_treasury_provenienz_ergänzen(
        snapshot, ambiguous_macro, {"Makro": "Makro_Briefing(2026-12-06).txt"}
    )
    _assert_single_canonical(ambiguous, "5.02", "Yahoo Finance (^TNX)")


def test_unqualified_or_unprovenanced_treasury_text_is_replaced_by_valid_yahoo():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury bei 4.9800% "
        "(Quelle: NICHT VERFÜGBAR; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: NICHT VERFÜGBAR; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "4.9800" not in rates


def test_unbound_fred_identity_is_a_non_numeric_diagnostic_not_a_second_observation():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10 Datenstand 2026-12-03; FRED-Wert nicht eindeutig ausgewiesen.",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot
    assert "QUELLENKONFLIKT: OFFEN" not in snapshot


def test_yahoo_tnx_is_never_relabelled_as_fred():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates


def test_nearby_cpi_or_fed_funds_values_are_not_bound_to_fred_dgs10():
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
        rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
        if unrelated_value.startswith("CPI"):
            assert "CPI 3.10%" in snapshot
        else:
            assert "Fed Funds Effective Rate 3.8900%" in snapshot


def test_multiple_or_unbound_fred_values_do_not_override_valid_yahoo():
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
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "5.0800" not in rates
    assert "5.0900" not in rates
    assert "US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG" in snapshot


def test_mislabelled_model_tnx_summary_does_not_override_source_date_order():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        RUN1382_MISLABELLED_SUMMARY,
    ) + "\n" + RUN1382_FRED_YAHOO_CONFLICT
    repaired = production._trading_radar_treasury_provenienz_ergänzen(
        report, "", {"Makro": "Makro_Briefing(2026-12-07).txt"}
    )
    rates = _assert_single_canonical(repaired, "5.02", "Yahoo Finance (^TNX)")
    assert "5.0800" not in rates
    assert "US 10Y Treasury Yield (^TNX)" not in rates


def test_unprovenanced_model_value_is_removed_when_a_valid_yahoo_value_exists():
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
    rates = _assert_single_canonical(enriched, "4.94", "Yahoo Finance (^TNX)")
    assert "5.0040" not in rates
    assert "5.0100" not in rates
    assert "5.01" not in rates

    # The canonical result is stable across repeated enrichment and a new live
    # snapshot. The snapshot's duplicate Yahoo close is collapsed into the
    # same single published value.
    repeated = production._trading_radar_treasury_provenienz_ergänzen(
        enriched, macro, {"Makro": "Makro_Briefing(2026-12-10).txt"}
    )
    assert repeated == enriched


def test_duplicate_fred_narrative_reference_does_not_create_a_second_report_value():
    replacement = (
        "Zinsen/Renditen: US 10Y Treasury Yield (DGS10): 5.0100% "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage)."
    )
    report = _replace_rates_line(report_fixture(ohlcv_warning=False), replacement)
    duplicate_note = (
        "Der Gesamtmarkt notiert mit US 10Y Treasury Yield (DGS10) bei 5.0100 % "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-08T14:19:58+00:00; Datenstichtag: 2026-12-04; "
        "Einheit: %; Verzögerung: 4 Kalendertage) "
        "(Datenstand 2026-12-04; Quelle: FRED US 10Y Treasury Yield (DGS10)) notiert."
    )
    report = report.replace("\n2. Thesen-Update", "\n" + duplicate_note + "\n2. Thesen-Update", 1)
    repaired = production._trading_radar_treasury_provenienz_ergänzen(report)
    rates = _assert_single_canonical(repaired, "5.01", "FRED DGS10")
    assert "5.0100 %" not in next(
        line for line in repaired.splitlines() if line.startswith("Der Gesamtmarkt")
    )


def test_conflicting_narrative_date_does_not_become_a_second_observation():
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
    report = report.replace("\n2. Thesen-Update", "\n" + mismatched_note + "\n2. Thesen-Update", 1)
    repaired = production._trading_radar_treasury_provenienz_ergänzen(report)
    rates = _assert_single_canonical(repaired, "5.01", "FRED DGS10")
    assert "Datenstand 2026-12-03; Quelle: FRED US 10Y Treasury Yield (DGS10)" in repaired
    assert "5.0100 %" not in next(
        line for line in repaired.splitlines() if line.startswith("Der Gesamtmarkt")
    )



def test_fred_values_before_or_after_unrelated_metric_labels_are_not_bound_to_us10y():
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
        rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
        if unrelated_value.startswith("CPI"):
            assert "CPI 3.10%" in snapshot
        else:
            assert "Fed Funds Effective Rate 3.8900%" in snapshot


def test_fred_values_after_slash_or_intervening_metric_do_not_inherit_us10y_label():
    unrelated_rows = (
        "Zinsen/Renditen: CPI 3.10% / 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: CPI 3.10%; 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: CPI 3.10% | 5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury: 5.02% / CPI 3.10% / "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
        "Zinsen/Renditen: US 10Y Treasury: 5.02%; CPI 3.10%; "
        "5.0800% (FRED DGS10, Datenstand 2026-12-03).",
    )
    for rates_line in unrelated_rows:
        report = _replace_rates_line(report_fixture(ohlcv_warning=False), rates_line)
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
        assert "5.0800" not in rates
        assert "CPI 3.10%" in snapshot


def test_explicit_fred_identity_colon_value_without_full_provenance_does_not_override_yahoo():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US 10Y Treasury Yield: 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T17:11:18+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10: 5.0800%.",
    )
    snapshot, findings = _append_snapshot(report)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates


def test_multiple_unbound_fred_dgs10_identities_do_not_displace_yahoo_fallback():
    ambiguous_rows = (
        "Zinsen/Renditen: FRED DGS10: 5.0800% (Datenstand 2026-12-03); "
        "CPI 3.10% / 5.0900% (FRED DGS10, Datenstand 2026-12-02).",
        "Zinsen/Renditen: FRED DGS10: 5.0800%; CPI 3.10%; "
        "FRED DGS10 ohne eindeutig gebundenen Wert.",
        "Zinsen/Renditen: 5.0800% (FRED DGS10; Zweitverweis FRED DGS10; "
        "Datenstand 2026-12-03).",
    )
    for rates_line in ambiguous_rows:
        report = _replace_rates_line(report_fixture(ohlcv_warning=False), rates_line)
        snapshot, findings = _append_snapshot(report)
        assert findings == []
        rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
        assert "5.0800" not in rates
        assert "5.0900" not in rates


def test_explicit_nominal_fred_identity_is_source_bound_but_older_than_yahoo():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "FRED DGS10 (US10Y_NOMINAL): 5.0800 % (Datenstand 2026-12-03).",
    )
    macro = _fred_macro_text().replace(
        "Datenstand=2026-12-03", "Datenstand=2026-12-03"
    )
    snapshot, findings = _append_snapshot(report, macro)
    assert findings == []
    rates = _assert_single_canonical(snapshot, "5.02", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates


def test_same_source_same_date_materially_different_four_decimal_values_remain_blocked():
    report = _replace_rates_line(
        report_fixture(ohlcv_warning=False),
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.0200% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:40:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US-10J-Rendite (^TNX): 5.0240% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-07T06:41:28+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    unresolved = production._trading_radar_treasury_provenienz_ergänzen(report)
    rates = next(line for line in unresolved.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "5.0200%" in rates and "5.0240%" in rates
    assert any(item.startswith("M-07:") for item in validate_report(unresolved))
