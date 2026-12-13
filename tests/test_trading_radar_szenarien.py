"""Legacy-only regression tests for the retained, inactive scenario module.

These tests do not define the current production report contract.
"""

from trading_radar_report_gate import validate_scenario_condition_consistency
from trading_radar_szenarien import trading_radar_szenarien_ergänzen


def _report(*, include_horizon=False, xle_3m="-3.55", include_breadth=True, include_cutoff=True, breadth_value="3/11"):
    horizon = "Zeithorizont: 1 bis 3 Monate\n" if include_horizon else ""
    breadth = f"Quantitative Marktbreite: {breadth_value}\n" if include_breadth else ""
    cutoff = "Datenstichtag: 2026-11-20\n" if include_cutoff else ""
    return (
        "1. Trading-Radar\n"
        "Marktregime: Restriktives Zinsregime mit selektiver Sektorrotation.\n"
        + breadth
        + "Volatilität VIX: 35.89\n"
        + horizon
        + "Basisszenario: NICHT ABLEITBAR – Datenlücke: Zeithorizont.\n\n"
        "2. Thesen-Update\n\n"
        "3. Ereignisradar\n\n"
        "4. Assetklassenvergleich\n"
        + cutoff
        + "Gesundheit-ETF (XLV) 1M +0.50%; 3M +1.84%\n"
        + f"Energie-ETF (XLE) 1M +0.20%; 3M {xle_3m}%\n"
        "5. Technische Kandidaten\n"
    )


def test_missing_horizon_does_not_suppress_measurable_scenario_conditions():
    result = trading_radar_szenarien_ergänzen(_report())
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert "Zeithorizont: nicht festgelegt" in result
    assert "Basisszenario: Restriktives Zinsregime" in result
    assert "Status: NICHT ERFÜLLT" in result
    assert "Status: TRIGGER AUSGELÖST" in result


def test_generated_statuses_match_the_current_measurements():
    result = trading_radar_szenarien_ergänzen(_report())
    baseline = result.split("Basisszenario:", 1)[1].split("Positives Alternativszenario:", 1)[0]
    positive = result.split("Positives Alternativszenario:", 1)[1].split("Negatives Alternativszenario:", 1)[0]
    negative = result.split("Negatives Alternativszenario:", 1)[1].split("2. Thesen-Update", 1)[0]

    assert "Status: NICHT ERFÜLLT" in baseline
    assert "Status: NICHT ERFÜLLT" in positive
    assert "Status: TRIGGER AUSGELÖST" in negative
    assert not validate_scenario_condition_consistency(result)


def test_missing_sector_measurement_is_named_and_not_claimed_as_fulfilled():
    result = trading_radar_szenarien_ergänzen(_report(xle_3m="NICHT VERFÜGBAR", breadth_value="9/11"))
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert "Status: NICHT ABLEITBAR" in result
    assert "Datenlücke: XLE 3M-Relative-Stärke fehlt" in result



def test_missing_market_breadth_generates_three_complete_not_ableitbar_scenarios():
    result = trading_radar_szenarien_ergänzen(_report(include_breadth=False))
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert result.count("Eintrittsbedingung:") == 3
    assert result.count("Status: NICHT ERFÜLLT") == 2
    assert result.count("Status: TRIGGER AUSGELÖST") == 1
    assert result.count("Datenlücke: Marktbreite fehlt") == 3
    assert "Marktbreite muss messbar vorliegen" in result


def test_missing_common_cutoff_marks_all_scenarios_not_ableitbar():
    result = trading_radar_szenarien_ergänzen(_report(include_cutoff=False))
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert result.count("Eintrittsbedingung:") == 3
    assert result.count("Status: NICHT ABLEITBAR") == 3
    assert result.count("Datenlücke: gemeinsamer Datenstichtag fehlt") == 3
    assert "Gemeinsamer Datenstichtag: nicht vorhanden" in result
    assert "0,00%" not in result


def test_missing_breadth_and_cutoff_are_both_named_without_inventing_values():
    result = trading_radar_szenarien_ergänzen(
        _report(include_breadth=False, include_cutoff=False)
    )
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert result.count("Status: NICHT ABLEITBAR") == 3
    assert result.count("Datenlücke: Marktbreite, gemeinsamer Datenstichtag fehlt") == 3
    assert "Marktbreite mindestens 0/1" not in result


def test_invalid_calendar_cutoff_is_not_accepted_as_common_data_date():
    report = _report().replace("2026-11-20", "2026-02-30")
    result = trading_radar_szenarien_ergänzen(report)
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert result.count("Status: NICHT ABLEITBAR") == 3
    assert result.count("Datenlücke: gemeinsamer Datenstichtag fehlt") == 3



def test_missing_breadth_with_positive_sectors_keeps_statuses_not_ableitbar():
    result = trading_radar_szenarien_ergänzen(
        _report(include_breadth=False, xle_3m="+2.10")
    )
    errors = validate_scenario_condition_consistency(result)

    assert not errors, errors
    assert result.count("Status: NICHT ABLEITBAR") == 2
    assert result.count("Status: NICHT ERFÜLLT") == 1
    assert result.count("Datenlücke: Marktbreite fehlt") == 3


def test_missing_sector_measurement_does_not_emit_numeric_zero_threshold():
    result = trading_radar_szenarien_ergänzen(
        _report(xle_3m="NICHT VERFÜGBAR")
    )

    assert "0,00%" not in result
    assert "0.00%" not in result
    assert "weisen positive 3M-Relative-Stärke auf" in result
    assert "weist keine positive 3M-Relative-Stärke auf" in result


def test_numeric_zero_threshold_is_only_rendered_when_both_sector_metrics_are_measured():
    result = trading_radar_szenarien_ergänzen(_report())

    assert "0,00%" in result
    assert "fällt auf 0,00% oder darunter" in result



def test_no_numeric_threshold_or_placeholder_when_all_scenario_indicators_are_missing():
    report = (
        "1. Trading-Radar\n"
        "Zeithorizont: 4 bis 12 Wochen\n"
        "Basisszenario: Fortsetzung der Seitwärtsbewegung\n"
        "\n4. Assetklassenvergleich\n"
        "\n2. Thesen-Update\n"
    )
    result = trading_radar_szenarien_ergänzen(report)

    assert result.count("NICHT ABLEITBAR – Datenlücke:") == 3
    assert "0,00%" not in result
    assert "0.00%" not in result
    assert "NICHT VERFÜGBAR" not in result
    assert "200-Tage-Linie" not in result
    assert result.count("Eintrittsbedingung:") == 3
    assert result.count("Status: NICHT ABLEITBAR") == 3


def test_stale_executive_breadth_bullet_is_reconciled_to_live_snapshot():
    from trading_radar_report_gate import validate_executive_market_metric_consistency

    report = (
        "1. Trading-Radar\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n"
        "Indizes/Marktbreite: ISM Manufacturing PMI 55.4\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update\n"
        "3. Ereignisradar\n"
        "4. Assetklassenvergleich\n"
        "Datenstichtag: 2026-11-20\n"
        "Gesundheit-ETF (XLV) 1M +0.50%; 3M +1.84%\n"
        "Energie-ETF (XLE) 1M +0.20%; 3M -3.55%\n"
        "5. Technische Kandidaten\n"
    )
    result = trading_radar_szenarien_ergänzen(report)

    assert "Quantitative Marktbreite (SMA50) 7/11" not in result
    assert result.count("Quantitative Marktbreite") >= 1
    assert "Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-11-20): 9/11" in result
    assert not validate_executive_market_metric_consistency(result)


def test_legacy_baseline_status_before_entry_condition_is_removed():
    report = _report().replace(
        "Basisszenario: NICHT ABLEITBAR – Datenlücke: Zeithorizont.",
        "Basisszenario: Anhaltend robuste Energiepreise stützen Infrastruktur. "
        "Status: ERFÜLLT. Eintrittsbedingung: Marktbreite mindestens 7/11 und "
        "XLV sowie XLE positiv. Status: NICHT ERFÜLLT. "
        "Bestätigungstrigger: Marktbreite mindestens 7/11.",
    )
    result = trading_radar_szenarien_ergänzen(report)
    baseline = result.split("Basisszenario:", 1)[1].split(
        "Positives Alternativszenario:", 1
    )[0]

    assert baseline.count("Status:") == 1
    assert "Anhaltend robuste Energiepreise stützen Infrastruktur" in baseline
    assert "Status: NICHT ERFÜLLT" in baseline
    assert not validate_scenario_condition_consistency(result)


def test_current_breadth_bullet_normalization_preserves_historical_and_threshold_values():
    report = (
        "1. Trading-Radar\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n"
        "Vorher: Quantitative Marktbreite (SMA50) 6/11 → Nachher: 9/11\n"
        "Strategische Schwelle: Quantitative Marktbreite (SMA50) 7/11\n"
        "Indizes/Marktbreite: ISM Manufacturing PMI 55.4\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update\n"
        "3. Ereignisradar\n"
        "4. Assetklassenvergleich\n"
        "Datenstichtag: 2026-11-20\n"
        "Gesundheit-ETF (XLV) 1M +0.50%; 3M +1.84%\n"
        "Energie-ETF (XLE) 1M +0.20%; 3M -3.55%\n"
        "5. Technische Kandidaten\n"
    )
    result = trading_radar_szenarien_ergänzen(report)
    section1 = result.split("2. Thesen-Update", 1)[0]

    assert "- Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-11-20): 9/11" in section1
    assert "Vorher: Quantitative Marktbreite (SMA50) 6/11 → Nachher: 9/11" in section1
    assert "Strategische Schwelle: Quantitative Marktbreite (SMA50) 7/11" in section1


def test_bold_markdown_baseline_status_is_removed_before_deterministic_status():
    report = _report().replace(
        "Basisszenario: NICHT ABLEITBAR – Datenlücke: Zeithorizont.",
        "Basisszenario: Robuste Nachfrage stützt die Sektoren. "
        "**Status:** **ERFÜLLT**. Eintrittsbedingung: Marktbreite mindestens 7/11.",
    )
    result = trading_radar_szenarien_ergänzen(report)
    baseline = result.split("Basisszenario:", 1)[1].split(
        "Positives Alternativszenario:", 1
    )[0]

    assert baseline.count("Status:") == 1
    assert "**Status:**" not in baseline
    assert "**ERFÜLLT**" not in baseline
    assert "Status: NICHT ERFÜLLT" in baseline
    assert not validate_scenario_condition_consistency(result)


def test_bold_current_breadth_bullet_is_reconciled_to_live_snapshot():
    report = (
        "1. Trading-Radar\n"
        "- **Quantitative Marktbreite** (SMA50) 7/11\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update\n"
        "3. Ereignisradar\n"
        "4. Assetklassenvergleich\n"
        "Datenstichtag: 2026-11-20\n"
        "Gesundheit-ETF (XLV) 1M +0.50%; 3M +1.84%\n"
        "Energie-ETF (XLE) 1M +0.20%; 3M -3.55%\n"
        "5. Technische Kandidaten\n"
    )
    result = trading_radar_szenarien_ergänzen(report)
    section1 = result.split("2. Thesen-Update", 1)[0]

    assert "- **Quantitative Marktbreite** (SMA50) 7/11" not in section1
    assert "- Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-11-20): 9/11" in section1



def test_legacy_gemini_scenario_definition_is_removed_and_live_indicators_win():
    from trading_radar_report_gate import validate_executive_market_metric_consistency

    report = """1. Trading-Radar
Marktregime: Restriktiv-stabiles Marktumfeld.
Volatilität VIX: 18.46
ENTFALLEN AUS DER DELTA-LISTE:
- Quantitative Marktbreite (SMA50) 7/11
Indizes/Marktbreite: ISM Manufacturing PMI 55.4
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Marktbreite Sektor-ETFs: SMA20: 9/11 von 11 ETFs; SMA50: 9/11 von 11 ETFs; SMA100: 8/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Szenarien-Definition:
  - Eintrittsbedingung: Marktbreite >= 7/11 UND Gesundheit-ETF (XLV) 3M-Relative-Stärke > 0.00% UND Energie-ETF (XLE) 3M-Relative-Stärke > 0.00%
  - Aktuelle Indikatoren: Marktbreite 7/11, Gesundheit-ETF (XLV) 3M +5.75 %, Energie-ETF (XLE) 3M -2.19 %
  - Status: NICHT ERFÜLLT
- Positives Alternativszenario:
  - Eintrittsbedingung: Marktbreite >= 7/11
- Negatives Alternativszenario:
  - Eintrittsbedingung: Marktbreite < 7/11
GESAMTMARKT / MARKTREGIME
Restriktives, substanzorientiertes Marktumfeld.
2. Thesen-Update
These.
3. Ereignisradar
Keine relevanten Ereignisse.
4. Assetklassenvergleich
Datenstichtag: 2026-12-03
Gesundheit-ETF (XLV) 1M +0.50%; 3M +5.75%
Energie-ETF (XLE) 1M +0.20%; 3M -2.19%
5. Technische Kandidaten
Keine.
"""
    result = trading_radar_szenarien_ergänzen(report)
    section1 = result.split("2. Thesen-Update", 1)[0]

    assert "Szenarien-Definition:" not in section1
    assert "Aktuelle Indikatoren: Marktbreite 7/11" not in section1
    assert section1.count("Basisszenario:") == 1
    assert section1.count("Positives Alternativszenario:") == 1
    assert section1.count("Negatives Alternativszenario:") == 1
    assert "Eintrittsbedingung: Marktbreite mindestens 7/11" in section1
    assert "Indikatoren: Marktbreite 9/11" in section1
    assert not validate_scenario_condition_consistency(result)
    assert not validate_executive_market_metric_consistency(result)



def test_malformed_live_snapshot_does_not_fall_back_to_stale_executive_breadth():
    report = _report(breadth_value="7/11").replace(
        "2. Thesen-Update",
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "SMA50: 9/11 von 10 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update",
    )
    result = trading_radar_szenarien_ergänzen(report)

    assert "Marktbreite muss messbar vorliegen" in result
    assert "Datenlücke: Marktbreite fehlt" in result
    assert "Marktbreite mindestens 7/11" not in result


def test_non_eleven_market_breadth_cannot_change_fixed_strategy_denominator():
    result = trading_radar_szenarien_ergänzen(
        _report(breadth_value="9/12")
    )

    assert "Marktbreite muss messbar vorliegen" in result
    assert "Datenlücke: Marktbreite fehlt" in result
    assert "Marktbreite mindestens 7/11" not in result


def test_legacy_definition_without_following_boundary_is_removed_from_section_end():
    report = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Szenarien-Definition:
  - Eintrittsbedingung: Marktbreite >= 7/11 UND (Gesundheit-ETF (XLV) 3M-Relative-Stärke > 0.00% ODER Energie-ETF (XLE) 3M-Relative-Stärke > 0.00%)
  - Aktuelle Indikatoren: Marktbreite 7/11, Gesundheit-ETF (XLV) 3M +8.54 %, Energie-ETF (XLE) 3M -1.21 %
  - Status: NICHT ERFÜLLT
2. Thesen-Update
These.
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Gemeinsamer Datenstichtag: 2026-12-04
Gesundheit-ETF (XLV) 1M -2.26%; 3M +8.54%
Energie-ETF (XLE) 1M -0.96%; 3M -1.21%
5. Technische Kandidaten
Keine.
"""
    result = trading_radar_szenarien_ergänzen(report)
    section1 = result.split("2. Thesen-Update", 1)[0]

    assert "Szenarien-Definition:" not in section1
    assert "Aktuelle Indikatoren: Marktbreite 7/11" not in section1
    assert section1.count("Basisszenario:") == 1
    assert section1.count("Positives Alternativszenario:") == 1
    assert section1.count("Negatives Alternativszenario:") == 1
    assert "Eintrittsbedingung: Marktbreite mindestens 7/11 und Gesundheit-ETF (XLV) sowie Energie-ETF (XLE)" in section1
    assert "Indikatoren: Marktbreite 9/11" in section1
    assert "Status: NICHT ERFÜLLT" in section1
    assert "Status: TRIGGER AUSGELÖST" in section1
    assert not validate_scenario_condition_consistency(result)


def test_scenario_enrichment_is_idempotent_after_legacy_cleanup():
    report = _report(breadth_value="9/11", xle_3m="-1.21")
    first = trading_radar_szenarien_ergänzen(report)
    second = trading_radar_szenarien_ergänzen(first)

    assert second == first


def test_report_gate_rejects_legacy_scenario_definition_even_if_canonical_blocks_exist():
    report = trading_radar_szenarien_ergänzen(_report(breadth_value="9/11"))
    report = report.replace(
        "2. Thesen-Update",
        "Szenarien-Definition:\n  - Eintrittsbedingung: Marktbreite >= 7/11 ODER Gesundheit-ETF (XLV) 3M-Relative-Stärke > 0.00%\n\n2. Thesen-Update",
        1,
    )
    errors = validate_scenario_condition_consistency(report)

    assert any("Legacy-Block 'Szenarien-Definition'" in item for item in errors), errors



def test_legacy_definition_without_boundary_preserves_following_executive_fields():
    report = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Szenarien-Definition:
  - Eintrittsbedingung: Marktbreite >= 7/11 UND XLV > 0 UND XLE > 0
  - Aktuelle Indikatoren: Marktbreite 7/11
  - Status: NICHT ERFÜLLT

Marktregime: Risk-on mit Einschränkungen
Volatilität VIX: 21.67
2. Thesen-Update
These.
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Gemeinsamer Datenstichtag: 2026-12-04
Gesundheit-ETF (XLV) 1M -2.26%; 3M +8.54%
Energie-ETF (XLE) 1M -0.96%; 3M -1.21%
5. Technische Kandidaten
Keine.
"""
    result = trading_radar_szenarien_ergänzen(report)
    section1 = result.split("2. Thesen-Update", 1)[0]

    assert "Szenarien-Definition:" not in section1
    assert "Marktregime: Risk-on mit Einschränkungen" in section1
    assert "Volatilität VIX: 21.67" in section1
    assert "Indikatoren: Marktbreite 9/11" in section1



def test_predecessor_delta_market_breadth_is_preserved_while_current_metric_is_reconciled():
    report = _report(include_breadth=False, breadth_value="9/11").replace(
        "2. Thesen-Update",
        "ENTFALLEN AUS DER DELTA-LISTE:\\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n\n"
        "Stärkste Belege: vorheriger Messwert 7/11 ist historisch.\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update",
        1,
    )
    result = trading_radar_szenarien_ergänzen(report)
    delta = result.split("ENTFALLEN AUS DER DELTA-LISTE:", 1)[1].split(
        "Stärkste Belege:", 1
    )[0]
    current = result.split("Stärkste Belege:", 1)[1].split(
        "2. Thesen-Update", 1
    )[0]

    assert "- Quantitative Marktbreite (SMA50) 7/11" in delta
    assert "- Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-11-20): 9/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt" in current



def test_delta_archive_without_end_marker_is_not_rewritten_by_live_snapshot():
    report = _report(include_breadth=False, breadth_value="9/11").replace(
        "2. Thesen-Update",
        "ENTFALLEN AUS DER DELTA-LISTE:\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n\n"
        "- Quantitative Marktbreite (SMA50) 7/11\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update",
        1,
    )
    result = trading_radar_szenarien_ergänzen(report)

    assert result.count("- Quantitative Marktbreite (SMA50) 7/11") == 2
    assert "Indikatoren: Marktbreite 9/11" in result
