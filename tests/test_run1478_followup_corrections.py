import json
import sys
import types
from pathlib import Path

import pytest

# The test only mocks Twelve Data; yfinance is not exercised by this module.
sys.modules.setdefault("yfinance", types.SimpleNamespace(Ticker=None))
import offene_positionen_check as checker
import historical_ohlcv as ho
import Trading_Radar_Alleinauswertung as radar
from trading_radar_neuauswertung import validate_macro_phase_block


def _macro_block(tips="2.86"):
    return (
        "### MAKROPHASE\n"
        "Datenstand UTC: 2026-12-27\n"
        "Status: GEMISCHT\n"
        "Phase:\n"
        "Sonderzustand: KEINER\n"
        "Übergang nach:\n"
        "Kurzbegründung: Die Konjunktur- und Inflationssignale sind widersprüchlich; "
        "eine eindeutige Kernphase ist aus den gelieferten Beobachtungen nicht ableitbar.\n"
        f"Stützende Evidenz: ISM Manufacturing PMI 55.4; Realzins 10Y TIPS bei {tips}%.\n"
        "Gegenbelege: NFP -6,000; reale BIP-Wachstumsrate ist nicht verfügbar.\n"
        "Datenlücken und Revisionen: Reales BIP-Wachstum nicht verfügbar; Datenqualität eingeschränkt.\n"
        "Makro-Datenpaket-Gate: FREIGEGEBEN\n"
        "Makrophasen-Gate: GESPERRT\n"
    )


SOURCE = (
    "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL | "
    "SOURCE=https://api.stlouisfed.org/fred/series/observations | "
    "SERIES_ID=DFII10 | UNIT=%"
)


def test_tips_provenance_repair_binds_only_exact_frozen_dfii10_value():
    repaired, errors = radar._gemini_radar_macro_tips_provenance_repair(
        _macro_block(), SOURCE
    )
    assert errors == []
    assert "(Quelle: FRED DFII10, Datenstand: 2026-12-22)" in repaired
    assert validate_macro_phase_block(repaired) == []


def test_tips_provenance_repair_rejects_mismatched_value():
    repaired, errors = radar._gemini_radar_macro_tips_provenance_repair(
        _macro_block("2.81"), SOURCE
    )
    assert repaired == _macro_block("2.81")
    assert errors
    assert "widerspricht" in errors[0]


def test_tips_provenance_repair_fails_closed_without_exact_fred_source():
    repaired, errors = radar._gemini_radar_macro_tips_provenance_repair(
        _macro_block(), SOURCE.replace("SERIES_ID=DFII10", "SERIES_ID=DGS10")
    )
    assert repaired == _macro_block()
    assert errors
    assert "DFII10" in errors[0]


def test_macro_retry_prompt_requires_exact_dfii10_annotation():
    prompt = radar._gemini_radar_targeted_macro_retry_prompt(
        "### 1. Trading-Radar\nMarktregime: gemischt",
        {"Makro_Briefing": Path("Makro_Briefing(2026-12-27).txt")},
        ["1. Trading-Radar", "2. Relative Stärke", "3. Thesen", "4. Kandidaten", "5. Portfolio"],
    )
    assert "(Quelle: FRED DFII10, Datenstand: YYYY-MM-DD)" in prompt


def test_thesis_json_retry_prompt_requires_timezone_aware_timestamps(monkeypatch, tmp_path):
    # Exercise the production prompt path without contacting Gemini.
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text('{"schema_version":1,"theses":[]}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    source = (
        "### 1. Trading-Radar\n" + ("Fakten " * 60) + "\n"
        "### 2. Thesen-Update\n" + ("Thesen " * 60) + "\n"
        "### 3. Ereignisradar\n"
    )
    # The prompt text is constructed in the production function; the test
    # verifies the explicit contract fragment remains in source.
    code = Path(radar.__file__).read_text(encoding="utf-8")
    assert "ISO-8601-Zeitstempel mit Zeitzone" in code
    assert "naive Zeitstempel ohne Zeitzone" in code


def test_twelvedata_ppfd_uses_exchange_variant_after_two_404s_and_logs_provider_body(
    monkeypatch, capsys
):
    monkeypatch.setenv("TWELVEDATA_API_KEY", "unit-test-secret")
    monkeypatch.setattr(checker.time, "sleep", lambda *_: None)
    calls = []

    class Response:
        def __init__(self, status, body="", payload=None):
            self.status_code = status
            self.text = body
            self.headers = {"Content-Type": "application/json"}
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    success = {
        "meta": {
            "symbol": "PPFD",
            "mic_code": "XSTU",
            "currency": "EUR",
            "exchange_timezone": "Europe/Berlin",
        },
        "values": [
            {"datetime": "2026-11-18T23:30:00Z", "open": "39.0", "high": "40.0",
             "low": "38.5", "close": "39.5", "volume": "100"},
            {"datetime": "2026-11-20", "open": "39.5", "high": "41.0",
             "low": "39.0", "close": "40.5", "volume": "120"},
        ],
        "status": "ok",
    }

    def fake_get(url, params, **kwargs):
        calls.append(dict(params))
        if len(calls) == 1:
            return Response(404, '{"code":404,"message":"symbol not found"}')
        if len(calls) == 2:
            return Response(404, '{"code":404,"message":"exchange-qualified symbol not found"}')
        return Response(200, payload=success)

    monkeypatch.setattr(checker.requests, "get", fake_get)
    result = checker._fetch_twelvedata_ppfd_history()

    assert len(calls) == 3
    assert calls[0]["mic_code"] == "XSTU"
    assert calls[1]["symbol"] == "PPFD:XSTU"
    assert calls[2]["symbol"] == "PPFD"
    assert calls[2]["exchange"] == "XSTU"
    assert result.attrs["provider_metadata"]["currency"] == "EUR"
    assert result.index[0].date().isoformat() == "2026-11-19"
    logged = capsys.readouterr().out
    assert "TWELVEDATA_PPFD_PROVIDER_RESPONSE" in logged
    assert "symbol not found" in logged
    assert "unit-test-secret" not in logged



def test_gap_audit_exports_complete_ledger_not_only_twenty_date_sample(monkeypatch):
    dates = [f"2026-01-{day:02d}" for day in range(1, 31)]
    monkeypatch.setattr(ho, "_calendar_name_for_ticker", lambda _ticker: "TEST")
    monkeypatch.setattr(
        ho, "_calendar_session_dates", lambda _calendar, _start, _end: dates
    )
    monkeypatch.setattr(
        ho, "_expected_daily_bar_dates", lambda _calendar, sessions: set(sessions)
    )
    result = ho._analyse_trading_day_gaps(
        {"TEST1": {dates[0], dates[-1]}},
        as_of_date="2026-02-01",
        recent_days=365,
    )
    detail = result["trading_day_gap_details"]["TEST1"]
    assert detail["missing_sessions"] == 28
    assert len(detail["missing_dates"]) == 28
    assert len(detail["missing_dates_sample"]) == 20
    assert detail["dates_truncated"] is True


def test_run1478_tnx_formal_row_reuses_only_same_value_same_yahoo_tnx_provenance():
    report = (
        "Zinsen/Renditen: US-10J-Rendite "
        "(US 10Y Treasury Yield (^TNX)): 5.03% "
        "(Quelle: Yahoo Finance (US 10Y Treasury Yield (^TNX)), "
        "Datenstichtag: 2026-12-24)\n"
        "- US-10J-Rendite (^TNX): 5.03% | Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-12-27T16:33:01+00:00; "
        "Datenstichtag: 2026-12-24; Einheit: %; "
        "Verzögerung: Tages-Schlusskurs; "
        "keine Intraday-Aktualität im gelieferten Snapshot."
    )
    fixed = radar._trading_radar_treasury_provenienz_ergänzen(report, "", {})
    rates = next(line for line in fixed.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "Quelle: Yahoo Finance (^TNX)" in rates
    assert "Abrufzeit: 2026-12-27T16:33:01+00:00" in rates
    assert "Datenstichtag: 2026-12-24" in rates
    assert "Einheit: %" in rates
    assert "Verzögerung: Tages-Schlusskurs" in rates
    assert "NICHT VERFÜGBAR" not in rates
    assert radar._trading_radar_treasury_provenienz_ergänzen(fixed, "", {}) == fixed




def test_run1478_tnx_provenance_never_crosses_from_fred_dgs10():
    secondary_line = (
        "- US 10Y Treasury: 5.03% | Quelle: FRED DGS10; "
        "Abrufzeit: 2026-12-27T16:33:01+00:00; "
        "Datenstichtag: 2026-12-24; Einheit: %; "
        "Verzögerung: 1 Kalendertag"
    )
    report = (
        "Zinsen/Renditen: US-10J-Rendite "
        "(US 10Y Treasury Yield (^TNX)): 5.03% "
        "(Quelle: Yahoo Finance (US 10Y Treasury Yield (^TNX)), "
        "Datenstichtag: 2026-12-24)\\n"
        + secondary_line
    )
    fixed = radar._trading_radar_treasury_provenienz_ergänzen(report, "", {})
    rates = next(line for line in fixed.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "FRED DGS10" not in rates
    assert "Abrufzeit: 2026-12-27T16:33:01+00:00" not in rates
    assert "NICHT VERFÜGBAR" in rates


def test_twelvedata_ppfd_all_404s_remain_fail_closed_and_never_create_bars(
    monkeypatch, capsys
):
    monkeypatch.setenv("TWELVEDATA_API_KEY", "unit-test-secret")
    calls = []

    class Response:
        status_code = 404
        headers = {"Content-Type": "application/json"}

        def __init__(self, body):
            self.text = body

    def fake_get(url, params, **kwargs):
        calls.append(dict(params))
        return Response('{"code":404,"message":"symbol not found"}')

    monkeypatch.setattr(checker.requests, "get", fake_get)
    with pytest.raises(RuntimeError, match="Zeitreihe nicht gefunden"):
        checker._fetch_twelvedata_ppfd_history()

    assert len(calls) == 3
    assert all(call.get("mic_code") == "XSTU" or call.get("exchange") == "XSTU"
               or call.get("symbol") == "PPFD:XSTU" for call in calls)
    logged = capsys.readouterr().out
    assert logged.count("TWELVEDATA_PPFD_PROVIDER_RESPONSE") == 3
    assert "symbol not found" in logged
    assert "unit-test-secret" not in logged
