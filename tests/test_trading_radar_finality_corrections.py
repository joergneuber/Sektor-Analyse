from datetime import date
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import Trading_Radar_Alleinauswertung as radar
from trading_radar_market_first import (
    _fomc_event_kind_from_record,
    _fomc_calendar_date_match,
    _is_trusted_event_evidence,
    _verify_fomc_official_source,
    normalize_event_section,
)


def report(delta_lines, *, markdown=False, delta_heading="Wichtigste Veränderungen seit dem letzten Bericht:"):
    prefix = "### " if markdown else ""
    bullets = "\n".join(delta_lines)
    return f"""{prefix}1. Trading-Radar

{prefix}EXECUTIVE ENTSCHEIDUNG
Haupthese: Beispielhafte Markteinschätzung.
Zeithorizont: Mittel- bis langfristig
Konfidenz: mittel
{delta_heading}
{bullets}
Stärkste Belege: ISM Manufacturing PMI.

{prefix}2. Thesen-Update
These: Beispiel.

{prefix}3. Ereignisradar
Keine relevanten Ereignisse.

{prefix}4. Assetklassenvergleich
Beispiel.

{prefix}5. Technische Kandidaten
Keine Kandidaten.

{prefix}6. Portfolio & Risiko
Beispiel.

{prefix}7. MSCI-Vergleich
Beispiel.

{prefix}8. Daten-/Prüfanhang
Beispiel.
"""


def with_verified_status(text):
    return text.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
        1,
    )


def test_status_helper_repairs_missing_delta_heading_before_existing_status():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    current = report(["1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n",
        "Vorberichtvergleich: VERIFIZIERT\n",
        1,
    )

    repaired = radar._trading_radar_vorbericht_status_ergänzen(current, "VERIFIZIERT")

    assert "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT" in repaired
    assert radar._trading_radar_vorbericht_text_gueltig(repaired)
    assert radar._extrahiere_trading_radar_delta_aussagen(repaired) == [
        "[UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."
    ]
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, previous) == []


def test_status_helper_uses_actual_predecessor_state_not_model_status():
    current = report([]).replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n",
        "Vorberichtvergleich: VERIFIZIERT\n",
        1,
    )
    repaired = radar._trading_radar_vorbericht_status_ergänzen(
        current, "NICHT VERIFIZIERBAR"
    )
    assert "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR" in repaired
    assert "Vorberichtvergleich: VERIFIZIERT" not in repaired
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, None) == []


def test_status_helper_inserts_heading_and_status_when_both_are_missing():
    current = report([]).replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n", "", 1
    )
    repaired = radar._trading_radar_vorbericht_status_ergänzen(
        current, "NICHT VERIFIZIERBAR"
    )
    assert "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR" in repaired
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, None) == []


def test_status_helper_preserves_legacy_fallback_without_executive_label():
    current = """1. Trading-Radar
Das Marktregime und das Marktbild bleiben selektiv.

2. Thesen-Update
These: Beispiel.
"""
    repaired = radar._trading_radar_vorbericht_status_ergänzen(
        current, "NICHT VERIFIZIERBAR"
    )
    assert "1. Trading-Radar\nWichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR" in repaired
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, None) == []


def test_output_gate_rejects_malformed_predecessor_status_line():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    current = with_verified_status(report([
        "1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."
    ]))
    current = current.replace(
        "Vorberichtvergleich: VERIFIZIERT",
        "Vorberichtvergleich: VERIFIZIERT (vom Modell ergänzt)",
        1,
    )

    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("ungültiges oder nicht unterstütztes Format" in error for error in errors)

    bold_bulleted = with_verified_status(report([
        "1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."
    ])).replace(
        "Vorberichtvergleich: VERIFIZIERT",
        "- **Vorberichtvergleich**: VERIFIZIERT (vom Modell ergänzt)",
        1,
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(bold_bulleted, previous)
    assert any("ungültiges oder nicht unterstütztes Format" in error for error in errors)

def test_changed_delta_comparison_uses_after_value_from_evidence_pair():
    previous = report(["1. US10Y_NOMINAL 4.8500 %."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] US10Y_NOMINAL 5.0600 % (Vorher: 4.8500 % → Nachher: 5.0600 %)."
    ]))
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_cpi_index_is_a_supported_metric_for_unchanged_delta_classification():
    previous = report([
        "1. Die Inflation zeigt sich mit einem VPI (CPI) von 337.4760 (+4.08 % YoY) weiterhin persistent."
    ])
    current = with_verified_status(report([
        "1. [UNVERÄNDERT] Inflation persistent (VPI 337.4760, +4.08 % YoY)."
    ]))
    assert radar._trading_radar_hauptkennzahl("VPI (CPI) von 337.4760 (+4.08 % YoY)") == (
        "CPI_INDEX", 337.476
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_us2y_and_tips_are_distinct_supported_delta_metrics():
    assert radar._trading_radar_hauptkennzahl("US 2Y Treasury bei 4.7400 %") == (
        "US2Y_TREASURY", 4.74
    )
    assert radar._trading_radar_hauptkennzahl("Realzins 10Y TIPS bei 2.7800 %") == (
        "US10Y_TIPS_REAL_YIELD", 2.78
    )


def test_changed_delta_list_requires_separate_claims_for_multiple_metrics():
    previous = report(["1. US 2Y Treasury 4.6300 %; Realzins 10Y TIPS 2.7900 %."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] US 2Y Treasury bei 4.7400 % und Realzins 10Y TIPS bei 2.7800 % "
        "(Vorher: 4.6300 % → Nachher: 4.7400 %)."
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("mehrere Kennzahlen" in error for error in errors)


def test_corrected_delta_list_with_split_metrics_and_removed_item_passes():
    removed = (
        "Der VIX und die kurzfristige Marktbreite signalisieren selektive Sektorrotationen "
        "hin zu defensiven und substanzstarken Grundstoffwerten."
    )
    previous = report([
        "1. Der ISM Manufacturing PMI verbleibt mit einem Wert von 55.5 im expansiven Bereich.",
        "2. Die 10-jährige US-Staatsanleihenrendite (US10Y_NOMINAL) notiert bei 4.8500 %.",
        "3. Die Inflation zeigt sich mit einem VPI (CPI) von 337.4760 (+4.08 % YoY) weiterhin persistent.",
        f"4. {removed}",
    ])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Zinsen/Renditen: US 2Y Treasury 4.6300 %; Realzins 10Y TIPS 2.7900 %.",
    )
    current = report([
        "1. [GEÄNDERT] ISM Manufacturing PMI verbleibt im expansiven Bereich 55.4 "
        "(Vorher: 55.5 → Nachher: 55.4).",
        "2. [GEÄNDERT] 10-jährige US-Staatsanleihenrendite (US10Y_NOMINAL) 5.0600 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
        "3. [UNVERÄNDERT] Inflation persistent (VPI 337.4760, +4.08 % YoY).",
        "4. [GEÄNDERT] US 2Y Treasury bei 4.7400 % "
        "(Vorher: 4.6300 % → Nachher: 4.7400 %).",
        "5. [GEÄNDERT] Realzins 10Y TIPS bei 2.7800 % "
        "(Vorher: 2.7900 % → Nachher: 2.7800 %).",
    ])
    current = with_verified_status(current).replace(
        "Stärkste Belege:",
        f"ENTFALLEN AUS DER DELTA-LISTE:\n- {removed}\nStärkste Belege:",
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_fomc_record_identity_uses_event_header_not_descriptive_metric_text():
    press_record = """- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
"""
    decision_record = """- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
Datum: 2026-12-09
Uhrzeit: 14:00
Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
"""
    assert _fomc_event_kind_from_record(press_record) == "PRESS_CONFERENCE"
    assert _fomc_event_kind_from_record(decision_record) == "DECISION"
    assert _fomc_event_kind_from_record(
        press_record + "- Ereignis: FOMC-Zinsentscheid\nEvent-ID: FOMC_DECISION\n"
    ) is None


def test_fomc_record_identity_rejects_unknown_explicit_event_id():
    record = """- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_OTHER
Datum: 2026-12-09
Uhrzeit: 14:30
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
"""
    assert _fomc_event_kind_from_record(record) is None
    empty_id_record = record.replace("Event-ID: FOMC_OTHER", "Event-ID:")
    assert _fomc_event_kind_from_record(empty_id_record) is None
    bold_unknown_id_record = record.replace(
        "Event-ID: FOMC_OTHER", "**Event-ID**: FOMC_OTHER"
    )
    assert _fomc_event_kind_from_record(bold_unknown_id_record) is None

def test_fomc_duplicate_press_record_is_merged_without_promoting_unverified_decision():
    report_text = """Datenstand: 2026-12-03T11:00:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
Datum: 2026-12-09
Uhrzeit: 14:00
Zeitzone: America/New_York
Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar)
Quellenprüfung: NICHT VERIFIZIERT (Quelle nicht live verifiziert)
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar)
Quellenprüfung: NICHT VERIFIZIERT (Quelle nicht live verifiziert)
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
- Quelle: Federal Reserve official calendar (https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar)
- Quellenprüfung: LIVE_VERIFIZIERT — prior text only; not trusted evidence

4. Assetklassenvergleich
"""

    class FedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = """<html><title>December 2026</title><table>
        <tr><td>December 8-9, 2026</td><td>Other event</td><td>1:00 p.m.</td></tr>
        <tr><td>December 9, 2026</td><td>FOMC Press Conference</td><td>2:30 p.m.</td></tr>
        </table></html>"""

    normalized, findings = normalize_event_section(
        report_text,
        fomc_requester=lambda *args, **kwargs: FedResponse(),
        today=date(2026, 12, 3),
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert event_section.count("- Ereignis: FOMC Pressekonferenz") == 1
    assert event_section.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert event_section.count("Quellenprüfung: LIVE_VERIFIZIERT") == 1
    assert event_section.count("Quelle: Federal Reserve official calendar") == 1
    assert "Event-ID: FOMC_DECISION" in event_section
    assert "Quellenprüfung: NICHT VERIFIZIERT" in event_section
    assert "Event-ID: FOMC_PRESS_CONFERENCE" in event_section
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in event_section
    # German/English display labels refer to the same exact official URL;
    # this is not a provenance conflict and must collapse to one canonical line.
    assert event_section.count("Quelle: Federal Reserve official calendar") == 1
    assert "FOMC-Datensatz enthält widersprüchliche Quellenangaben" not in findings
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "FOMC-Ereignis nicht live gegen den offiziellen Fed-Kalender verifiziert" in findings


def test_fomc_duplicate_record_with_conflicting_fields_remains_non_final():
    report_text = """Datenstand: 2026-12-03T11:00:00+00:00
3. Ereignisradar
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Quelle: Federal Reserve official calendar
Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: UTC
Quelle: Alternative source
Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
"""

    class FedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = """<html><title>December 2026</title><table>
        <tr><td>December 9, 2026</td><td>FOMC Press Conference</td><td>2:30 p.m.</td></tr>
        </table></html>"""

    normalized, findings = normalize_event_section(
        report_text,
        fomc_requester=lambda *args, **kwargs: FedResponse(),
        today=date(2026, 12, 3),
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert event_section.count("- Ereignis: FOMC Pressekonferenz") == 1
    assert "Zeitzone: America/New_York" in event_section
    assert "Zeitzone: UTC" in event_section
    assert any("widersprüchliche Werte für Feld 'Zeitzone'" in finding for finding in findings)
    assert any("widersprüchliche Quellenangaben" in finding for finding in findings)


def test_fomc_monthly_calendar_distinguishes_minutes_decision_and_press_conference():
    class MonthlyResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar"
        text = """<html><body><h2>December 2026</h2><h3>FOMC Meetings</h3><table>
        <tr><td>2:00 p.m.</td><td>FOMC Minutes</td><td>Meeting of December 8-9</td><td>30</td></tr>
        <tr><td>2:30 p.m.</td><td>FOMC Press Conference</td><td>9</td></tr>
        <tr><td>2:00 p.m.</td><td>FOMC Meeting</td><td>Two-day meeting, December 8 - 9</td><td>Press Conference</td><td>9</td></tr>
        </table><p>Last Update: June 24, 2025</p></body></html>"""

    def requester(url, **kwargs):
        assert "/newsevents/2026-december.htm" in url
        return MonthlyResponse()

    decision = _verify_fomc_official_source(
        date(2026, 12, 9), requester=requester, event_kind="DECISION"
    )
    press = _verify_fomc_official_source(
        date(2026, 12, 9), requester=requester, event_kind="PRESS_CONFERENCE"
    )
    assert decision.verified and decision.event_id == "FOMC_DECISION"
    assert press.verified and press.event_id == "FOMC_PRESS_CONFERENCE"
    assert decision.event_time == "14:00"
    assert press.event_time == "14:30"


def test_fomc_calendar_date_match_uses_english_month_independent_of_locale():
    class LocaleIndependentDate:
        month = 12
        year = 2026
        day = 9

    event_date = LocaleIndependentDate()
    assert _fomc_calendar_date_match(
        "Two-day meeting, December 8 - 9",
        event_date,
        page_context="December 2026",
    )


def test_fomc_month_calendar_text_fallback_parses_actual_time_title_day_order():
    class MonthlyResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = """<html><body><h2>December 2026</h2><h3>FOMC Meetings</h3>
        <p>Time:</p><p>Release Date(s):</p>
        <p>2:00 p.m.</p><p>FOMC Minutes</p>
        <p>Meeting of December 8 - 9</p><p>30</p>
        <p>2:30 p.m.</p><p>FOMC Press Conference</p><p>9</p>
        <p>2:00 p.m.</p><p>FOMC Meeting</p>
        <p>Two-day meeting, December 8 - 9</p><p>Press Conference</p><p>9</p>
        <h3>Statistical Releases</h3></body></html>"""

    requested = []

    def requester(url, **kwargs):
        requested.append(url)
        return MonthlyResponse()

    evidence = _verify_fomc_official_source(
        date(2026, 12, 9), requester=requester, event_kind="PRESS_CONFERENCE"
    )
    assert evidence.verified
    assert evidence.adapter == "federal_reserve_month_calendar_text_fallback"
    assert evidence.event_id == "FOMC_PRESS_CONFERENCE"
    assert evidence.event_time == "14:30"
    assert evidence.final_url == "https://www.federalreserve.gov/newsevents/2026-december.htm"
    assert len(requested) == 2

    decision = _verify_fomc_official_source(
        date(2026, 12, 9), requester=requester, event_kind="DECISION"
    )
    assert decision.verified
    assert decision.event_id == "FOMC_DECISION"
    assert decision.event_time == "14:00"
    assert _is_trusted_event_evidence(
        evidence, kind="FOMC",
        event_name="- Ereignis: FOMC Pressekonferenz\\nEvent-ID: FOMC_PRESS_CONFERENCE\\nKennzahl: Pressekonferenz",
        event_date="2026-12-09",
    )


def test_fomc_month_calendar_text_fallback_rejects_wrong_day_time_title_or_missing_context():
    cases = [
        # The press-conference release day is wrong, even though the meeting range contains Dec 9.
        ("2:30 p.m.", "FOMC Press Conference", "8", "Two-day meeting, December 8 - 9"),
        # The title is attached to the wrong clock.
        ("2:00 p.m.", "FOMC Press Conference", "9", "Two-day meeting, December 8 - 9"),
        # A meeting/minutes title cannot stand in for the press conference.
        ("2:30 p.m.", "FOMC Minutes", "9", "Meeting of December 8 - 9"),
        # Without a date-bound FOMC Meeting, a bare day number is insufficient.
        ("2:30 p.m.", "FOMC Press Conference", "9", "Two-day meeting"),
    ]
    for clock, title, release_day, meeting_detail in cases:
        class MonthlyResponse:
            status_code = 200
            url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
            text = (
                "<html><body><h2>December 2026</h2><h3>FOMC Meetings</h3>"
                f"<p>{clock}</p><p>{title}</p><p>{release_day}</p>"
                f"<p>2:00 p.m.</p><p>FOMC Meeting</p><p>{meeting_detail}</p>"
                "<h3>Statistical Releases</h3></body></html>"
            )

        evidence = _verify_fomc_official_source(
            date(2026, 12, 9), requester=lambda *args, **kwargs: MonthlyResponse(),
            event_kind="PRESS_CONFERENCE",
        )
        assert not evidence.verified, (clock, title, release_day, meeting_detail)



def test_output_gate_accepts_grounded_non_primary_metric_change():
    previous = report(["1. VIX bei 23.81."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] VIX bei 21.96 (Vorher: VIX bei 23.81 → Nachher: VIX bei 21.96).",
    ]))
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_fed_funds_and_tips_are_separately_paired_from_full_report_values():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Fed Funds Effective Rate: 3.8800 %. Realzins (10Y TIPS): 2.7900 %.",
    )
    current = report([
        "1. [GEÄNDERT] Fed Funds Effective Rate: 3.8900 % "
        "(Vorher: 3.8800 % → Nachher: 3.8900 %).",
        "2. [GEÄNDERT] Realzins (10Y TIPS): 2.7800 % "
        "(Vorher: 2.7900 % → Nachher: 2.7800 %).",
    ])
    current = with_verified_status(current).replace(
        "Stärkste Belege:",
        "ENTFALLEN AUS DER DELTA-LISTE:\n- VIX bei 23.81.\nStärkste Belege:",
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_output_gate_rejects_multiple_strict_metrics_in_one_changed_claim():
    previous = report(["1. US10Y nominal yield: 4.8500 %."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 % und "
        "Realzins (10Y TIPS): 2.7800 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors)


def test_output_gate_rejects_two_values_for_same_strict_metric_in_one_claim():
    previous = report(["1. US10Y nominal yield: 4.8500 %."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 %; "
        "US10Y nominal yield: 5.1000 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors)


def test_full_report_threshold_does_not_create_false_fed_funds_change():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Fed Funds Effective Rate: Ziel unter 3.50 %.",
    )
    current = report(["1. Fed Funds Effective Rate bei 3.75 %."])
    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "VERIFIZIERT"
    assert result["neu"] == ["Fed Funds Effective Rate bei 3.75 %."]
    assert result["geaendert"] == []


def test_full_report_threshold_does_not_create_false_ism_change():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI: Schwelle mindestens 50.0.",
    )
    current = report(["1. ISM Manufacturing PMI bei 55.5."])
    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "VERIFIZIERT"
    assert result["neu"] == ["ISM Manufacturing PMI bei 55.5."]
    assert result["geaendert"] == []


def test_new_multi_metric_claim_is_rejected_when_metrics_already_exist_in_full_predecessor():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "US 2Y Treasury 4.6300 %; Realzins 10Y TIPS 2.7900 %.",
    )
    current = with_verified_status(report([
        "1. [NEU] US 2Y Treasury bei 4.7400 % und Realzins 10Y TIPS bei 2.7800 %.",
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("[NEU] enthält mehrere Kennzahlen" in error for error in errors)


def test_conflicting_full_report_values_make_metric_comparison_not_verifiable():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "US10Y nominal yield: 4.8500 %. US10Y nominal yield: 4.9000 %.",
    )
    current = report(["1. US10Y nominal yield: 5.0600 %."])
    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "NICHT_VERIFIZIERBAR"
    assert result["neu"] == []
    assert result["geaendert"] == []


def test_tips_scenario_threshold_is_not_treated_as_observed_previous_value():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Realzins (10Y TIPS) unter 2.50 %.",
    )
    assert radar._trading_radar_kennzahlwerte(previous, "US10Y_TIPS_REAL_YIELD") == []
    assert radar._trading_radar_hauptkennzahl("Realzins (10Y TIPS) unter 2.50 %") is None


def test_tips_metric_requires_an_immediately_associated_observed_percentage():
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS): 2.7900 %", "US10Y_TIPS_REAL_YIELD"
    ) == [2.79]
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS) Daten fehlen. VIX 22.50", "US10Y_TIPS_REAL_YIELD"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "10Y TIPS real yield not available; current VIX 22.50", "US10Y_TIPS_REAL_YIELD"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS) wird beobachtet; Schwelle 2.50 %, aktueller Wert fehlt",
        "US10Y_TIPS_REAL_YIELD",
    ) == []
    assert radar._trading_radar_hauptkennzahl("Realzins (10Y TIPS) unter 2.50 %") is None


def test_us10y_metric_requires_an_immediately_associated_observed_percentage():
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield: 4.8500 %", "US10Y_NOMINAL"
    ) == [4.85]
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield not available. VIX 22.50", "US10Y_NOMINAL"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield threshold below 4.00%; current VIX 22.50", "US10Y_NOMINAL"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "10Y Treasury yield unavailable; S&P 500 6200", "US10Y_NOMINAL"
    ) == []
    assert radar._trading_radar_hauptkennzahl(
        "US10Y nominal yield not available. VIX 22.50"
    ) is None


def test_strict_yield_parsers_require_metric_label_word_boundaries():
    assert radar._trading_radar_us10y_nominal_values("XUS10Y nominal yield 4.8500 %") == []
    assert radar._trading_radar_tips_real_yield_values("XRealzins (10Y TIPS) 2.7900 %") == []


def test_fed_funds_threshold_is_not_misread_as_observed_rate():
    text = "Fed Funds Effective Rate: Ziel unter 3.50 %. Aktueller beobachteter Wert 3.75 %."
    assert radar._trading_radar_kennzahlwerte(text, "FED_FUNDS_EFFECTIVE_RATE") == []
    assert radar._trading_radar_kennzahlwerte(
        "Fed Funds Effective Rate liegt bei 3,88%.", "FED_FUNDS_EFFECTIVE_RATE"
    ) == [3.88]


def test_ism_threshold_is_not_misread_as_observed_pmi():
    text = "ISM Manufacturing PMI: Schwelle mindestens 50.0; letzter Wert 52.3."
    assert radar._trading_radar_kennzahlwerte(text, "ISM_MANUFACTURING_PMI") == []
    assert radar._trading_radar_kennzahlwerte(
        "ISM Manufacturing PMI bei 55.5.", "ISM_MANUFACTURING_PMI"
    ) == [55.5]


def test_us2y_and_cpi_parsers_reject_thresholds_and_core_cpi_alias():
    assert radar._trading_radar_kennzahlwerte(
        "US 2Y Treasury target below 4.00 %", "US2Y_TREASURY"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "Kern-VPI (Core CPI) 339.9000 (+2.87 % YoY)", "CPI_INDEX"
    ) == []


def test_fomc_month_calendar_text_fallback_requires_month_year_and_date_bound_meeting():
    cases = [
        "<html><body><h2>November 2026</h2><h3>FOMC Meetings</h3>"
        "<p>2:30 p.m.</p><p>FOMC Press Conference</p><p>9</p>"
        "<p>2:00 p.m.</p><p>FOMC Meeting</p><p>Two-day meeting, December 8 - 9</p>"
        "<h3>Statistical Releases</h3></body></html>",
        "<html><body><h2>December 2026</h2><h3>FOMC Meetings</h3>"
        "<p>2:30 p.m.</p><p>FOMC Press Conference</p><p>9</p>"
        "<p>2:00 p.m.</p><p>FOMC Meeting</p><p>Two-day meeting, November 8 - 9</p>"
        "<h3>Statistical Releases</h3></body></html>",
    ]
    for html_page in cases:
        class MonthlyResponse:
            status_code = 200
            url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
            text = html_page

        evidence = _verify_fomc_official_source(
            date(2026, 12, 9), requester=lambda *args, **kwargs: MonthlyResponse(),
            event_kind="PRESS_CONFERENCE",
        )
        assert not evidence.verified



def test_fomc_mixed_event_section_verifies_both_clocks_and_collapses_duplicate_press_record():
    report_text = """Datenstand: 2026-12-03T11:00:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
Datum: 2026-12-09
Uhrzeit: 14:00
Zeitzone: America/New_York
Quelle: Federal Reserve official calendar
Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
Quelle: Federal Reserve official calendar
Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
Quelle: Federal Reserve official calendar
Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
"""

    class MonthlyResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = """<html><body><h2>December 2026</h2><h3>FOMC Meetings</h3>
        <p>Time:</p><p>Release Date(s):</p>
        <p>2:30 p.m.</p><p>FOMC Press Conference</p><p>9</p>
        <p>2:00 p.m.</p><p>FOMC Meeting</p>
        <p>Two-day meeting, December 8 - 9</p><p>Press Conference</p><p>9</p>
        <h3>Statistical Releases</h3></body></html>"""

    def requester(url, **kwargs):
        return MonthlyResponse()

    normalized, findings = normalize_event_section(
        report_text,
        fomc_requester=requester,
        today=date(2026, 12, 3),
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert findings == []
    assert event_section.count("- Ereignis: FOMC-Zinsentscheid") == 1
    assert event_section.count("- Ereignis: FOMC Pressekonferenz") == 1
    assert event_section.count("Event-ID: FOMC_DECISION") == 1
    assert event_section.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert event_section.count("Quellenprüfung: LIVE_VERIFIZIERT") == 2


def test_name_ticker_gate_rejects_two_issuers_mixed_into_one_ticker_pair(monkeypatch):
    name_tickers = {
        "chevron corporation": {"CVX"},
        "totalenergies se": {"TTE"},
        "sea limited": {"SE"},
        "eog resources, inc.": {"EOG"},
    }
    ticker_names = {
        "CVX": {"Chevron Corporation"},
        "TTE": {"TotalEnergies SE"},
        "SE": {"Sea Limited"},
        "EOG": {"EOG Resources, Inc."},
    }
    monkeypatch.setattr(
        radar, "_lade_name_ticker_quellenmapping",
        lambda: (name_tickers, ticker_names),
    )

    malformed = """1. Trading-Radar
Belegte Top-Profiteur-Kandidaten: Chevron Corporation (CVX), TotalEnergies Sea Limited (SE) (TTE), EOG Resources, Inc. (EOG).
2. Thesen-Update
"""
    with pytest.raises(RuntimeError, match="NAME_TICKER_GATE_UNGUELTIG"):
        radar._pruefe_name_ticker_gate(malformed)

    valid = """1. Trading-Radar
Belegte Top-Profiteur-Kandidaten: Chevron Corporation (CVX), TotalEnergies SE (TTE), Sea Limited (SE), EOG Resources, Inc. (EOG).
2. Thesen-Update
"""
    radar._pruefe_name_ticker_gate(valid)


def test_trading_radar_name_normalizer_flags_mixed_source_issuer_names(tmp_path):
    import csv

    source = tmp_path / "candidates.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["Name", "Ticker"], delimiter=";")
        writer.writeheader()
        writer.writerows([
            {"Name": "Chevron Corporation", "Ticker": "CVX"},
            {"Name": "TotalEnergies SE", "Ticker": "TTE"},
            {"Name": "Sea Limited", "Ticker": "SE"},
            {"Name": "EOG Resources, Inc.", "Ticker": "EOG"},
        ])

    malformed = """1. Trading-Radar
Belegte Top-Profiteur-Kandidaten: Chevron Corporation (CVX), TotalEnergies Sea Limited (SE) (TTE), EOG Resources, Inc. (EOG).
2. Thesen-Update
"""
    radar._trading_radar_name_ticker_normalisieren(
        malformed, {"Trade_Story_Setup_Rohuniversum(2026-12-03).csv": str(source)}
    )
    findings = getattr(radar, "_TRADING_RADAR_NAME_TICKER_FINDINGS", [])
    assert any("fremde Firmenidentität" in finding for finding in findings)
    assert any("Ticker TTE" in finding for finding in findings)

    valid = malformed.replace(
        "TotalEnergies Sea Limited (SE) (TTE)",
        "TotalEnergies SE (TTE), Sea Limited (SE)",
    )
    radar._trading_radar_name_ticker_normalisieren(
        valid, {"Trade_Story_Setup_Rohuniversum(2026-12-03).csv": str(source)}
    )
    assert getattr(radar, "_TRADING_RADAR_NAME_TICKER_FINDINGS", []) == []


def test_output_gate_rejects_multiple_measurements_in_one_before_after_fragment():
    previous = report(["1. Fed Funds Effective Rate bei 3.8800 %."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Fed Funds Effective Rate 3.8800 % und US2Y Treasury 4.6300 %.",
    )
    current = with_verified_status(report([
        "1. [GEÄNDERT] Fed Funds Effective Rate bei 3.8900 % "
        "(Vorher: Fed Funds Effective Rate 3.8800 % und US2Y Treasury 4.6300 % "
        "→ Nachher: Fed Funds Effective Rate 3.8900 %).",
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors)
