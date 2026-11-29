"""Regression tests for preserving already-dated FOMC event records."""

import trading_radar_market_first as radar


def test_future_explicitly_dated_fomc_record_preserves_status_and_unknown_fields(monkeypatch):
    report = """Datenstand: 2026-11-28T12:32:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Event-Name nicht aufgelöst (ID): Name nicht aufgelöst (FOMC_DECISION)
  Datum: 2026-12-09
  Quelle: Federal Reserve
  Uhrzeit: NICHT VERFÜGBAR
  Zeitzone: NICHT VERFÜGBAR
  Quellenprüfung: NICHT VERIFIZIERT — nicht live bestätigt
- Ereignis: FOMC-Zinsentscheid
  Datum: 2026-12-09
  Quelle: Federal Reserve
  Uhrzeit: NICHT VERFÜGBAR
  Zeitzone: NICHT VERFÜGBAR
  Quellenprüfung: NICHT VERIFIZIERT — nicht live bestätigt

4. Assetklassenvergleich
Marktbild.
"""
    calls = []

    def unsafe_enrichment(body, report_text, *args, **kwargs):
        calls.append((body, report_text))
        return body.replace("2026-12-09", "2026-12-10").replace(
            "Uhrzeit: NICHT VERFÜGBAR", "Uhrzeit: 14:00"
        ).replace("Quellenprüfung: NICHT VERIFIZIERT", "Quellenprüfung: LIVE_VERIFIZIERT")

    monkeypatch.setattr(radar, "_enrich_fomc_event", unsafe_enrichment)
    # Keep this regression deterministic and offline. The test asserts that an
    # unverified future record retains its unknown fields; a real HTTP 200 from
    # the Fed calendar is allowed to enrich those fields in production.
    monkeypatch.setattr(radar, "_verify_fomc_official_source", lambda *args, **kwargs: None)
    result, findings = radar.normalize_event_section(report)

    # A valid future date is preserved; it must not be silently rewritten.
    assert calls == []
    assert result.count("Ereignis: FOMC-Zinsentscheid") == 1
    assert result.count("Datum: 2026-12-09") == 1
    assert "Datum: 2026-12-10" not in result
    assert "Event-ID: FOMC_DECISION" in result
    assert "Event-Name nicht aufgelöst" not in result
    assert result.count("Uhrzeit: NICHT VERFÜGBAR") == 1
    assert result.count("Zeitzone: NICHT VERFÜGBAR") == 1
    assert "Quellenprüfung: NICHT VERIFIZIERT" in result
    assert "Quellenprüfung: LIVE_VERIFIZIERT" not in result
    assert "4. Assetklassenvergleich" in result
    assert any("nicht live" in item.lower() for item in findings)


def test_undated_fomc_record_still_allows_enrichment(monkeypatch):
    report = """3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Quelle: Federal Reserve

4. Assetklassenvergleich
Marktbild.
"""
    calls = []

    def safe_enrichment(body, report_text, *args, **kwargs):
        calls.append(True)
        return body + "\\nQuellenprüfung: NICHT VERIFIZIERT — Test\\n"

    monkeypatch.setattr(radar, "_enrich_fomc_event", safe_enrichment)
    radar.normalize_event_section(report)
    assert calls == [True]


def test_stale_explicit_fomc_date_is_replaced_by_next_calendar_event(monkeypatch):
    report = """Datenstand: 2026-11-28T12:32:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Event-Name nicht aufgelöst (ID): Name nicht aufgelöst (FOMC_DECISION)
  Datum: 2026-10-28
  Quelle: Federal Reserve
  Uhrzeit: 14:00
  Zeitzone: America/New_York
  Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC-Zinsentscheid
  Datum: 2026-10-28
  Quelle: Federal Reserve
  Uhrzeit: 14:00
  Zeitzone: America/New_York
  Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Marktbild.
"""
    calls = []

    def enrich(body, report_text, *args, **kwargs):
        calls.append((body, report_text))
        return (
            "- Ereignis: FOMC-Zinsentscheid\n"
            "Event-ID: FOMC_DECISION\n"
            "Datum: 2026-12-09\n"
            "Uhrzeit: 14:00\n"
            "Zeitzone: America/New_York\n"
            "Quelle: Federal Reserve official calendar\n"
            "Quellenprüfung: NICHT VERIFIZIERT — Testdiagnose\n"
        )

    monkeypatch.setattr(radar, "_enrich_fomc_event", enrich)
    monkeypatch.setattr(radar, "_verify_fomc_official_source", lambda *a, **k: None)
    result, _ = radar.normalize_event_section(report, today=__import__("datetime").date(2026, 11, 28))

    assert len(calls) == 1
    assert result.count("Ereignis: FOMC-Zinsentscheid") == 1
    assert "Datum: 2026-12-09" in result
    assert "Datum: 2026-10-28" not in result
    assert "Event-ID: FOMC_DECISION" in result
    assert "Event-Name nicht aufgelöst" not in result
    assert "4. Assetklassenvergleich" in result


def test_fomc_verification_failure_keeps_http_diagnostic(monkeypatch):
    report = """Datenstand: 2026-11-28T12:32:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Datum: 2026-10-28
  Event-Name nicht aufgelöst (ID): Name nicht aufgelöst (FOMC_DECISION)
  Quelle: Federal Reserve
  Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Marktbild.
"""
    requested = []

    class FailedResponse:
        status_code = 503
        text = ""

        def __init__(self, url):
            self.url = url

    def requester(url, **kwargs):
        requested.append(url)
        return FailedResponse(url)

    result, findings = radar.normalize_event_section(report, fomc_requester=requester)
    assert requested
    assert "Datum: 2026-12-09" in result
    assert "Datum: 2026-10-28" not in result
    assert "Fed-Verifikationsdiagnose" in result
    assert "HTTP 503" in result
    assert any("FOMC-Ereignis nicht live" in finding for finding in findings)


def test_stale_fomc_date_is_not_left_as_upcoming_when_calendar_has_no_future_event(monkeypatch):
    report = """Datenstand: 2026-11-28T12:32:00+00:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Datum: 2026-10-28
  Zeitraum: Sitzungstermin 2026-10-28
  Quelle: Federal Reserve
  Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Marktbild.
"""

    def no_future_event(body, report_text, *args, **kwargs):
        return body + "\nQuellenprüfung: NICHT VERIFIZIERT (kein passender zukünftiger Termin im Projektkalender)\n"

    monkeypatch.setattr(radar, "_enrich_fomc_event", no_future_event)
    monkeypatch.setattr(radar, "_verify_fomc_official_source", lambda *a, **k: None)
    result, findings = radar.normalize_event_section(report)
    assert "Datum: 2026-10-28" not in result
    assert "Datum: NICHT VERFÜGBAR (kein verifizierbarer zukünftiger FOMC-Termin)" in result
    assert "Zeitraum: Sitzungstermin 2026-10-28" not in result
    assert "4. Assetklassenvergleich" in result
    assert any("ohne Datum" in item for item in findings)


def test_mixed_fomc_decision_and_press_conference_use_separate_cutoffs(monkeypatch):
    from datetime import date

    report = """Datenstand: 2026-12-09T14:15:00-05:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Event-ID: FOMC_DECISION
  Datum: 2026-12-09
  Quelle: Federal Reserve
  Uhrzeit: 14:00
  Zeitzone: America/New_York
  Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC-Pressekonferenz
  Event-ID: FOMC_PRESS_CONFERENCE
  Datum: 2026-12-09
  Quelle: Federal Reserve
  Uhrzeit: 14:30
  Zeitzone: America/New_York
  Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Marktbild.
"""
    enriched_records = []

    def enrich_one_record(body, report_text, *args, **kwargs):
        enriched_records.append(body)
        assert "FOMC-Zinsentscheid" in body
        assert "FOMC-Pressekonferenz" not in body
        return body.replace("2026-12-09", "2027-01-27")

    monkeypatch.setattr(radar, "_enrich_fomc_event", enrich_one_record)
    monkeypatch.setattr(radar, "_verify_fomc_official_source", lambda *a, **k: None)

    result, _ = radar.normalize_event_section(report, today=date(2026, 12, 9))

    assert len(enriched_records) == 1
    assert "Datum: 2027-01-27" in result
    press_record = result.split("- Ereignis: FOMC-Pressekonferenz", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert "Datum: 2026-12-09" in press_record
    assert "Datum: NICHT VERFÜGBAR" not in press_record


def test_fomc_cutoff_fallback_uses_new_york_date_for_aware_timestamps():
    from datetime import date, datetime, timezone

    # 00:30 UTC on December 10 is still 19:30 ET on December 9.
    assert radar._fomc_cutoff_date(
        "Report without a Datenstand",
        "PRESS_CONFERENCE",
        today=datetime(2026, 12, 10, 0, 30, tzinfo=timezone.utc),
    ) == date(2026, 12, 9)
