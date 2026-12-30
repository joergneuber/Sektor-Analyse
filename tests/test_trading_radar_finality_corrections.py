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



def test_fomc_identity_supports_event_clock_format_and_keeps_minutes_separate():
    decision = """- Ereignis-Uhrzeit: 09.12.2026 14:00
- Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
- Datum: 2026-12-09
- Uhrzeit: 14:00
"""
    press = """- Ereignis-Uhrzeit: 09.12.2026 14:30
- Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
- Datum: 2026-12-09
- Uhrzeit: 14:30
"""
    minutes = """- Ereignis-Uhrzeit: 09.12.2026 14:00
- Kennzahl: FOMC Minutes / Sitzungsprotokoll
- Datum: 2026-12-09
"""
    assert _fomc_event_kind_from_record(decision) == "DECISION"
    assert _fomc_event_kind_from_record(press) == "PRESS_CONFERENCE"
    assert _fomc_event_kind_from_record(minutes) == "MINUTES"


def test_fomc_event_clock_report_verifies_decision_and_press_independently():
    report_text = """Datenstand: 2026-12-03T11:00:00+00:00
3. Ereignisradar
- Ereignis-Uhrzeit: 09.12.2026 14:00
- Datum: 2026-12-09
- Uhrzeit: 14:00
- Zeitzone: America/New_York
- Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
- Quelle: Federal Reserve official calendar
- Quellenprüfung: NICHT VERIFIZIERT
- Ereignis-Uhrzeit: 09.12.2026 14:30
- Datum: 2026-12-09
- Uhrzeit: 14:30
- Zeitzone: America/New_York
- Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
- Quelle: Federal Reserve official calendar
- Quellenprüfung: NICHT VERIFIZIERT
- Ereignis-Uhrzeit: 09.12.2026 14:00
- Datum: 2026-12-09
- Uhrzeit: 14:00
- Zeitzone: America/New_York
- Kennzahl: FOMC Minutes / Sitzungsprotokoll
- Quelle: Federal Reserve official calendar
- Quellenprüfung: NICHT VERIFIZIERT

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

    normalized, findings = normalize_event_section(
        report_text,
        fomc_requester=lambda *args, **kwargs: MonthlyResponse(),
        today=date(2026, 12, 3),
    )
    section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert section.count("Event-ID: FOMC_DECISION") == 1
    assert section.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert section.count("Event-ID: FOMC_MINUTES") == 1
    assert section.count("Quellenprüfung: LIVE_VERIFIZIERT") == 2
    assert "FOMC_MINUTES" in section
    assert "Quellenprüfung: NICHT VERIFIZIERT" in section
    minutes = section.split("Event-ID: FOMC_MINUTES", 1)[1]
    assert "14:00" not in minutes
    assert any("FOMC-Minutes/Protokoll nicht über eine eigene offizielle" in finding for finding in findings)

    # A wrong press-conference date must not inherit the decision's valid
    # evidence merely because both records belong to the same FOMC meeting.
    wrong_press_date = report_text.replace(
        "Ereignis-Uhrzeit: 09.12.2026 14:30\n- Datum: 2026-12-09",
        "Ereignis-Uhrzeit: 10.12.2026 14:30\n- Datum: 2026-12-10",
        1,
    )
    wrong_date_normalized, wrong_date_findings = normalize_event_section(
        wrong_press_date,
        fomc_requester=lambda *args, **kwargs: MonthlyResponse(),
        today=date(2026, 12, 3),
    )
    wrong_date_section = wrong_date_normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert wrong_date_section.count("Quellenprüfung: LIVE_VERIFIZIERT") == 1
    assert "FOMC Pressekonferenz" in wrong_date_section
    assert "Quellenprüfung: NICHT VERIFIZIERT" in wrong_date_section
    assert any("FOMC-Ereignis nicht live" in finding for finding in wrong_date_findings)

    # The same report layout without leading bullets remains segmentable.
    unbulleted_headers = report_text.replace(
        "- Ereignis-Uhrzeit:", "Ereignis-Uhrzeit:"
    )
    unbulleted_normalized, unbulleted_findings = normalize_event_section(
        unbulleted_headers,
        fomc_requester=lambda *args, **kwargs: MonthlyResponse(),
        today=date(2026, 12, 3),
    )
    assert unbulleted_normalized.count("Event-ID: FOMC_DECISION") == 1
    assert unbulleted_normalized.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert any("FOMC-Minutes/Protokoll" in item for item in unbulleted_findings)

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

    conflicting_metric = """- Ereignis-Uhrzeit: 09.12.2026 14:00
Event-ID: FOMC_DECISION
Kennzahl: FOMC Minutes / Sitzungsprotokoll
Datum: 2026-12-09
"""
    assert _fomc_event_kind_from_record(conflicting_metric) is None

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
    assert any("FOMC-Ereignis nicht live gegen den offiziellen Fed-Kalender verifiziert" in item for item in findings)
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
    assert any(
        "Vorher-/Nachher-Belege" in error
        or "deterministische Gegenprüfung" in error
        for error in errors
    )


def test_output_gate_rejects_two_values_for_same_strict_metric_in_one_claim():
    previous = report(["1. US10Y nominal yield: 4.8500 %."])
    current = with_verified_status(report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 %; "
        "US10Y nominal yield: 5.1000 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ]))
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any(
        "Vorher-/Nachher-Belege" in error
        or "deterministische Gegenprüfung" in error
        for error in errors
    )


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


def test_delta_normalizer_splits_multi_metric_claims_and_adds_grounded_evidence():
    previous = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. US10Y_NOMINAL 4.8500 %.",
        "3. Verbraucherpreisindex CPI von 337.4760 (+4.08 % YoY) und Kern-CPI von 339.9000 (+2.87 % YoY).",
        "4. Der VIX und die kurzfristige Marktbreite signalisieren selektive Sektorrotationen.",
    ])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- VIX: 23.81\n- Marktbreite Sektor-ETFs (über SMA): SMA50: 7/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    current = report([
        "1. Der ISM Manufacturing PMI verbleibt mit einem Wert von 55.4 im expansiven Bereich.",
        "2. Die 10-jährige US-Staatsanleihenrendite (US10Y_NOMINAL) notiert bei 5.0700 %.",
        "3. Die Inflation zeigt sich mit einem Verbraucherpreisindex CPI von 337.4760 (+4.08 % YoY) "
        "und einem Kern-CPI von 339.9000 (+2.87 % YoY) unverändert persistent.",
        "4. Der VIX und die kurzfristige Marktbreite signalisieren selektive Sektorrotationen.",
    ])
    current = current.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- VIX: 18.46\n- Marktbreite Sektor-ETFs (über SMA): SMA50: 9/11 von 11 ETFs\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    current = with_verified_status(current)
    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    assert "[GEÄNDERT] VIX 18.46 (Vorher: 23.81 → Nachher: 18.46)." in normalized
    assert "[GEÄNDERT] Quantitative Marktbreite (SMA50) 9/11 (Vorher: 7 / 11 → Nachher: 9 / 11)." in normalized
    assert "[UNVERÄNDERT] CPI 337.4760" in normalized
    assert "[UNVERÄNDERT] Kern-CPI 339.9000" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" not in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []


def test_delta_normalizer_is_idempotent_for_multi_metric_predecessor_claims():
    previous = report([
        "1. Der ISM Manufacturing PMI verbleibt mit einem Wert von 55.5 im expansiven Bereich.",
        "2. Die 10-jährige US-Staatsanleihenrendite (US10Y_NOMINAL) notiert bei 4.8500 %.",
        "3. Die Inflation zeigt sich mit einem VPI (CPI) von 337.4760 und einem Kern-VPI (Core CPI) von 339.9000 weiterhin persistent.",
        "4. Der VIX und die kurzfristige Marktbreite signalisieren selektive Sektorrotationen.",
    ])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\\n"
        "- VIX: 23.81\\n- SMA50: 7/11\\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    current = report([
        "1. Der ISM Manufacturing PMI verbleibt mit einem Wert von 55.4 im expansiven Bereich.",
        "2. Die 10-jährige US-Staatsanleihenrendite (US10Y_NOMINAL) notiert bei 5.0700 %.",
        "3. Die Inflation zeigt sich mit einem VPI (CPI) von 337.4760 und einem Kern-CPI von 339.9000 unverändert persistent.",
        "4. Der VIX und die kurzfristige Marktbreite signalisieren selektive Sektorrotationen.",
    ])
    current = current.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\\n"
        "- VIX: 18.46\\n- SMA50: 9/11\\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        with_verified_status(current), previous
    )
    repeated = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        normalized, previous
    )
    assert repeated == normalized
    assert normalized.index("[GEÄNDERT] Quantitative Marktbreite") < normalized.index("[GEÄNDERT] US10Y_NOMINAL")
    assert normalized.index("[GEÄNDERT] US10Y_NOMINAL") < normalized.index("[GEÄNDERT] VIX")
    assert normalized.index("[GEÄNDERT] VIX") < normalized.index("[GEÄNDERT] ISM Manufacturing PMI")


def test_scenario_normalizer_reconciles_live_breadth_xle_and_single_baseline_condition():
    import re
    import trading_radar_szenarien as scenarios
    import trading_radar_report_gate as gate

    source = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite: 7/11 Sektor-ETFs über SMA50; ergänzend SMA20/SMA100.
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Datenstand UTC: 2026-12-04T05:33:51+00:00
- Marktbreite Sektor-ETFs: SMA20: 9/11 von 11 ETFs | SMA50: 9/11 von 11 ETFs | SMA100: 8/11 von 11 ETFs
- Marktbreite-Proxy: 9/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Basisszenario: Robuste Energiepreise stützen Infrastruktur. Eintrittsbedingung: ISM Manufacturing PMI >= 50 UND US 10Y Treasury >= 4.00 %. Status: ERFÜLLT. Konsequenz: Beobachten.
2. Thesen-Update
- Thesis ID: test_thesis (Version 1) | Status: BESTÄTIGT
- Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %.
Thesenregister – kompakte Übersicht:
- test_thesis | Version 1 | Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %.

4. Assetklassenvergleich
Relative-Stärke-Matrix:
Gemeinsamer Datenstichtag: 2026-12-03
Sektoren:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%

5. Technische Kandidaten
Keine Kandidaten.
"""
    normalized = scenarios.trading_radar_szenarien_ergänzen(source)
    normalized_twice = scenarios.trading_radar_szenarien_ergänzen(normalized)
    assert normalized_twice == normalized
    baseline = re.search(r"(?im)^Basisszenario:.*$", normalized).group(0)
    assert baseline.count("Eintrittsbedingung:") == 1
    assert "ISM Manufacturing PMI >= 50" not in baseline
    assert "Marktbreite mindestens 7/11" in baseline
    assert "Status: NICHT ERFÜLLT" in baseline
    assert "Quantitative Marktbreite: 7/11" not in normalized
    assert "Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-12-03): 9/11" in normalized
    assert "Energie-ETF (XLE) 3M-Relative-Stärke bei -2.19 %" in normalized
    assert "Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %" not in normalized
    thesis_section = normalized[normalized.find("2. Thesen-Update"):normalized.find("4. Assetklassenvergleich")]
    assert "Energie-ETF (XLE) 3M-Relative-Stärke bei -2.19 %" in thesis_section
    assert "Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %" not in thesis_section
    assert gate.validate_scenario_condition_consistency(normalized) == []


def test_name_normalizer_preserves_etc_delta_header_and_fund_share_class(tmp_path):
    import csv

    source = tmp_path / "source_names.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["Name", "Ticker"], delimiter=";")
        writer.writeheader()
        writer.writerows([
            {"Name": "Albemarle Corporation", "Ticker": "ALB"},
            {"Name": "iShares Core MSCI World UCITS ETF USD (Acc)", "Ticker": "EUNL.DE"},
            {"Name": "iShares Physical Metals plc - iShares Physical Silver ETC", "Ticker": "PPFD.SG"},
            {"Name": "Global X Lithium & Battery Tech UCITS ETF USD Acc", "Ticker": "LI7U.DE"},
            {"Name": "Sixt SE", "Ticker": "SIX2.DE"},
            {"Name": "NEUE POSITION - Pflichtfelder: Ticker, Einstieg, Stop", "Ticker": "ANLEITUNG"},
        ])

    source_report = """1. Trading-Radar
ENTFALLEN Name nicht aufgelöst (AUS) Name nicht aufgelöst (DER) Name nicht aufgelöst (DELTA)-Name nicht aufgelöst (LISTE):
- VIX wurde entfernt.
Albemarle Corporation (ALB) – NEUE POSITION - Pflichtfelder: Ticker, Einstieg, Stop. (ANLEITUNG)
iShares Core MSCI World UCITS ETF USD (Acc) (EUNL.DE).
iShares Physical Metals plc - iShares Physical Silver Name nicht aufgelöst (ETC) (PPFD.SG).
Ereignisabhängigkeiten: Name nicht aufgelöst (FOMC_DECISION).
Global X Lithium & Battery Tech UCITS ETF USD Acc (LI7U.Name nicht aufgelöst (DE)).
Sixt SE (SIX2.Name nicht aufgelöst (DE)).
Aktualität: FRED, Name nicht aufgelöst (BLS), ISM November.
2. Thesen-Update
"""
    normalized = radar._trading_radar_name_ticker_normalisieren(
        source_report, {"source_names.csv": str(source)}
    )
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in normalized
    assert "Name nicht aufgelöst (AUS)" not in normalized
    assert "Name nicht aufgelöst (DER)" not in normalized
    assert "Name nicht aufgelöst (DELTA)" not in normalized
    assert "Name nicht aufgelöst (LISTE)" not in normalized
    assert "Name nicht aufgelöst (ETC)" not in normalized
    assert "Name nicht aufgelöst (FOMC_DECISION)" not in normalized
    assert "Name nicht aufgelöst (BLS)" not in normalized
    assert "LI7U.DE" in normalized
    assert "SIX2.DE" in normalized
    assert "NEUE POSITION - Pflichtfelder" not in normalized
    assert radar._TRADING_RADAR_NAME_TICKER_FINDINGS == []


def test_name_ticker_normalizer_is_idempotent_for_bond_etf_aliases():
    source_report = """1. Trading-Radar
- Anleihe-ETF TLT 1M: -1.53%.
- US-Anleihen (TLT) 1M -1.53%; 3M -1.88%
2. Thesen-Update
"""
    normalized = radar._trading_radar_name_ticker_normalisieren(
        source_report, {}
    )
    repeated = radar._trading_radar_name_ticker_normalisieren(
        normalized, {}
    )
    assert repeated == normalized
    assert "- US-Anleihen (TLT) 1M -1.53%; 3M -1.88%" in normalized


def test_market_breadth_delta_metric_requires_the_fixed_eleven_etf_universe():
    assert radar._trading_radar_kennzahlwerte(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->"
        "SMA50: 9/11"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "MARKET_BREADTH_SMA50",
    ) == [9.0]
    assert radar._trading_radar_kennzahlwerte(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->"
        "SMA50: 9/12"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "MARKET_BREADTH_SMA50",
    ) == []


def test_core_cpi_parser_accepts_legacy_kern_vpi_parenthetical_core_cpi_label():
    source = "Kern-VPI (Core CPI) von 339.9000 (+2.87 % YoY)"
    assert radar._trading_radar_kennzahlwerte(source, "CORE_CPI_INDEX") == [339.9]


def test_delta_metric_key_detection_does_not_count_core_cpi_as_headline_cpi():
    assert radar._trading_radar_delta_metric_keys(
        "Kern-VPI (Core CPI) von 339.9000"
    ) == ["CORE_CPI_INDEX"]


def test_delta_expansion_keeps_cpi_and_core_cpi_as_separate_metrics():
    for statement in (
        "CPI 337.4760 und Kern-VPI (Core CPI) 339.9000.",
        "CPI 337.4760 und Core CPI 339.9000.",
    ):
        expanded = radar._trading_radar_delta_aussagen_aufspalten(
            [statement], statement
        )
        assert expanded == [
            "Kern-CPI 339.9000",
            "CPI 337.4760",
        ]


def test_core_cpi_value_is_not_counted_as_headline_cpi_value():
    statement = "CPI 337.4760 und Core CPI 339.9000."
    assert radar._trading_radar_kennzahlwerte(statement, "CPI_INDEX") == [337.476]
    assert radar._trading_radar_kennzahlwerte(statement, "CORE_CPI_INDEX") == [339.9]


def test_delta_extractor_keeps_numbered_items_across_formatter_blank_lines():
    text = """1. Trading-Radar
EXECUTIVE ENTSCHEIDUNG
Wichtigste Veränderungen seit dem letzten Bericht:
1. ISM Manufacturing PMI 55.4 (Vorher: 55.5).

2. US10Y_NOMINAL 5.0700 % (Vorher: 4.8500 %).

3. CPI 337.4760 und Kern-VPI (Core CPI) 339.9000.

4. VIX 18.46 und quantitative Marktbreite 9/11.

Stärkste Belege:
- Marktbreite verbessert.

2. Thesen-Update
- Thesis ID: test (Version 1)
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Keine.
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Keine.
7. MSCI-Vergleich
Keine.
8. Daten-/Prüfanhang
Keine.
"""
    assert radar._extrahiere_trading_radar_delta_aussagen(text) == [
        "ISM Manufacturing PMI 55.4 (Vorher: 55.5).",
        "US10Y_NOMINAL 5.0700 % (Vorher: 4.8500 %).",
        "CPI 337.4760 und Kern-VPI (Core CPI) 339.9000.",
        "VIX 18.46 und quantitative Marktbreite 9/11.",
    ]



def test_name_ticker_gate_uses_complete_foreign_issuer_names_not_shared_words(monkeypatch):
    name_tickers = {
        "nucor corporation": {"NUE"},
        "taiwan semiconductor manufacturing company limited": {"TSM"},
        "ishares core msci world ucits etf usd acc": {"EUNL.DE"},
        "dollar general corporation": {"DG"},
        "msci inc": {"MSCI"},
        "live nation entertainment inc": {"LYV"},
    }
    ticker_names = {
        "NUE": {"Nucor Corporation"},
        "TSM": {"Taiwan Semiconductor Manufacturing Company Limited"},
        "EUNL.DE": {"iShares Core MSCI World UCITS ETF USD Acc"},
        "DG": {"Dollar General Corporation"},
        "MSCI": {"MSCI Inc"},
        "LYV": {"Live Nation Entertainment Inc"},
    }
    monkeypatch.setattr(
        radar, "_lade_name_ticker_quellenmapping",
        lambda: (name_tickers, ticker_names),
    )
    text = """1. Trading-Radar
Manufacturing data improved; Nucor Corporation (NUE) remains a beneficiary.
The general market remains selective; iShares Core MSCI World UCITS ETF USD (Acc) (EUNL.DE) is a portfolio reference.
MSCI World exposure is broad; MSCI Inc (MSCI) is not the index itself.
2. Thesen-Update
"""
    radar._pruefe_name_ticker_gate(text)


def test_name_ticker_source_mapping_does_not_flag_single_shared_words(tmp_path):
    import csv

    source = tmp_path / "issuer_sources.csv"
    rows = [
        {"Name": "Nucor Corporation", "Ticker": "NUE"},
        {"Name": "Taiwan Semiconductor Manufacturing Company Limited", "Ticker": "TSM"},
        {"Name": "iShares Core MSCI World UCITS ETF USD Acc", "Ticker": "EUNL.DE"},
        {"Name": "Dollar General Corporation", "Ticker": "DG"},
        {"Name": "MSCI Inc", "Ticker": "MSCI"},
        {"Name": "Live Nation Entertainment Inc", "Ticker": "LYV"},
    ]
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["Name", "Ticker"], delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    text = """1. Trading-Radar
Manufacturing data improved; Nucor Corporation (NUE) remains a beneficiary.
The general market remains selective; iShares Core MSCI World UCITS ETF USD (Acc) (EUNL.DE) is a portfolio reference.
MSCI World exposure is broad; MSCI Inc (MSCI) is not the index itself.
2. Thesen-Update
"""
    radar._trading_radar_name_ticker_normalisieren(
        text, {"Trade_Story_Setup_Rohuniversum(2026-12-04).csv": str(source)}
    )
    assert getattr(radar, "_TRADING_RADAR_NAME_TICKER_FINDINGS", []) == []


def test_real_yield_verbleibt_phrase_is_a_changed_metric_against_full_predecessor():
    previous = report([
        "1. [GEÄNDERT] US10Y_NOMINAL 4.8500 % (Vorher: 4.7000 % → Nachher: 4.8500 %).",
        "2. [UNVERÄNDERT] ISM Manufacturing PMI 55.5.",
    ]).replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI 55.5. "
        "Zinsen/Renditen: US 10Y Treasury 4.8500 %; Realzins 10Y TIPS 2.7900 %; "
        "Kern-CPI 339.9000; CPI 337.4760.",
    )
    current = with_verified_status(report([
        "1. [NEU] Der Realzins 10Y TIPS verbleibt bei 2.7800 % (Datenstand 2026-11-30)).",
        "2. [GEÄNDERT] US10Y_NOMINAL 5.0700 % (Vorher: 4.8500 % → Nachher: 5.0700 %).",
        "3. [GEÄNDERT] ISM Manufacturing PMI 55.4 (Vorher: 55.5 → Nachher: 55.4).",
        "4. [UNVERÄNDERT] Kern-CPI 339.9000",
        "5. [UNVERÄNDERT] CPI 337.4760",
    ]))

    assert radar._trading_radar_hauptkennzahl(
        "Der Realzins 10Y TIPS verbleibt bei 2.7800 %"
    ) == ("US10Y_TIPS_REAL_YIELD", 2.78)
    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == []
    assert len(comparison["geaendert"]) == 3

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    assert "[NEU] Der Realzins 10Y TIPS" not in normalized
    assert "[GEÄNDERT] Realzins 10Y TIPS 2.78 % (Vorher: 2.79 % → Nachher: 2.78 %)" in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []



def test_vpi_macro_abbreviation_is_not_promoted_to_a_company_ticker():
    source = (
        "Die Inflation bleibt mit einem Name nicht aufgelöst (VPI) (CPI) "
        "von +4.08 % YoY und einem Kern-Name nicht aufgelöst (VPI) "
        "(Core CPI) von +2.87 % YoY präsent."
    )
    normalized = radar._trading_radar_name_ticker_normalisieren(
        source, eingabedateien={}
    )
    assert "Name nicht aufgelöst" not in normalized
    assert "VPI (CPI) von +4.08 % YoY" in normalized
    assert "Kern-VPI (Core CPI) von +2.87 % YoY" in normalized
    assert "Die Inflation bleibt mit einem VPI" in normalized



def test_candidate_register_enriches_missing_direction_from_canonical_trade_story_universe(tmp_path):
    import csv
    import json
    import trade_story_universum

    raw = tmp_path / "Trade_Story_Setup_Rohuniversum(2026-12-04).csv"
    with raw.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "Ticker", "Name", "Status2", "Trade_Story_Status", "Setup_Typ",
                "Pattern", "Einstieg", "Stop", "TP1", "CRV1",
            ],
            delimiter=";",
        )
        writer.writeheader()
        writer.writerow({
            "Ticker": "AMZN", "Name": "Amazon.com, Inc.", "Status2": "VALIDE",
            "Trade_Story_Status": "VORFILTER_VALIDE", "Setup_Typ": "Kumo-Ausbruch",
            "Pattern": "Hammer", "Einstieg": "258.78", "Stop": "235.96",
            "TP1": "286.18", "CRV1": "1.20",
        })
    central = tmp_path / "Trade_Story_Universum(2026-12-04).json"
    central_payload = trade_story_universum.build_trade_story_universe({
        "Trade_Story_Setup_Rohuniversum(...).csv": str(raw),
    })
    central.write_text(
        json.dumps(central_payload, ensure_ascii=False), encoding="utf-8"
    )

    source = """5. Technische Kandidaten
Keine belastbaren technischen Kandidaten.
6. Portfolio & Risiko
Beispiel.
"""
    normalized = radar._trading_radar_kandidatenquellen_absichern(
        source,
        {
            "Trade_Story_Setup_Rohuniversum(...).csv": str(raw),
            "Trade_Story_Universum(...).json": str(central),
        },
    )
    assert "Richtung: LONG" in normalized
    assert "Richtung: NICHT VERFÜGBAR" not in normalized
    # Direction enrichment is not a technical confirmation or trade release.
    assert "BESTÄTIGTE SETUPS: 0 bestätigte Setups" in normalized


def test_candidate_register_does_not_override_explicit_or_conflicted_direction(tmp_path):
    import csv
    import json

    raw = tmp_path / "Trade_Story_Setup_Rohuniversum(2026-12-04).csv"
    with raw.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["Ticker", "Name", "Status2", "Richtung"],
            delimiter=";",
        )
        writer.writeheader()
        writer.writerows([
            {"Ticker": "AAA", "Name": "Alpha AG", "Status2": "VALIDE", "Richtung": "SHORT"},
            {"Ticker": "BBB", "Name": "Beta AG", "Status2": "VALIDE", "Richtung": ""},
        ])
    central = tmp_path / "Trade_Story_Universum(2026-12-04).json"
    central.write_text(json.dumps({
        "candidates": [
            {"ticker": "AAA", "direction": "Long"},
            {"ticker": "BBB", "direction": "CONFLICT", "status_conflict": True},
        ],
    }), encoding="utf-8")

    source = """5. Technische Kandidaten
Keine belastbaren technischen Kandidaten.
6. Portfolio & Risiko
Beispiel.
"""
    normalized = radar._trading_radar_kandidatenquellen_absichern(
        source,
        {
            "Trade_Story_Setup_Rohuniversum(...).csv": str(raw),
            "Trade_Story_Universum(...).json": str(central),
        },
    )
    assert "Richtung: SHORT" in normalized
    assert "BBB" in normalized and "Richtung: NICHT VERFÜGBAR" in normalized


def test_run1379_b4_production_regression_normalizes_narrative_change_without_false_neu():
    """Reproduce the exact 2026-12-06 Run 1379 delta-classification failure.

    Fixtures preserve section 1 verbatim from the production report and its
    exact Drive predecessor; sections 2-8 are minimal structural placeholders.
    The predecessor SHA-256 was independently confirmed from the run-evidence
    artifact: 9b71d7be55ddace34bd4904c20567eadbf488bc1365b674191d2f454e3abf547.
    """
    fixtures = Path(__file__).parent / "fixtures"
    previous = (fixtures / "b4_run1379_previous_section1.txt").read_text(encoding="utf-8")
    current = (fixtures / "b4_run1379_current_section1.txt").read_text(encoding="utf-8")

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert (len(comparison["neu"]), len(comparison["geaendert"]),
            len(comparison["unveraendert"]), len(comparison["entfallen"])) == (0, 1, 3, 0)

    # The unnormalized production report must be rejected; normalization must
    # render only the comparator-backed categories and preserve both statements
    # verbatim for a non-registered narrative metric.
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    assert normalized != current
    assert "[NEU] Der S&P 500" not in normalized
    assert "[GEÄNDERT] Der S&P 500" in normalized
    # The predecessor's delta carried stale FRED 5.08%, but its formal
    # Zinsen/Renditen row has a newer fully sourced Yahoo close at 5.02%.
    assert "[UNVERÄNDERT] US10Y_NOMINAL 5.02 %" in normalized
    assert "[UNVERÄNDERT] ISM Manufacturing PMI 55.4" in normalized
    assert "[UNVERÄNDERT] Kern-CPI 339.9000" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" not in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []
    assert radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        normalized, previous
    ) == normalized


def test_run1379_narrative_change_evidence_rejects_tampered_before_or_after_text():
    fixtures = Path(__file__).parent / "fixtures"
    previous = (fixtures / "b4_run1379_previous_section1.txt").read_text(encoding="utf-8")
    current = (fixtures / "b4_run1379_current_section1.txt").read_text(encoding="utf-8")
    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(current, previous)
    changed_line = next(line for line in normalized.splitlines() if "[GEÄNDERT] Der S&P 500" in line)

    tampered_before = changed_line.replace(
        "Vorher: „Der S&P 500 Index", "Vorher: „Der NASDAQ 100 Index", 1
    )
    tampered_after = changed_line.replace(
        "Nachher: „Der S&P 500 Index", "Nachher: „Der NASDAQ 100 Index", 1
    )
    for tampered in (tampered_before, tampered_after):
        report = normalized.replace(changed_line, tampered, 1)
        assert radar._pruefe_trading_radar_vorberichtsausgabe(report, previous)


def _run486366_source_bound_delta_reports(*, current_rates_provenance=True):
    previous_rates = (
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.00% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-09T08:54:24+00:00; "
        "Datenstichtag: 2026-12-08; Einheit: %; Verzögerung: Tages-Schlusskurs) | "
        "Quelldatei: Makro_Briefing(2026-12-09).txt; "
        "US 10Y Treasury: 5.0100 % "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-09T08:33:24+00:00; Datenstichtag: 2026-12-07; "
        "Einheit: %; Verzögerung: 2 Kalendertage)"
    )
    current_provenance = (
        " (Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-10T21:10:18+00:00; "
        "Datenstichtag: 2026-12-09; Einheit: %; Verzögerung: Tages-Schlusskurs)"
        if current_rates_provenance else ""
    )
    current_rates = f"Zinsen/Renditen: US-10J-Rendite (^TNX): 4.94%{current_provenance}"
    previous = report([
        "1. [UNVERÄNDERT] US10Y_NOMINAL 5.0100 %",
        "2. [UNVERÄNDERT] Kern-CPI 339.9000",
    ]).replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Kern-CPI 339.9000.\n" + previous_rates,
        1,
    )
    current = report([
        "1. [NEU] Kern-CPI 339.9000 Core CPI 340.7320",
        "2. [UNVERÄNDERT] US10Y_NOMINAL 5.01 %",
    ]).replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\n" + current_rates,
        1,
    )
    return previous, current


def test_run486366_reconciles_repeated_core_cpi_alias_values_against_predecessor():
    previous, current = _run486366_source_bound_delta_reports()

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )

    assert "[GEÄNDERT] Kern-CPI 340.7320 (Vorher: 339.9000 → Nachher: 340.7320)." in normalized
    assert "[NEU] Kern-CPI" not in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:\n- Kern-CPI" not in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []
    assert radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        normalized, previous
    ) == normalized


def test_run486366_binds_us10y_delta_to_newest_fully_provenanced_observation():
    previous, current = _run486366_source_bound_delta_reports()

    assert radar._trading_radar_kennzahlwerte(previous, "US10Y_NOMINAL") == [5.0]
    assert radar._trading_radar_kennzahlwerte(current, "US10Y_NOMINAL") == [4.94]

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )

    assert "[GEÄNDERT] US10Y_NOMINAL 4.94 % (Vorher: 5.00 % → Nachher: 4.94 %)." in normalized
    assert "[UNVERÄNDERT] US10Y_NOMINAL 5.01 %" not in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []


def test_run486366_us10y_comparison_fails_closed_without_canonical_row_provenance():
    previous, current = _run486366_source_bound_delta_reports(
        current_rates_provenance=False
    )

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)

    assert comparison["status"] == "NICHT_VERIFIZIERBAR"
    assert comparison["neu"] == []
    assert comparison["geaendert"] == []


def test_repeated_core_cpi_alias_with_same_value_is_one_metric_observation():
    metrics = radar._trading_radar_erkannte_kennzahlen(
        "Kern-CPI 340.7320 Core CPI 340.7320"
    )
    assert metrics == [("CORE_CPI_INDEX", 340.732)]


def test_fcx_generated_prose_uses_canonical_issuer_name_without_touching_tab2():
    source = (
        "1. Trading-Radar\n- Freeport-MoRan Inc. (FCX) ist schwach.\n"
        "10.5 Geschlossene Positionen\nQuellzeile: 1 | Ticker: FCX | Name: Freeport-MoRan Inc.\n"
        "TAB-2-EXPORT-SHA256=unchanged\n"
    )
    normalized = radar._bereinige_ausgabe_und_formatiere(source)
    assert "Freeport-McMoRan Inc. (FCX) ist schwach." in normalized
    assert "Name: Freeport-MoRan Inc." in normalized
    assert "TAB-2-EXPORT-SHA256=unchanged" in normalized


def test_predecessor_delta_normalizer_handles_bold_executive_boundaries_and_removed_claims():
    previous = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. Kern-CPI 339.9000.",
    ])
    current = report([
        "1. Der ISM Manufacturing PMI verbleibt mit einem Wert von 55.4 im expansiven Bereich.",
    ], delta_heading="**Wichtigste Veränderungen seit dem letzten Bericht**:")
    current = current.replace("Stärkste Belege:", "**Stärkste Belege**:", 1)
    current = with_verified_status(current)

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )

    assert normalized != current
    assert "[GEÄNDERT] ISM Manufacturing PMI 55.4" in normalized
    assert "Vorher: 55.5" in normalized and "Nachher: 55.4" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in normalized
    assert "Kern-CPI 339.9000" in normalized
    assert radar._pruefe_trading_radar_vorberichtsausgabe(normalized, previous) == []
    assert radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        normalized, previous
    ) == normalized



def test_secondary_drive_source_status_is_deferred_to_final_10_5_export(monkeypatch, capsys):
    def unexpected_drive_access():
        raise AssertionError("early secondary-source lookup must not access Drive")

    monkeypatch.setattr(radar, "get_drive_service", unexpected_drive_access)
    assert radar.lade_sekundaere_positionsdatei_von_drive() is None
    output = capsys.readouterr().out
    assert "noch nicht abschließend bewertet" in output
    assert "10.5-Drive-Export" in output
    assert "fehlt" not in output.lower()


def test_final_name_ticker_audit_uses_run_bound_source_map(monkeypatch):
    expected = {"Offene Positionen+Check.xlsx": "/tmp/run-bound-master.xlsx"}
    monkeypatch.setattr(radar, "_GEMINI_EINGABEDATEIEN_AUSWERTUNG", expected, raising=False)
    assert radar._trading_radar_final_name_ticker_source_files() is expected


def test_final_name_ticker_audit_fails_closed_without_source_map(monkeypatch):
    monkeypatch.delattr(radar, "_GEMINI_EINGABEDATEIEN_AUSWERTUNG", raising=False)
    assert radar._trading_radar_final_name_ticker_source_files() == {}


def test_five_part_public_report_is_valid_predecessor_and_post_render_delta_auditable():
    previous = """1. Gesamtmarkt und Marktregime
Executive Entscheidung.
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. Marktbreite bleibt bei 8/11.

2. Relative Stärke und Kapitalrotation
Matrix.

3. Thesen, Szenarien und Vorschau
These.

4. Technische Kandidaten und Trading
Kandidaten.

5. Portfolio-Auswirkung
Portfolio.
"""
    current = previous.replace("Marktbreite bleibt bei 8/11.", "Marktbreite bleibt bei 8/11.", 1)

    assert radar._trading_radar_vorbericht_text_gueltig(previous)
    assert radar._extrahiere_trading_radar_delta_aussagen(previous) == [
        "Marktbreite bleibt bei 8/11."
    ]
    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert len(comparison["unveraendert"]) == 1


def test_five_part_public_report_with_malformed_section_contract_is_not_valid_predecessor():
    malformed = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. Aussage.

2. Relative Stärke und Kapitalrotation
Matrix.

3. Thesen, Szenarien und Vorschau
These.

4. Technische Kandidaten und Trading
Kandidaten.
"""
    assert not radar._trading_radar_vorbericht_text_gueltig(malformed)
    assert radar.vergleiche_trading_radar_vorberichte(malformed, malformed)["status"] == "NICHT_VERIFIZIERBAR"


def test_post_render_audit_reconciles_verified_status_and_fails_closed_on_mismatch():
    report_text = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. Aussage.

2. Relative Stärke und Kapitalrotation
Matrix.

3. Thesen, Szenarien und Vorschau
These.

4. Technische Kandidaten und Trading
Kandidaten.

5. Portfolio-Auswirkung
Portfolio.
TRADING_RADAR_FACHLICH_FINAL=FINAL
"""
    matched, findings = radar._trading_radar_post_render_vorbericht_status_pruefen(
        report_text, "VERIFIZIERT"
    )
    assert matched == report_text
    assert findings == []

    blocked, findings = radar._trading_radar_post_render_vorbericht_status_pruefen(
        report_text, "NICHT_VERIFIZIERBAR"
    )
    assert findings and "Post-Render-Audit" in findings[0]
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in blocked
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in blocked
    assert "TRADING_RADAR_FACHLICH_FINAL=FINAL" not in blocked


def test_post_render_audit_rejects_duplicate_or_malformed_status_lines():
    report_text = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
Vorberichtvergleich: VERIFIZIERT (vom Modell ergänzt)
1. Aussage.

2. Relative Stärke und Kapitalrotation
Matrix.

3. Thesen, Szenarien und Vorschau
These.

4. Technische Kandidaten und Trading
Kandidaten.

5. Portfolio-Auswirkung
Portfolio.
TRADING_RADAR_FACHLICH_FINAL=FINAL
"""
    blocked, findings = radar._trading_radar_post_render_vorbericht_status_pruefen(
        report_text, "VERIFIZIERT"
    )
    assert findings
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in blocked
    assert blocked.count("Vorberichtvergleich: NICHT VERIFIZIERBAR") == 2


def test_legacy_predecessor_and_public_five_part_current_report_are_comparable():
    previous = report(["1. Marktbreite bleibt bei 8/11."])
    current = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [UNVERÄNDERT] Marktbreite bleibt bei 8/11.
Stärkste Belege: Marktbreite bleibt bei 8/11.

2. Relative Stärke und Kapitalrotation
Matrix.

3. Thesen, Szenarien und Vorschau
These.

4. Technische Kandidaten und Trading
Kandidaten.

5. Portfolio-Auswirkung
Portfolio.
"""
    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert len(comparison["unveraendert"]) == 1


def test_new_delta_claim_already_present_outside_previous_delta_is_rejected():
    previous = report([]).replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: Marktbreite bleibt bei 8/11.",
        1,
    )
    current = with_verified_status(report([
        "1. [NEU] Marktbreite bleibt bei 8/11."
    ]))
    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == ["Marktbreite bleibt bei 8/11."]
    findings = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("bereits enthalten oder ihm zu ähnlich" in item for item in findings), findings


def test_cboe_volatility_index_parenthesized_ticker_is_bound_to_vix_metric():
    claim = "Der Cboe Volatility Index (^VIX) liegt bei 23.77."
    assert radar._trading_radar_kennzahlwerte(claim, "VIX_INDEX") == [23.77]
    assert radar._trading_radar_erkannte_kennzahlen(claim) == [("VIX_INDEX", 23.77)]


def test_cboe_volatility_index_delta_is_not_misclassified_as_new_when_predecessor_contains_it():
    previous = report([]).replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: Der Cboe Volatility Index (^VIX) liegt bei 23.77.",
        1,
    )
    current = with_verified_status(report([
        "1. [NEU] Der Cboe Volatility Index (^VIX) liegt bei 23.77."
    ]))

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)

    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == []
    assert len(comparison["unveraendert"]) == 1
    assert comparison["unveraendert"][0]["aussage"] == (
        "Der Cboe Volatility Index (^VIX) liegt bei 23.77."
    )


def _five_part_metals_report(section_one: str, section_two: str, section_three: str = "", section_four: str = "") -> str:
    return f"""1. Gesamtmarkt und Marktregime
{section_one}

2. Relative Stärke und Kapitalrotation
{section_two}

3. Thesen, Szenarien und Vorschau
{section_three}

4. Technische Kandidaten und Trading
{section_four}

5. Portfolio-Auswirkung
Keine Auswirkungen.
"""



def test_generic_real_yield_in_zinsen_dollar_slot_gets_verified_dfii10_provenance():
    macro_text = (
        "Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    report_text = (
        "Marktregime-Datenstichtag: 2026-12-22\n"
        "- Zinsen / Dollar: Restriktiv / Stark. Belege: Realzins bei 2.81 %.\n"
    )

    normalized = radar._trading_radar_tips_real_yield_provenienz_synchronisieren(
        report_text, macro_text
    )

    assert (
        "Realzins (10Y TIPS) bei 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)"
    ) in normalized
    assert radar._trading_radar_validate_tips_real_yield_against_macro_source(
        normalized, macro_text
    ) == []


def test_generic_real_yield_outside_zinsen_dollar_slot_is_not_silently_bound():
    macro_text = (
        "Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    report_text = (
        "Marktregime-Datenstichtag: 2026-12-22\n"
        "- Szenario: Realzins bei 2.81 %.\n"
    )

    normalized = radar._trading_radar_tips_real_yield_provenienz_synchronisieren(
        report_text, macro_text
    )

    assert normalized == report_text
    errors = radar._trading_radar_validate_tips_real_yield_against_macro_source(
        normalized, macro_text
    )
    assert len(errors) == 1
    assert "weicht von der aktuellen FRED-DFII10-Beobachtung ab" in errors[0]

def test_metal_quote_validator_does_not_borrow_unrelated_later_source_or_date():
    report_text = _five_part_metals_report(
        "Keine Snapshotdaten.",
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-23.",
        "Thesen ohne Metallkurse.",
        "Gold Future (GC=F) bei 3784.80, Silber Future (SI=F) "
        "bei 45.68, Quelle: Yahoo Finance, Datenstichtag: 2026-12-11.",
    )
    assert radar._trading_radar_validate_precious_metal_futures_consistency(report_text) == []


def test_metal_quote_validator_still_rejects_unprovenanced_conflicting_value():
    report_text = _five_part_metals_report(
        "Keine Snapshotdaten.",
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-23.",
        "Thesen ohne Metallkurse.",
        "Gold Future (GC=F) bei 3784.80, Silber Future (SI=F) bei 45.68.",
    )
    errors = radar._trading_radar_validate_precious_metal_futures_consistency(report_text)
    assert len(errors) == 2
    assert any("GC=F" in error and "provenienz" in error.casefold() for error in errors)
    assert any("SI=F" in error and "provenienz" in error.casefold() for error in errors)


def test_metal_quote_validator_rejects_two_prices_with_same_data_date():
    report_text = _five_part_metals_report(
        "Keine Snapshotdaten.",
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-23.",
        "Keine Metallkurse in Thesen.",
        "Gold Future (GC=F) bei 3784.80, Silber Future (SI=F) bei 45.68, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-23.",
    )
    errors = radar._trading_radar_validate_precious_metal_futures_consistency(report_text)
    assert len(errors) == 2
    assert all("selben Datenstichtag" in error for error in errors)


def test_metal_quote_validator_accepts_distinct_fully_dated_quotes():
    report_text = _five_part_metals_report(
        "Keine Snapshotdaten.",
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-23.",
        "Keine Metallkurse in Thesen.",
        "Gold Future (GC=F) bei 3784.80, Silber Future (SI=F) bei 45.68, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-11.",
    )
    assert radar._trading_radar_validate_precious_metal_futures_consistency(report_text) == []


def test_historical_sp500_thesis_value_is_explicitly_labelled_when_live_snapshot_conflicts():
    text = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix: S&P 500 ohne aktuelle Werte.
3. Thesen, Szenarien und Vorschau
Gegenbeleg: S&P 500 Schlusskurs 6974.08 (Datenstichtag: 2026-12-16).
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine Änderung.
"""
    marked = radar._trading_radar_historische_sp500_thesenwerte_kennzeichnen(text)
    assert "Historische Evidenz (Vorbericht; Datenstichtag 2026-12-16)" in marked
    assert "S&P 500 Schlusskurs 6974.08" in marked


def test_historical_sp500_marker_does_not_hide_same_day_or_undated_values():
    text = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; Datenstichtag: 2026-12-24; Status: SOURCE_CONFLICT.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix: S&P 500 ohne aktuelle Werte.
3. Thesen, Szenarien und Vorschau
Gegenbeleg: S&P 500 Schlusskurs 7000 (Datenstichtag: 2026-12-24).
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine Änderung.
"""
    marked = radar._trading_radar_historische_sp500_thesenwerte_kennzeichnen(text)
    assert "Historische Evidenz" not in marked


def test_single_position_ohlcv_exception_is_documented_but_not_a_global_finality_finding(tmp_path):
    import hashlib
    import json

    positions = tmp_path / "Offene_Positionen.csv"
    database = tmp_path / "historical_ohlcv.sqlite"
    positions.write_text("Ticker;Einstiegsdatum;Status\nPPFD.SG;2026-03-01;Offen\n", encoding="utf-8")
    database.write_bytes(b"verified database")
    manifest = {
        "schema_version": 1,
        "status": "COMPLETE_WITH_POSITION_EXCEPTIONS",
        "positions_file": str(positions),
        "positions_file_sha256": hashlib.sha256(positions.read_bytes()).hexdigest(),
        "database_file": str(database),
        "database_file_sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
        "checked_count": 1,
        "exception_count": 1,
        "exceptions": [{
            "ticker": "PPFD.SG",
            "rows": 80,
            "last_date": "2026-12-18",
            "quality_status": "INCOMPLETE",
            "reasons": ["LAST_3_BARS_NOT_VALID", "EXPECTED_SESSION_UNAVAILABLE"],
            "technical_status": "BLOCKED",
            "stop_tp_allowed": False,
        }],
        "unclassified_tickers": [],
    }
    manifest_path = tmp_path / "exceptions.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    validated, findings = radar._trading_radar_validate_position_exception_manifest(
        manifest_path
    )
    assert findings == []
    assert validated["exception_count"] == 1

    report_text = (
        "1. Gesamtmarkt und Marktregime\nMarktregime: neutral.\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix geprüft.\n"
        "3. Thesen, Szenarien und Vorschau\nThese geprüft.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nPPFD.SG bleibt im Portfolio.\n"
        "TRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    )
    noted = radar._trading_radar_position_exception_note(report_text, validated)
    assert "PPFD.SG: TECHNISCH GESPERRT" in noted
    assert "Stop/TP nicht zulässig" in noted
    assert noted.endswith("TRADING_RADAR_FACHLICH_FINAL=FINAL\n")


def test_position_exception_cannot_cover_an_active_technical_candidate(tmp_path):
    import hashlib
    import json

    positions = tmp_path / "Offene_Positionen.csv"
    database = tmp_path / "historical_ohlcv.sqlite"
    positions.write_text("Ticker;Einstiegsdatum;Status\nPPFD.SG;2026-03-01;Offen\n", encoding="utf-8")
    database.write_bytes(b"verified database")
    manifest = {
        "schema_version": 1,
        "status": "COMPLETE_WITH_POSITION_EXCEPTIONS",
        "positions_file": str(positions),
        "positions_file_sha256": hashlib.sha256(positions.read_bytes()).hexdigest(),
        "database_file": str(database),
        "database_file_sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
        "checked_count": 1,
        "exception_count": 1,
        "exceptions": [{
            "ticker": "PPFD.SG", "rows": 10, "last_date": "2026-12-18",
            "quality_status": "INCOMPLETE", "reasons": ["LAST_3_BARS_NOT_VALID"],
            "technical_status": "BLOCKED", "stop_tp_allowed": False,
        }],
        "unclassified_tickers": [],
    }
    manifest_path = tmp_path / "exceptions.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    candidate_report = """1. Gesamtmarkt und Marktregime
Marktregime: neutral.
2. Relative Stärke und Kapitalrotation
Matrix geprüft.
3. Thesen, Szenarien und Vorschau
These geprüft.
4. Technische Kandidaten und Trading
- Asset/Ticker: PPFD.SG (PPFD.SG)
- Statusgruppe: TECHNISCH PRÜFEN
5. Portfolio-Auswirkung
PPFD.SG bleibt im Portfolio.
"""
    _, findings = radar._trading_radar_validate_position_exception_manifest(
        manifest_path, report_text=candidate_report
    )
    assert any("aktive technische Kandidaten" in item for item in findings)


def test_complete_position_manifest_requires_zero_exceptions_and_valid_source_hashes(tmp_path):
    import hashlib
    import json

    positions = tmp_path / "Offene_Positionen.csv"
    database = tmp_path / "historical_ohlcv.sqlite"
    positions.write_text("Ticker;Einstiegsdatum;Status\nPPFD.SG;2026-03-01;Offen\n", encoding="utf-8")
    database.write_bytes(b"verified database")
    manifest = {
        "schema_version": 1,
        "status": "COMPLETE",
        "positions_file": str(positions),
        "positions_file_sha256": hashlib.sha256(positions.read_bytes()).hexdigest(),
        "database_file": str(database),
        "database_file_sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
        "checked_count": 1,
        "exception_count": 0,
        "exceptions": [],
        "unclassified_tickers": [],
    }
    manifest_path = tmp_path / "exceptions.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    validated, findings = radar._trading_radar_validate_position_exception_manifest(manifest_path)
    assert findings == []
    assert validated["status"] == "COMPLETE"


def test_clean_final_ohlcv_sync_does_not_require_exception_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manifest, findings = radar._trading_radar_validate_final_position_proof("complete")
    assert manifest is None
    assert findings == []


def test_exception_bearing_final_ohlcv_sync_still_requires_exception_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manifest, findings = radar._trading_radar_validate_final_position_proof(
        "complete_with_position_exceptions"
    )
    assert manifest is None
    assert any("fehlt" in item.lower() for item in findings)


def _canonical_metal_snapshot_v2():
    return """<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Snapshot-Vertrag: 2
- Gold (GC=F) bei 3564.20 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Silber (SI=F) bei 41.13 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Platin (PL=F) bei 2100.00 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium (PA=F) bei 1600.00 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"""


def test_public_metal_consistency_uses_actual_section_2_and_4_boundaries():
    report_text = _five_part_metals_report(
        _canonical_metal_snapshot_v2(),
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98; "
        "Quelle: Yahoo Finance; Datenstichtag: 2026-12-23.",
        "Thesen ohne Metallkurse.",
        "Gold Future (GC=F) bei 3564.20, Silber Future (SI=F) bei 41.13; "
        "Quelle: Yahoo Finance; Datenstichtag: 2026-12-29.",
    )
    errors = radar._trading_radar_validate_precious_metal_futures_consistency(report_text)
    assert len(errors) == 2, errors
    assert all("öffentlichem Abschnitt 2" in item for item in errors)
    assert all("öffentlichem Abschnitt 4" not in item for item in errors)


def test_public_metal_consistency_rejects_stale_value_in_actual_section_4():
    report_text = _five_part_metals_report(
        _canonical_metal_snapshot_v2(),
        "Aktuelle Snapshotkurse Gold Future (GC=F) bei 3564.20 und "
        "Silber Future (SI=F) bei 41.13; Quelle: Yahoo Finance; Datenstichtag: 2026-12-29.",
        "Thesen.",
        "Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98; "
        "Quelle: Yahoo Finance; Datenstichtag: 2026-12-23.",
    )
    errors = radar._trading_radar_validate_precious_metal_futures_consistency(report_text)
    assert len(errors) == 2, errors
    assert all("öffentlichem Abschnitt 4" in item for item in errors)


def test_public_metal_consistency_accepts_snapshot_values_in_sections_2_and_4():
    current = (
        "Gold Future (GC=F) bei 3564.20, Silber Future (SI=F) bei 41.13; "
        "Quelle: Yahoo Finance; Datenstichtag: 2026-12-29."
    )
    report_text = _five_part_metals_report(
        _canonical_metal_snapshot_v2(), current, "Thesen.", current
    )
    assert radar._trading_radar_validate_precious_metal_futures_consistency(report_text) == []


def test_predecessor_evidence_is_frozen_and_hash_bound_for_all_delta_stages():
    previous = report(["1. VIX bei 23.81."])
    original = (
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT,
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_CAPTURED,
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_SHA256,
    )
    try:
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT = None
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_CAPTURED = False
        radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_SHA256 = None
        assert radar._trading_radar_vorbericht_snapshot_setzen(previous) == previous
        assert radar._trading_radar_vorbericht_snapshot_abrufen() == previous
        assert radar._trading_radar_vorbericht_snapshot_setzen(previous) == previous
        with pytest.raises(RuntimeError, match="nicht ausgetauscht"):
            radar._trading_radar_vorbericht_snapshot_setzen(previous + "\nchanged")
        assert radar._trading_radar_vorbericht_snapshot_abrufen() == previous
    finally:
        (
            radar._TRADING_RADAR_VORBERICHT_SNAPSHOT,
            radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_CAPTURED,
            radar._TRADING_RADAR_VORBERICHT_SNAPSHOT_SHA256,
        ) = original


def test_public_current_metal_quote_requires_explicit_snapshot_source_and_date():
    report_text = _five_part_metals_report(
        _canonical_metal_snapshot_v2(),
        "Gold Future (GC=F) bei 3564.20 und Silber Future (SI=F) bei 41.13.",
        "Thesen.",
        "Keine weiteren Metallkurse.",
    )
    errors = radar._trading_radar_validate_precious_metal_futures_consistency(report_text)
    assert len(errors) == 2, errors
    assert all("nicht vollständig an den kanonischen Snapshot gebunden" in item for item in errors)


def test_explicitly_historical_metal_prices_are_separate_from_current_snapshot_quotes():
    report_text = _five_part_metals_report(
        _canonical_metal_snapshot_v2(),
        "Historische Gold Future (GC=F) Notierung bei 3607.30 und "
        "Silber Future (SI=F) bei 40.98; Quelle: Yahoo Finance; Datenstichtag: 2026-12-23.",
        "Thesen.",
        "Keine aktuellen Metallnotierungen.",
    )
    assert radar._trading_radar_validate_precious_metal_futures_consistency(report_text) == []
