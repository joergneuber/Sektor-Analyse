from datetime import datetime, timezone, timedelta
import json
import pytest
from trading_radar_market_first import normalize_event, deduplicate_events, classify_ohlcv_row, summarize_ohlcv_status

def _phase9_macro_block_text():
    return """### MAKROPHASE
Status: EINDEUTIG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Robustes Wachstum bei moderatem Preisdruck.
Stützende Evidenz: S&P 500 und Marktbreite am gemeinsamen Datenstichtag.
Gegenbelege: Erhöhte Realzinsen begrenzen die Sicherheit.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
"""



def test_event_missing_time_timezone_marked_once_and_not_verified():
    event = normalize_event({"name": "FOMC", "date": "2026-10-28", "source": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                             "source_verification": "LIVE_VERIFIZIERT — HTTP 200; Datum, FOMC und 14:00 Uhr im abgegrenzten offiziellen Kalenderbereich bestätigt (https://www.federalreserve.gov/newsevents/2026-october.htm; Abruf: https://www.federalreserve.gov/newsevents/2026-october.htm)",
                             "time": "NICHT VERFÜGBAR", "timezone": "NICHT VERFÜGBAR"})
    assert event["time"] is None
    assert event["timezone"] is None
    assert event["time_verified"] is False
    # A historical report diagnostic is not proof of an executed verifier.
    assert event["status"] == "INCOMPLETE"
    assert event["missing_required"] == ["source"]


def test_event_duplicates_are_collapsed():
    rows = [{"name": "CPI", "date": "2026-11-12", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"},
            {"name": "CPI", "date": "2026-11-12", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"}]
    assert len(deduplicate_events(rows)) == 1


def test_event_deduplication_is_casefolded_and_preserves_first_record():
    first = {
        "event_id": "FOMC-Decision",
        "name": "Federal Reserve Rate Decision",
        "date": "2026-11-05",
        "source": "HTTPS://WWW.FEDERALRESERVE.GOV/newsevents/2026-November.htm",
    }
    duplicate = {
        "event_id": "fomc-decision",
        "name": "federal reserve rate decision",
        "date": " 2026-11-05 ",
        "source": "https://www.federalreserve.gov/newsevents/2026-November.htm",
    }

    result = deduplicate_events([first, duplicate])

    assert len(result) == 1
    assert result[0]["event_id"] == "FOMC-Decision"
    assert result[0]["name"] == "Federal Reserve Rate Decision"
    assert result[0]["source"] == first["source"]


def test_event_deduplication_normalizes_unicode_and_whitespace_only_for_key():
    rows = [
        {"event_id": "ＣＰＩ", "name": "  Core   CPI ", "date": "2026-11-05", "source": "BLS"},
        {"event_id": "cpi", "name": "core cpi", "date": "2026-11-05", "source": "bls"},
    ]
    assert len(deduplicate_events(rows)) == 1


def test_event_deduplication_does_not_casefold_case_sensitive_url_paths():
    rows = [
        {"event_id": "E1", "name": "CPI", "date": "2026-11-05", "source": "Official calendar (https://example.org/Calendar)"},
        {"event_id": "E1", "name": "CPI", "date": "2026-11-05", "source": "official calendar (https://example.org/calendar)"},
    ]
    assert len(deduplicate_events(rows)) == 2


@pytest.mark.parametrize(
    ("clock", "expected"),
    [
        ("2026-11-20T21:14:00+00:00", "2026-11-19"),  # 14 minutes after Friday close
        ("2026-11-20T21:15:00+00:00", "2026-11-20"),  # publication buffer elapsed
        ("2026-11-21T17:00:00+00:00", "2026-11-20"),  # Saturday
        ("2026-11-22T23:00:00+00:00", "2026-11-20"),  # Sunday
        ("2026-11-23T14:00:00+00:00", "2026-11-20"),  # Monday before close
        ("2026-11-23T21:16:00+00:00", "2026-11-23"),  # Monday after close + buffer
        ("2026-11-26T22:00:00+00:00", "2026-11-25"),  # Thanksgiving
        ("2026-11-27T18:00:00+00:00", "2026-11-25"),  # Black Friday before 13:15 ET
        ("2026-11-27T18:16:00+00:00", "2026-11-27"),  # Black Friday after early close + buffer
    ],
)
def test_completed_nyse_session_cutoff_uses_real_xnys_sessions(clock, expected):
    from trading_radar_market_first import _completed_nyse_session_cutoff

    assert _completed_nyse_session_cutoff(clock).isoformat() == expected


def test_completed_nyse_session_cutoff_fails_closed_on_calendar_runtime_error(monkeypatch):
    import exchange_calendars
    from trading_radar_market_first import _completed_nyse_session_cutoff

    def broken_calendar(_name):
        raise RuntimeError("calendar database unavailable")

    monkeypatch.setattr(exchange_calendars, "get_calendar", broken_calendar)
    with pytest.raises(RuntimeError, match="calendar database unavailable"):
        _completed_nyse_session_cutoff("2026-11-22T22:00:00+00:00")


def test_market_snapshot_fails_closed_when_xnys_calendar_is_unavailable(monkeypatch):
    import builtins
    from trading_radar_market_first import append_live_market_snapshot

    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: neutral.\nBasisszenario: neutral.\n"
        "2. Thesen-Update\n3. Ereignisradar\n"
        "4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    fetch_called = False
    original_import = builtins.__import__

    def import_without_exchange_calendar(name, *args, **kwargs):
        if name == "exchange_calendars":
            raise ImportError("calendar deliberately unavailable in regression test")
        return original_import(name, *args, **kwargs)

    def fetcher(_symbols):
        nonlocal fetch_called
        fetch_called = True
        raise AssertionError("fetcher must not run without a trusted session cutoff")

    monkeypatch.setattr(builtins, "__import__", import_without_exchange_calendar)
    output, findings = append_live_market_snapshot(
        report, fetcher=fetcher, as_of_time="2026-11-22T22:00:00+00:00"
    )

    assert output == report
    assert not fetch_called
    assert len(findings) == 1
    assert "NYSE-Kalenderfehler" in findings[0]
    assert "calendar deliberately unavailable" in findings[0]


def test_event_missing_required_fields_are_explicit():
    row = normalize_event({"name": "CPI"})
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["date", "source"]


def test_ohlcv_missing_stale_invalid_and_valid_are_separate():
    cutoff = datetime(2026, 10, 27, tzinfo=timezone.utc)
    base = {"open": 10, "high": 12, "low": 9, "close": 11, "volume": 100,
            "timestamp": "2026-10-26T00:00:00+00:00"}
    assert classify_ohlcv_row({**base, "close": None}, cutoff=cutoff) == "MISSING"
    assert classify_ohlcv_row({**base, "timestamp": "2026-09-01T00:00:00+00:00"}, cutoff=cutoff) == "STALE"
    assert classify_ohlcv_row({**base, "high": 8}, cutoff=cutoff) == "INVALID"
    assert classify_ohlcv_row(base, cutoff=cutoff) == "VALID"


def test_ohlcv_summary_counts_only_known_states():
    assert summarize_ohlcv_status(["VALID", "MISSING", "STALE", "INVALID"]) == {
        "INVALID": 1, "MISSING": 1, "STALE": 1, "VALID": 1, "TOTAL": 4}
    with pytest.raises(ValueError):
        summarize_ohlcv_status(["UNKNOWN"])



def test_fomc_event_is_enriched_from_project_calendar_and_official_source(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event
    import json
    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28", "2026-12-09"]}), encoding="utf-8")
    report = "Datenstand: 2026-10-28T04:29:51+00:00"
    body = "- **Ereignis 1:**\n- **Kennzahl:** FOMC Zinsentscheid\n- **Quelle:** Federal Reserve / fomc_termine.json\nUhrzeit: NICHT VERFÜGBAR"
    class FakeResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = "<html><body><table><tr><td>October 27-28, 2026</td><td>FOMC meeting</td><td>2:00 p.m. Press Conference 2:30 p.m.</td></tr></table></body></html>"
    result = _enrich_fomc_event(body, report, calendar, source_requester=lambda *a, **k: FakeResponse())
    assert "Datum: 2026-10-28" in result
    assert "Uhrzeit: 14:00" in result
    assert "America/New_York" in result
    assert "federalreserve.gov" in result
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in result
    assert "Event-ID: FOMC_DECISION" in result
    assert "Event-ID: FOMC_PRESS_CONFERENCE" not in result
    assert "Ereignis: FOMC Pressekonferenz" not in result
    assert "Uhrzeit: 14:30" not in result



def test_fomc_enrichment_verifies_only_the_requested_event_identity(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event, normalize_event_section
    import json

    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28"]}), encoding="utf-8")
    report = "Datenstand: 2026-10-28T04:29:51+00:00"
    body = "- Ereignis: FOMC-Zinsentscheid\n- Kennzahl: FOMC Zinsentscheid"

    class Response:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = "<table><tr><td>October 27-28, 2026</td><td>FOMC meeting</td><td>2:00 p.m. Press Conference 2:30 p.m.</td></tr></table>"

    results = {}
    enriched = _enrich_fomc_event(
        body, report, calendar, source_requester=lambda *a, **k: Response(),
        verification_results=results,
    )
    assert results[("2026-10-28", "DECISION")].event_id == "FOMC_DECISION"
    assert ("2026-10-28", "PRESS_CONFERENCE") not in results
    normalized, findings = normalize_event_section(
        "Datenstand: 2026-10-28T04:29:51+00:00\n"
        "3. Ereignisradar\n" + enriched + "\n4. Assetklassenvergleich\n",
        fomc_requester=lambda *a, **k: Response(),
    )
    assert normalized.count("- Ereignis: FOMC-Zinsentscheid") == 1
    assert normalized.count("- Ereignis: FOMC Pressekonferenz") == 0
    assert "Ereignis ohne verifizierte Quelle" not in findings

def test_fomc_page_wide_matches_cannot_verify_different_calendar_rows(tmp_path):
    from trading_radar_market_first import _verify_fomc_official_source
    from datetime import date
    class FakeResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = ("<table><tr><td>October 27-28, 2026</td><td>Other event</td><td>2:00 p.m.</td></tr>"
                "<tr><td>October 29, 2026</td><td>FOMC meeting</td><td>2:30 p.m.</td></tr></table>")
    verified, detail = _verify_fomc_official_source(
        date(2026, 10, 28), requester=lambda *a, **k: FakeResponse()
    )
    assert not verified
    assert "same" not in detail.lower() or "Kein einzelner" in detail


def test_fomc_press_conference_not_claimed_without_same_event_time(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event
    import json
    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28"]}), encoding="utf-8")
    report = "Datenstand: 2026-10-28T04:29:51+00:00"
    body = "- Ereignis: FOMC Zinsentscheid"
    class FakeResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = "<table><tr><td>October 27-28, 2026</td><td>FOMC meeting</td><td>2:00 p.m.</td></tr></table>"
    result = _enrich_fomc_event(body, report, calendar, source_requester=lambda *a, **k: FakeResponse())
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in result
    assert "Ereignis: FOMC Pressekonferenz" not in result
    assert "Event-ID: FOMC_DECISION" in result


def test_fomc_same_day_event_is_skipped_after_1400_new_york_time(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event
    import json
    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28", "2026-12-09"]}), encoding="utf-8")
    report = "Datenstand: 2026-10-28T19:00:00+00:00"
    body = "- Ereignis: FOMC Zinsentscheid"
    requested = []
    class FakeResponse:
        status_code = 200
        text = "<table><tr><td>December 8-9, 2026</td><td>FOMC meeting</td><td>2:00 p.m.</td></tr></table>"
        @property
        def url(self):
            return requested[-1]
    def requester(url, **kwargs):
        requested.append(url)
        return FakeResponse()
    result = _enrich_fomc_event(body, report, calendar, source_requester=requester)
    assert requested
    assert "2026-december.htm" in requested[0]
    assert "Datum: 2026-12-09" in result


def test_fomc_event_is_not_marked_verified_when_official_source_is_unavailable(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event, normalize_event_section
    import json
    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28"]}), encoding="utf-8")
    report = "### 1. Trading-Radar\nDatenstand: 2026-10-28T04:29:51+00:00\n### 2. Thesen-Update\n### 3. Ereignisradar\n"
    body = "- Ereignis: FOMC-Zinsentscheid\nKennzahl: FOMC\nQuelle: Federal Reserve"
    result = _enrich_fomc_event(body, report, calendar, source_requester=lambda *a, **k: (_ for _ in ()).throw(TimeoutError("offline")))
    assert "Quellenprüfung: NICHT VERIFIZIERT" in result
    whole = report + result + "\n### 4. Assetklassenvergleich\n"

    # The test models an unavailable official source. Keep the second
    # normalization pass offline as well; otherwise a successful real Fed
    # request can legitimately upgrade the event and make this test flaky.
    def offline_fed_requester(*args, **kwargs):
        raise TimeoutError("offline test fixture")

    _, findings = normalize_event_section(
        whole, fomc_requester=offline_fed_requester
    )
    assert any("nicht live" in finding.lower() for finding in findings)


def test_ohlcv_universe_gaps_are_not_a_blanket_report_veto():
    from trading_radar_market_first import validate_ohlcv_audit
    audit = {
        "status": "gaps", "universe_count": 862, "covered_count": 846,
        "missing_tickers": ["ADYEN.AS"], "stale_tickers": [],
        "recent_invalid_ohlcv_tickers": [],
        "affected_candidates": [{"ticker": "ADYEN.AS", "tradeability": "NICHT HANDELBAR"}],
    }
    assert validate_ohlcv_audit(audit) == []


def test_affected_candidate_is_downgraded_without_changing_other_candidate():
    from trading_radar_market_first import downgrade_ohlcv_affected_candidates
    report = """### 5. Technische Kandidaten
- **Asset/Ticker:** XPO, Inc. (XPO)
  - **Trigger:** Ausbruch
  - **Regel-/Datenstatus:** JETZT TECHNISCH PRÜFEN
- **Asset/Ticker:** Microsoft (MSFT)
  - **Trigger:** Ausbruch
  - **Regel-/Datenstatus:** JETZT TECHNISCH PRÜFEN

### 6. Portfolio & Risiko
"""
    audit = {"missing_tickers": ["XPO"], "stale_tickers": [], "recent_invalid_ohlcv_tickers": []}
    result = downgrade_ohlcv_affected_candidates(report, audit)
    xpo = result.split("Microsoft")[0]
    assert "NICHT HANDELBAR" in xpo
    assert "OHLCV-Datenhinweis" in xpo
    assert "JETZT TECHNISCH PRÜFEN" in result.split("Microsoft")[1]


def test_live_market_snapshot_adds_real_numeric_market_evidence():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({col: [100 + i * 0.2 for i in range(len(index))] for col in columns}, index=index)
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()
    report = "### 1. Trading-Radar\nMarktregime konstruktiv.\nIndizes/Marktbreite: Platzhalter.\n\n### 2. Thesen-Update\n"
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert not findings
    assert "Index S&P 500" in result
    assert "Marktbreite-Proxy: 11 von 11 gültigen Sektor-ETFs über eigenem SMA50" in result
    assert "Coverage 11/11" in result
    canonical_rows = [line for line in result.splitlines() if "SMA50-Sektorbreite:" in line]
    assert len(canonical_rows) == 2  # same observation in snapshot and Market-First field
    import re
    observations = [
        re.search(r"SMA50-Sektorbreite: (.*?nicht abgedeckt=[^.]+\.)", line).group(1)
        for line in canonical_rows
    ]
    assert len(set(observations)) == 1




def test_legacy_unmarked_snapshot_without_basisszenario_preserves_following_five_phase_block():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({col: [100 + i * 0.2 for i in range(len(index))] for col in columns}, index=index)
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()

    report = (
        "### 1. Trading-Radar\n"
        "**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**\n"
        "- Alter Snapshot-Wert, der ersetzt werden muss.\n"
        "Indizes/Marktbreite: 8/11.\n"
        "### MAKROPHASE\n"
        "Status: GEMISCHT\n"
        "Phase: \n"
        "Übergang nach: \n"
        "Kurzbegründung: widersprüchliche Evidenz.\n"
        "Stützende Evidenz: Quelle A.\n"
        "Gegenbelege: Quelle B.\n"
        "Datenlücken und Revisionen: Keine.\n"
        "Makro-Gate: GESPERRT\n"
        "### 2. Thesen-Update\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    assert "Alter Snapshot-Wert" not in result
    assert "Indizes/Marktbreite: Index S&P 500" in result
    assert "SMA50-Sektorbreite:" in result
    assert "### MAKROPHASE" in result
    assert "Status: GEMISCHT" in result
    assert "Kurzbegründung: widersprüchliche Evidenz." in result
    assert "Gegenbelege: Quelle B." in result
    assert "Makro-Gate: GESPERRT" in result
    assert result.count("**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**") == 1
    assert "Basisszenario:" not in result


def test_live_market_snapshot_populates_canonical_m02_fields_from_real_snapshot():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns}
    values[("^VIX", "Close")] = [18.0 + i * 0.01 for i in range(len(index))]
    values[("DX-Y.NYB", "Close")] = [101.0 + i * 0.01 for i in range(len(index))]
    data = pd.DataFrame(values, index=index)
    report = (
        "### 1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Dollar/Liquidität/Volatilität: M2-Geldmenge 23.413,90 Mrd. USD; Name nicht aufgelöst (VIX).\n"
        "### 2. Thesen-Update\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    risk = next(line for line in result.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:"))
    assert "VIX: 18.79" in risk
    assert "DXY: 101.79" in risk
    assert "Marktregime-Datenstichtag: 2026-09-18" in result


def test_live_market_snapshot_inserts_inside_section_one_with_decorated_heading():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({col: [100 + i * 0.2 for i in range(len(index))] for col in columns}, index=index)
    report = "### 1. Trading-Radar — Executive-Entscheidung\nMarktregime: konstruktiv.\n\n### 2. Thesen-Update (Register)\n"
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    assert result.index("**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**") < result.index("### 2. Thesen-Update")
    assert "Index S&P 500" in result.split("### 2. Thesen-Update")[0]
    assert result.count("**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**") == 1

    # Reprocessing must replace the previous snapshot, not duplicate it,
    # even when section 2 has a decorated heading suffix.
    repeated, repeated_findings = append_live_market_snapshot(
        result, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert repeated_findings == []
    assert repeated.count("**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**") == 1
    assert "### 2. Thesen-Update (Register)" in repeated


def test_market_first_audit_does_not_fail_only_on_portfolio_length():
    from trading_radar_neuauswertung import audit_market_first_content
    long_portfolio = "Position mit dokumentiertem Datenstand. " * 100
    report = f"""1 · Trading-Radar
Marktregime: risk-off. Indizes/Marktbreite: S&P 500 und Nasdaq schwach; Marktbreite rückläufig.
Zinsen/Renditen: Treasury-Renditen steigen. Dollar/Liquidität/Volatilität: Dollar und VIX ziehen an; Liquidität eng.
Basisszenario: defensives Marktbild.
2 · Thesen-Update
Thesen-Name: T1
Gegenbelege: Gewinne stabilisieren sich trotz schwacher Breite.
Alternative: Seitwärtsmarkt bei nachlassender Volatilität.
Bestätigungstrigger: Marktbreite verbessert sich über mehrere Sitzungen.
Invalidierungstrigger: S&P 500 fällt unter das letzte bestätigte Swing-Tief.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke zeigt Rotation aus Growth in Energie; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: Kandidat A
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: Kandidat B
Asset/Ticker: Beispiel AG (ABC)
Statusgruppe: AUF TRIGGER WARTEN
Trigger: Ausbruch über bestätigten Widerstand
Gegenargument: Volumen bestätigt den Ausbruch noch nicht
Regel-/Datenstatus: Watchlist; nicht freigegeben.
6 · Portfolio & Risiko
{long_portfolio}
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert not any("Portfolio-Abschnitt ist deutlich umfangreicher" in error for error in errors)


def test_market_first_audit_accepts_compact_risk_regime_with_numeric_market_evidence():
    from trading_radar_neuauswertung import audit_market_first_content

    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth 7/11 sectors above their 50-day averages.
Zinsen/Renditen: US 10Y Treasury yield 4.2%.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow across several sectors.
Alternative: sideways market if yields rise further.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energy outperforms growth; winners and losers diverge.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio impacts reviewed.
7 · MSCI-Vergleich
Comparison reviewed.
8 · Daten-/Prüfanhang
Data reviewed."""
    assert audit_market_first_content(report) == []


def test_market_first_audit_still_rejects_qualitative_only_rates_and_dollar_fields():
    from trading_radar_neuauswertung import audit_market_first_content

    report = """1 · Trading-Radar
Marktregime: risk-off.
Indizes/Marktbreite: S&P 500 breadth weakens across 7/11 sectors.
Zinsen/Renditen: Treasury yields stable across the curve.
Dollar/Liquidität/Volatilität: DXY stable and VIX lower, liquidity tight.
Basisszenario: defensive market conditions with weak breadth.
2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: earnings remain resilient despite weak breadth.
Alternative: sideways market if volatility fades.
Bestätigungstrigger: breadth improves across several sessions.
Invalidierungstrigger: S&P 500 falls below the last confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke shows rotation from growth into energy; winners and losers diverge.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Relevant impacts reviewed.
7 · MSCI-Vergleich
Comparison reviewed.
8 · Daten-/Prüfanhang
Data reviewed."""
    errors = audit_market_first_content(report)
    assert any("Zinsen/Renditen" in error for error in errors)
    assert any("Dollar/Liquidität/Volatilität" in error for error in errors)
    assert not any("Marktregime" in error for error in errors)

def test_market_first_audit_requires_fields_per_thesis_and_candidate():
    from trading_radar_neuauswertung import audit_market_first_content
    report = """1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
Basisszenario: selective risk-on.
2 · Thesen-Update
Thesen-Name: T-01
Begründung: Markt bleibt konstruktiv; Trigger und Alternative wurden irgendwo erwähnt.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: Beispiel AG (ABC).
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
Asset/Ticker: Beispiel AG (ABC)
Trigger: Ausbruch
Gegenargument: Volumen fehlt
Regel-/Datenstatus: Watchlist
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert any("Gegenbelege" in e for e in errors)
    assert any("Alternative" in e for e in errors)
    assert any("Bestätigungstrigger" in e for e in errors)
    assert any("Invalidierungstrigger" in e for e in errors)
    assert any("Statusgruppe" in e for e in errors)


def test_market_first_audit_accepts_structurally_complete_thesis_and_candidate():
    from trading_radar_neuauswertung import audit_market_first_content
    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: Beispiel AG (ABC).
Asset/Ticker: Beispiel AG (ABC)
Statusgruppe: AUF TRIGGER WARTEN
Trigger: Ausbruch über Widerstand
Gegenargument: Volumen bestätigt nicht
Regel-/Datenstatus: Watchlist, nicht freigegeben.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    assert audit_market_first_content(report) == []


def test_market_first_audit_accepts_four_explicitly_empty_candidate_groups():
    from trading_radar_neuauswertung import audit_market_first_content
    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    assert audit_market_first_content(report) == []


def test_market_first_audit_rejects_candidate_in_wrong_group():
    from trading_radar_neuauswertung import audit_market_first_content
    report = """1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
Basisszenario: selective risk-on.
2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
Asset/Ticker: Beispiel AG (ABC)
Statusgruppe: NICHT HANDELBAR
Trigger: Ausbruch über Widerstand
Gegenargument: Volumen bestätigt nicht
Regel-/Datenstatus: Watchlist.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert any("stimmt nicht mit der umgebenden Kandidatengruppe" in e for e in errors)


def test_market_first_audit_rejects_explicitly_empty_group_with_candidate():
    from trading_radar_neuauswertung import audit_market_first_content
    report = """1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
Basisszenario: selective risk-on.
2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
Asset/Ticker: Beispiel AG (ABC)
Statusgruppe: AUF TRIGGER WARTEN
Trigger: Ausbruch über Widerstand
Gegenargument: Volumen bestätigt nicht
Regel-/Datenstatus: Watchlist.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert any("als leer markiert" in e for e in errors)


def test_market_first_audit_accepts_markdown_group_headings_with_empty_markers():
    from trading_radar_neuauswertung import audit_market_first_content
    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
### JETZT TECHNISCH PRÜFEN
Keine Kandidaten.
### AUF TRIGGER WARTEN
0 Kandidaten
### EREIGNIS ABWARTEN
Explizit leer
### NICHT HANDELBAR
Keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    assert audit_market_first_content(report) == []


def test_market_first_audit_rejects_duplicate_candidate_group_headings():
    from trading_radar_neuauswertung import audit_market_first_content
    report = """1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
Basisszenario: selective risk-on.
2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert any("kommt mehrfach vor" in error for error in errors)


def test_market_first_audit_handles_optional_rejected_group_consistently():
    from trading_radar_neuauswertung import audit_market_first_content
    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesen-Name: T-01
Gegenbelege: breadth remains narrow.
Alternative: sideways market if yields rise.
Bestätigungstrigger: breadth improves for three sessions.
Invalidierungstrigger: S&P 500 closes below confirmed swing low.
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: keine Kandidaten.
AUF TRIGGER WARTEN: keine Kandidaten.
EREIGNIS ABWARTEN: keine Kandidaten.
NICHT HANDELBAR: keine Kandidaten.
### VERWERFEN / INVALIDIERT
Keine Kandidaten.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    assert audit_market_first_content(report) == []


def test_fomc_official_calendar_returns_separate_decision_and_press_evidence():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source

    html = """<html><head><title>October 2026</title></head><body>
    <h2>FOMC Meetings</h2><div>Time</div><div>Release Date(s)</div>
    <div>2:00 p.m.</div><div>FOMC Meeting</div>
    <div>Two-day meeting, October 27 - 28, 2026</div>
    <div>Press Conference</div><div>2:30 p.m.</div>
    <div>FOMC Press Conference</div><div>28</div>
    <h2>Beige Book</h2><div>2:00 p.m.</div>
    </body></html>"""

    class Response:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = html

    requester = lambda *a, **k: Response()
    decision = _verify_fomc_official_source(date(2026, 10, 28), requester=requester)
    press = _verify_fomc_official_source(
        date(2026, 10, 28), requester=requester, event_kind="PRESS_CONFERENCE"
    )
    assert decision.verified and decision.event_id == "FOMC_DECISION" and decision.event_time == "14:00"
    assert press.verified and press.event_id == "FOMC_PRESS_CONFERENCE" and press.event_time == "14:30"
    wrong_day = _verify_fomc_official_source(date(2026, 10, 27), requester=requester)
    assert not wrong_day.verified




def test_fomc_separate_press_row_is_bound_to_the_confirmed_meeting_end_date():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source

    class Response:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = """<html><title>October 2026</title><table>
        <tr><td>October 27 - 28</td><td>FOMC Meeting</td><td>2:00 p.m.</td></tr>
        <tr><td>28</td><td>FOMC Press Conference</td><td>2:30 p.m.</td></tr>
        </table></html>"""

    requester = lambda *a, **k: Response()
    decision = _verify_fomc_official_source(date(2026, 10, 28), requester=requester)
    press = _verify_fomc_official_source(
        date(2026, 10, 28), requester=requester, event_kind="PRESS_CONFERENCE"
    )
    wrong_day = _verify_fomc_official_source(
        date(2026, 10, 27), requester=requester, event_kind="PRESS_CONFERENCE"
    )
    assert decision.verified
    assert press.verified and press.event_id == "FOMC_PRESS_CONFERENCE"
    assert not wrong_day.verified

def test_fomc_decision_and_press_evidence_cannot_verify_each_other():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source, normalize_event

    class Response:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = "<tr><td>October 27-28, 2026</td><td>FOMC Meeting</td><td>2:00 p.m. Press Conference 2:30 p.m.</td></tr>"

    decision = _verify_fomc_official_source(date(2026, 10, 28), requester=lambda *a, **k: Response())
    press_event = normalize_event({
        "name": "FOMC Pressekonferenz", "date": "2026-10-28",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    }, verification_evidence=decision)
    assert press_event["source_verified"] is False
    press = _verify_fomc_official_source(
        date(2026, 10, 28), requester=lambda *a, **k: Response(), event_kind="PRESS_CONFERENCE"
    )
    press_event = normalize_event({
        "name": "FOMC Pressekonferenz", "date": "2026-10-28",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    }, verification_evidence=press)
    assert press_event["source_verified"] is True
    decision_event = normalize_event({
        "name": "FOMC-Zinsentscheid", "date": "2026-10-28",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    }, verification_evidence=press)
    assert decision_event["source_verified"] is False

def test_event_scenario_bullets_remain_in_same_event_record(monkeypatch):
    import trading_radar_market_first as market_first

    class FedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = "<html><title>October 2026</title><tr><td>October 27 - 28</td><td>FOMC Meeting</td><td>2:00 p.m.</td><td>2:30 p.m.</td></tr></html>"
    report = """Datenstand: 2026-10-27T12:00:00-04:00
3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
  Datum: 2026-10-28
  Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)
  Quellenprüfung: NICHT VERIFIZIERT — vorhandener Reporttext ist kein Prüfergebnis
  Uhrzeit: 14:00
  Zeitzone: America/New_York
  Kennzahl: Fed Funds Rate
  Zeitraum: Sitzungstermin 2026-10-28
  Letzter Wert: 3,75%-4,00%
  Konsens: 3,75%-4,00%
- Szenarien unter Konsens: unerwartete Zinssenkung
- Szenarien entsprechend Konsens: Korridor bleibt unverändert
- Szenarien über Konsens: unerwartete Zinserhöhung
- Reaktionskanäle: Anleihen, Devisen, Aktien

4. Assetklassenvergleich
"""
    result, findings = market_first.normalize_event_section(
        report, fomc_requester=lambda *a, **k: FedResponse()
    )
    assert result.count("- Ereignis: FOMC-Zinsentscheid") == 1
    assert not any("ohne Datum" in item or "ohne verifizierte Quelle" in item for item in findings)


def test_fomc_official_calendar_retries_canonical_month_url_after_http_error():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source

    requested = []
    class ErrorResponse:
        status_code = 403
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar"
        text = "blocked"

    class SuccessResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = """<html><head><title>Calendar December 2026</title></head><body>
        <h2>FOMC Meetings</h2><div>Time</div><div>Release Date(s)</div>
        <div>2:00 p.m.</div><div>FOMC Meeting</div>
        <div>Two-day meeting, December 8 - 9</div>
        <div>Press Conference</div><div>2:30 p.m.</div>
        <div>FOMC Press Conference</div><div>9</div>
        <h2>Beige Book</h2><div>2:00 p.m.</div>
        </body></html>"""

    def requester(url, **kwargs):
        requested.append(url)
        return ErrorResponse() if len(requested) == 1 else SuccessResponse()

    decision = _verify_fomc_official_source(date(2026, 12, 9), requester=requester)
    assert decision.verified
    assert len(requested) == 2
    assert "HTTP 403" in decision.detail
    press = _verify_fomc_official_source(
        date(2026, 12, 9), requester=lambda *a, **k: SuccessResponse(),
        event_kind="PRESS_CONFERENCE",
    )
    assert press.verified
    assert press.event_id == "FOMC_PRESS_CONFERENCE"


def test_fomc_official_calendar_failure_diagnostic_includes_both_urls():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source

    requested = []
    def requester(url, **kwargs):
        requested.append(url)
        raise OSError("connection reset")

    verified, detail = _verify_fomc_official_source(date(2026, 12, 9), requester=requester)
    assert not verified
    assert len(requested) == 2
    assert "connection reset" in detail
    assert "2026-december.htm?view=calendar" in detail
    assert "2026-december.htm" in detail


def test_ohlcv_audit_accepts_complete_candidate_mapping_with_no_affected_candidates():
    from trading_radar_market_first import validate_ohlcv_audit
    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": [],
        "candidate_tickers_checked": ["AEP", "REGN"],
        "candidate_mapping_complete": True,
        "unmapped_candidate_tickers": [],
    }
    assert validate_ohlcv_audit(audit) == []


def test_ohlcv_audit_does_not_accept_empty_affected_list_without_mapping_proof():
    from trading_radar_market_first import validate_ohlcv_audit
    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": [],
        "candidate_tickers_checked": [],
        "candidate_mapping_complete": False,
        "unmapped_candidate_tickers": [],
    }
    findings = validate_ohlcv_audit(audit)
    assert any("Kandidaten-Mapping-Nachweis" in item for item in findings)


def test_ohlcv_audit_keeps_affected_candidate_rows_visible():
    from trading_radar_market_first import validate_ohlcv_audit
    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": ["AEP"],
        "candidate_tickers_checked": ["AEP", "REGN"],
        "candidate_mapping_complete": True,
        "unmapped_candidate_tickers": [],
    }
    assert validate_ohlcv_audit(audit) == []


def test_report_candidate_parser_reads_ticker_from_asset_ticker_field():
    import Trading_Radar_Alleinauswertung as report_module
    report = """# 5. Technische Kandidaten
- **Asset/Ticker**: American Electric Power Company, Inc. (AEP)
  - **Regel-/Datenstatus**: NICHT HANDELBAR

- **Asset/Ticker**: Regeneron Pharmaceuticals, Inc. (REGN)
  - **Regel-/Datenstatus**: NICHT HANDELBAR

# 6. Portfolio & Risiko
"""
    assert report_module._trading_radar_kandidaten_aus_abschnitt5(report) == ["AEP", "REGN"]


def test_report_candidate_parser_excludes_explicit_nontradable_archive_rows():
    import Trading_Radar_Alleinauswertung as report_module
    report = """# 5. Technische Kandidaten
- Asset/Ticker: Amazon.com, Inc. (AMZN)
  - Statusgruppe: JETZT TECHNISCH PRÜFEN
- Asset/Ticker: Paramount Global (PARA)
  - Statusgruppe: NICHT HANDELBAR
- Asset/Ticker: Sony Group Corporation (SONY)
  - Statusgruppe: VERWERFEN / INVALIDIERT
# 6. Portfolio & Risiko
"""
    assert report_module._trading_radar_kandidaten_aus_abschnitt5(report) == ["AMZN"]


def test_market_first_normalizer_adds_evidence_labels_and_groups_nontradable_records():
    from trading_radar_neuauswertung import normalize_market_first_report_structure, audit_market_first_content
    report = """# 1. Trading-Radar
**Hauptthese**: Moderate Marktstabilisierung.
- **Stärkste Belege**: S&P 500 stabil.
- **Wichtigste Gegenbelege**: Small Caps schwach.
- **Nächste beobachtbare Bestätigung/Invalidierung**: Qualitätshoch bestätigen; Rendite über 5,20% invalidiert.

Live-Marktbelege:
- Index S&P 500 (^GSPC): letzter Schluss 100; 1M +1%; 3M +2%.
- Volatilität VIX: 17.
- Dollar-Proxy DXY: 102.
- US-10J-Rendite (^TNX): 5,00%.
- Marktbreite-Proxy: 8/11 Sektor-ETFs über 50-Tage-Durchschnitt.

# 2. Thesen-Update
**Thesen-ID**: TH-1
**Version**: 1
**Status**: BESTÄTIGT
**Begründung**: Defensive Rotation bleibt sichtbar.
**Gegenbelege**: Small Caps schwach.
**Alternative**: Rotation endet.
**Bestätigungstrigger**: Qualitäts-ETF überschreitet Hoch.
**Invalidierungstrigger**: Rendite über 5,20%.

# 3. Ereignisradar
Keine relevanten Ereignisse im geprüften Zeitraum.

# 4. Assetklassenvergleich
Aktien zeigen relative Stärke.

# 5. Technische Kandidaten
- **Asset/Ticker**: American Electric Power Company, Inc. (AEP)
  - **Trigger**: A-Status gemeldet, Setup nicht bestätigt.
  - **Einstieg**: NICHT VERFÜGBAR
  - **Stop**: NICHT VERFÜGBAR
  - **TP1**: NICHT VERFÜGBAR
  - **TP2**: NICHT VERFÜGBAR
  - **CRV**: NICHT VERFÜGBAR
  - **Gegenargument**: Levels fehlen.
  - **Regel-/Datenstatus**: NICHT HANDELBAR – Statusmeldung ist kein Kauf.

# 6. Portfolio & Risiko
Keine offenen Positionen.

# 7. MSCI-Vergleich
Kennzahlen nicht verfügbar.

# 8. Daten-/Prüfanhang
OHLCV-Abdeckung: 862/862; Status=gaps.
"""
    normalized = normalize_market_first_report_structure(report)
    assert "Indizes/Marktbreite:" in normalized
    assert "Dollar/Liquidität/Volatilität:" in normalized
    assert "Statusgruppe: NICHT HANDELBAR" in normalized
    findings = audit_market_first_content(normalized)
    assert not any("Kandidatengruppe" in finding or "Statusgruppe fehlt" in finding for finding in findings), findings



def test_market_first_audit_accepts_numeric_m2_as_liquidity_evidence():
    from trading_radar_neuauswertung import audit_market_first_content

    report = """1 · Trading-Radar
Marktregime: Restriktives, zinsgetriebenes Makroregime mit defensiver Rotation.
Indizes/Marktbreite: S&P 500 7/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt.
Zinsen/Renditen: US 10Y Treasury bei 5,00%.
Dollar/Liquidität/Volatilität: M2 bei 23.413,9 Mrd. USD (Stand 01.09.2026).
Basisszenario: Seitwärts bis moderat aufwärts bei erhöhtem Selektionsdruck.
2 · Thesen-Update
Keine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung.
3 · Ereignisradar
Keine relevanten Ereignisse im geprüften Zeitraum.
4 · Assetklassenvergleich
Relative Stärke: defensive Sektoren stärker, zyklische Segmente schwächer.
5 · Technische Kandidaten
JETZT TECHNISCH PRÜFEN: Keine Kandidaten
AUF TRIGGER WARTEN: Keine Kandidaten
EREIGNIS ABWARTEN: Keine Kandidaten
NICHT HANDELBAR: Keine Kandidaten
6 · Portfolio & Risiko
Portfolio-Risiken geprüft.
7 · MSCI-Vergleich
Benchmark-Vergleich geprüft.
8 · Daten-/Prüfanhang
Datenstand geprüft."""
    errors = audit_market_first_content(report)
    assert not any("Dollar/Liquidität/Volatilität" in error for error in errors)


def test_ohlcv_gaps_with_full_symbol_coverage_are_not_misreported_as_missing_symbols():
    from trading_radar_market_first import validate_ohlcv_audit

    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": [],
        "candidate_tickers_checked": [],
        "candidate_mapping_complete": False,
        "unmapped_candidate_tickers": [],
    }
    findings = validate_ohlcv_audit(audit)
    assert any("Datenqualitätsstatus 'gaps' trotz Symbolabdeckung 862/862" in item for item in findings)
    assert not any("Abdeckung nicht vollständig: 862/862" in item for item in findings)


def test_ohlcv_gaps_allow_explicit_zero_candidate_report_without_candidate_mapping():
    from trading_radar_market_first import validate_ohlcv_audit

    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": [],
        "candidate_tickers_checked": [],
        "candidate_mapping_complete": False,
        "unmapped_candidate_tickers": [],
    }
    assert validate_ohlcv_audit(audit, explicit_no_candidates=True) == []


def test_noncanonical_numbered_heading_does_not_get_swallowed_into_previous_section():
    import Trading_Radar_Alleinauswertung as production

    required = (
        "1. Trading-Radar",
        "2. Thesen-Update",
        "3. Ereignisradar",
        "4. Assetklassenvergleich",
        "5. Technische Kandidaten",
        "6. Portfolio & Risiko",
        "7. MSCI-Vergleich",
        "8. Daten-/Prüfanhang",
    )
    raw = """### 1. Trading-Radar
Marktüberblick.
### 2. Thesenkontinuität
Alter/abweichender Abschnittstitel.
### 3. Ereignisradar
Ereignisse.
### 4. Assetklassenvergleich
Rotation.
### 5. Technische Kandidaten
Keine Kandidaten.
### 6. Portfolio & Risiko
Risiko.
### 7. MSCI-Vergleich
Benchmark.
### 8. Daten-/Prüfanhang
Daten."""
    sections = production._gemini_radar_abschnitte(raw, required)
    assert "2. Thesen-Update" not in sections
    assert "Thesenkontinuität" not in sections["1. Trading-Radar"]
    retry = "### 2. Thesen-Update\nKeine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung."
    merged, missing = production._gemini_radar_abschnitte_zusammenfuehren(
        raw, retry, required, ["2. Thesen-Update"]
    )
    assert missing == []
    assert merged.count("### 2.") == 1
    assert "### 2. Thesen-Update" in merged
    assert "Thesenkontinuität" not in merged



def test_empty_candidate_groups_are_normalized_before_ohlcv_assessment():
    import Trading_Radar_Alleinauswertung as production
    from trading_radar_neuauswertung import normalize_market_first_report_structure
    from trading_radar_market_first import (
        report_explicitly_declares_no_technical_candidates,
        report_has_explicit_empty_candidate_groups,
        validate_ohlcv_audit,
    )

    report = """### 1. Trading-Radar
Marktregime: Restriktives Marktregime mit defensiver Rotation.
### 2. Thesen-Update
Keine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung.
### 3. Ereignisradar
Keine relevanten Ereignisse im geprüften Zeitraum.
### 4. Assetklassenvergleich
Relative Stärke: defensive Werte stärker als zyklische Werte.
### 5. Technische Kandidaten
Keine belastbaren technischen Kandidaten; keine Handelsfreigabe.
### 6. Portfolio & Risiko
Risiko geprüft.
### 7. MSCI-Vergleich
Benchmark geprüft.
### 8. Daten-/Prüfanhang
Daten geprüft."""
    normalized = normalize_market_first_report_structure(report)
    assert report_explicitly_declares_no_technical_candidates(normalized)
    assert report_has_explicit_empty_candidate_groups(normalized)
    assert production._trading_radar_kandidaten_aus_abschnitt5(normalized) == []

    audit = {
        "status": "gaps",
        "universe_count": 862,
        "covered_count": 862,
        "affected_candidates": [],
        "candidate_tickers_checked": [],
        "candidate_mapping_complete": False,
        "unmapped_candidate_tickers": [],
    }
    assert validate_ohlcv_audit(audit, explicit_no_candidates=True) == []


def test_relative_strength_matrix_uses_common_cutoff_and_identical_21_63_day_windows():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({
        col: [100.0 + i * (0.1 + j * 0.001) for i in range(len(index))]
        for j, col in enumerate(columns)
    }, index=index)
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()
    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "### 2. Thesen-Update\nThesenstatus: keine neue These.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    assert "Relative-Stärke-Matrix" in result
    assert "Gemeinsamer Datenstichtag: 2026-" in result
    for group in ("Indizes (absolute", "Regionen (absolute", "Sektoren (SPY-relative", "Anlageklassen (absolute"):
        assert group in result
    assert "Sektor-RS-Gewinner:" in result and "Sektor-RS-Verlierer:" in result and "Sektor-RS-Divergenz:" in result
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "1M " in matrix and "3M " in matrix
    assert "1M NICHT VERFÜGBAR" not in matrix


def test_live_snapshot_does_not_publish_a_second_treasury_conflict_record():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({col: [100.0] * len(index) for col in columns}, index=index)
    data[("^TNX", "Close")] = 4.99
    report = (
        "### 1. Trading-Radar\n10-jährige US-Treasury-Rendite: 5,0000%.\n"
        "### 2. Thesen-Update\nThesen.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    assert "GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN" not in result
    assert "QUELLENKONFLIKT: OFFEN" not in result
    assert "Makro-Wert:" not in result
    assert "Live-Wert:" not in result
    assert "10-jährige US-Treasury-Rendite: 5,0000%" in result
    # The snapshot may have no eligible ^TNX close for its risk-session cutoff;
    # regardless, it must not emit a second Makro/Live numeric conflict row.



def test_relative_strength_keeps_expected_session_when_one_core_ticker_is_stale():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.1 for i in range(len(index))] for col in columns},
        index=index,
    )
    # One core index is stale. It must be reported as a gap, not move the
    # common expected session backwards for every other index/region/sector.
    data[("^GSPC", "Close")] = pd.Series(
        [100.0 + i * 0.1 for i in range(len(index) - 1)], index=index[:-1]
    )
    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "### 2. Thesen-Update\nKeine neue These.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert "Relative-Stärke-Matrix" in result, f"findings={findings!r}; tail={result[-1000:]!r}"
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert findings == []
    assert f"Gemeinsamer Datenstichtag: {index[-1].date().isoformat()}T00:00:00+00:00" in matrix
    sp500 = next(line for line in matrix.splitlines() if "S&P 500 (^GSPC)" in line)
    assert "1M NICHT VERFÜGBAR" in sp500
    assert "kein Kurs exakt am gemeinsamen Stichtag" in sp500
    assert "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in result
    assert "Nasdaq (^IXIC) 1M +" in matrix
    assert "Russell 2000 (^RUT) 1M +" in matrix


def test_m02_uses_explicit_uup_proxy_when_spot_dxy_missing_on_core_cutoff():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
               "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD"]
    index = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns}, index=index)
    # Crypto must not move the core equity cutoff. Spot DXY is missing on that
    # date, so the UUP ETF is an explicitly named, same-date dollar proxy.
    data.loc[index[-1], ("DX-Y.NYB", "Close")] = float("nan")
    report = (
        "### 1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Dollar/Liquidität/Volatilität: M2-Liquidität wird beobachtet.\n"
        "### 2. Thesen-Update\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    assert "Marktregime-Datenstichtag: 2026-09-18" in result
    assert "Dollar-Proxy UUP (US-Dollar-ETF):" in result
    assert "Quelle: Yahoo Finance (UUP)" in result
    risk = next(line for line in result.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:"))
    assert "Dollarproxy:" in risk
    assert "DXY: NICHT VERFÜGBAR" not in risk


def test_event_date_is_never_promoted_from_period_even_when_period_contains_full_date():
    row = normalize_event({
        "name": "ADP Weekly Employment Change",
        "period": "Wöchentlich / In 2 Tagen (2026-11-17)",
        "source": "https://www.bls.gov/schedule/news_release/empsit.htm",
    })
    assert row["date"] is None
    assert row["date_valid"] is False
    assert row["status"] == "INCOMPLETE"
    assert "date" in row["missing_required"]
    assert row["period"] == "Wöchentlich / In 2 Tagen (2026-11-17)"


def test_event_section_never_promotes_a_date_from_period_fields():
    from trading_radar_market_first import normalize_event_section

    report = (
        "3. Ereignisradar\n"
        "- Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "- Kennzahl: ADP Weekly Employment Change\n"
        "- Zeitraum: Wöchentlich / In 2 Tagen (2026-11-17)\n"
        "- Quelle: https://www.bls.gov/schedule/news_release/empsit.htm\n"
        "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt, ist nicht vertrauenswürdig oder nicht live verifiziert)\n"
        "\n4. Assetklassenvergleich\nAktien und Anleihen werden verglichen.\n"
    )
    normalized, findings = normalize_event_section(report)
    assert "Datum: NICHT VERFÜGBAR" in normalized
    assert "Ereignis ohne Datum" in findings
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "Zeitraum: Wöchentlich / In 2 Tagen (2026-11-17)" in normalized

    relative = normalize_event({"name": "CPI", "period": "In 2 Tagen", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"})
    ambiguous = normalize_event({"name": "CPI", "period": "2026-11-17 bis 2026-11-18", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"})
    invalid = normalize_event({"name": "CPI", "period": "2026-02-30", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"})
    german = normalize_event({"name": "CPI", "period": "17.11.2026", "source": "https://www.bls.gov/schedule/news_release/cpi.htm"})
    assert relative["date"] is None
    assert ambiguous["date"] is None
    assert invalid["date"] is None
    assert german["date"] is None


def test_explicit_event_date_is_not_relabelled_as_inferred_from_period():
    from trading_radar_market_first import normalize_event_section

    report = (
        "Datenstand: 2026-11-16T12:00:00-05:00\n"
        "3. Ereignisradar\n"
        "- Ereignis: FOMC-Zinsentscheid\n"
        "- Datum: 2026-11-17\n"
        "- Zeitraum: Sitzungstermin 2026-11-17\n"
        "- Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt, ist nicht vertrauenswürdig oder nicht live verifiziert)\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(report)

    assert "Datum: 2026-11-17" in normalized
    assert "nicht live verifiziert" in normalized
    assert "DATUM AUS ZEITRAUM ÜBERNOMMEN" not in normalized
    assert "Ereignis ohne Datum" not in findings


def test_fred_observations_api_is_not_a_verified_release_calendar_source():
    from trading_radar_market_first import normalize_event_section

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: Initial Jobless Claims\n"
        "- Datum: 2026-11-19\n"
        "- Zeitraum: Wöchentlich\n"
        "- Quelle: https://api.stlouisfed.org/fred/series/observations\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(report)
    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "NICHT VERIFIZIERT" in normalized
    assert "LIVE_VERIFIZIERT" not in normalized


def test_explicit_event_date_is_confirmed_only_by_real_forexfactory_adapter():
    import json
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([{
            "id": "ff-123", "country": "USD", "date": "2026-11-17T13:15:00-05:00",
            "title": "ADP Employment Report", "time": "08:15am", "timezone": "America/New_York",
        }])
        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: ADP: ADP Employment Report\n"
        "- Datum: 2026-11-17\n"
        "- Zeitraum: November 2026\n"
        "- Quelle: ForexFactory (LIVE)\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT — Textmarker allein\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=lambda *a, **k: FFResponse()
    )
    assert findings == []
    assert "Datum: 2026-11-17" in normalized
    assert "ForexFactory LIVE adapter" in normalized
    assert "HTTP 200" in normalized



def test_event_section_uses_later_valid_date_after_unavailable_placeholder():
    import json
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([{
            "id": "ff-adp-20261208",
            "country": "USD",
            "date": "2026-12-08T08:15:00-05:00",
            "title": "ADP Weekly Employment Change",
        }])

        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: ADP Weekly Employment Change\n"
        "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "Uhrzeit: NICHT VERFÜGBAR\n"
        "Zeitzone: NICHT VERFÜGBAR\n"
        "Kennzahl: ADP Weekly Employment Change\n"
        "- Event-ID: ADP_EMPLOYMENT_CHANGE\n"
        "- Datum: 2026-12-08\n"
        "- Quelle: ForexFactory (LIVE)\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)\n"
        "\n4. Assetklassenvergleich\n"
    )

    from datetime import date

    normalized, findings = normalize_event_section(
        report,
        forexfactory_requester=lambda *a, **k: FFResponse(),
        today=date(2026, 12, 9),
    )

    assert findings == []
    assert "ForexFactory LIVE adapter" in normalized
    assert "LIVE_VERIFIZIERT" in normalized
    assert "Uhrzeit: 08:15" in normalized
    assert "Zeitzone: UTC-05:00" in normalized
    assert normalized.count("Datum: 2026-12-08") == 1
    assert "Datum: NICHT VERFÜGBAR" not in normalized


def test_event_section_rejects_conflicting_explicit_dates_without_live_lookup():
    from trading_radar_market_first import normalize_event_section

    def unexpected_request(*args, **kwargs):
        raise AssertionError("A conflicting event date must not trigger live lookup")

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: ADP Weekly Employment Change\n"
        "- Datum: 2026-12-08\n"
        "- Datum: 2026-12-09\n"
        "- Quelle: ForexFactory (LIVE)\n"
        "\n4. Assetklassenvergleich\n"
    )

    normalized, findings = normalize_event_section(
        report, forexfactory_requester=unexpected_request
    )

    assert "Ereignis mit widersprüchlichen Datumsangaben" in findings
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "LIVE_VERIFIZIERT" not in normalized


def test_unresolved_event_clock_headers_use_metric_for_live_forexfactory_verification():
    import json
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([
            {
                "id": "ff-adp-20261117", "country": "USD",
                "date": "2026-11-17T08:15:00-05:00",
                "title": "ADP Weekly Employment Change",
            },
            {
                "id": "ff-claims-20261119", "country": "USD",
                "date": "2026-11-19T08:30:00-05:00",
                "title": "Unemployment Claims",
            },
        ])

        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "- Ereignis-Uhrzeit: Name nicht aufgelöst (HEUTE) (2026-11-17)\n"
        "  - Zeitzone: UTC\n"
        "  - Kennzahl: ADP Weekly Employment Change\n"
        "  - Zeitraum: Aktuelle Berichtsperiode\n"
        "  - Datum: 2026-11-17\n"
        "  - Unter Konsens: Nachlassen des Lohndrucks\n"
        "  - Datum: NICHT VERFÜGBAR (Szenariofeld, kein eigener Termin)\n"
        "  - Quelle: ForexFactory (CACHE) / Makro-Datenpaket\n"
        "  - Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)\n"
        "- Ereignis-Uhrzeit: in 2 Tag(en) (2026-11-19)\n"
        "  - Zeitzone: UTC\n"
        "  - Kennzahl: Unemployment Claims (Initial Jobless Claims)\n"
        "  - Zeitraum: Wöchentlich\n"
        "  - Datum: 2026-11-19\n"
        "  - Entsprechend Konsens: Keine Überraschung\n"
        "  - Datum: NICHT VERFÜGBAR (Szenariofeld, kein eigener Termin)\n"
        "  - Quelle: ForexFactory (CACHE) / Makro-Datenpaket\n"
        "  - Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=lambda *a, **k: FFResponse()
    )

    assert findings == []
    assert normalized.count("ForexFactory LIVE adapter") == 2
    assert normalized.count("LIVE_VERIFIZIERT") == 2
    assert "Ereignis-Uhrzeit: ADP Weekly Employment Change (2026-11-17)" in normalized
    assert "Ereignis-Uhrzeit: Unemployment Claims (2026-11-19)" in normalized
    assert "Name nicht aufgelöst" not in normalized
    assert "in 2 Tag(en)" not in normalized
    assert normalized.count("Uhrzeit: 08:15") == 1
    assert normalized.count("Uhrzeit: 08:30") == 1
    assert normalized.count("Zeitzone: UTC-05:00") == 2
    assert normalized.count("Abrufzeit=") == 2
    assert "ForexFactory (CACHE)" not in normalized


def test_generic_numbered_event_resolves_unique_upcoming_forexfactory_event_without_date():
    import json
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([{
            "id": "ff-ism-20261201", "country": "USD",
            "date": "2026-12-01T10:00:00-05:00",
            "title": "ISM Manufacturing PMI", "period": "November 2026",
            "previous": "55.5", "forecast": "55.2",
        }])
        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "- **Ereignis 1**:\n"
        "  - Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "  - Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "  - Kennzahl: ISM Manufacturing PMI\n"
        "  - Zeitraum: Datenmonat 2026-10\n"
        "  - Letzter Wert: 55.5\n"
        "  - Konsens: NICHT VERFÜGBAR\n"
        "  - Quelle: ForexFactory (LIVE) / ISM\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report,
        forexfactory_requester=lambda *a, **k: FFResponse(),
        today=date(2026, 11, 29),
    )

    assert findings == []
    assert "Kennzahl: ISM Manufacturing PMI" in normalized
    assert "Datum: 2026-12-01" in normalized
    assert "Uhrzeit: 10:00" in normalized
    assert "Zeitzone: UTC-05:00" in normalized
    assert "Berichtszeitraum: November 2026" in normalized
    assert "Vorwert-Datenmonat: Datenmonat 2026-10" in normalized
    assert "Letzter Wert: 55.5" in normalized
    assert "Konsens: 55.2" in normalized
    assert "ForexFactory LIVE adapter" in normalized
    assert "Ereignis-Uhrzeit:" not in normalized
    assert "- Ereignis: ISM Manufacturing PMI" in normalized
    assert "Ereignis 1" not in normalized
    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" not in findings
    import trading_radar_report_gate as report_gate
    gate_errors = report_gate.validate_report(normalized)
    assert not any(error.startswith("M-08:") for error in gate_errors), gate_errors


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"country": "USD", "date": "2026-12-01T10:00:00-05:00", "title": "ISM Manufacturing PMI"},
         {"country": "USD", "date": "2026-12-02T10:00:00-05:00", "title": "ISM Manufacturing PMI"}],
        [{"country": "USD", "date": "2026-11-28T10:00:00-05:00", "title": "ISM Manufacturing PMI"}],
        [{"country": "EUR", "date": "2026-12-01T10:00:00-05:00", "title": "ISM Manufacturing PMI"}],
        [{"country": "USD", "date": "2026-12-01T10:00:00-05:00", "title": "ISM Manufacturing Prices"}],
        [{"country": "USD", "date": "2026-12-14T10:00:00-05:00", "title": "ISM Manufacturing PMI"}],
    ],
)
def test_forexfactory_name_only_resolution_fails_closed_without_one_unique_upcoming_usd_match(rows):
    import json
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps(rows)
        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n- **Ereignis 1**:\n"
        "  - Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "  - Kennzahl: ISM Manufacturing PMI\n"
        "  - Zeitraum: Datenmonat 2026-10\n"
        "  - Letzter Wert: 55.5\n"
        "  - Quelle: ForexFactory (LIVE)\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report,
        forexfactory_requester=lambda *a, **k: FFResponse(),
        today=date(2026, 11, 29),
    )

    assert "Ereignis ohne Datum" in findings
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "Datum: NICHT VERFÜGBAR" in normalized
    assert "LIVE_VERIFIZIERT" not in normalized
    assert "ForexFactory LIVE adapter" not in normalized


def test_forexfactory_http_200_wrong_event_or_date_is_not_evidence():
    import json
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([{"id": "x", "country": "USD", "date": "2026-11-18", "title": "CPI"}])
        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n- Ereignis: ADP Employment Report\n"
        "- Datum: 2026-11-17\n- Quelle: ForexFactory (LIVE)\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT\n\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=lambda *a, **k: FFResponse()
    )
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "NICHT VERIFIZIERT" in normalized



def test_forexfactory_calendar_url_alone_does_not_verify_event():
    row = normalize_event({
        "name": "ADP Employment Report", "date": "2026-11-17",
        "source": "https://www.forexfactory.com/calendar",
        "source_verification": "LIVE_VERIFIZIERT",
    })
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"



def test_fomc_mixed_decision_and_press_conference_record_is_not_classified():
    from trading_radar_market_first import _fomc_event_kind

    assert _fomc_event_kind("FOMC-Zinsentscheid") == "DECISION"
    assert _fomc_event_kind("FOMC Pressekonferenz") == "PRESS_CONFERENCE"
    assert _fomc_event_kind("FOMC-Zinsentscheid und FOMC Pressekonferenz") is None
    assert _fomc_event_kind("FOMC Minutes und FOMC Pressekonferenz") is None

def test_fomc_diagnostic_without_verifier_is_rejected_even_when_date_is_present():
    from trading_radar_market_first import normalize_event_section

    report = (
        "3. Ereignisradar\n- Ereignis: FOMC-Zinsentscheid\n"
        "- Datum: 2026-12-09\n"
        "- Quelle: Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT — HTTP 200; Datum bestätigt\n\n"
        "4. Assetklassenvergleich\n"
    )
    class BadResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm"
        text = "<html>October 2026; no matching meeting</html>"
    normalized, findings = normalize_event_section(
        report, fomc_requester=lambda *a, **k: BadResponse()
    )
    assert "FOMC-Ereignis nicht live" in " ".join(findings)
    assert "NICHT VERIFIZIERT" in normalized

def test_structured_event_normalizer_rejects_fred_observations_url_as_source():
    row = normalize_event({
        "name": "Initial Jobless Claims",
        "date": "2026-11-19",
        "source": "https://api.stlouisfed.org/fred/series/observations",
    })
    assert row["date"] == "2026-11-19"
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["source"]


def test_structured_event_normalizer_rejects_invalid_explicit_calendar_date():
    row = normalize_event({
        "name": "Initial Jobless Claims",
        "date": "2026-02-30",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
    })
    assert row["date_valid"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["date"]


def test_generic_untrusted_url_is_not_a_verified_event_source():
    row = normalize_event({
        "name": "CPI",
        "date": "2026-12-10",
        "source": "https://example.invalid/calendar",
    })
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["source"]


def test_event_source_requires_https_calendar_url_not_provider_name():
    from trading_radar_market_first import _is_verified_event_source

    assert _is_verified_event_source("https://www.bls.gov/schedule/news_release/empsit.htm")
    assert _is_verified_event_source("https://www.forexfactory.com/calendar")
    assert not _is_verified_event_source("FRED")
    assert not _is_verified_event_source("Yahoo Finance")
    assert not _is_verified_event_source("Official ADP Calendar")
    assert not _is_verified_event_source("https://evil.example/fred")
    assert not _is_verified_event_source("https://www.bls.gov:invalid/schedule/news_release/empsit.htm")
    assert not _is_verified_event_source("https://user@www.bls.gov/schedule/news_release/empsit.htm")
    assert not _is_verified_event_source("https://api.stlouisfed.org/fred/series/observations")


def test_event_with_explicit_date_but_provider_name_only_remains_incomplete():
    row = normalize_event({
        "name": "Initial Jobless Claims",
        "date": "2026-11-19",
        "source": "FRED",
    })
    assert row["date_valid"] is True
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["source"]


def test_generic_trusted_provider_calendar_source_keeps_existing_policy():
    row = normalize_event({
        "name": "CPI",
        "date": "2026-11-19",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
    })
    assert row["date_valid"] is True
    assert row["source_verified"] is True
    assert row["status"] == "READY"


def test_bare_live_verified_marker_is_not_accepted_as_fetch_evidence():
    row = normalize_event({
        "name": "CPI", "date": "2026-11-19",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    })
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"


def test_live_fetch_evidence_must_match_declared_source_and_calendar_path():
    for fetched_url in ("https://evil.example/calendar", "https://www.bls.gov/"):
        row = normalize_event({
            "name": "CPI", "date": "2026-11-19",
            "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
            "source_verification": f"LIVE_VERIFIZIERT — HTTP 200; Abruf: {fetched_url}",
        })
        assert row["source_verified"] is False
        assert row["status"] == "INCOMPLETE"


def test_trusted_calendar_url_without_live_verification_is_not_verified():
    from trading_radar_market_first import normalize_event

    row = normalize_event({
        "name": "ADP Employment Report",
        "date": "2026-11-17",
        "source": "https://www.forexfactory.com/calendar",
    })
    assert row["date_valid"] is True
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["source"]


def test_negative_wrapped_live_verification_marker_is_not_accepted():
    from trading_radar_market_first import _has_live_verification

    assert not _has_live_verification("NICHT LIVE_VERIFIZIERT")
    assert not _has_live_verification("Quelle NICHT VERIFIZIERT (vorher LIVE_VERIFIZIERT)")
    assert not _has_live_verification("Quelle wurde LIVE_VERIFIZIERT erwähnt")
    assert not _has_live_verification(
        "Name nicht aufgelöst (LIVE_VERIFIZIERT) — offizieller Kalender geprüft",
        "ForexFactory (LIVE)", event_name="ADP", event_date="2026-11-17",
    )


def test_event_header_narrative_date_is_not_promoted_to_explicit_event_date():
    from trading_radar_market_first import normalize_event_section

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: Initial Jobless Claims am 2026-11-19\n"
        "- Zeitraum: Wöchentlich\n"
        "- Quelle: https://www.dol.gov/newsroom/releases\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT — HTTP 200; Abruf: https://www.dol.gov/newsroom/releases\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(report)
    assert "Ereignis ohne Datum" in findings
    assert "Datum: NICHT VERFÜGBAR" in normalized
    assert "Initial Jobless Claims am 2026-11-19" in normalized
    assert "Datum: 2026-11-19" not in normalized


@pytest.mark.parametrize(
    "status",
    ["NICHT LIVE_VERIFIZIERT", "Quelle wurde LIVE_VERIFIZIERT erwähnt", "UNVERIFIZIERT"],
)
def test_event_verification_requires_positive_status_token_at_start(status):
    from trading_radar_market_first import normalize_event

    row = normalize_event({
        "name": "ADP Employment Report",
        "date": "2026-11-17",
        "source": "https://www.forexfactory.com/calendar",
        "source_verification": status,
    })
    assert row["source_verified"] is False
    assert row["status"] == "INCOMPLETE"


@pytest.mark.parametrize(
    "url",
    [
        "https://attacker@www.bls.gov/schedule/news_release/empsit.htm",
        "https://www.bls.gov:8443/schedule/news_release/empsit.htm",
        "https://www.bls.gov.evil.example/schedule/news_release/empsit.htm",
    ],
)
def test_event_source_rejects_credential_port_and_lookalike_hosts(url):
    from trading_radar_market_first import _is_verified_event_source

    assert _is_verified_event_source(url) is False


def test_narrative_date_in_event_title_is_not_promoted_to_release_date():
    from trading_radar_market_first import normalize_event

    row = normalize_event({
        "name": "CPI-Veröffentlichung (2026-12-10)",
        "period": "Dezember 2026",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
        "source_verification": "LIVE_VERIFIZIERT — HTTP 200; Abruf: https://www.bls.gov/schedule/news_release/cpi.htm",
    })
    assert row["date"] is None
    assert row["date_valid"] is False
    assert row["status"] == "INCOMPLETE"
    assert row["missing_required"] == ["date", "source"]


def test_project_forexfactory_live_stamp_requires_actual_adapter_evidence():
    from trading_radar_market_first import _is_verified_event_source, normalize_event

    assert _is_verified_event_source("ForexFactory (LIVE) / Makro-Datenpaket")
    assert not _is_verified_event_source("ForexFactory")
    assert not _is_verified_event_source("ForexFactory (CACHE)")

    event = normalize_event({
        "name": "ADP Weekly Employment Change",
        "date": "2026-11-17",
        "source": "ForexFactory (LIVE) / Makro-Datenpaket",
        "source_verification": "LIVE_VERIFIZIERT",
    })
    assert event["status"] == "INCOMPLETE"
    assert event["source_verified"] is False



def test_generic_live_evidence_requires_matching_event_date_and_exact_release_url():
    row = normalize_event({
        "name": "CPI-Veröffentlichung", "date": "2026-11-19",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
        "source_verification": (
            "LIVE_VERIFIZIERT — HTTP 200; Abruf: "
            "https://www.bls.gov/schedule/news_release/cpi.htm; "
            "bestätigt: CPI-Veröffentlichung am 2026-11-19"
        ),
    })
    assert row["source_verified"] is True
    assert row["status"] == "READY"

def test_live_verification_rejects_unrelated_same_host_release_page():
    from trading_radar_market_first import normalize_event

    event = normalize_event({
        "name": "CPI-Veröffentlichung",
        "date": "2026-11-19",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
        "source_verification": (
            "LIVE_VERIFIZIERT — HTTP 200; Abruf: "
            "https://www.bls.gov/schedule/news_release/empsit.htm"
        ),
    })
    assert event["source_verified"] is False
    assert event["status"] == "INCOMPLETE"
    assert "source" in event["missing_required"]


def test_live_verification_requires_matching_event_and_date_in_fetched_evidence():
    from trading_radar_market_first import normalize_event

    event = normalize_event({
        "name": "CPI-Veröffentlichung",
        "date": "2026-11-19",
        "source": "https://www.bls.gov/schedule/news_release/cpi.htm",
        "source_verification": (
            "LIVE_VERIFIZIERT — HTTP 200; Abruf: "
            "https://www.bls.gov/schedule/news_release/cpi.htm; "
            "bestätigt: Employment Situation am 2026-11-06"
        ),
    })
    assert event["source_verified"] is False
    assert event["status"] == "INCOMPLETE"


def test_fomc_month_page_exception_is_bound_to_event_month_and_name():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source, normalize_event

    class FedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar"
        text = "<html><title>December 2026</title><tr><td>December 8 - 9</td><td>FOMC Meeting</td><td>2:00 p.m.</td></tr></html>"

    evidence = _verify_fomc_official_source(
        date(2026, 12, 9), requester=lambda *a, **k: FedResponse()
    )
    valid = normalize_event({
        "name": "FOMC-Zinsentscheid", "date": "2026-12-09",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT — report text is not evidence",
    }, verification_evidence=evidence)
    forged = normalize_event({
        "name": "FOMC-Zinsentscheid", "date": "2026-12-09",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT — HTTP 200; Abruf: https://www.federalreserve.gov/newsevents/2026-december.htm",
    })
    wrong_event = normalize_event({
        "name": "US-Arbeitsmarktbericht", "date": "2026-12-09",
        "source": "Federal Reserve official calendar https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    }, verification_evidence=evidence)
    assert valid["source_verified"] is True
    assert forged["source_verified"] is False
    assert wrong_event["source_verified"] is False


def test_event_section_downgrades_same_host_but_wrong_release_page():
    from trading_radar_market_first import normalize_event_section

    report = """3. Ereignisradar
- Ereignis: CPI-Veröffentlichung
- Datum: 2026-11-19
- Quelle: https://www.bls.gov/schedule/news_release/cpi.htm
- Quellenprüfung: LIVE_VERIFIZIERT — HTTP 200; Abruf: https://www.bls.gov/schedule/news_release/empsit.htm

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(report)
    event_section = normalized.split("3. Ereignisradar", 1)[1].split("4. Assetklassenvergleich", 1)[0]
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "Quellenprüfung: NICHT VERIFIZIERT" in event_section
    assert "LIVE_VERIFIZIERT" not in event_section


def test_caller_constructed_evidence_object_is_not_accepted_as_live_proof():
    from trading_radar_market_first import _EventVerificationEvidence, normalize_event

    forged = _EventVerificationEvidence(
        kind="FOMC", event_id="FOMC_DECISION", event_name="FOMC Zinsentscheid",
        event_date="2026-12-09", event_time="14:00", timezone="America/New_York",
        requested_url="https://www.federalreserve.gov/newsevents/2026-december.htm",
        final_url="https://www.federalreserve.gov/newsevents/2026-december.htm",
        http_status=200, retrieved_at="2026-11-16T10:00:00+00:00",
        content_match=True, adapter="federal_reserve_month_calendar_verifier",
        response_sha256="not-a-real-response-hash", verified=True, detail="forged",
    )
    event = normalize_event({
        "name": "FOMC-Zinsentscheid", "date": "2026-12-09",
        "source": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "source_verification": "LIVE_VERIFIZIERT",
    }, verification_evidence=forged)
    assert event["source_verified"] is False
    assert event["status"] == "INCOMPLETE"


def test_generic_bls_live_verification_still_accepts_matching_real_fetch_evidence():
    """The ForexFactory/FOMC adapter changes must not disable other providers."""
    source = "https://www.bls.gov/schedule/news_release/cpi.htm"
    row = normalize_event({
        "name": "CPI", "date": "2026-11-19", "source": source,
        "source_verification": (
            "LIVE_VERIFIZIERT — HTTP 200; Abruf: " + source
            + "; Event: CPI am 2026-11-19"
        ),
    })
    assert row["source_verified"] is True
    assert row["status"] == "READY"


def test_fomc_event_identity_classifier_does_not_prefer_decision_when_ambiguous():
    from trading_radar_market_first import _fomc_event_kind

    assert _fomc_event_kind("FOMC-Zinsentscheid") == "DECISION"
    assert _fomc_event_kind("FOMC Pressekonferenz") == "PRESS_CONFERENCE"
    assert _fomc_event_kind("FOMC-Zinsentscheid und FOMC Pressekonferenz") is None



def test_fomc_press_conference_remains_same_day_at_1415_new_york_time(tmp_path):
    from trading_radar_market_first import _enrich_fomc_event
    import json

    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28", "2026-12-09"]}), encoding="utf-8")
    report = "Datenstand: 2026-10-28T18:15:00+00:00"  # 14:15 EDT
    body = "- Ereignis: FOMC Pressekonferenz"
    requested = []

    class Response:
        status_code = 200
        text = "<table><tr><td>October 27-28, 2026</td><td>FOMC meeting</td><td>2:00 p.m. Press Conference 2:30 p.m.</td></tr></table>"

        @property
        def url(self):
            return requested[-1]

    def requester(url, **kwargs):
        requested.append(url)
        return Response()

    result = _enrich_fomc_event(body, report, calendar, source_requester=requester)
    assert requested and "2026-october.htm" in requested[0]
    assert "Event-ID: FOMC_PRESS_CONFERENCE" in result
    assert "Datum: 2026-10-28" in result
    assert "Uhrzeit: 14:30" in result


@pytest.mark.parametrize(
    "cutoff_utc",
    ["2026-10-28T18:30:00+00:00", "2026-10-28T18:31:00+00:00"],
)
def test_fomc_press_conference_moves_to_next_meeting_at_or_after_1430_new_york_time(
    tmp_path, cutoff_utc
):
    from trading_radar_market_first import _enrich_fomc_event
    import json

    calendar = tmp_path / "fomc_termine.json"
    calendar.write_text(json.dumps({"termine": ["2026-10-28", "2026-12-09"]}), encoding="utf-8")
    report = f"Datenstand: {cutoff_utc}"  # 14:30 / 14:31 EDT
    body = "- Ereignis: FOMC Pressekonferenz"
    requested = []

    class Response:
        status_code = 200
        text = "<table><tr><td>December 8-9, 2026</td><td>FOMC meeting</td><td>2:00 p.m. Press Conference 2:30 p.m.</td></tr></table>"

        @property
        def url(self):
            return requested[-1]

    def requester(url, **kwargs):
        requested.append(url)
        return Response()

    result = _enrich_fomc_event(body, report, calendar, source_requester=requester)
    assert requested and "2026-december.htm" in requested[0]
    assert "Datum: 2026-12-09" in result


def test_fomc_press_row_day_30_is_not_matched_by_230pm_minute_digits():
    from datetime import date
    from trading_radar_market_first import _verify_fomc_official_source

    class Response:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-october.htm?view=calendar"
        text = """<html><title>October 2026</title><table>
        <tr><td>October 29-30, 2026</td><td>FOMC Meeting</td><td>2:00 p.m.</td></tr>
        <tr><td>2</td><td>FOMC Press Conference</td><td>2:30 p.m.</td></tr>
        </table></html>"""

    result = _verify_fomc_official_source(
        date(2026, 10, 30), requester=lambda *a, **k: Response(),
        event_kind="PRESS_CONFERENCE",
    )
    assert not result.verified


def test_combined_event_time_zone_label_is_a_field_not_a_new_event_record():
    from trading_radar_market_first import normalize_event_section
    report = """3. Ereignisradar
- Ereignis: ADP Weekly Employment Change
  - Datum: 2026-11-17
  - Quelle: ADP official calendar
  - Uhrzeit/Zeitzone: 08:15 America/New_York
  - Kennzahl: ADP Beschäftigungsänderung
  - Berichtszeitraum: November 2026
  - Letzter Wert: 42.000
  - Konsens: 35.000

4. Assetklassenvergleich
"""
    normalized, findings = normalize_event_section(report)
    assert findings == []
    assert normalized.count("Ereignis: ADP Weekly Employment Change") == 1
    assert normalized.count("Uhrzeit/Zeitzone:") == 1
    assert "4. Assetklassenvergleich" in normalized


def test_combined_event_time_zone_unavailable_is_preserved_as_one_field():
    from trading_radar_market_first import normalize_event_section
    report = """3. Ereignisradar
- Ereignis: ADP Weekly Employment Change
  - Datum: 2026-11-17
  - Quelle: ADP official calendar
  - Uhrzeit/Zeitzone: NICHT VERFÜGBAR
  - Kennzahl: ADP Beschäftigungsänderung
  - Berichtszeitraum: November 2026
  - Letzter Wert: NICHT VERFÜGBAR
  - Konsens: NICHT VERFÜGBAR

4. Assetklassenvergleich
"""
    normalized, findings = normalize_event_section(report)
    assert findings == []
    assert normalized.count("Ereignis: ADP Weekly Employment Change") == 1
    assert normalized.count("Uhrzeit/Zeitzone:") == 1


def test_fed_waller_speaker_adapter_verifies_official_calendar_and_utc_time():
    from datetime import date
    from trading_radar_market_first import (
        _is_trusted_event_evidence, _verify_fed_waller_speaker_event,
    )

    url = "https://www.federalreserve.gov/newsevents/2026-November.htm"
    html = """
    <html><body>
      <h3>November 2026</h3>
      <div>8:25 a.m.</div>
      <div>Speech - Governor Christopher J. Waller</div>
      <div>Welcoming Remarks</div>
      <div>At the College Fed Challenge Finals</div>
      <div>20</div>
    </body></html>
    """

    class Response:
        status_code = 200
        def __init__(self, requested_url):
            self.url = requested_url
            self.text = html

    evidence, detail = _verify_fed_waller_speaker_event(
        "FOMC Member Waller Speaks", requester=lambda requested_url, **k: Response(requested_url),
        today=date(2026, 11, 20),
    )
    assert evidence is not None
    assert evidence.event_date == "2026-11-20"
    assert evidence.event_time == "13:25"
    assert evidence.timezone == "UTC"
    assert _is_trusted_event_evidence(
        evidence, kind="FED_SPEAKER",
        event_name="FOMC Member Waller Speaks", event_date="2026-11-20",
    )
    assert "08:25 America/New_York" in detail
    assert "13:25 UTC" in detail


def test_event_normalizer_enriches_undated_waller_only_from_official_fed_calendar():
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    url = "https://www.federalreserve.gov/newsevents/2026-November.htm"
    html = """
    <html><body>
      <div>8:25 a.m.</div>
      <div>Speech - Governor Christopher J. Waller</div>
      <div>Welcoming Remarks</div>
      <div>At the College Fed Challenge Finals</div>
      <div>20</div>
    </body></html>
    """

    class Response:
        status_code = 200
        def __init__(self, requested_url):
            self.url = requested_url
            self.text = html

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: HEUTE | Zeitzone: UTC | Kennzahl: FOMC Member Waller Speaks | Zeitraum: Aktuell | Letzter Wert: NICHT VERFÜGBAR | Konsens: NICHT VERFÜGBAR | Quelle: ForexFactory
- Betroffene These/Assetklasse/konkrete offene Positionen: Zinsmärkte
- Datum: NICHT VERFÜGBAR
- Quellenprüfung: NICHT VERIFIZIERT
4. Assetklassenvergleich
"""
    normalized, findings = normalize_event_section(
        report,
        fed_speaker_requester=lambda requested_url, **kwargs: Response(requested_url),
        today=date(2026, 11, 20),
    )
    assert not findings
    assert "Datum: 2026-11-20" in normalized
    assert "Federal Reserve official calendar" in normalized
    assert "Uhrzeit: 13:25" in normalized
    assert "Zeitzone: UTC" in normalized
    assert "Kennzahl: FOMC Member Waller Speaks" in normalized
    assert "Quelle: ForexFactory" not in normalized
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in normalized


def test_live_snapshot_replaces_only_attached_vix_dxy_values_and_preserves_neighbor_numbers():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns}
    values[("^VIX", "Close")] = [18.0 + i * 0.01 for i in range(len(index))]
    values[("DX-Y.NYB", "Close")] = [100.0 + i * 0.02 for i in range(len(index))]
    data = pd.DataFrame(values, index=index)
    report = ("### 1. Trading-Radar\nMarktregime: konstruktiv.\nIndizes/Marktbreite: S&P stabil.\n"
              "Dollar/Liquidität/Volatilität: USD-Liquidität stabil; VIX NICHT VERFÜGBAR; Liquiditätsindikator 42; DXY 99,90; Treasury-Narrativ 4,5%.\n"
              "\n### 2. Thesen-Update\n")
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert not findings
    risk_line = next(line for line in result.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:"))
    assert risk_line.count("VIX:") == 1 and risk_line.count("DXY:") == 1
    assert "Liquiditätsindikator 42" in risk_line and "Treasury-Narrativ 4,5%" in risk_line
    assert "NICHT VERFÜGBAR" not in risk_line
    assert sum("- Volatilität VIX:" in line for line in result.splitlines()) == 1
    assert sum("- Dollar-Proxy DXY" in line for line in result.splitlines()) == 1
    second_pass, second_findings = append_live_market_snapshot(
        result, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert not second_findings
    second_risk_line = next(line for line in second_pass.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:"))
    assert second_risk_line == risk_line


def test_live_snapshot_ignores_legacy_insertion_anchor_and_normalizer_removes_old_blocks():
    import pandas as pd
    import re
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE",
        "XLU", "XLV", "XLY",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns}
    values[("^VIX", "Close")] = [18.0 + i * 0.01 for i in range(len(index))]
    values[("DX-Y.NYB", "Close")] = [100.0 + i * 0.02 for i in range(len(index))]
    data = pd.DataFrame(values, index=index)

    report = (
        "1. Trading-Radar\n"
        "Marktregime: konstruktiv.\n"
        "Indizes/Marktbreite: Marktbreite 8/11.\n"
        "Zinsen/Renditen: US 10Y Treasury bei 4,00%.\n"
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00.\n"
        "**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**\n"
        "- Altbestand, darf bei der Migration ersetzt werden.\n"
        "Basisszenario: BASISSZENARIO_DAUERHAFT_ERHALTEN.\n"
        "Positives Alternativszenario: POSITIVES_ALTERNATIVSZENARIO_DAUERHAFT_ERHALTEN.\n"
        "Negatives Alternativszenario: NEGATIVES_ALTERNATIVSZENARIO_DAUERHAFT_ERHALTEN.\n"
        "MAKROPHASE\n"
        "Status: EINDEUTIG\n"
        "Phase: Aufschwung\nSonderzustand: KEINER\n"
        "Übergang nach: \n"
        "Kurzbegründung: Robustes Wachstum bei moderatem Preisdruck.\n"
        "Stützende Evidenz: S&P 500 und Marktbreite 8/11.\n"
        "Gegenbelege: Erhöhte Realzinsen.\n"
        "Datenlücken und Revisionen: Keine bekannten Revisionen.\n"
        "Makro-Gate: FREIGEGEBEN\n\n"
        "2. Thesen-Update\nThesen-ID: T-1 | Version: 1 | Status: BESTÄTIGT.\n\n"
        "3. Ereignisradar\nKeine relevanten Ereignisse.\n\n"
        "4. Assetklassenvergleich\nRelative-Stärke-Matrix folgt.\n\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n\n"
        "6. Portfolio & Risiko\nKeine offenen Positionen.\n\n"
        "7. MSCI-Vergleich\nBenchmarkdaten.\n\n"
        "8. Daten-/Prüfanhang\nPrüfprotokoll.\n"
    )

    first, first_findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    second, second_findings = append_live_market_snapshot(
        first, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert not first_findings and not second_findings
    for marker in (
        "BASISSZENARIO_DAUERHAFT_ERHALTEN",
        "POSITIVES_ALTERNATIVSZENARIO_DAUERHAFT_ERHALTEN",
        "NEGATIVES_ALTERNATIVSZENARIO_DAUERHAFT_ERHALTEN",
    ):
        assert first.count(marker) == 1
        assert second.count(marker) == 1
    assert second.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert second.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END") == 1
    assert second.count("**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**") == 1
    assert second.index("NEGATIVES_ALTERNATIVSZENARIO_DAUERHAFT_ERHALTEN") < second.index(
        "TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START"
    ) < second.index("2. Thesen-Update")
    from trading_radar_neuauswertung import normalize_market_first_report_structure
    normalized = normalize_market_first_report_structure(second)
    for label in ("Basisszenario:", "Positives Alternativszenario:", "Negatives Alternativszenario:"):
        assert label not in normalized
    assert "MAKROPHASE" in normalized
    assert normalized.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    for number, title in enumerate(
        (
            "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
            "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang",
        ),
        start=1,
    ):
        assert re.search(rf"(?m)^{number}\. {re.escape(title)}$", second)


def test_pipe_delimited_forexfactory_event_header_is_normalized_and_live_verified():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = json.dumps([{
            "id": "adp-weekly-20261124",
            "country": "USD",
            "title": "ADP Weekly Employment Change",
            "date": "2026-11-24T14:15:00+01:00",
        }])

        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "* ADP Weekly Employment Change | 2026-11-24 | 14:15 MEZ | "
        "Erwartung: NICHT VERFÜGBAR | Quelle: ForexFactory.\n"
        "- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt)\n"
        "Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "* Auswirkung: Volatilität bei Zins-Assets; bestätigt die These bei hoher Arbeitsmarktaktivität.\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report,
        forexfactory_requester=lambda requested_url, **kwargs: Response(),
    )

    assert findings == []
    assert normalized.count("ADP Weekly Employment Change") >= 1
    assert "Datum: 2026-11-24" in normalized
    assert "Uhrzeit: 14:15" in normalized
    assert "Zeitzone: UTC+01:00" in normalized
    assert "ForexFactory LIVE adapter" in normalized
    assert "LIVE_VERIFIZIERT" in normalized
    assert "Auswirkung:" in normalized
    assert "Ereignis ohne Datum" not in findings


def test_live_snapshot_uses_core_market_session_not_weekend_crypto_and_falls_back_to_uup():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    business_dates = pd.date_range(end="2026-11-23", periods=80, freq="B", tz="UTC")
    sunday = pd.DatetimeIndex([pd.Timestamp("2026-11-22", tz="UTC")])
    index = business_dates.union(sunday).sort_values()
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {}
    for symbol in symbols:
        if symbol == "BTC-USD":
            series = pd.Series(float("nan"), index=index)
            series.loc[business_dates[-3]] = 90.0
            series.loc[sunday[0]] = 91.0
        else:
            series = pd.Series(float("nan"), index=index)
            series.loc[business_dates] = [100.0 + i * 0.25 for i in range(len(business_dates))]
        if symbol == "^VIX":
            series.loc[business_dates] = [18.0 + i * 0.01 for i in range(len(business_dates))]
        if symbol == "DX-Y.NYB":
            # Both index feeds stop on Friday; UUP is the only exact Monday proxy.
            series.loc[business_dates[-1]] = float("nan")
        if symbol == "UUP":
            series.loc[business_dates] = [25.0 + i * 0.01 for i in range(len(business_dates))]
        values[(symbol, "Close")] = series.to_numpy()
    data = pd.DataFrame(values, index=index, columns=columns)
    report = (
        "1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Indizes/Marktbreite: Marktbreite 8/11.\n"
        "Zinsen/Renditen: US 10Y Treasury bei 4,00%.\n"
        "Dollar/Liquidität/Volatilität: VIX NICHT VERFÜGBAR; DXY NICHT VERFÜGBAR; Liquiditätslage stabil.\n\n"
        "2. Thesen-Update\n\n3. Ereignisradar\nKeine relevanten Ereignisse.\n"
        "4. Assetklassenvergleich\n\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time="2026-11-24T05:30:00+00:00",
    )

    assert findings == []
    assert "Gemeinsamer Datenstichtag: 2026-11-23T00:00:00+00:00" in result
    assert "- Volatilität VIX:" in result and "Datenstichtag: 2026-11-23" in result
    assert "- Dollar-Proxy UUP (US-Dollar-ETF):" in result
    assert "Quelle: Yahoo Finance (UUP)" in result
    assert "Dollarproxy:" in next(
        line for line in result.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:")
    )
    assert "Datenlücke: kein Kurs exakt am gemeinsamen Stichtag" in result


def test_pipe_delimited_event_header_does_not_claim_live_verification_without_feed_match():
    import json
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = "[]"

        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "* ADP Weekly Employment Change | 2026-11-24 | 14:15 MEZ | Quelle: ForexFactory.\n"
        "- Datum: NICHT VERFÜGBAR\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt)\n"
        "Uhrzeit: NICHT VERFÜGBAR\n"
        "Zeitzone: NICHT VERFÜGBAR\n"
        "Kennzahl: NICHT VERFÜGBAR\n"
        "Berichtszeitraum: NICHT VERFÜGBAR\n"
        "* Auswirkung: Volatilität bei Zins-Assets.\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=lambda requested_url, **kwargs: Response()
    )

    assert "Datum: 2026-11-24" in normalized
    assert "Uhrzeit: 14:15" in normalized
    assert "Zeitzone: Europe/Berlin" in normalized
    assert "LIVE_VERIFIZIERT" not in normalized
    assert any("Ereignis ohne verifizierte Quelle" in item for item in findings)


def test_us_prefixed_forexfactory_events_bind_live_values_and_payload_provenance():
    from trading_radar_market_first import normalize_event_section

    class FFResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

        def __init__(self):
            self.text = json.dumps([
                {
                    "id": "eur-decoy",
                    "country": "EUR",
                    "date": "2026-11-25T08:30:00-05:00",
                    "title": "Prelim GDP q/q",
                    "previous": "9.9%",
                    "forecast": "9.9%",
                },
                {
                    "id": "usd-gdp",
                    "country": "USD",
                    "date": "2026-11-25T08:30:00-05:00",
                    "title": "Prelim GDP q/q",
                    "period": "Q3 2026",
                    "previous": "3.4%",
                    "forecast": "3.5%",
                    "actual": "4.3%",
                },
            ])

        def json(self):
            return json.loads(self.text)

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: US Prelim GDP q/q (Q3 2026)\n"
        "- Datum: 2026-11-25\n"
        "- Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: US Bruttoinlandsprodukt\n"
        "- Berichtszeitraum: HEUTE (2026-11-25)\n"
        "- Letzter Wert: 1.5% (Q2 2026)\n"
        "- Konsens: NICHT VERFÜGBAR\n"
        "- Quelle: ForexFactory LIVE\n"
        "- Istwert: NICHT VERFÜGBAR\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=lambda *_a, **_k: FFResponse()
    )

    assert findings == []
    assert "Uhrzeit: 08:30" in normalized
    assert "Zeitzone: UTC-05:00" in normalized
    assert "Berichtszeitraum: Q3 2026" in normalized
    assert "Letzter Wert: 3.4%" in normalized
    assert "Konsens: 3.5%" in normalized
    assert "Istwert: 4.3%" in normalized
    assert "Wert-Provenienz: ForexFactory JSON" in normalized
    assert "Payload-SHA256=" in normalized
    assert "ForexFactory LIVE adapter" in normalized


def test_ecb_non_monetary_council_meeting_is_verified_without_inventing_a_clock():
    from trading_radar_market_first import normalize_event_section

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body><div>25/11/2026</div>"
            "<div>Governing Council of the ECB: non-monetary policy meeting (in Frankfurt)</div>"
            "</body></html>"
        )

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: EZB-Rat Nicht-geldpolitische Sitzung\n"
        "- Datum: 2026-11-25\n"
        "- Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: UTC / MEZ\n"
        "- Kennzahl: Nicht-geldpolitische Sitzung des EZB-Rats\n"
        "- Berichtszeitraum: HEUTE (2026-11-25)\n"
        "- Letzter Wert: NICHT VERFÜGBAR\n"
        "- Konsens: NICHT VERFÜGBAR\n"
        "- Quelle: ECB official calendar\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, ecb_requester=lambda *_a, **_k: ECBResponse()
    )

    assert findings == []
    assert "ECB official calendar (https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html)" in normalized
    assert "Zeitzone: Europe/Berlin" in normalized
    assert "Berichtszeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)" in normalized
    assert "Uhrzeit: NICHT VERFÜGBAR" in normalized
    assert "LIVE_VERIFIZIERT" in normalized
    assert "Payload-SHA256=" in normalized


def test_ecb_non_monetary_event_without_date_resolves_earliest_unique_upcoming_official_entry():
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body>"
            "<li><span>24/02/2027</span> Governing Council of the ECB: non-monetary policy meeting (virtual)</li>"
            "<li><span>19/05/2027</span> Governing Council of the ECB: non-monetary policy meeting (virtual)</li>"
            "</body></html>"
        )

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: EZB-Rat Nicht-geldpolitische Sitzung\n"
        "- Datum: NICHT VERFÜGBAR\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: EZB-Rat Sitzung\n"
        "- Berichtszeitraum: NICHT VERFÜGBAR\n"
        "- Quelle: EZB offizieller Kalender\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, ecb_requester=lambda *_a, **_k: ECBResponse(), today=date(2026, 11, 29)
    )

    assert findings == []
    assert "Datum: 2027-02-24" in normalized
    assert "Zeitzone: Europe/Berlin" in normalized
    assert "ECB official calendar" in normalized
    assert "LIVE_VERIFIZIERT" in normalized
    assert "Ereignis ohne Datum" not in findings
    assert "Payload-SHA256=" in normalized


def test_ecb_name_only_resolution_fails_closed_on_duplicate_earliest_date():
    from datetime import date
    from trading_radar_market_first import _verify_ecb_governing_council_event

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body>"
            "<li><span>24/02/2027</span> Governing Council of the ECB: non-monetary policy meeting (virtual)</li>"
            "<li><span>24/02/2027</span> Governing Council of the ECB: non-monetary policy meeting (virtual)</li>"
            "</body></html>"
        )

    evidence, detail = _verify_ecb_governing_council_event(
        "EZB-Rat Nicht-geldpolitische Sitzung",
        requester=lambda *_a, **_k: ECBResponse(),
        today=date(2026, 11, 29),
    )
    assert evidence is None
    assert "2 exakt datums- und ereignisgebundene Treffer" in detail


def test_ecb_name_only_resolution_fails_closed_when_no_upcoming_calendar_entry_exists():
    from datetime import date
    from trading_radar_market_first import _verify_ecb_governing_council_event

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body><li><span>25/11/2026</span> Governing Council of the ECB: "
            "non-monetary policy meeting (virtual)</li></body></html>"
        )

    evidence, detail = _verify_ecb_governing_council_event(
        "EZB-Rat Nicht-geldpolitische Sitzung",
        requester=lambda *_a, **_k: ECBResponse(),
        today=date(2026, 11, 29),
    )
    assert evidence is None
    assert "0 exakt datums- und ereignisgebundene Treffer" in detail


def test_ecb_event_is_not_verified_when_date_and_event_are_not_in_same_calendar_context():
    from trading_radar_market_first import _verify_ecb_governing_council_event

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body><div>25/11/2026</div><div>Other meeting</div>"
            "<div>26/11/2026</div>"
            "<div>Governing Council of the ECB: non-monetary policy meeting (in Frankfurt)</div>"
            "</body></html>"
        )

    evidence, detail = _verify_ecb_governing_council_event(
        "EZB-Rat Nicht-geldpolitische Sitzung",
        "2026-11-25",
        requester=lambda *_a, **_k: ECBResponse(),
    )
    assert evidence is None
    assert "0 exakt datums- und ereignisgebundene Treffer" in detail


def test_fomc_calendar_does_not_masquerade_as_a_live_rate_or_futures_consensus_source():
    from trading_radar_market_first import normalize_event_section

    class FedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2026-december.htm"
        text = (
            "<html><body><table><tr><td>December 8-9, 2026</td>"
            "<td>FOMC Meeting</td><td>2:00 p.m.</td></tr></table></body></html>"
        )

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: FOMC Leitzinsentscheidung (Fed)\n"
        "- Datum: 2026-12-09\n"
        "- Ereignis-Uhrzeit: NICHT VERFÜGBAR\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: Fed Target Range\n"
        "- Zeitraum: 2026-12-09\n"
        "- Letzter Wert: 3.75%-4.00% (EFFR 3.88%)\n"
        "- Konsens: Hold 66%, Hike 34% (Impliziert aus Futures ZQ)\n"
        "- Quelle: Federal Reserve / FOMC Termine\n"
        "\n4. Assetklassenvergleich\n"
    )
    from datetime import date

    normalized, findings = normalize_event_section(
        report, fomc_requester=lambda *_a, **_k: FedResponse(),
        today=date(2026, 12, 9),
    )
    assert findings == []
    assert "Letzter Wert: NICHT VERFÜGBAR (Fed-Kalender bestätigt keinen vorherigen Zielkorridor)" in normalized
    assert "Konsens: NICHT VERFÜGBAR (keine separat live verifizierte Futures-Quelle)" in normalized
    assert "Unverifizierter Vorwert: 3.75%-4.00% (EFFR 3.88%)" in normalized
    assert "Unverifizierte Markterwartung: Hold 66%, Hike 34% (Impliziert aus Futures ZQ)" in normalized


def test_live_market_snapshot_uses_common_vix_dxy_close_after_nyse_early_close():
    """Black Friday's XNYS early close must not make the 17:00 ET DXY bar complete."""
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range(end="2026-11-27", periods=100, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {
        (symbol, "Close"): [100.0 + i * 0.1 for i in range(len(index))]
        for symbol in symbols
    }
    values[("^VIX", "Close")] = [18.0 + i * 0.1 for i in range(len(index))]
    values[("DX-Y.NYB", "Close")] = [100.0 + i * 0.1 for i in range(len(index))]
    data = pd.DataFrame(values, index=index, columns=columns)
    report = (
        "1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Indizes/Marktbreite: Marktbreite 8/11.\n"
        "Zinsen/Renditen: US 10Y Treasury bei 4,00%.\n"
        "Dollar/Liquidität/Volatilität: VIX NICHT VERFÜGBAR; DXY NICHT VERFÜGBAR.\n"
        "2. Thesen-Update\n\n3. Ereignisradar\nKeine relevanten Ereignisse.\n"
        "4. Assetklassenvergleich\n\n5. Technische Kandidaten\n"
    )

    # 19:58:28 UTC = 14:58:28 ET. VIX's 13:00 ET early close is complete,
    # but Yahoo DX-Y.NYB's 17:00 ET daily close is not. The latest common
    # completed observation is therefore the previous session, 2026-11-26.
    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda requested: data,
        as_of_time="2026-11-27T19:58:28+00:00",
    )

    assert findings == []
    assert "Marktregime-Datenstichtag: 2026-11-26" in result
    vix_line = next(line for line in result.splitlines() if line.startswith("- Volatilität VIX:"))
    dxy_line = next(line for line in result.splitlines() if line.startswith("- Dollar-Proxy DXY"))
    assert "Datenstichtag: 2026-11-26" in vix_line
    assert "Datenstichtag: 2026-11-26" in dxy_line
    assert "Datenstichtag: 2026-11-27" not in vix_line + dxy_line
    expected_index = index.get_loc(pd.Timestamp("2026-11-26", tz="UTC"))
    assert f": {18.0 + expected_index * 0.1:.2f} |" in vix_line
    assert f": {100.0 + expected_index * 0.1:.2f} |" in dxy_line
    # ^TNX must also use the common risk date, even though a newer XNYS bar
    # exists in the same response after the early close.
    tnx_line = next(line for line in result.splitlines() if line.startswith("- US-10J-Rendite ("))
    expected_tnx = 100.0 + expected_index * 0.1
    expected_tnx = expected_tnx / 10.0 if abs(expected_tnx) >= 10.0 else expected_tnx
    assert "Datenstichtag: 2026-11-26" in tnx_line
    assert f": {expected_tnx:.2f}% |" in tnx_line
    assert "VIX: 18.00" not in next(
        line for line in result.splitlines()
        if line.startswith("Dollar/Liquidität/Volatilität:")
    )



@pytest.mark.parametrize("event_date", ["2027-02-24", "24.02.2027", "2027-02-24T00:00:00+01:00"])
def test_ecb_explicit_iso_and_german_dates_are_all_verifiable(event_date):
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body>"
            "<li><span>24/02/2027</span> Governing Council of the ECB: "
            "non-monetary policy meeting (virtual)</li>"
            "</body></html>"
        )

    report = (
        "3. Ereignisradar\n"
        "- Ereignis: EZB-Rat Nicht-geldpolitische Sitzung\n"
        f"- Datum: {event_date}\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: EZB-Rat Sitzung\n"
        "- Berichtszeitraum: NICHT VERFÜGBAR\n"
        "- Quelle: EZB offizieller Kalender\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report,
        ecb_requester=lambda *_a, **_k: ECBResponse(),
        today=date(2026, 11, 29),
    )

    assert findings == []
    assert "LIVE_VERIFIZIERT" in normalized
    assert "Datum: NICHT VERFÜGBAR" not in normalized
    assert "Ort=virtual" in normalized

def test_ecb_datumlose_aufloesung_verwendet_berliner_kalendertag(monkeypatch):
    from datetime import datetime, timezone
    import trading_radar_market_first as radar

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2027, 2, 23, 23, 30, tzinfo=timezone.utc)
            return value.astimezone(tz) if tz is not None else value.replace(tzinfo=None)

    class ECBResponse:
        status_code = 200
        url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        text = (
            "<html><body>"
            "<li><span>23/02/2027</span> Governing Council of the ECB: "
            "non-monetary policy meeting (Frankfurt)</li>"
            "<li><span>24/02/2027</span> Governing Council of the ECB: "
            "non-monetary policy meeting (virtual)</li>"
            "</body></html>"
        )

    monkeypatch.setattr(radar, "datetime", FrozenDateTime)
    evidence, detail = radar._verify_ecb_governing_council_event(
        "EZB-Rat Nicht-geldpolitische Sitzung",
        requester=lambda *_a, **_k: ECBResponse(),
    )

    assert evidence is not None, detail
    assert evidence.event_date == "2027-02-24"
    assert "Ort=virtual" in detail
def test_event_scenario_outcome_bullets_are_not_misclassified_as_new_events():
    from trading_radar_market_first import normalize_event_section

    report = """3. Ereignisradar
- Ereignis: Consumer Price Index
  Datum: 2026-12-01
  Uhrzeit: 10:00
  Zeitzone: America/New_York
  Kennzahl: Consumer Price Index
  Quelle: BLS official calendar (https://www.bls.gov/schedule/news_release/cpi.htm)
  Quellenprüfung: LIVE_VERIFIZIERT (test fixture; no live claim) — HTTP 200; Event: Consumer Price Index am 2026-12-01; Abruf: https://www.bls.gov/schedule/news_release/cpi.htm
  - Betroffene These / Assetklasse / konkrete offene Positionen: Makro-These; Aktien.
  - Bestätigung / Widerlegung: Ein Wert über 50 bestätigt die These.
  - Szenarien:
    - Unter Konsens / Wert unter 50.0: Kontraktive Industrietätigkeit.
      - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
      - Quellenprüfung: NICHT VERIFIZIERT
    - Entsprechend Konsens / Moderat über 50.0: Stabile Nachfrage.
      - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
      - Quellenprüfung: NICHT VERIFIZIERT
    - Über Konsens / Starker Anstieg: Beschleunigtes Wachstum.
      - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
      - Quellenprüfung: NICHT VERIFIZIERT
  - Unveränderter Zins / Hold: Keine Änderung.
    - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
    - Quellenprüfung: NICHT VERIFIZIERT
  - Zinsschritt / 25bp Hike: Straffung.
    - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
    - Quellenprüfung: NICHT VERIFIZIERT
  - Zinsschritt / 25bp Cut: Lockerung.
    - Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
    - Quellenprüfung: NICHT VERIFIZIERT

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(report, today=__import__("datetime").date(2026, 11, 29))

    assert not any("Ereignis ohne Datum" in finding for finding in findings), findings
    assert not any("Ereignis ohne verifizierte Quelle" in finding for finding in findings), findings
    assert normalized.count("- Ereignis: Consumer Price Index") == 1
    assert "Unter Konsens / Wert unter 50.0" in normalized
    assert "Entsprechend Konsens / Moderat über 50.0" in normalized
    assert "Über Konsens / Starker Anstieg" in normalized


def test_bls_jolts_event_is_verified_against_exact_official_release_row():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr>"
            "<tr><td>November 2026</td><td>Jan. 05, 2027</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Letzter Wert: 7523.0000
  - Konsens: NICHT VERFÜGBAR
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response()
    )

    assert not findings, findings
    assert "Quelle: BLS official JOLTS release schedule (https://www.bls.gov/schedule/news_release/jolts.htm)" in normalized
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in normalized
    assert "Uhrzeit: 10:00" in normalized
    assert "Zeitzone: America/New_York" in normalized
    assert "Berichtszeitraum: October 2026" in normalized
    assert "Datenquelle: ForexFactory (LIVE) / FRED (bestehende Wertquellenangabe; Werte nicht durch BLS-Terminprüfung verifiziert)" in normalized
    assert "Letzter Wert: 7523.0000" in normalized
    assert "Konsens: NICHT VERFÜGBAR" in normalized


def test_bls_jolts_verifier_rejects_wrong_period_or_date_and_duplicate_rows():
    from trading_radar_market_first import _verify_bls_jolts_event

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    evidence, detail = _verify_bls_jolts_event(
        "JOLTS Job Openings", "2026-12-01", reporting_period="October 2026",
        event_time="10:00", timezone_value="UTC-5 (EST)",
        requester=lambda *a, **k: Response(),
    )
    assert evidence is None
    assert "2 exakt passende Tabellenzeilen" in detail

    Response.text = (
        "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
        "<tr><td>November 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
    )
    evidence, detail = _verify_bls_jolts_event(
        "JOLTS Job Openings", "2026-12-01", reporting_period="October 2026",
        event_time="10:00", timezone_value="UTC-5 (EST)",
        requester=lambda *a, **k: Response(),
    )
    assert evidence is None
    assert "0 exakt passende Tabellenzeilen" in detail

    Response.text = (
        "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
        "<tr><td>October 2026</td><td>Dec. 02, 2026</td><td>10:00 AM</td></tr></table>"
    )
    evidence, detail = _verify_bls_jolts_event(
        "JOLTS Job Openings", "2026-12-01", reporting_period="October 2026",
        event_time="10:00", timezone_value="UTC-5 (EST)",
        requester=lambda *a, **k: Response(),
    )
    assert evidence is None
    assert "0 exakt passende Tabellenzeilen" in detail



def test_bls_jolts_verifier_requires_official_table_headers_and_valid_period_time_zone():
    from trading_radar_market_first import _verify_bls_jolts_event

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Other</th><th>Date</th><th>Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    def verify(period="October 2026", clock="10:00", zone="UTC-05:00"):
        return _verify_bls_jolts_event(
            "JOLTS Job Openings", "2026-12-01", reporting_period=period,
            event_time=clock, timezone_value=zone,
            requester=lambda *a, **k: Response(),
        )

    evidence, detail = verify()
    assert evidence is not None, detail
    assert evidence.reporting_period == "October 2026"

    evidence, detail = verify(period="10/2026")
    assert evidence is not None, detail

    evidence, detail = verify(period="unknown period")
    assert evidence is None
    assert "Berichtszeitraum nicht eindeutig parsebar" in detail

    evidence, detail = verify(clock="ten o'clock")
    assert evidence is None
    assert "Uhrzeit nicht eindeutig parsebar" in detail

    evidence, detail = verify(zone="EDT")
    assert evidence is None
    assert "EST/EDT-Zeitzone widerspricht" in detail

    evidence, detail = verify(zone="UTC-04:00")
    assert evidence is None
    assert "UTC-Offset widerspricht" in detail


def test_bls_jolts_schedule_parser_ignores_tables_without_canonical_headers():
    from trading_radar_market_first import _bls_jolts_schedule_rows

    raw = (
        "<table><tr><th>Month</th><th>Date</th><th>Time</th></tr>"
        "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
    )
    assert _bls_jolts_schedule_rows(raw) == []



def test_jolts_event_ignores_orphaned_unverified_stub_after_horizontal_rule():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Letzter Wert: 7523.0000
  - Konsens: NICHT VERFÜGBAR
  - Quelle: ForexFactory (LIVE) / FRED

---
- Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt, ist nicht vertrauenswürdig oder nicht live verifiziert)
Datum: 2026-12-01
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)

---
4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert not findings, findings
    assert "Quelle: BLS official JOLTS release schedule" in normalized
    assert "Uhrzeit: 10:00" in normalized
    assert "Datenquelle: ForexFactory (LIVE) / FRED (bestehende Wertquellenangabe; Werte nicht durch BLS-Terminprüfung verifiziert)" in normalized
    assert "NICHT VERIFIZIERT (Quelle fehlt" not in normalized
    assert "Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" not in normalized



def test_jolts_normalizer_does_not_drop_a_distinct_unverified_event_stub():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

---
- Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)
Datum: 2026-12-02
Uhrzeit: NICHT VERFÜGBAR

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert "Datum: 2026-12-02" in normalized
    assert "Uhrzeit: NICHT VERFÜGBAR" in normalized
    assert "Ereignis ohne verifizierte Quelle" in findings


def test_bls_jolts_verification_checks_clock_from_event_header_not_only_date():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 11:00 (EST) / 2026-12-01
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert any("Ereignis ohne verifizierte Quelle" in finding for finding in findings)
    assert "NICHT VERIFIZIERT" in normalized
    assert "BLS official JOLTS release schedule" not in normalized
    assert "Quellenprüfung: LIVE_VERIFIZIERT" not in normalized


def test_bls_jolts_verification_rejects_conflicting_header_and_clock_field():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 11:00 (EST) / 2026-12-01
  - Uhrzeit: 10:00
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert any("Ereignis ohne verifizierte Quelle" in finding for finding in findings)
    assert "BLS official JOLTS release schedule" not in normalized
    assert "Quellenprüfung: LIVE_VERIFIZIERT" not in normalized


def test_bls_jolts_verification_rejects_conflicting_header_and_field_timezones():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01
  - Zeitzone: UTC-4 (EDT)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert any("Ereignis ohne verifizierte Quelle" in finding for finding in findings)
    assert "BLS official JOLTS release schedule" not in normalized
    assert "Quellenprüfung: LIVE_VERIFIZIERT" not in normalized


def test_bls_jolts_verification_rejects_utc_offset_in_event_header_without_separate_timezone_field():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (UTC-4) / 2026-12-01
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "NICHT VERIFIZIERT" in normalized
    assert "Quelle: ForexFactory (LIVE) / FRED" in normalized
    assert "LIVE_VERIFIZIERT" not in normalized


def test_orphaned_stub_matches_nearest_prior_event_date_not_first_event_date():
    from trading_radar_market_first import normalize_event_section

    class ForexFactoryResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = '[{"country":"USD","title":"ISM Manufacturing PMI","date":"2026-11-30T10:00:00-05:00","time":"10:00","timezone":"UTC-5"}]'

        def json(self):
            return [{
                "country": "USD",
                "title": "ISM Manufacturing PMI",
                "date": "2026-11-30T10:00:00-05:00",
                "time": "10:00",
                "timezone": "UTC-5",
            }]

    class BLSResponse:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-11-30
  - Zeitzone: UTC-5
  - Kennzahl: ISM Manufacturing PMI
  - Quelle: ForexFactory LIVE adapter
- Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01
  - Zeitzone: UTC-5 (EST)
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

---
- Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)
Datum: 2026-12-01
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)

---
4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report,
        forexfactory_requester=lambda *a, **k: ForexFactoryResponse(),
        bls_jolts_requester=lambda *a, **k: BLSResponse(),
        today="2026-11-29",
    )
    assert not findings, findings
    assert "NICHT VERIFIZIERT (Quelle fehlt" not in normalized
    assert "Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" not in normalized
    assert "Quelle: BLS official JOLTS release schedule" in normalized


def test_bls_jolts_verification_rejects_conflicting_zone_tokens_in_event_header():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (EST/EDT) / 2026-12-01
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "NICHT VERIFIZIERT" in normalized
    assert "LIVE_VERIFIZIERT" not in normalized


def test_bls_jolts_verification_accepts_matching_utc_offset_in_event_header_alone():
    from trading_radar_market_first import normalize_event_section

    class Response:
        status_code = 200
        url = "https://www.bls.gov/schedule/news_release/jolts.htm"
        text = (
            "<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
            "<tr><td>October 2026</td><td>Dec. 01, 2026</td><td>10:00 AM</td></tr></table>"
        )

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: 10:00 (UTC-5) / 2026-12-01
  - Kennzahl: JOLTS Job Openings
  - Zeitraum: Monat Oktober 2026
  - Quelle: ForexFactory (LIVE) / FRED

4. Assetklassenvergleich
Relative Stärke.
"""
    normalized, findings = normalize_event_section(
        report, bls_jolts_requester=lambda *a, **k: Response(), today="2026-11-29"
    )
    assert not findings, findings
    assert "Quelle: BLS official JOLTS release schedule" in normalized
    assert "Datenquelle: ForexFactory (LIVE) / FRED" in normalized



def test_final_event_dedup_keeps_verified_press_conference_and_separate_unverified_decision():
    from trading_radar_market_first import deduplicate_event_section_records

    report = """3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
Datum: 2026-12-09
Uhrzeit: 14:00
Zeitzone: America/New_York
Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar)
Quellenprüfung: NICHT VERIFIZIERT (Quelle nicht live verifiziert)

- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York (EDT/EST gemäß Ereignisdatum)
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
Quelle: Federal Reserve, offizieller Kalender (https://www.federalreserve.gov/newsevents/2026-december.htm?view=calendar)
Quellenprüfung: NICHT VERIFIZIERT (Quelle nicht live verifiziert)
Berichtszeitraum: NICHT VERFÜGBAR
Betroffene These/Assetklasse/konkrete offene Positionen: makro_zins_infrastruktur_2026 | Zinsen/Dollar | EUNL.DE

- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
- Quelle: Federal Reserve official calendar (https://www.federalreserve.gov/newsevents/2026-december.htm)
- Quellenprüfung: LIVE_VERIFIZIERT — HTTP 200; FOMC Press Conference; Datum=2026-12-09; Zeit=14:30 America/New_York; Payload-SHA256=abc123
- Zeitraum: NICHT VERFÜGBAR
- Letzter Wert: NICHT VERFÜGBAR
- Konsens: NICHT VERFÜGBAR

4. Assetklassenvergleich
Relative-Stärke-Matrix.
"""
    normalized, findings = deduplicate_event_section_records(report)
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]

    assert findings == []
    assert event_section.count("Event-ID: FOMC_DECISION") == 1
    assert event_section.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert event_section.count("- Ereignis: FOMC Pressekonferenz") == 1
    assert event_section.count("Quellenprüfung: LIVE_VERIFIZIERT") == 1
    assert "Betroffene These/Assetklasse" in event_section
    assert "Quellenprüfung: NICHT VERIFIZIERT" in event_section  # decision remains unverified


def test_final_event_dedup_fails_closed_on_conflicting_timezones():
    from trading_radar_market_first import deduplicate_event_section_records

    report = """3. Ereignisradar
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Quellenprüfung: NICHT VERIFIZIERT
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: Europe/Berlin
Quellenprüfung: LIVE_VERIFIZIERT
4. Assetklassenvergleich
"""
    normalized, findings = deduplicate_event_section_records(report)
    assert normalized == report
    assert len(findings) == 1
    assert "widersprüchlichen Zeitzonen" in findings[0]



def test_final_event_dedup_never_copies_verification_or_status_from_weaker_duplicate():
    from trading_radar_market_first import deduplicate_event_section_records

    report = """3. Ereignisradar
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Quellenprüfung: LIVE_VERIFIZIERT — HTTP 200; offizieller Kalender geprüft
- Ereignis: FOMC Pressekonferenz
Event-ID: FOMC_PRESS_CONFERENCE
Datum: 2026-12-09
Uhrzeit: 14:30
Zeitzone: America/New_York
Source Verification: NICHT VERIFIZIERT
Status: NICHT VERIFIZIERT
Kennzahl: FOMC Pressekonferenz / Erläuterung des Zinsentscheids
4. Assetklassenvergleich
"""
    normalized, findings = deduplicate_event_section_records(report)

    assert findings == []
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert event_section.count("Event-ID: FOMC_PRESS_CONFERENCE") == 1
    assert "Quellenprüfung: LIVE_VERIFIZIERT" in event_section
    assert "Source Verification: NICHT VERIFIZIERT" not in event_section
    assert "Status: NICHT VERIFIZIERT" not in event_section
    assert "Kennzahl: FOMC Pressekonferenz" in event_section


def test_final_event_dedup_does_not_rank_a_live_token_in_source_description_as_verified():
    from trading_radar_market_first import deduplicate_event_section_records

    report = """3. Ereignisradar
- Ereignis: CPI
Event-ID: CPI_RELEASE
Datum: 2026-12-10
Uhrzeit: 08:30
Zeitzone: America/New_York
Quelle: Official calendar text quotes LIVE_VERIFIZIERT but has no verification field
Kennzahl: CPI
- Ereignis: CPI
Event-ID: CPI_RELEASE
Datum: 2026-12-10
Uhrzeit: 08:30
Zeitzone: America/New_York
Quellenprüfung: NICHT VERIFIZIERT
Berichtszeitraum: Oktober 2026
Konsens: 2.1 %
Letzter Wert: 2.2 %
4. Assetklassenvergleich
"""
    normalized, findings = deduplicate_event_section_records(report)

    assert findings == []
    event_section = normalized.split("3. Ereignisradar", 1)[1].split(
        "4. Assetklassenvergleich", 1
    )[0]
    assert "Quellenprüfung: NICHT VERIFIZIERT" in event_section
    assert "Quelle: Official calendar text quotes LIVE_VERIFIZIERT" not in event_section


def test_adp_orphan_placeholder_does_not_promote_unverified_event_and_normalization_is_idempotent():
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    class EmptyForexFactoryResponse:
        status_code = 200
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        text = "[]"

        def json(self):
            return []

    report = """3. Ereignisradar
- Ereignis: ADP Weekly Employment Change
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
  - Event-ID: ADP_EMPLOYMENT_CHANGE
  - Datum: 2026-12-08
  - Kennzahl: ADP Weekly Employment Change
  - Zeitraum: November 2026 / Aktuelle Woche
  - Quelle: ForexFactory (LIVE)
  - Quellenprüfung: NICHT VERIFIZIERT (Quelle fehlt)
---
4. Assetklassenvergleich
Relative Stärke.
"""

    requester = lambda *args, **kwargs: EmptyForexFactoryResponse()
    normalized, findings = normalize_event_section(
        report, forexfactory_requester=requester, today=date(2026, 12, 8)
    )
    normalized_again, findings_again = normalize_event_section(
        normalized, forexfactory_requester=requester, today=date(2026, 12, 8)
    )

    assert "Ereignis ohne verifizierte Quelle" in findings
    assert "Ereignis ohne verifizierte Quelle" in findings_again
    assert "LIVE_VERIFIZIERT" not in normalized
    assert normalized.count("Event-ID: ADP_EMPLOYMENT_CHANGE") == 1
    assert normalized.count("Datum: 2026-12-08") == 1
    assert normalized_again == normalized


@pytest.mark.parametrize(
    ("cutoff", "expected"),
    [
        ("2026-12-09T18:00:00+00:00", "2026-12-09"),  # 13:00 New York, before decision
        ("2026-12-09T19:00:00+00:00", "2026-12-10"),  # 14:00 New York, decision time reached
        ("2026-12-10T05:07:13+00:00", "2026-12-10"),  # report run after midnight New York
    ],
)
def test_fomc_cutoff_prefers_latest_full_report_timestamp_over_older_date_only_labels(cutoff, expected):
    from datetime import date
    from trading_radar_market_first import _fomc_cutoff_date

    report = (
        "Datenstand 2026-12-08 (historischer Marktbreite-Proxy).\n"
        f"Datenstand UTC: {cutoff}\n"
        "Datenstand 2026-12-09 (gemeinsamer Marktdatenstichtag).\n"
    )
    assert _fomc_cutoff_date(report, "DECISION", today=date(2026, 12, 10)).isoformat() == expected


def test_fomc_cutoff_date_only_labels_never_override_newer_local_run_date():
    from datetime import date
    from trading_radar_market_first import _fomc_cutoff_date

    report = "Datenstand 2026-12-08\nDatenstand 2026-12-09\n"
    assert _fomc_cutoff_date(
        report, "DECISION", today=date(2026, 12, 10)
    ).isoformat() == "2026-12-10"


def test_past_fomc_event_is_not_kept_as_upcoming_when_report_snapshot_is_newer():
    from trading_radar_market_first import normalize_event_section

    class JanuaryFedResponse:
        status_code = 200
        url = "https://www.federalreserve.gov/newsevents/2027-january.htm"
        text = (
            "<html><body><table><tr><td>January 26-27, 2027</td>"
            "<td>FOMC Meeting</td><td>2:00 p.m.</td></tr></table></body></html>"
        )

    report = (
        "1. Trading-Radar\n"
        "Datenstand 2026-12-08 (historischer Proxy).\n"
        "Datenstand UTC: 2026-12-10T05:07:13+00:00\n"
        "Datenstand 2026-12-09 (Marktdatenstichtag).\n"
        "3. Ereignisradar\n"
        "- Ereignis: FOMC Leitzinsentscheidung (Fed)\n"
        "- Datum: 2026-12-09\n"
        "- Kennzahl: Fed Target Range\n"
        "- Quelle: Federal Reserve / FOMC Termine\n"
        "\n4. Assetklassenvergleich\n"
    )
    normalized, findings = normalize_event_section(
        report, fomc_requester=lambda *_a, **_k: JanuaryFedResponse(),
        today=__import__("datetime").date(2026, 12, 10),
    )
    assert "Datum: 2027-01-27" in normalized
    assert "Datum: 2026-12-09" not in normalized
    assert "FOMC-Zinsentscheid" in normalized
    assert not any("zukünftigen FOMC-Termin" in item for item in findings)


def test_market_first_normalizer_accepts_production_spelling_haupthese():
    from trading_radar_neuauswertung import normalize_market_first_report_structure

    report = (
        "1. Trading-Radar\n"
        "EXECUTIVE ENTSCHEIDUNG\n"
        "Haupthese: Anhaltend robuste Energiepreise und hohe Industriemetallnotierungen "
        "stützen physische Infrastruktur und Grundstoffe bei restriktivem geldpolitischem Umfeld.\n"
        "Stützende Evidenz: US-10J-Rendite (^TNX) bei 4.93% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-12T18:21:01+00:00; "
        "Datenstichtag: 2026-12-10; Einheit: %; Verzögerung: 2 Kalendertage).\n"
        "2. Thesen-Update\n"
    )

    normalized = normalize_market_first_report_structure(report)

    assert "Marktregime: Anhaltend robuste Energiepreise" in normalized
    assert "Zinsen/Renditen:" in normalized
    assert "Indizes/Marktbreite:" in normalized


def test_m02_replaces_stale_parenthesized_dxy_observation_with_current_live_value():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-07-01", periods=100, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame(
        {column: [100.0 + i * 0.1 for i in range(len(index))] for column in columns},
        index=index,
    )
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()
    data[("DX-Y.NYB", "Close")] = 105.92
    data[("DX-Y.NYB", "Adj Close")] = 105.92
    data[("^VIX", "Close")] = 24.61
    data[("^VIX", "Adj Close")] = 24.61

    # This is the exact stale-plus-live conflict found in run 1418:
    # Gemini's older DXY value carries a ticker in parentheses, while the
    # independently generated snapshot supplies the current 105.92 close.
    report = (
        "### 1. Trading-Radar\n"
        "Marktregime: restriktiv-substanzorientiert.\n"
        "Dollar/Liquidität/Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 105.51; "
        "M2: 23532.8 Mrd. USD; VIX: 24.61\n"
        "### 2. Thesen-Update\nThesen.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert findings == []
    risk_line = next(
        line for line in result.splitlines()
        if line.startswith("Dollar/Liquidität/Volatilität:")
    )
    assert "105.51" not in risk_line
    assert "US-Dollar-Index" not in risk_line
    assert risk_line.count("DXY:") == 1
    assert "DXY: 105.92" in risk_line
    assert "gemeinsamer Datenstichtag:" in risk_line

    from trading_radar_report_gate import validate_report
    m02_findings = [
        finding for finding in validate_report(result)
        if finding.startswith("M-02:") and ("DXY" in finding or "Dollarproxy" in finding)
    ]
    assert m02_findings == [], m02_findings

    # UUP is an ETF proxy, not an accepted DXY index/futures ticker. It must
    # not be silently erased by the normalizer when a valid live DXY is added.
    invalid_report = report.replace(
        "DXY (DX-Y.NYB): 105.51", "DXY (UUP): 105.51"
    )
    invalid_result, invalid_findings = append_live_market_snapshot(
        invalid_report,
        fetcher=lambda _requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert invalid_findings == []
    invalid_risk_line = next(
        line for line in invalid_result.splitlines()
        if line.startswith("Dollar/Liquidität/Volatilität:")
    )
    assert "DXY (UUP): 105.51" in invalid_risk_line
    invalid_gate_findings = validate_report(invalid_result)
    assert any("unzulässigen Ticker/Proxy UUP" in finding for finding in invalid_gate_findings), invalid_gate_findings


def test_sector_rs_ranking_requires_sign_and_does_not_pad_groups():
    from trading_radar_market_first import _rank_sector_rs_results

    results = {
        "XLP": (1.0, 15.97),
        "XLV": (1.0, 15.71),
        "XLY": (1.0, 13.02),
        "XLU": (1.0, 11.32),
        "XLF": (1.0, 2.61),
        "XLE": (1.0, -3.67),
        "XLK": (1.0, -9.58),
    }

    winners, losers = _rank_sector_rs_results(results, limit=3)

    assert winners == [("XLP", 15.97), ("XLV", 15.71), ("XLY", 13.02)]
    assert losers == [("XLK", -9.58), ("XLE", -3.67)]
    assert "XLF" not in {ticker for ticker, _ in losers}


def test_sector_rs_ranking_uses_numeric_order_then_ticker_for_exact_ties():
    from trading_radar_market_first import _rank_sector_rs_results

    winners, losers = _rank_sector_rs_results(
        {
            "XLV": (None, 5.0),
            "XLB": (None, 5.0),
            "XLC": (None, 3.0),
            "XLF": (None, -2.0),
            "XLE": (None, -2.0),
            "XLK": (None, -5.0),
            "XLI": (None, 0.0),
        },
        limit=3,
    )

    assert winners == [("XLB", 5.0), ("XLV", 5.0), ("XLC", 3.0)]
    assert losers == [("XLK", -5.0), ("XLE", -2.0), ("XLF", -2.0)]


def test_sector_rs_ranking_excludes_zero_and_non_finite_values():
    from trading_radar_market_first import _rank_sector_rs_results

    winners, losers = _rank_sector_rs_results(
        {"XLB": (None, 0.0), "XLE": (None, float("nan")), "XLK": (None, -1.0)}
    )

    assert winners == []
    assert losers == [("XLK", -1.0)]


def test_macro_phase_normalizer_fails_closed_and_keeps_stagflation_as_overlay():
    from trading_radar_neuauswertung import (
        _normalize_canonical_macro_phase_block, validate_macro_phase_block,
    )

    invalid = """### MAKROPHASE
Status: ÜBERGANG
Phase: Mittlerer Zyklus
Sonderzustand: Name nicht aufgelöst (KEINER)
Übergang nach: Spätzyklus/Inflation
Kurzbegründung: Keine eindeutige Zuordnung aus den vorliegenden Indikatoren.
Stützende Evidenz: PMI und Inflationsdaten mit Zeitraum und Quelle.
Gegenbelege: Widersprüchliche Renditesignale.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
"""
    normalized = _normalize_canonical_macro_phase_block(invalid)
    assert "Status: NICHT EINDEUTIG" in normalized
    assert "Phase: \n" in normalized
    assert "Sonderzustand: KEINER" in normalized
    assert "Übergang nach: \n" in normalized
    assert validate_macro_phase_block(normalized) == []

    canonical = invalid.replace(
        "Status: ÜBERGANG\nPhase: Mittlerer Zyklus\nSonderzustand: Name nicht aufgelöst (KEINER)\nÜbergang nach: Spätzyklus/Inflation",
        "Status: EINDEUTIG\nPhase: Erholung\nSonderzustand: STAGFLATION\nÜbergang nach:",
    )
    assert _normalize_canonical_macro_phase_block(canonical) == canonical


def test_compact_thesis_echo_is_rendered_as_one_canonical_readable_record():
    from trading_radar_neuauswertung import (
        _render_structured_thesis_records, validate_thesis_ids_match_report,
    )

    thesis = {
        "thesis_id": "makro_zins_infrastruktur_2026",
        "version": 32,
        "status": "BESTÄTIGT",
        "thesis": "Infrastrukturinvestitionen bleiben strukturell gestützt.",
        "horizon": "6-12 Monate",
        "evidence": ["ISM Manufacturing PMI 55.4"],
        "counter_evidence": ["Realzins 10Y TIPS 2.80 %"],
        "alternative": "Investitionen verlangsamen sich bei steigenden Finanzierungskosten.",
        "confirm_triggers": ["ISM PMI bleibt über 50"],
        "invalidate_triggers": ["ISM PMI fällt unter 50"],
        "confidence": "mittel",
        "data_cutoff": "2026-12-15T18:57:00+00:00",
        "updated_at": "2026-12-15T18:57:00+00:00",
        "event_dependencies": [],
        "asset_classes": ["Aktien"],
        "candidates": [],
    }
    report = (
        "2. Thesen-Update\nTHESENKONTINUITÄT\n"
        "- makro_zins_infrastruktur_2026 | Version 32 | Status BESTÄTIGT\n"
        "Gegenbelege: Realzins 10Y TIPS 2.80 %\n"
        "Alternative: Investitionen verlangsamen sich.\n"
        "Bestätigungstrigger: ISM PMI bleibt über 50\n"
        "Invalidierungstrigger: ISM PMI fällt unter 50\n"
        "Thesen-ID, Version und Status je aktualisierter These:\n"
        "- Thesen-ID: makro_zins_infrastruktur_2026\n"
        "```json\n" + json.dumps({"data_cutoff": thesis["data_cutoff"], "theses": [thesis]})
        + "\n```\nTHESENREGISTER-VERGLEICH: NOT_UPDATED\n"
        "3. Ereignisradar\n"
    )
    normalized = _render_structured_thesis_records(report, [thesis])
    assert normalized.count("Thesis ID: makro_zins_infrastruktur_2026") == 1
    assert "Thesen-ID, Version und Status je aktualisierter These" not in normalized
    assert "Gegenbelege: Realzins 10Y TIPS 2.80 %" in normalized
    assert "Konfidenz: mittel" in normalized
    assert validate_thesis_ids_match_report(normalized, {"theses": [thesis]}) == []


def test_m02_retries_missing_vix_from_bulk_download_as_single_ticker():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    bulk = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns},
        index=index,
    )
    # The bulk response has a missing VIX close at the exact risk cutoff.
    bulk.loc[index[-1], ("^VIX", "Close")] = float("nan")
    single_calls = []

    def fetcher(requested):
        single_calls.append(tuple(requested))
        if requested == ["^VIX"]:
            return pd.DataFrame(
                {"Close": [20.0 + i * 0.1 for i in range(len(index))]},
                index=index,
            )
        return bulk

    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "Dollar/Liquidität/Volatilität: Risikoblick.\n"
        "### 2. Thesen-Update\nKeine neue These.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert ("^VIX",) in single_calls
    vix_line = next(line for line in result.splitlines() if line.startswith("- Volatilität VIX:"))
    assert "27.90" in vix_line
    assert "Quelle: Yahoo Finance (^VIX)" in vix_line
    assert f"Datenstichtag: {index[-1].date().isoformat()}" in vix_line


def test_m02_retries_missing_spot_dxy_from_bulk_download_as_single_ticker():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    bulk = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns},
        index=index,
    )
    bulk.loc[index[-1], ("DX-Y.NYB", "Close")] = float("nan")
    # Yahoo can return a complete raw Close but an incomplete Adj Close field.
    # The risk contract must prefer the actual daily Close for index feeds.
    for symbol in symbols:
        bulk[(symbol, "Adj Close")] = bulk[(symbol, "Close")].copy()
    bulk.loc[index[-1], ("DX-Y.NYB", "Adj Close")] = float("nan")
    single_calls = []

    def fetcher(requested):
        single_calls.append(tuple(requested))
        if requested == ["DX-Y.NYB"]:
            return pd.DataFrame(
                {"Close": [101.0 + i * 0.1 for i in range(len(index))]},
                index=index,
            )
        return bulk

    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "Dollar/Liquidität/Volatilität: Risikoblick.\n"
        "### 2. Thesen-Update\nKeine neue These.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert ("DX-Y.NYB",) in single_calls
    dollar_line = next(line for line in result.splitlines() if line.startswith("- Dollar-Proxy DXY"))
    assert "108.90" in dollar_line
    assert "Quelle: Yahoo Finance (DX-Y.NYB)" in dollar_line
    assert f"Datenstichtag: {index[-1].date().isoformat()}" in dollar_line


def test_live_market_snapshot_retries_missing_bulk_index_and_adjusted_sector_symbols_individually():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    complete = pd.DataFrame(
        {col: [100.0 + i * 0.1 for i in range(len(index))] for col in columns},
        index=index,
    )
    # Simulate Yahoo bulk-download partial omissions while the per-symbol
    # endpoints still return valid observations for the exact expected date.
    missing = ["^GSPC", "^IXIC", "^RUT", "XLB", "XLC", "SPY"]
    bulk = complete.drop(columns=[(symbol, field) for symbol in missing for field in ("Close", "Adj Close")])
    calls = []

    def fetcher(requested):
        calls.append(tuple(requested))
        if len(requested) == 1:
            symbol = requested[0]
            return complete.loc[:, [(symbol, "Close"), (symbol, "Adj Close")]]
        return bulk

    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "Dollar/Liquidität/Volatilität: Daten werden geprüft.\n"
        "### 2. Thesen-Update\nKeine neue These.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        history_fetcher=lambda symbol: complete.xs(symbol, axis=1, level=0),
        as_of_time=f"{index[-1].date()}T23:00:00+00:00"
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "S&P 500 (^GSPC) 1M +" in matrix
    assert "XLB) 1M-RS +" in matrix
    assert "1M NICHT VERFÜGBAR" not in matrix


def test_live_market_snapshot_uses_shared_series_overrides_for_bulk_risk_success():
    """Bulk VIX/DXY success must use the same override registry as retries."""
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {col: [100.0 + i * 0.1 for i in range(len(index))] for col in columns},
        index=index,
    )
    bulk[("^VIX", "Close")] = [20.0 + i * 0.1 for i in range(len(index))]
    bulk[("DX-Y.NYB", "Close")] = [105.0 + i * 0.01 for i in range(len(index))]
    calls = []

    def fetcher(requested):
        calls.append(tuple(requested))
        return bulk

    report = (
        "### 1. Trading-Radar\nMarktregime: neutral.\n"
        "Dollar/Liquidität/Volatilität: Daten werden geprüft.\n"
        "### 2. Thesen-Update\nKeine neue These.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher, as_of_time=f"{index[-1].date()}T23:00:00+00:00"
    )
    assert findings == []
    assert calls == [tuple(symbols)]
    assert "VIX:" in result and "29.60" in result
    assert "DXY: 105.96" in result


def _five_part_market_first_report(candidate_group="NICHT HANDELBAR", trigger_value="NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)"):
    from trading_radar_neuauswertung import audit_market_first_content

    return f"""1. Gesamtmarkt und Marktregime
MAKROPHASE
Status: NICHT EINDEUTIG
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Die verfügbaren Indikatoren liefern keine eindeutige Phasenzuordnung.
Stützende Evidenz: ISM Manufacturing PMI bei 52,0; Realzins bei 2,0 Prozent.
Gegenbelege: Uneinheitliche Marktbreite und erhöhte Zinsen.
Datenlücken und Revisionen: Einzelne Datenreihen weisen unterschiedliche Stichtage auf.
Makro-Gate: FREIGEGEBEN
Indizes und Marktbreite: S&P 500 1M +1,0%; Marktbreite 5/11.
Zinsen und Renditen: 10Y TIPS Realzins 2,0 Prozent.
Dollar, Liquidität und Volatilität: VIX 20,0; DXY 105,0; M2 23.000.
Marktregime: Restriktiv-substanzorientiertes Umfeld mit selektiver Kapitalrotation.
[[TRADING_RADAR_EVENTS_BEGIN]]
Keine relevanten Ereignisse im geprüften Zeitraum.
[[TRADING_RADAR_EVENTS_END]]

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix: Industrie und Gesundheit zeigen relative Stärke; Technologie bleibt zurück.

3. Thesen, Szenarien und Vorschau
Thesis ID: test_thesis
Status: BESTÄTIGT
Gegenbelege: Uneinheitliche Marktbreite und erhöhte Realzinsen.
Alternative: Konjunkturelle Abschwächung bei anhaltend restriktiven Finanzierungsbedingungen.
Bestätigungstrigger: PMI bleibt über 50 Punkten.
Invalidierungstrigger: PMI fällt unter 50 Punkte.
```TRADING_RADAR_THESEN_JSON
{{"data_cutoff":"2026-12-18T05:00:00+00:00","theses":[{{"thesis_id":"test_thesis","version":1,"updated_at":"2026-12-18T05:00:00+00:00","data_cutoff":"2026-12-18T05:00:00+00:00","thesis":"Testthese","horizon":"Mittel- bis langfristig","alternative":"Konjunkturelle Abschwächung","evidence":["PMI über 50"],"counter_evidence":["Uneinheitliche Marktbreite"],"confidence":"mittel","confirm_triggers":["PMI bleibt über 50"],"invalidate_triggers":["PMI fällt unter 50"],"event_dependencies":[],"asset_classes":["Aktien"],"candidates":["TEST"],"status":"BESTÄTIGT","replaced_by":null}}]}}
```

4. Technische Kandidaten und Trading
JETZT TECHNISCH PRÜFEN: keine Kandidaten
AUF TRIGGER WARTEN: keine Kandidaten
EREIGNIS ABWARTEN: keine Kandidaten
{candidate_group}:
- Asset/Ticker: Test Corp (TEST) | Setup-ID: TEST-001 | Quelle: Hebeltrader_Analyse_Daten(2026-12-18).json | Quellzeile: 10
  - Trigger: {trigger_value}
  - Gegenargument: Kein vollständiger, quellenbelegter Handelsplan vorhanden.
  - Regel-/Datenstatus: NICHT HANDELBAR – Level und CRV nicht vollständig verifiziert.
  - Statusgruppe: {candidate_group}

5. Portfolio-Auswirkung
Portfolio wird nachgelagert bewertet; das Marktuniversum bleibt davon unabhängig.
"""


def test_market_first_audit_accepts_public_five_part_report_and_nontradable_missing_trigger():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report()
    assert audit_market_first_content(report) == []


def test_market_first_audit_still_requires_trigger_for_actionable_candidates():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report(
        candidate_group="AUF TRIGGER WARTEN",
        trigger_value="NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)",
    )
    findings = audit_market_first_content(report)
    assert any("Pflichtfeld 'Trigger'" in item for item in findings)


def test_market_first_audit_requires_explicit_trigger_field_even_for_nontradable_candidates():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report().replace(
        "  - Trigger: NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)\n", ""
    )
    findings = audit_market_first_content(report)
    assert any("Trigger muss konkret" in item for item in findings)


def test_market_first_audit_rejects_empty_trigger_label_for_nontradable_candidate():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report().replace(
        "  - Trigger: NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)\n",
        "  - Trigger:\n",
    )
    findings = audit_market_first_content(report)
    assert any("Trigger muss konkret" in item for item in findings)


def test_market_first_audit_rejects_ambiguous_trigger_placeholder_for_nontradable_candidate():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report().replace(
        "NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)",
        "TBD",
    )
    findings = audit_market_first_content(report)
    assert any("Trigger muss konkret" in item for item in findings)


def test_market_first_audit_does_not_accept_required_market_fields_only_inside_fenced_code():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _five_part_market_first_report()
    original = "Indizes und Marktbreite: S&P 500 1M +1,0%; Marktbreite 5/11."
    assert original in report
    report = report.replace(
        original,
        "```text\n" + original + "\n```",
    )
    findings = audit_market_first_content(report)
    assert any("Indizes/Marktbreite" in item for item in findings)


def test_market_first_accepts_complete_compact_thesis_register_without_prose_duplicate():
    from trading_radar_neuauswertung import audit_market_first_content

    report = f"""1 · Trading-Radar
Marktregime: risk-on.
Indizes/Marktbreite: S&P 500 breadth improves.
Zinsen/Renditen: US 10Y Treasury yield 4.2% remains stable.
Dollar/Liquidität/Volatilität: DXY 102.3; VIX 18.4, both below prior readings.
{_phase9_macro_block_text()}2 · Thesen-Update
Thesenregister – kompakte Übersicht:
- makro_zins_infrastruktur_2026 | Version 35 | Status BESTÄTIGT | Konfidenz mittel
  - Datenstichtag: 2026-12-18T11:31:40+00:00
  - Aktualisiert: 2026-12-18T11:31:40+00:00
  - These: Robuste Energiepreise und Industriemetalle stützen Infrastruktur.
  - Horizont: Mittel- bis langfristig
  - Alternative: Nachfrageschwäche bei Rohstoffen führt zu einer Rezession.
  - Belege: ISM Manufacturing PMI bei 55.4 (Quelle: ISM, Dezember 2026)
  - Gegenbelege: Realzins 10Y TIPS bei 2.81 % (Quelle: FRED DFII10, 2026-12-16)
  - Bestätigungstrigger: ISM Manufacturing PMI verbleibt über 50.0
  - Invalidierungstrigger: ISM Manufacturing PMI fällt unter 50.0
  - Ereignisabhängigkeiten: FOMC_DECISION
  - Assetklassen: Energie/Rohstoffe; Aktien/ETFs
  - Verknüpfte Kandidaten: Nucor Corporation (NUE)
THESENREGISTER-VERGLEICH: PASS
3 · Ereignisradar
FOMC.
4 · Assetklassenvergleich
Relative Stärke: Energie outperformt Growth; Gewinner und Verlierer divergieren.
5 · Technische Kandidaten
Kandidatenquellen: Setups.csv
BESTÄTIGTE SETUPS: keine bestätigten Setups. Begründung: keine vollständig belegten Setups.
WATCHLIST: keine Watchlist-Einträge. Begründung: keine belastbaren Trigger.
VERWORFENE KANDIDATEN: keine verworfenen Kandidaten. Begründung: keine.
6 · Portfolio & Risiko
Portfolio.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""

    findings = audit_market_first_content(report)
    assert not any("Thesen-Update fehlt" in finding for finding in findings), findings
    assert not any("keine einzeln abgrenzbaren Thesen-Datensätze" in finding for finding in findings), findings


def test_live_snapshot_retries_tnx_individually_for_the_same_xnys_session():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {col: [100.0] * len(index) for col in columns if col[0] != "^TNX"},
        index=index,
    )
    calls = []

    def fetcher(requested):
        calls.append(tuple(requested))
        if list(requested) == ["^TNX"]:
            return pd.DataFrame(
                {"Close": [4.97, 4.98]},
                index=pd.DatetimeIndex([index[-2], index[-1]]),
            )
        return bulk

    report = (
        "### 1. Trading-Radar\nZinsen/Renditen werden quellengebunden ausgewiesen.\n"
        "### 2. Thesen-Update\nThesen.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert ("^TNX",) in calls
    assert "- US-10J-Rendite (^TNX): 4.98%" in result
    assert "Datenstichtag: 2026-12-15" in result
    assert not any("TNX" in item for item in findings)


def test_live_snapshot_never_uses_stale_tnx_when_common_risk_session_is_missing():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {col: [100.0] * len(index) for col in columns if col[0] != "^TNX"},
        index=index,
    )
    stale_index = index[index.date <= pd.Timestamp("2026-12-12").date()]

    def fetcher(requested):
        if list(requested) == ["^TNX"]:
            return pd.DataFrame(
                {"Close": [4.96, 4.97]},
                index=pd.DatetimeIndex(stale_index[-2:]),
            )
        return bulk

    report = (
        "### 1. Trading-Radar\n10-jährige US-Treasury-Rendite: 4.97%.\n"
        "### 2. Thesen-Update\nThesen.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert "- US-10J-Rendite (^TNX): NICHT VERFÜGBAR." in result
    assert "- US-10J-Rendite (^TNX): 4.97%" not in result
    assert findings == []


def test_tlt_monthly_performance_is_not_published_from_a_stale_xnys_session():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.date_range("2026-06-01", periods=80, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    values = {col: [100.0 + i * 0.2 for i in range(len(index))] for col in columns}
    values[("TLT", "Close")][-1] = float("nan")
    data = pd.DataFrame(values, index=index)
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()
    data[("TLT", "Adj Close")] = data[("TLT", "Close")].copy()

    report = "### 1. Trading-Radar\nMarktregime konstruktiv.\n\n### 2. Thesen-Update\n"
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "- Anleihe-ETF TLT 1M: NICHT VERFÜGBAR." in result


def test_live_market_snapshot_restore_preserves_original_tnx_observation_and_values():
    from trading_radar_market_first import restore_live_market_snapshot_block

    source = (
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Index Nasdaq Composite (NASDAQ Composite Index (^IXIC)): letzter Schluss 24888.18.\n"
        "- US-10J-Rendite (^TNX): 4.98% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-18.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    )
    report = (
        "1. Trading-Radar\nMarktregime: neutral.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Index Nasdaq Composite (NASDAQ Composite Index (^IXIC)): letzter Schluss 24888.18.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Thesen-Update\nThesenregister geprüft.\n"
    )
    restored, findings = restore_live_market_snapshot_block(report, source)
    assert findings == []
    assert restored.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert "US-10J-Rendite (^TNX): 4.98%" in restored
    assert "Datenstichtag: 2026-12-18" in restored


def test_live_market_snapshot_restore_reinserts_a_removed_original_block_without_inventing_values():
    from trading_radar_market_first import restore_live_market_snapshot_block

    source = (
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): NICHT VERFÜGBAR.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    )
    report = "1. Trading-Radar\nMarktregime: neutral.\n2. Thesen-Update\nThesenregister geprüft.\n"
    restored, findings = restore_live_market_snapshot_block(report, source)
    assert findings == []
    assert "US-10J-Rendite (^TNX): NICHT VERFÜGBAR." in restored
    assert restored.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1


def test_live_snapshot_retries_tnx_with_scalar_yahoo_request_when_list_shape_omits_symbol():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-18")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {col: [100.0] * len(index) for col in columns if col[0] != "^TNX"},
        index=index,
    )
    calls = []

    def fetcher(requested):
        calls.append(requested)
        if requested == "^TNX":
            return pd.DataFrame(
                {"Close": [4.971, 4.979]},
                index=pd.DatetimeIndex([index[-2], index[-1]]),
            )
        return bulk

    report = (
        "### 1. Trading-Radar\nZinsen/Renditen werden quellengebunden ausgewiesen.\n"
        "### 2. Thesen-Update\nThesen.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert ["^TNX"] in calls
    assert "- US-10J-Rendite (^TNX): 4.98%" in result
    assert "Datenstichtag: 2026-12-18" in result
    assert not any("TNX" in item for item in findings)


def test_macro_phase_gate_binds_generic_realzins_to_fred_dfii10_provenance():
    from trading_radar_neuauswertung import validate_macro_phase_block

    report = (
        "Datenstand UTC: 2026-12-18T18:00:00+00:00\n"
        + _phase9_macro_block_text().replace(
            "Stützende Evidenz: S&P 500 und Marktbreite am gemeinsamen Datenstichtag.",
            "Stützende Evidenz: Realzins bei 2.81 % "
            "(Quelle: FRED DFII10, Datenstand: 2026-12-16).",
        )
    )
    assert validate_macro_phase_block(report) == []

    malformed = report.replace(
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)",
        "(Quelle: FRED Yahoo Finance, FRED (DFII10), Datenstand: 2026-12-16)",
    )
    findings = validate_macro_phase_block(malformed)
    assert any("numerischer TIPS-Beleg in 'Stützende Evidenz'" in item for item in findings), findings


def test_run1439_fomc_continuation_fields_do_not_become_phantom_events():
    from trading_radar_market_first import normalize_event_section

    report = """3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
Event-ID: FOMC_DECISION
- Ereignis-Uhrzeit: FOMC Zinsentscheid
- Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
- Zeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)
- Letzter Wert: NICHT VERFÜGBAR
- Konsens: NICHT VERFÜGBAR
- Quelle: Federal Reserve preliminary annual meeting calendar (https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)
- Datum: 2027-01-27
- Quellenprüfung: DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; UHRZEIT_NICHT_VERIFIZIERT
- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026 | Zinsen/Dollar
- Szenarien: Unter Konsens: defensiv; Über Konsens: restriktiv.
- Reaktionskanäle: US-Treasury-Yields, DXY, Sektorrotation.
Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026 | Zinsen/Dollar
- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt)

4. Assetklassenvergleich
Relative-Stärke-Matrix.
"""

    def offline_fed(*args, **kwargs):
        raise TimeoutError("offline test fixture")

    normalized, findings = normalize_event_section(
        report, fomc_requester=offline_fed,
        today=__import__("datetime").date(2026, 12, 20),
    )
    assert not any(item == "Ereignis ohne Datum" for item in findings), findings
    assert not any(item == "Ereignis ohne verifizierte Quelle" for item in findings), findings
    assert any("FOMC-Ereignis nicht live gegen den offiziellen Fed-Kalender verifiziert" in item for item in findings), findings
    assert normalized.count("Event-ID: FOMC_DECISION") == 1
    assert "Betroffene These / Assetklasse / offene Positionen" in normalized
    assert "Datum: 2027-01-27" in normalized


def test_live_snapshot_recovers_stale_bulk_with_exact_session_ticker_history():
    """A stale bulk response must not erase a fresh per-ticker Yahoo history bar."""
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    stale_index = index[:-1]
    bulk_columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {
            column: [100.0 + i * (0.15 + (j * 0.001)) for i in range(len(stale_index))]
            for j, column in enumerate(bulk_columns)
        },
        index=stale_index,
    )
    histories = {
        symbol: pd.DataFrame(
            {
                "Close": [100.0 + i * (0.15 + (j * 0.001)) for i in range(len(index))],
                "Adj Close": [100.0 + i * (0.15 + (j * 0.001)) for i in range(len(index))],
            },
            index=index,
        )
        for j, symbol in enumerate(symbols)
    }
    requested = []
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _symbols: bulk,
        history_fetcher=lambda symbol: requested.append(symbol) or histories[symbol],
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "- Index S&P 500 (^GSPC): letzter Schluss" in result
    assert "- Dollar-Proxy DXY (DX-Y.NYB):" in result
    assert "SMA50: 11/11" in result
    matrix = result.split("Relative-Stärke-Matrix", 1)[1]
    for ticker in ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"):
        row = next(line for line in matrix.splitlines() if f"({ticker})" in line)
        assert "3M-RS NICHT VERFÜGBAR" not in row, (ticker, row)
    assert "^GSPC" in requested and "SPY" in requested
    assert all(ticker in requested for ticker in ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"))


def test_production_default_yfinance_fetcher_uses_ticker_history_fallback(monkeypatch):
    import sys
    import types
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    stale_index = index[:-1]
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    bulk = pd.DataFrame(
        {column: [100.0 + i * (0.15 + j * 0.001) for i in range(len(stale_index))]
         for j, column in enumerate(columns)},
        index=stale_index,
    )
    histories = {
        symbol: pd.DataFrame(
            {
                "Close": [100.0 + i * (0.15 + j * 0.001) for i in range(len(index))],
                "Adj Close": [100.0 + i * (0.15 + j * 0.001) for i in range(len(index))],
            },
            index=index,
        )
        for j, symbol in enumerate(symbols)
    }
    history_calls = []

    class FakeTicker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            history_calls.append((self.symbol, kwargs))
            return histories[self.symbol]

    fake_yfinance = types.SimpleNamespace(
        download=lambda **kwargs: bulk,
        Ticker=FakeTicker,
    )
    monkeypatch.setitem(sys.modules, "yfinance", fake_yfinance)

    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )
    result, findings = append_live_market_snapshot(
        report, as_of_time=f"{index[-1].date()}T23:00:00+00:00"
    )

    assert findings == []
    assert "- Index S&P 500 (^GSPC): letzter Schluss" in result
    assert "SMA50: 11/11" in result
    assert all(ticker in {call[0] for call in history_calls} for ticker in (
        "^GSPC", "SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"
    ))
    assert all(call[1].get("auto_adjust") is False for call in history_calls)


def test_live_snapshot_never_promotes_stale_single_ticker_history():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
               "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD"]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    stale = pd.DataFrame(
        {column: [100.0 + i * (0.15 + j * 0.001) for i in range(len(index) - 1)]
         for j, column in enumerate(columns)},
        index=index[:-1],
    )
    stale_histories = {
        symbol: pd.DataFrame(
            {
                "Close": [100.0 + i * (0.15 + j * 0.001) for i in range(len(index) - 1)],
                "Adj Close": [100.0 + i * (0.15 + j * 0.001) for i in range(len(index) - 1)],
            },
            index=index[:-1],
        )
        for j, symbol in enumerate(symbols)
    }
    report = "1. Trading-Radar\nIndizes/Marktbreite: alt.\n2. Thesen-Update\nThesen.\n4. Assetklassenvergleich\nVergleich.\n5. Technische Kandidaten\nKeine.\n"
    result, _findings = append_live_market_snapshot(
        report,
        fetcher=lambda _symbols: stale,
        history_fetcher=lambda symbol: stale_histories[symbol],
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in result
    assert "SMA50: 0/0" in result
    assert "3M-RS NICHT VERFÜGBAR" in result


def test_orphaned_event_metadata_stub_with_betroffene_these_is_removed():
    from datetime import date
    from trading_radar_market_first import normalize_event_section

    report = """3. Ereignisradar
- Ereignis-Uhrzeit: FOMC-Zinsentscheid (2027-01-27)
  - Event-ID: FOMC_DECISION
  - Datum: 2027-01-27
  - Quelle: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
  - Quellenprüfung: DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; UHRZEIT_NICHT_VERIFIZIERT
  - Zeitzone: NICHT VERFÜGBAR
---
Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026 | Zinsen/Dollar
- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt)

4. Assetklassenvergleich
"""

    normalized, findings = normalize_event_section(
        report, today=date(2026, 12, 23),
        fomc_requester=lambda *a, **k: (_ for _ in ()).throw(TimeoutError("offline")),
    )

    assert normalized.count("Event-ID: FOMC_DECISION") == 1
    assert "Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026" not in normalized
    assert "Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" not in normalized
    assert not any(item == "Ereignis ohne Datum" for item in findings), findings
    assert not any(item == "Ereignis ohne verifizierte Quelle" for item in findings), findings


def _market_snapshot_fixture(symbols, index, *, missing_adj_last=()):
    import pandas as pd
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(
        {
            column: [100.0 + i * (0.12 + j * 0.001) for i in range(len(index))]
            for j, column in enumerate(columns)
        },
        index=index,
    )
    for symbol in missing_adj_last:
        data.loc[index[-1], (symbol, "Adj Close")] = float("nan")
    return data


def test_market_snapshot_merges_recent_yahoo_history_only_after_overlap_matches():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    stale_index = index[:-1]
    bulk = _market_snapshot_fixture(symbols, stale_index)
    full_histories = {
        symbol: _market_snapshot_fixture([symbol], index).xs(symbol, axis=1, level=0)
        for symbol in symbols
    }
    long_histories = {symbol: frame.loc[stale_index] for symbol, frame in full_histories.items()}
    recent_histories = {symbol: frame.loc[index[-5:]] for symbol, frame in full_histories.items()}
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _symbols: bulk,
        history_fetcher=lambda symbol: long_histories[symbol],
        recent_history_fetcher=lambda symbol: recent_histories[symbol],
        adjusted_history_fetcher=lambda symbol: long_histories[symbol],
        alpaca_history_fetcher=lambda *_args: None,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "SMA50: 11/11" in result
    # ^GSPC must not be completed from a second Yahoo endpoint (5d).
    # Its stale max-history observation remains unavailable for the exact
    # session; other symbols may still use the established recent merge.
    assert "Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in result
    assert "S&P 500 (^GSPC)" in result.split("Relative-Stärke-Matrix", 1)[1]


def test_market_snapshot_uses_complete_alpaca_adjustment_all_panel_when_yahoo_adjusted_close_is_stale(monkeypatch):
    import pandas as pd
    from types import SimpleNamespace
    import ohlcv_quality_gate as quality_gate
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    adjusted_symbols = ["SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    bulk = _market_snapshot_fixture(symbols, index, missing_adj_last=adjusted_symbols)
    stale_index = index[:-1]
    stale_histories = {
        symbol: _market_snapshot_fixture([symbol], stale_index).xs(symbol, axis=1, level=0)
        for symbol in symbols
    }

    alpaca_index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    tuples = [(symbol, timestamp) for symbol in adjusted_symbols for timestamp in alpaca_index]
    alpaca_index_multi = pd.MultiIndex.from_tuples(tuples, names=["symbol", "timestamp"])
    alpaca_raw = pd.DataFrame(
        {
            "open": [100.0 + i * 0.12 for i in range(len(tuples))],
            "high": [101.0 + i * 0.12 for i in range(len(tuples))],
            "low": [99.0 + i * 0.12 for i in range(len(tuples))],
            "close": [100.5 + i * 0.12 for i in range(len(tuples))],
            "volume": [100000.0] * len(tuples),
        },
        index=alpaca_index_multi,
    )
    monkeypatch.setattr(
        quality_gate, "apply_ohlcv_quality_gate",
        lambda frame, ticker, **kwargs: (frame, SimpleNamespace(quality_status="PASS")),
    )
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _symbols: bulk,
        history_fetcher=lambda symbol: stale_histories[symbol],
        recent_history_fetcher=lambda symbol: stale_histories[symbol],
        adjusted_history_fetcher=lambda symbol: stale_histories[symbol],
        alpaca_history_fetcher=lambda _symbols, _start, _end: alpaca_raw,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "ALPACA-ADJUSTED-PANEL PASS symbols=12" in result or "SMA50: 11/11" in result
    assert "SMA50: 11/11" in result
    matrix = result.split("Relative-Stärke-Matrix", 1)[1]
    assert "3M-RS NICHT VERFÜGBAR" not in matrix
    assert "Quelle: Alpaca Adjustment.ALL" in matrix


def test_market_snapshot_uses_yahoo_auto_adjust_close_only_as_verified_adjusted_close():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    adjusted_symbols = ["SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    stale_index = index[:-1]
    bulk = _market_snapshot_fixture(symbols, index, missing_adj_last=adjusted_symbols)
    stale_histories = {
        symbol: _market_snapshot_fixture([symbol], stale_index).xs(symbol, axis=1, level=0)
        for symbol in symbols
    }
    auto_adjust_histories = {
        symbol: _market_snapshot_fixture([symbol], index).xs(symbol, axis=1, level=0)[["Close"]]
        for symbol in adjusted_symbols
    }
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _symbols: bulk,
        history_fetcher=lambda symbol: stale_histories[symbol],
        recent_history_fetcher=lambda symbol: stale_histories[symbol],
        adjusted_history_fetcher=lambda symbol: auto_adjust_histories[symbol],
        alpaca_history_fetcher=lambda *_args: None,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "SMA50: 11/11" in result
    assert "SPY/Sektor-ETFs: Yahoo Finance Adj Close / auto_adjust=True Close" in result
    matrix = result.split("Relative-Stärke-Matrix", 1)[1]
    assert "Quelle: Yahoo Finance auto_adjust=True Close" in matrix
    assert "3M-RS NICHT VERFÜGBAR" not in matrix


def test_market_snapshot_rejects_partial_alpaca_adjusted_panel_without_mixing_providers(monkeypatch):
    import pandas as pd
    from types import SimpleNamespace
    import ohlcv_quality_gate as quality_gate
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    adjusted_symbols = ["SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    index = pd.bdate_range("2026-08-03", "2026-12-15", tz="UTC")
    stale_index = index[:-1]
    bulk = _market_snapshot_fixture(symbols, index, missing_adj_last=adjusted_symbols)
    stale_histories = {
        symbol: _market_snapshot_fixture([symbol], stale_index).xs(symbol, axis=1, level=0)
        for symbol in symbols
    }
    partial_symbols = adjusted_symbols[:-1]
    tuples = [(symbol, timestamp) for symbol in partial_symbols for timestamp in index]
    partial_index = pd.MultiIndex.from_tuples(tuples, names=["symbol", "timestamp"])
    partial_alpaca = pd.DataFrame(
        {
            "open": [100.0] * len(tuples), "high": [101.0] * len(tuples),
            "low": [99.0] * len(tuples), "close": [100.5] * len(tuples),
            "volume": [100000.0] * len(tuples),
        }, index=partial_index,
    )
    monkeypatch.setattr(
        quality_gate, "apply_ohlcv_quality_gate",
        lambda frame, ticker, **kwargs: (frame, SimpleNamespace(quality_status="PASS")),
    )
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: alte Werte.\n"
        "Dollar/Liquidität/Volatilität: alte Werte.\n"
        "2. Thesen-Update\nThesen.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
        "4. Assetklassenvergleich\nVergleich.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _symbols: bulk,
        history_fetcher=lambda symbol: stale_histories[symbol],
        recent_history_fetcher=lambda symbol: stale_histories[symbol],
        adjusted_history_fetcher=lambda symbol: stale_histories[symbol],
        alpaca_history_fetcher=lambda *_args: partial_alpaca,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert "SMA50: 0/0" in result
    assert "Quelle SPY/Sektor-ETFs: Alpaca Adjustment.ALL" not in result
    assert "3M-RS NICHT VERFÜGBAR" in result.split("Relative-Stärke-Matrix", 1)[1]


def test_live_snapshot_replacement_supports_public_five_part_section_two_heading():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-03", "2026-12-22", tz="UTC")
    data = _market_snapshot_fixture(symbols, index)
    report = """1. Gesamtmarkt und Marktregime
Vorbericht / Marktbeobachtung.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- ALT-SNAPSHOT-MUSS-ERSETZT-WERDEN
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix (adjusted close; alter Inhalt)
- ALT-RS-MATRIX
3. Thesen, Szenarien und Vorschau
Theseninhalt.
4. Assetklassenvergleich
Assetklasseninhalt.
5. Technische Kandidaten und Trading
Kandidateninhalt.
"""

    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _symbols: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert findings == []
    assert result.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert "ALT-SNAPSHOT-MUSS-ERSETZT-WERDEN" not in result
    assert "ALT-RS-MATRIX" not in result
    assert result.index("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") < result.index(
        "2. Relative Stärke und Kapitalrotation"
    )
    assert "3. Thesen, Szenarien und Vorschau" in result
    assert "4. Assetklassenvergleich" in result
    assert result.index("Relative-Stärke-Matrix (Adj Close;") < result.index(
        "3. Thesen, Szenarien und Vorschau"
    )

    second, second_findings = append_live_market_snapshot(
        result, fetcher=lambda _symbols: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    assert second_findings == []
    assert second.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert second.count("Relative-Stärke-Matrix (Adj Close;") == 1
    assert "3. Thesen, Szenarien und Vorschau" in second
    assert "4. Assetklassenvergleich" in second



def test_shared_market_source_conflict_is_not_bypassed_by_single_symbol_retry():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE",
        "XLU", "XLV", "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV",
        "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    values = {}
    for symbol in symbols:
        close = [100.0 + i * 0.2 for i in range(len(index))]
        values[(symbol, "Close")] = close
        values[(symbol, "Adj Close")] = close
    data = pd.DataFrame(values, index=index)
    data.attrs["trading_radar_market_symbols_rejected"] = [("^GSPC", "SOURCE_CONFLICT")]
    fetch_calls = []

    def fetcher(requested):
        fetch_calls.append(tuple(requested) if isinstance(requested, list) else requested)
        return data

    report = (
        "1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Indizes/Marktbreite: 8/11.\n"
        "2. Thesen-Update\n3. Ereignisradar\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=fetcher, as_of_time=f"{index[-1].date()}T23:00:00+00:00"
    )

    assert not findings
    assert fetch_calls == [tuple([
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU",
        "XLV", "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO",
        "UUP", "BTC-USD",
    ])]
    assert "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in result
    assert "Status: SOURCE_CONFLICT" in result
    assert "Grund: SOURCE_CONFLICT" in result
    assert "1M NICHT VERFÜGBAR" in result and "3M NICHT VERFÜGBAR" in result
    assert "S&P 500 (^GSPC) 1M NICHT VERFÜGBAR" in result
    assert "Datenstichtag: 2026-09-18; Quelle: Yahoo Finance (^GSPC); Status: NICHT VERFÜGBAR" in result
    assert "Nasdaq (^IXIC) 1M " in result and "3M " in result
    assert "Russell 2000 (^RUT) 1M " in result and "3M " in result



def test_individual_yahoo_history_conflict_stops_all_later_fallbacks():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE",
        "XLU", "XLV", "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV",
        "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    values = {}
    for symbol in symbols:
        close = [100.0 + i * 0.2 for i in range(len(index))]
        values[(symbol, "Close")] = close
        values[(symbol, "Adj Close")] = close
    data = pd.DataFrame(values, index=index)
    conflict_frame = pd.DataFrame(
        {"Close": [100.0 + i * 0.2 for i in range(len(index))],
         "Adj Close": [100.0 + i * 0.2 for i in range(len(index))]},
        index=index,
    )
    conflict_frame.attrs["market_data_conflicts"] = ["max/5d close conflict"]
    fetch_calls = []
    history_calls = []
    recent_calls = []
    adjusted_calls = []

    def fetcher(requested):
        fetch_calls.append(tuple(requested) if isinstance(requested, list) else requested)
        return data

    def history_fetcher(symbol):
        history_calls.append(symbol)
        return conflict_frame if symbol == "^GSPC" else None

    def recent_history_fetcher(symbol):
        recent_calls.append(symbol)
        return None

    def adjusted_history_fetcher(symbol):
        adjusted_calls.append(symbol)
        return None

    report = (
        "1. Trading-Radar\nMarktregime: konstruktiv.\nIndizes/Marktbreite: 8/11.\n"
        "2. Thesen-Update\n3. Ereignisradar\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report,
        fetcher=fetcher,
        history_fetcher=history_fetcher,
        recent_history_fetcher=recent_history_fetcher,
        adjusted_history_fetcher=adjusted_history_fetcher,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )

    assert not findings
    assert history_calls == ["^GSPC"]
    assert recent_calls == []
    assert adjusted_calls == []
    assert len(fetch_calls) == 1
    assert "Status: PARTIAL_OR_UNAVAILABLE" in result or "SOURCE_CONFLICT" in result
    assert "S&P 500 (^GSPC) 1M NICHT VERFÜGBAR" in result



def test_partial_sector_breadth_uses_one_observation_and_discloses_missing_coverage():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-06-01", periods=80, freq="B")
    values = {}
    for symbol in symbols:
        close = [100.0 + i * 0.2 for i in range(len(index))]
        values[(symbol, "Close")] = close
        values[(symbol, "Adj Close")] = close
    data = pd.DataFrame(values, index=index)

    def fetcher(requested):
        return data

    report = (
        "1. Trading-Radar\nMarktregime: konstruktiv.\n"
        "Indizes/Marktbreite: Kurzbegründung: neutral; Indizes und Marktbreite: "
        "Volatilität VIX: 15.68 (Datenstichtag: 2026-09-17); "
        "Dollar-Proxy DXY: 106.25 (Datenstichtag: 2026-09-17).\n"
        "Indizes und Marktbreite: VIX 15.68 / DXY 106.25 (Datenstichtag: 2026-09-17).\n"
        "2. Thesen-Update\n3. Ereignisradar\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, _findings = append_live_market_snapshot(
        report, fetcher=fetcher, as_of_time=f"{index[-1].date()}T23:00:00+00:00"
    )

    canonical_rows = [line for line in result.splitlines() if "SMA50-Sektorbreite:" in line]
    assert len(canonical_rows) == 3
    import re
    observations = [
        re.search(r"SMA50-Sektorbreite: (.*?nicht abgedeckt=[^.]+\.)", line).group(1)
        for line in canonical_rows
    ]
    assert observations[0] == observations[1]
    observation = observations[0]
    assert "Universum=11" in observation
    assert "Coverage=9/11" in observation
    assert "Status=PARTIAL" in observation
    assert "nicht abgedeckt=XLC,XLRE" in observation
    assert "XLC" in result and "XLRE" in result
    market_field = next(line for line in result.splitlines() if line.startswith("Indizes/Marktbreite:"))
    assert "Kurzbegründung: neutral" in market_field
    assert "Datenstichtag: 2026-09-18" in market_field
    assert "2026-09-17" not in market_field
    separate_field = next(line for line in result.splitlines() if line.startswith("Indizes und Marktbreite:"))
    assert "2026-09-18" in separate_field and "2026-09-17" not in separate_field



def test_index_matrix_reports_one_month_available_when_three_month_history_is_short():
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot

    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE",
        "XLU", "XLV", "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV",
        "USO", "UUP", "BTC-USD",
    ]
    index = pd.date_range("2026-07-20", periods=40, freq="B")
    values = {}
    for symbol in symbols:
        close = [100.0 + i * 0.3 for i in range(len(index))]
        values[(symbol, "Close")] = close
        values[(symbol, "Adj Close")] = close
    data = pd.DataFrame(values, index=index)

    result, _findings = append_live_market_snapshot(
        "1. Trading-Radar\nMarktregime.\nIndizes/Marktbreite: placeholder.\n"
        "2. Thesen-Update\n3. Ereignisradar\n4. Assetklassenvergleich\n5. Technische Kandidaten\n",
        fetcher=lambda requested: data,
        as_of_time=f"{index[-1].date()}T23:00:00+00:00",
    )
    sp500_row = next(
        line for line in result.splitlines()
        if line.startswith("- S&P 500 (^GSPC) 1M ")
    )
    assert "1M +" in sp500_row
    assert "3M NICHT VERFÜGBAR (Grund=INSUFFICIENT_63_PRIOR_SESSIONS)" in sp500_row
    assert "Status: PARTIAL" in sp500_row
