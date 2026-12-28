"""Regression tests for degraded-but-safe FOMC calendar verification."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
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


market = _load_module("market_first_fomc_degraded_regression", ROOT / "trading_radar_market_first.py")
radar = _load_module("radar_fomc_degraded_regression", ROOT / "Trading_Radar_Alleinauswertung.py")
gate = _load_module("gate_fomc_degraded_regression", ROOT / "trading_radar_report_gate.py")
fixtures = _load_module(
    "gate_fomc_degraded_fixtures", ROOT / "tests" / "test_trading_radar_report_gate.py"
)

ANNUAL_CALENDAR_HTML = """<html><body>
<h4>2027 FOMC Meetings</h4>
<p>January</p><p>26-27</p>
<p>March</p><p>16-17</p>
<p>April</p><p>27-28</p>
<p>June</p><p>8-9</p>
<p>July</p><p>27-28</p>
<p>September</p><p>14-15</p>
<p>October</p><p>26-27</p><p>Monetary Policy Strategy Meeting</p>
<p>November</p><p>16-17</p>
<p>Note: Each two-day meeting is tentative until confirmed at the meeting immediately preceding it.</p>
<p>Last Update: December 09, 2026</p>
</body></html>"""

REVISED_SCHEDULE_HTML = """<html><body>
<h1>Federal Reserve announces revised tentative schedule of Federal Open Market Committee meetings in 2027</h1>
<p>The Committee plans to meet on the dates listed below to discuss monetary policy and will announce its policy decision as usual on the second day of each meeting, except the October 26-27 meeting. That meeting will be dedicated to the discussion of broad monetary policy strategy issues:</p>
<ul>
<li>January 26-27 (Tuesday-Wednesday)</li>
<li>March 16-17 (Tuesday-Wednesday)</li>
<li>April 27-28 (Tuesday-Wednesday)</li>
<li>June 8-9 (Tuesday-Wednesday)</li>
<li>July 27-28 (Tuesday-Wednesday)</li>
<li>September 14-15 (Tuesday-Wednesday)</li>
<li>October 26-27 (Tuesday-Wednesday)</li>
<li>November 16-17 (Tuesday-Wednesday)</li>
</ul>
</body></html>"""


class NotPublished:
    status_code = 404
    text = "Not Found"

    def __init__(self, url):
        self.url = url


class AnnualCalendar:
    status_code = 200
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    text = ANNUAL_CALENDAR_HTML


class RevisedScheduleRelease:
    status_code = 200
    url = (
        "https://www.federalreserve.gov/newsevents/pressreleases/"
        "monetary20261112a.htm"
    )
    text = REVISED_SCHEDULE_HTML


def requester_for_annual(url, **kwargs):
    if url == "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm":
        return AnnualCalendar()
    if url == RevisedScheduleRelease.url:
        return RevisedScheduleRelease()
    return NotPublished(url)


def test_annual_fed_calendar_confirms_tentative_decision_date_but_not_time():
    evidence = market._verify_fomc_official_source(
        date(2027, 1, 27), requester=requester_for_annual, event_kind="DECISION"
    )
    assert evidence.date_listed is True
    assert evidence.verified is False
    assert evidence.time_verified is False
    assert evidence.event_time is None
    assert evidence.timezone is None
    assert evidence.final_url == AnnualCalendar.url
    assert "Termin bleibt vorläufig" in evidence.detail
    assert "zweiten Sitzungstag" in evidence.detail
    november = market._verify_fomc_official_source(
        date(2027, 11, 17), requester=requester_for_annual, event_kind="DECISION"
    )
    assert november.date_listed
    assert market._is_trusted_fomc_date_listing_evidence(
        evidence, event_name="FOMC-Zinsentscheid", event_date="2027-01-27"
    )


def test_annual_fed_calendar_rejects_first_day_and_strategy_only_meeting():
    first_day = market._verify_fomc_official_source(
        date(2027, 1, 26), requester=requester_for_annual, event_kind="DECISION"
    )
    strategy_day = market._verify_fomc_official_source(
        date(2027, 10, 27), requester=requester_for_annual, event_kind="DECISION"
    )
    assert not first_day.date_listed
    assert not strategy_day.date_listed
    assert "Strategy Meeting" in strategy_day.detail or "kein eindeutiger" in strategy_day.detail


def test_run1480_betroffene_these_field_does_not_start_phantom_undated_event():
    report = """1. Gesamtmarkt und Marktregime
Ereignisradar:
- Ereignis: FOMC-Zinsentscheid
  Event-ID: FOMC_DECISION
  Datum: 2027-01-27
  Uhrzeit: NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)
  Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
  Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
  Zeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)
  Letzter Wert: NICHT VERFÜGBAR
  Konsens: NICHT VERFÜGBAR
- Betroffene These / Assetklasse / Offene Position: makro_zins_infrastruktur_2026 | Zinsen/Dollar | EUNL.DE
- Szenarien: Unter Konsens: Wachstum; Entsprechend Konsens: Fortsetzung; Über Konsens: Druck.
- Reaktionskanäle: US-Treasury-Yields, DXY.
- Bestätigung/Widerlegung: Bestätigung stützt die These.
- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt)
- Uhrzeit: NICHT VERFÜGBAR
- Zeitzone: NICHT VERFÜGBAR
- Kennzahl: NICHT VERFÜGBAR
- Berichtszeitraum: NICHT VERFÜGBAR
- Letzter Wert: NICHT VERFÜGBAR
- Konsens: NICHT VERFÜGBAR
2. Relative Stärke und Kapitalrotation
"""
    normalized, findings = market.normalize_event_section(
        report,
        today=date(2026, 12, 28),
        fomc_requester=requester_for_annual,
    )
    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" not in findings
    assert "- Ereignis: FOMC-Zinsentscheid" in normalized
    assert "- Betroffene These / Assetklasse / Offene Position:" in normalized


def test_run1480_actual_report_has_no_phantom_undated_event_after_normalization():
    report_path = (
        Path(__file__).parent / "fixtures" / "run1480"
        / "Trading_Radar_2026-12-28_NICHT_FINAL.txt"
    )
    report = report_path.read_text(encoding="utf-8")
    normalized, findings = market.normalize_event_section(
        report,
        today=date(2026, 12, 28),
        fomc_requester=requester_for_annual,
    )
    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" not in findings
    assert normalized.count("Event-ID: FOMC_DECISION") == 1


def test_annual_date_listing_is_not_trusted_without_revised_schedule_release():
    def annual_without_release(url, **kwargs):
        if url == "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm":
            return AnnualCalendar()
        return NotPublished(url)

    evidence = market._verify_fomc_official_source(
        date(2027, 1, 27), requester=annual_without_release, event_kind="DECISION"
    )
    assert not evidence.date_listed
    assert not evidence.verified
    assert "monetary20261112a.htm" in evidence.detail
    assert "HTTP 404" in evidence.detail


def test_annual_fed_calendar_does_not_claim_a_press_conference():
    evidence = market._verify_fomc_official_source(
        date(2027, 1, 27), requester=requester_for_annual, event_kind="PRESS_CONFERENCE"
    )
    assert not evidence.verified
    assert not evidence.date_listed
    assert evidence.event_time is None
    assert "separate Pressekonferenz" in evidence.detail or "Fed-Kalenderprüfung fehlgeschlagen" in evidence.detail


def test_normalizer_removes_unverified_clocks_and_keeps_fomc_as_warning():
    report = (
        "Datenstand: 2026-12-10T12:00:00Z\n"
        + (ROOT / "tests" / "fixtures" / "trading_radar_run48529650529_fomc_section.txt").read_text(
            encoding="utf-8"
        )
        + "\n4. Assetklassenvergleich\n"
        + "Assetklassenvergleich mit nachvollziehbaren Belegen und Gegenargumenten.\n"
    )
    normalized, findings = market.normalize_event_section(
        report,
        fomc_requester=requester_for_annual,
        today=date(2026, 12, 10),
    )
    decision = normalized.split("Event-ID: FOMC_DECISION", 1)[1].split(
        "Event-ID: FOMC_PRESS_CONFERENCE", 1
    )[0]
    press = normalized.split("Event-ID: FOMC_PRESS_CONFERENCE", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert "Federal Reserve preliminary annual meeting calendar" in decision
    assert "DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT" in decision
    assert "Uhrzeit: NICHT VERFÜGBAR" in decision
    assert "14:00" not in decision
    assert "Uhrzeit: NICHT VERFÜGBAR" in press
    assert "14:30" not in press
    assert "Zeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)" in decision
    assert "Zeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)" in press
    assert "Monatsende / Dezember 2026" not in decision
    assert "Zeitraum: Dezember 2026" not in press
    assert "Projektkalender" in press
    assert findings
    assert all(item.startswith("FOMC-") for item in findings)
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(findings)
    assert blockers == []
    assert len(warnings) >= 2


def test_only_fomc_calendar_availability_is_non_blocking_and_m08_accepts_explicit_unknown_time():
    blockers, warnings = radar._trading_radar_partition_event_quality_findings([
        "FOMC-Uhrzeit nicht live verifiziert; Datum im vorläufigen Fed-Jahreskalender aufgeführt",
        "FOMC-Ereignis nicht live gegen den offiziellen Fed-Kalender verifiziert",
        "Ereignis ohne Datum",
        "Ereignis ohne verifizierte Quelle",
        "FOMC-Datensatz enthält widersprüchliche Quellenangaben",
    ])
    assert len(warnings) == 2
    assert len(blockers) == 3

    warning_report = radar._trading_radar_ereignis_freigabepruefung_aktualisieren(
        "Berichtstext", [], warnings
    )
    assert "Ereignis-/Freigabehinweis: WARNUNG" in warning_report
    assert "Ereignis-/Freigabeprüfung: NICHT_FINAL" not in warning_report

    report = fixtures.report_fixture()
    old_event = (
        "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | "
        "Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9."
    )
    assert old_event in report
    date_only_event = """- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
Datum: 2027-01-27
Uhrzeit: NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Uhrzeit)
Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
Berichtszeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)
Letzter Wert: NICHT VERFÜGBAR
Konsens: NICHT VERFÜGBAR"""
    report = report.replace(old_event, date_only_event, 1)
    report = report.replace(
        "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL",
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
    )
    errors = gate.validate_report(report)
    assert not any(error.startswith("M-08:") for error in errors), errors


def test_total_fed_calendar_outage_downgrades_only_fomc_availability_to_warning():
    report = (
        "Datenstand: 2026-12-10T12:00:00Z\n"
        + (ROOT / "tests" / "fixtures" / "trading_radar_run48529650529_fomc_section.txt").read_text(
            encoding="utf-8"
        )
        + "\n4. Assetklassenvergleich\n"
    )

    def all_fed_sources_unavailable(url, **kwargs):
        return NotPublished(url)

    normalized, findings = market.normalize_event_section(
        report,
        fomc_requester=all_fed_sources_unavailable,
        today=date(2026, 12, 10),
    )
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(findings)
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert blockers == []
    assert len(warnings) == 1
    assert "14:00" not in event_section
    assert "14:30" not in event_section
    assert event_section.count("Uhrzeit: NICHT VERFÜGBAR") == 2
    assert "Datum: 2027-01-27" in event_section
    warning_report = radar._trading_radar_ereignis_freigabepruefung_aktualisieren(
        normalized, blockers, warnings
    )
    assert "Ereignis-/Freigabehinweis: WARNUNG" in warning_report
    assert "Ereignis-/Freigabeprüfung: NICHT_FINAL" not in warning_report

def test_unverified_fomc_minutes_are_a_hard_blocker_and_assumed_time_is_removed():
    report = """Datenstand: 2026-12-10T12:00:00Z
3. Ereignisradar
- Ereignis-Uhrzeit: 09.12.2026 14:00
Event-ID: FOMC_MINUTES
Datum: 2026-12-09
Uhrzeit: 14:00
Zeitzone: ET
Kennzahl: FOMC Minutes / Sitzungsprotokoll
Quelle: Federal Reserve, Projektkalender
Quellenprüfung: NICHT VERIFIZIERT (separater Minutes-Nachweis fehlt)

4. Assetklassenvergleich
Assetklassenvergleich mit nachvollziehbaren Belegen und Gegenargumenten.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 10)
    )
    event = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert "Uhrzeit: NICHT VERFÜGBAR" in event
    assert "Ereignis-Uhrzeit: FOMC Minutes / Sitzungsprotokoll" in event
    assert "14:00" not in event
    assert any(
        "FOMC-Minutes/Protokoll nicht über eine eigene offizielle" in item
        for item in findings
    )
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(findings)
    assert any("FOMC-Minutes/Protokoll" in item for item in blockers)
    assert warnings == []


def test_fomc_event_without_input_date_gets_calendar_date_but_not_assumed_clock():
    report = """Datenstand: 2026-12-10T12:00:00Z
3. Ereignisradar
- Ereignis: FOMC Zinsentscheid
Event-ID: FOMC_DECISION
Datum: NICHT VERFÜGBAR
Uhrzeit: 14:00
Zeitzone: ET
Quelle: Federal Reserve, Projektkalender

4. Assetklassenvergleich
Assetklassenvergleich mit nachvollziehbaren Belegen und Gegenargumenten.
"""
    normalized, findings = market.normalize_event_section(
        report, fomc_requester=requester_for_annual, today=date(2026, 12, 10)
    )
    event = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert "Uhrzeit: NICHT VERFÜGBAR" in event
    assert "14:00" not in event
    assert "Datum: 2027-01-27" in event
    assert "Federal Reserve preliminary annual meeting calendar" in event
    assert "DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT" in event
    assert "Termin bleibt vorläufig" in event
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(findings)
    assert blockers == []
    assert warnings


def test_event_without_date_and_verifiable_source_is_removed_not_a_finality_blocker():
    report = """3. Ereignisradar
- Ereignis: FOMC Member Barkin Speaks
Event-ID: FOMC_BARKIN_SPEAKS
Datum: NICHT VERFÜGBAR (kein verifizierbarer zukünftiger FOMC-Termin)
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Kennzahl: FOMC Member Barkin Speaks / Geldpolitische Rede
- Zeitraum: Dezember 2026
- Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt, ist nicht vertrauenswürdig oder nicht live verifiziert)

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(
        findings
    )

    assert "Barkin" not in event_section
    assert "FOMC_BARKIN_SPEAKS" not in event_section
    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in event_section
    assert blockers == []
    assert warnings == [
        "Ereignis ohne Datum und verifizierte Quelle entfernt"
    ]

    normalized_again, findings_again = market.normalize_event_section(
        normalized, today=date(2026, 12, 11)
    )
    assert normalized_again == normalized
    assert findings_again == []


def test_event_with_date_but_unverified_source_remains_a_hard_blocker():
    report = """3. Ereignisradar
- Ereignis: ADP Weekly Employment Change
Event-ID: ADP_EMPLOYMENT_CHANGE
Datum: 2026-12-08
Uhrzeit: NICHT VERFÜGBAR
Zeitzone: NICHT VERFÜGBAR
Kennzahl: ADP Weekly Employment Change
Berichtszeitraum: November 2026
Quelle: ForexFactory (LIVE)
Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(
        findings
    )

    assert "ADP_EMPLOYMENT_CHANGE" in event_section
    assert "Datum: 2026-12-08" in event_section
    assert "Ereignis ohne verifizierte Quelle" in blockers
    assert warnings == []


def test_fomc_speaker_with_unverified_input_date_is_removed_after_calendar_checks():
    report = """3. Ereignisradar
- Ereignis: FOMC Member Barkin Speaks
Event-ID: FOMC_BARKIN_SPEAKS
Datum: 2027-01-27
Uhrzeit: NICHT VERFÜGBAR
Zeitzone: NICHT VERFÜGBAR
Kennzahl: FOMC Member Barkin Speaks / Geldpolitische Rede
Quellenprüfung: NICHT VERIFIZIERT (kein offizieller Speaker-Nachweis)

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(
        findings
    )

    # The supplied date is not trusted for a speaker event and is removed by
    # the pre-existing FOMC calendar checks. The new rule then removes only
    # this now-undated, source-unverified placeholder.
    assert "Barkin" not in event_section
    assert "FOMC_BARKIN_SPEAKS" not in event_section
    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in event_section
    assert blockers == []
    assert warnings == [
        "Ereignis ohne Datum und verifizierte Quelle entfernt"
    ]


def test_empty_event_state_preserves_explanatory_intro_when_only_speaker_placeholder_is_removed():
    intro = "Hinweis: Geprüft werden ausschließlich relevante, belegbare Termine."
    report = f"""3. Ereignisradar
{intro}

- Ereignis: FOMC Member Barkin Speaks
Event-ID: FOMC_BARKIN_SPEAKS
Datum: NICHT VERFÜGBAR
Uhrzeit: NICHT VERFÜGBAR
Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]

    assert intro in event_section
    assert "Barkin" not in event_section
    assert "FOMC_BARKIN_SPEAKS" not in event_section
    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in event_section
    assert findings == ["Ereignis ohne Datum und verifizierte Quelle entfernt"]

    normalized_again, findings_again = market.normalize_event_section(
        normalized, today=date(2026, 12, 11)
    )
    assert normalized_again == normalized
    assert findings_again == []


def test_no_events_marker_still_discards_orphaned_placeholder_fields_before_marker():
    report = """3. Ereignisradar
- Uhrzeit: NICHT VERFÜGBAR
* Keine relevanten Ereignisse im geprüften Zeitraum.

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]

    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in event_section
    assert "Uhrzeit:" not in event_section
    assert findings == []


def test_no_events_marker_does_not_accept_unlabelled_fomc_speaker_title_as_preamble():
    report = """3. Ereignisradar
FOMC Member Barkin Speaks
* Keine relevanten Ereignisse im geprüften Zeitraum.

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )

    # An unlabelled speaker title is event content, not explanatory prose.
    # The explicit empty-state shortcut must therefore fail closed.
    assert "FOMC Member Barkin Speaks" in normalized
    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in normalized
    assert findings == [
        "Ereignis ohne Datum",
        "Ereignis ohne verifizierte Quelle",
    ]


def test_unverified_fomc_speaker_with_multiword_name_is_removed_without_event_id():
    report = """3. Ereignisradar
- Ereignis: FOMC Member Lael Brainard Speaks
Datum: NICHT VERFÜGBAR
Quelle: NICHT VERFÜGBAR
Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = market.normalize_event_section(
        report, today=date(2026, 12, 11)
    )
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    blockers, warnings = radar._trading_radar_partition_event_quality_findings(
        findings
    )

    assert "Lael Brainard" not in event_section
    assert "Keine relevanten Ereignisse im geprüften Zeitraum" in event_section
    assert blockers == []
    assert warnings == [
        "Ereignis ohne Datum und verifizierte Quelle entfernt"
    ]
