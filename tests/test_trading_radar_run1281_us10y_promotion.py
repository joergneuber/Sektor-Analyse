"""Regression tests for the single canonical, source-stamped US-10Y report value."""
import json
from pathlib import Path

from tests.test_m07_production_parser_boundary import production
from tests.test_trading_radar_report_gate import report_fixture
from trading_radar_report_gate import _us10y_observation_records, validate_report


LIVE_TNX = (
    "- US-10J-Rendite (^TNX): 4.89% "
    "(Quelle: Yahoo Finance (^TNX); "
    "Abrufzeit: 2026-11-05T10:45:00+00:00; "
    "Datenstichtag: 2026-11-04T00:00:00+00:00; "
    "Einheit: %; Verzögerung: Tages-Schlusskurs) "
    "| Quelldatei: Makro_Briefing(2026-11-05).txt"
)


def _run1281_report():
    report = report_fixture(ohlcv_warning=False)
    report = report.replace(
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | Einheit: % | Verzögerung: 1 Börsentag.",
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
    )
    marker = "\n\n2. Thesen-Update"
    live_block = (
        "\n\n**Live-Marktbelege (Yahoo Finance; Schlusskurse, keine Prognose):**\n"
        "- Datenstand UTC: 2026-11-05T10:45:00+00:00\n"
        + LIVE_TNX
        + "\n"
    )
    assert marker in report
    return report.replace(marker, live_block + marker, 1)


def _macro_line(
    *,
    value="4.9800",
    observed="2026-10-29",
    retrieved="2026-10-30T14:30:00+00:00",
    series_id="DGS10",
    instrument="US10Y_NOMINAL",
):
    return (
        f"US 10Y Treasury: {value} | Datenstand={observed} | "
        "STATUS=REAL_CACHED | "
        "SOURCE=FRED DGS10 (https://api.stlouisfed.org/fred/series/observations?series_id=DGS10) | "
        f"SERIES_ID={series_id} | INSTRUMENT={instrument} | "
        f"RETRIEVED_AT={retrieved} | DELAY_DAYS=7 | UNIT=%"
    )


def _normalize(report, macro_text):
    return production._trading_radar_treasury_provenienz_ergänzen(
        report,
        macro_text,
        {"Makro": "Makro_Briefing(2026-11-05).txt"},
    )


def _assert_one(report, expected_value, expected_source):
    rates_line = next(
        line for line in report.splitlines()
        if line.startswith("Zinsen/Renditen:")
    )
    records = _us10y_observation_records(rates_line)
    assert [str(value) for value, _ in records] == [str(expected_value)], rates_line
    assert expected_source in rates_line, rates_line
    errors = validate_report(report)
    assert not [item for item in errors if item.startswith("M-07:")], errors
    assert "QUELLENKONFLIKT: OFFEN" not in report
    assert "ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN" not in report
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in report
    return rates_line


def test_live_tnx_appendix_is_promoted_and_fred_is_not_published_as_a_second_value():
    normalized = _normalize(_run1281_report(), _macro_line())
    rates_line = _assert_one(normalized, "4.89", "Yahoo Finance (^TNX)")
    assert "Datenstichtag: 2026-11-04" in rates_line
    assert "4.98%" not in rates_line
    assert "FRED DGS10" not in rates_line
    assert not any(line.startswith("- US-10J-Rendite") for line in normalized.splitlines())


def test_missing_fred_retrieval_time_does_not_displace_valid_yahoo_canonical_value():
    macro = _macro_line().replace(
        "RETRIEVED_AT=2026-10-30T14:30:00+00:00",
        "RETRIEVED_AT=NICHT VERFÜGBAR",
    )
    normalized = _normalize(_run1281_report(), macro)
    rates_line = _assert_one(normalized, "4.89", "Yahoo Finance (^TNX)")
    assert "FRED DGS10" not in rates_line
    assert "Makro-Cache DGS10" not in normalized


def test_mismatching_model_treasury_value_is_removed_not_given_fred_provenance():
    macro = _macro_line(value="4.9700")
    normalized = _normalize(_run1281_report(), macro)
    rates_line = _assert_one(normalized, "4.89", "Yahoo Finance (^TNX)")
    assert "4.98%" not in rates_line
    assert "4.97%" not in rates_line
    assert "Nicht zugeordneter Makro-Textwert" not in normalized


def test_newer_complete_fred_observation_becomes_the_single_canonical_value():
    macro = _macro_line(
        value="5.0100",
        observed="2026-11-05",
        retrieved="2026-11-05T11:14:59+00:00",
    )
    report = _run1281_report().replace(
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, "
        "US 10Y Treasury bei 5.0100% (Quelle: FRED DGS10; Datenstichtag: 2026-11-05), "
        "10Y TIPS 2,63% (Realzins).",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "5.01", "FRED DGS10")
    assert "Datenstichtag: 2026-11-05" in rates_line
    assert "Yahoo Finance (^TNX)" not in rates_line
    assert not any(line.startswith("- US-10J-Rendite") for line in normalized.splitlines())


def test_foreign_ten_year_yield_does_not_replace_the_nominal_us10y_source():
    report = _run1281_report().replace(
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
        "Zinsen/Renditen: Deutsche Bundesanleihe 10 Jahre 2,80%.",
    )
    normalized = _normalize(report, _macro_line())
    rates_line = _assert_one(normalized, "4.89", "Yahoo Finance (^TNX)")
    assert "Deutsche Bundesanleihe 10 Jahre 2,80%" in normalized
    assert "Bundesanleihe" not in rates_line.split("US-10J-Rendite", 1)[0]


def test_treasury_canonicalization_is_idempotent_and_keeps_one_value():
    first = _normalize(_run1281_report(), _macro_line())
    second = _normalize(first, _macro_line())
    assert second == first
    rates_line = _assert_one(second, "4.89", "Yahoo Finance (^TNX)")
    assert rates_line.count("US-10J-Rendite") == 1
    assert second.count("US-10J-Rendite (^TNX): 4.89%") == 1


def test_nominal_dgs10_identity_markers_allow_newer_fred_to_be_canonical():
    macro = _macro_line(
        value="5.0100",
        observed="2026-11-05",
        retrieved="2026-11-05T11:14:59+00:00",
        series_id="DGS10",
        instrument="US10Y_NOMINAL",
    )
    report = _run1281_report().replace(
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, "
        "US 10Y Treasury bei 5.0100% (Quelle: FRED DGS10; Datenstichtag: 2026-11-05), "
        "10Y TIPS 2,63% (Realzins).",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "5.01", "FRED DGS10")
    assert "SERIES_ID" not in rates_line
    assert "INSTRUMENT" not in rates_line
    assert "Abrufzeit: 2026-11-05T11:14:59+00:00" in rates_line


def test_wrong_or_partial_dgs10_identity_does_not_override_valid_yahoo():
    for series_id, instrument in (
        ("DFII10", "US10Y_NOMINAL"),
        ("DGS10", "US10Y_REAL"),
        ("DFII10", "US10Y_REAL"),
    ):
        macro = _macro_line(
            value="5.0100",
            observed="2026-11-05",
            retrieved="2026-11-05T11:14:59+00:00",
            series_id=series_id,
            instrument=instrument,
        )
        normalized = _normalize(_run1281_report(), macro)
        rates_line = _assert_one(normalized, "4.89", "Yahoo Finance (^TNX)")
        assert "FRED DGS10" not in rates_line


def test_newest_observation_wins_when_report_contains_two_complete_sources():
    report = report_fixture(ohlcv_warning=False)
    original_rates = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    mixed_rates = (
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 4.85% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-11-26T05:30:44+00:00; "
        "Datenstichtag: 2026-11-25; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury 4,91 % (Quelle: FRED DGS10; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: 2026-11-24; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR); Realzins 10Y TIPS 2,88 %."
    )
    assert original_rates in report
    report = report.replace(original_rates, mixed_rates, 1)
    macro = _macro_line(
        value="4.9100",
        observed="2026-11-24",
        retrieved="2026-11-26T05:03:40+00:00",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.85", "Yahoo Finance (^TNX)")
    assert "4.91" not in rates_line
    assert "Realzins 10Y TIPS 2,88 %" in normalized


def test_invalid_fred_identity_keeps_yahoo_as_the_only_canonical_value():
    report = report_fixture(ohlcv_warning=False)
    original_rates = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    mixed_rates = (
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 4.85% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-11-26T05:30:44+00:00; "
        "Datenstichtag: 2026-11-25; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "US 10Y Treasury 4,91 % (Quelle: FRED DGS10; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: 2026-11-24; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR); Realzins 10Y TIPS 2,88 %."
    )
    assert original_rates in report
    report = report.replace(original_rates, mixed_rates, 1)
    macro = _macro_line(
        value="4.9100",
        observed="2026-11-24",
        retrieved="2026-11-26T05:03:40+00:00",
        series_id="DFII10",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.85", "Yahoo Finance (^TNX)")
    assert "4.91" not in rates_line


def test_final_post_compression_recheck_removes_late_unprovenanced_thesis_value():
    report = _normalize(_run1281_report(), _macro_line())
    thesis_payload = {
        "theses": [{
            "thesis_id": "macro-us10y-01",
            "version": 1,
            "status": "BESTÄTIGT",
            "confidence": "mittel",
            "thesis": "Das nominale US-Zinsniveau bleibt erhöht.",
            "horizon": "2-4 Wochen",
            "alternative": "Seitwärtsbewegung",
            "evidence": ["US 10Y Treasury 4.98%"],
            "counter_evidence": [],
            "confirm_triggers": [],
            "invalidate_triggers": [],
            "event_dependencies": [],
            "asset_classes": ["Anleihen"],
            "candidates": [],
        }],
    }
    marker = "3. Ereignisradar"
    report = report.replace(
        marker,
        "```TRADING_RADAR_THESEN_JSON\n"
        + json.dumps(thesis_payload, ensure_ascii=False)
        + "\n```\n"
        + marker,
        1,
    )
    compressed = production._trading_radar_lesefassung_komprimieren(report)
    assert any("Belege: US 10Y Treasury 4.98%" in line for line in compressed.splitlines())
    final_text = _normalize(compressed, _macro_line())
    rates_line = _assert_one(final_text, "4.89", "Yahoo Finance (^TNX)")
    assert "4.98%" not in final_text
    assert "Belege: US 10Y Treasury" not in final_text
    assert "Quelle: Yahoo Finance (^TNX)" in rates_line


def test_treasury_rendite_and_zins_descriptors_are_removed_as_duplicate_mentions():
    report = report_fixture(ohlcv_warning=False)
    original_rates = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    replacement = (
        "Zinsen/Renditen: US 10Y Treasury Rendite bei 4.91% "
        "(Datenstichtag: 2026-11-24; Quelle: FRED DGS10).\n"
        "US 10Y Treasury-Zins stabilisiert sich bei 4.91%."
    )
    assert original_rates in report
    report = report.replace(original_rates, replacement, 1)
    macro = _macro_line(
        value="4.9100",
        observed="2026-11-24",
        retrieved="2026-11-27T11:14:59+00:00",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.91", "FRED DGS10")
    assert "US 10Y Treasury Rendite bei 4.91%" not in normalized
    assert "US 10Y Treasury-Zins stabilisiert sich bei 4.91%" not in normalized
    assert "Abrufzeit: 2026-11-27T11:14:59+00:00" in rates_line


def test_final_recheck_occurs_after_compression_and_before_report_gate():
    source = Path(production.__file__).read_text(encoding="utf-8")
    start = source.index("def speichere_ergebnis(")
    end = source.index("\ndef _gemini_report_metall_status", start)
    body = source[start:end]
    compression = body.index("text = _trading_radar_lesefassung_komprimieren(text)")
    final_recheck = body.index("TRADING_RADAR_US10Y_FINAL_RECHECK=")
    final_gate = body.index("report_gate_input = text.rstrip()")
    assert compression < final_recheck < final_gate


def test_plural_treasury_renditen_wording_is_removed_after_fred_canonicalization():
    report = report_fixture(ohlcv_warning=False)
    report = report.replace(
        "3. Ereignisradar",
        "stabile US 10Y Treasury Renditen von 4.91%.\n3. Ereignisradar",
        1,
    )
    macro = _macro_line(
        value="4.9100",
        observed="2026-11-24",
        retrieved="2026-11-27T11:14:59+00:00",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.91", "FRED DGS10")
    assert "stabile US 10Y Treasury Renditen von 4.91%" not in normalized
    assert "Abrufzeit: 2026-11-27T11:14:59+00:00" in rates_line


def test_live_snapshot_wins_over_conflicting_same_date_yahoo_narrative_echo():
    report = _run1281_report().replace(
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 4.93% "
        "(Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-12-13T13:36:58+00:00; "
        "Datenstichtag: 2026-12-11; Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    report = report.replace(
        "1. Trading-Radar\n",
        "1. Trading-Radar\n2. [UNVERÄNDERT] US10Y_NOMINAL 4.93 %\n",
        1,
    )
    marker = "\n\n2. Thesen-Update"
    live_snapshot = (
        "\n\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): 4.88% "
        "(Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-12-13T13:50:09+00:00; "
        "Datenstichtag: 2026-12-11; Einheit: %; Verzögerung: Tages-Schlusskurs)\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
    )
    assert marker in report
    report = report.replace(marker, live_snapshot + marker, 1)

    macro = _macro_line(
        value="4.9300", observed="2026-12-10",
        retrieved="2026-12-13T13:29:43+00:00",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.88", "Yahoo Finance (^TNX)")

    assert "Datenstichtag: 2026-12-11" in rates_line
    assert "4.93%" not in rates_line
    assert "4.93%" not in normalized
    assert "4.98%" not in rates_line
    assert "FRED DGS10" not in rates_line
    assert "US10Y_NOMINAL: siehe quellengebundene Einzelbeobachtung" in normalized



def test_live_snapshot_rejects_later_dated_non_snapshot_yahoo_narrative_echo():
    report = _run1281_report().replace(
        "Zinsen/Renditen: Fed Funds Effective Rate 3,88%, 10Y Treasury 4,98%, "
        "10Y TIPS 2,63% (Realzins).",
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.01% "
        "(Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-12-13T14:05:00+00:00; "
        "Datenstichtag: 2026-12-12; Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    marker = "\n\n2. Thesen-Update"
    live_snapshot = (
        "\n\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): 4.88% "
        "(Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-12-13T13:50:09+00:00; "
        "Datenstichtag: 2026-12-11; Einheit: %; Verzögerung: Tages-Schlusskurs)\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
    )
    assert marker in report
    report = report.replace(marker, live_snapshot + marker, 1)

    macro = _macro_line(
        value="4.9300", observed="2026-12-10",
        retrieved="2026-12-13T13:29:43+00:00",
    )
    normalized = _normalize(report, macro)
    rates_line = _assert_one(normalized, "4.88", "Yahoo Finance (^TNX)")

    assert "Datenstichtag: 2026-12-11" in rates_line
    assert "5.01%" not in normalized
    assert "4.93%" not in normalized
