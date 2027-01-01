from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

import os_kurse as sut


WKN = "ABC123"
STAMP = (datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None) - timedelta(minutes=1)).strftime("%d.%m.%Y / %H:%M:%S")


def html(*parts):
    return f"<html><body>WKN: {WKN} {' '.join(parts)}</body></html>"


def test_parser_prefers_bid_and_keeps_bid_ask_last_separate():
    quote = sut.parse_stuttgart_html(
        html("Geld 1,20 Brief 1,25 Letzter Preis 1,22", "Kurszeit", STAMP), WKN
    )
    assert quote.aktueller_kurs == 1.20
    assert quote.kursart == "Geldkurs"
    assert quote.geldkurs == 1.20
    assert quote.briefkurs == 1.25
    assert quote.letzter_kurs == 1.22
    assert quote.kurszeit == STAMP


def test_parser_uses_timestamped_last_price_only_when_bid_missing():
    quote = sut.parse_stuttgart_html(
        html("Brief 1,25 Letzter Preis 1,22", "Kurszeit", STAMP), WKN
    )
    assert quote.aktueller_kurs == 1.22
    assert quote.kursart == "Letzter Preis"
    assert quote.geldkurs is None
    assert quote.briefkurs == 1.25


def test_parser_rejects_ask_only_quote():
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="Kein verwertbarer"):
        sut.parse_stuttgart_html(html("Brief 1,25", "Kurszeit", STAMP), WKN)


@pytest.mark.parametrize("stamp", [None, "31.02.2027 / 09:15:30", "01.01.2027 / 29:15"])
def test_parser_rejects_missing_or_invalid_source_timestamp(stamp):
    parts = ["Geld 1,20 Brief 1,25"]
    if stamp:
        parts += ["Kurszeit", stamp]
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="Kurszeit"):
        sut.parse_stuttgart_html(html(*parts), WKN)



def test_parser_rejects_stale_or_future_source_timestamp():
    stale = (datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
             - timedelta(days=30)).strftime("%d.%m.%Y / %H:%M:%S")
    future = (datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
              + timedelta(days=1)).strftime("%d.%m.%Y / %H:%M:%S")
    for stamp in (stale, future):
        with pytest.raises(sut.OptionsscheinAbrufFehler, match="Kurszeit"):
            sut.parse_stuttgart_html(html("Geld 1,20 Brief 1,25", "Kurszeit", stamp), WKN)


def test_parser_rejects_crossed_market():
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="Unplausibler"):
        sut.parse_stuttgart_html(
            html("Geld 1,30 Brief 1,25", "Kurszeit", STAMP), WKN
        )


def test_parser_rejects_wrong_wkn():
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="WKN"):
        sut.parse_stuttgart_html("WKN: XYZ999 Geld 1,20 Kurszeit " + STAMP, WKN)


def test_german_number_parser_rejects_zero_and_malformed_values():
    assert sut._zahl_de("1.234,56") == 1234.56
    assert sut._zahl_de("0") is None
    assert sut._zahl_de("1,2,3") is None
    assert sut._zahl_de("nan") is None


class FakeResponse:
    def __init__(self, status=200, body="", headers=None):
        self.status_code = status
        self.text = body
        self.headers = headers or {}
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def close(self):
        self.closed = True


def test_http_retries_transient_503_then_succeeds(monkeypatch):
    responses = [FakeResponse(503, headers={"Retry-After": "0"}),
                 FakeResponse(200, html("Geld 1,20 Brief 1,25", "Kurszeit", STAMP))]
    calls = []
    sleeps = []

    def fake_get(*args, **kwargs):
        calls.append((args, kwargs))
        return responses.pop(0)

    monkeypatch.setattr(sut.requests, "get", fake_get)
    monkeypatch.setattr(sut.time, "sleep", sleeps.append)
    quote = sut.hole_optionsschein_kurs(WKN)
    assert quote.aktueller_kurs == 1.20
    assert len(calls) == 2
    assert sleeps == [0.0]


def test_http_does_not_retry_permanent_404(monkeypatch):
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(1)
        return FakeResponse(404)

    monkeypatch.setattr(sut.requests, "get", fake_get)
    monkeypatch.setattr(sut.time, "sleep", lambda _: pytest.fail("unexpected retry"))
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="HTTP-Abruf"):
        sut.hole_optionsschein_kurs(WKN)
    assert len(calls) == 1


def test_http_retries_timeout_but_stops_after_limit(monkeypatch):
    calls = []
    sleeps = []

    def fake_get(*args, **kwargs):
        calls.append(1)
        raise requests.Timeout("temporary")

    monkeypatch.setattr(sut.requests, "get", fake_get)
    monkeypatch.setattr(sut.time, "sleep", sleeps.append)
    with pytest.raises(sut.OptionsscheinAbrufFehler, match="nach 3 Versuchen"):
        sut.hole_optionsschein_kurs(WKN)
    assert len(calls) == 3
    assert len(sleeps) == 2


def test_performance_requires_finite_positive_entry():
    assert sut.berechne_os_performance("2,00", 2.5) == 25.0
    assert sut.berechne_os_performance(0, 2.5) is None
    assert sut.berechne_os_performance(float("inf"), 2.5) is None
    assert sut.berechne_os_performance(2.0, float("nan")) is None


def test_update_writes_real_quote_and_calculates_performance(monkeypatch):
    monkeypatch.setattr(
        sut, "hole_optionsschein_kurs",
        lambda _: sut.OptionsscheinKurs(
            wkn=WKN, aktueller_kurs=1.5, kurszeit=STAMP, kursart="Geldkurs"
        ),
    )
    frame = pd.DataFrame([{
        "Ticker": "ABC", "Produkt_Typ": "Optionsschein", "Status": "Offen",
        "OS_WKN": WKN.lower(), "OS_Einstiegskurs": 1.0,
        "OS_Aktueller_Kurs": 9.99, "OS_Performance%": 899.0,
        "OS_Quelle": "old", "OS_Kurszeit": "old-time",
    }])
    result = sut.aktualisiere_optionsscheine(frame)
    assert result.loc[0, "OS_Aktueller_Kurs"] == 1.5
    assert result.loc[0, "OS_Performance%"] == 50.0
    assert result.loc[0, "OS_Quelle"] == sut.QUELLE
    assert result.loc[0, "OS_Kurszeit"] == STAMP
    assert result.loc[0, "OS_WKN"] == WKN


def test_update_clears_old_quote_when_refresh_fails(monkeypatch):
    def fail(_):
        raise sut.OptionsscheinAbrufFehler("no current quote")

    monkeypatch.setattr(sut, "hole_optionsschein_kurs", fail)
    frame = pd.DataFrame([{
        "Ticker": "ABC", "Produkt_Typ": "Optionsschein", "Status": "Offen",
        "OS_WKN": WKN, "OS_Einstiegskurs": 1.0,
        "OS_Aktueller_Kurs": 9.99, "OS_Performance%": 899.0,
        "OS_Quelle": sut.QUELLE, "OS_Kurszeit": STAMP,
    }])
    result = sut.aktualisiere_optionsscheine(frame)
    assert result.loc[0, "OS_Aktueller_Kurs"] == ""
    assert result.loc[0, "OS_Performance%"] == ""
    assert result.loc[0, "OS_Kurszeit"] == ""
    assert result.loc[0, "OS_Quelle"] == sut.NICHT_VERFUEGBAR


def test_update_leaves_non_options_and_other_status_untouched(monkeypatch):
    monkeypatch.setattr(sut, "hole_optionsschein_kurs", lambda _: pytest.fail("not called"))
    frame = pd.DataFrame([
        {"Ticker": "STK", "Produkt_Typ": "Aktie", "Status": "Offen", "OS_Aktueller_Kurs": 3.0},
        {"Ticker": "CLOSED", "Produkt_Typ": "Optionsschein", "Status": "Gestoppt", "OS_Aktueller_Kurs": 4.0},
    ])
    result = sut.aktualisiere_optionsscheine(frame)
    assert result.loc[0, "OS_Aktueller_Kurs"] == 3.0
    assert result.loc[1, "OS_Aktueller_Kurs"] == 4.0


def test_update_preserves_valid_manual_quote_and_calculates_performance(monkeypatch):
    monkeypatch.setattr(
        sut, "hole_optionsschein_kurs",
        lambda _: pytest.fail("manual quote must not call Stuttgart"),
    )
    manual_stamp = datetime.now(ZoneInfo("Europe/Berlin")).replace(
        tzinfo=None
    ).strftime("%d.%m.%Y / %H:%M:%S")
    frame = pd.DataFrame([{
        "Ticker": "ABC", "Produkt_Typ": "Optionsschein", "Status": "Offen",
        "OS_WKN": WKN.lower(), "OS_Einstiegskurs": 1.0,
        "OS_Aktueller_Kurs": "1,75", "OS_Performance%": "",
        "OS_Quelle": "Manuell", "OS_Kurszeit": manual_stamp,
    }])
    result = sut.aktualisiere_optionsscheine(frame)
    assert result.loc[0, "OS_Aktueller_Kurs"] == 1.75
    assert result.loc[0, "OS_Performance%"] == 75.0
    assert result.loc[0, "OS_Quelle"] == "Manuell"
    assert result.loc[0, "OS_Kurszeit"] == manual_stamp
    assert result.loc[0, "OS_WKN"] == WKN


@pytest.mark.parametrize("price,stamp", [
    ("", STAMP),
    ("0", STAMP),
    ("1,25", ""),
    ("1,25", "31.02.2027 / 09:15:00"),
])
def test_update_rejects_invalid_manual_quote(price, stamp, monkeypatch):
    monkeypatch.setattr(
        sut, "hole_optionsschein_kurs",
        lambda _: pytest.fail("invalid manual quote must not call Stuttgart"),
    )
    frame = pd.DataFrame([{
        "Ticker": "ABC", "Produkt_Typ": "Optionsschein", "Status": "Offen",
        "OS_WKN": WKN, "OS_Einstiegskurs": 1.0,
        "OS_Aktueller_Kurs": price, "OS_Performance%": 12.0,
        "OS_Quelle": "Manuell", "OS_Kurszeit": stamp,
    }])
    result = sut.aktualisiere_optionsscheine(frame)
    assert result.loc[0, "OS_Aktueller_Kurs"] == ""
    assert result.loc[0, "OS_Performance%"] == ""
    assert result.loc[0, "OS_Kurszeit"] == ""
    assert result.loc[0, "OS_Quelle"] == sut.NICHT_VERFUEGBAR


def test_manual_timestamp_enforces_48_hour_limit():
    now = datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
    within_limit = (now - timedelta(hours=47)).strftime("%d.%m.%Y / %H:%M:%S")
    beyond_limit = (now - timedelta(hours=49)).strftime("%d.%m.%Y / %H:%M:%S")
    future = (now + timedelta(days=1)).strftime("%d.%m.%Y / %H:%M:%S")
    assert sut._validiere_manuelle_kurszeit(within_limit) == within_limit
    assert sut._validiere_manuelle_kurszeit(beyond_limit) is None
    assert sut._validiere_manuelle_kurszeit(future) is None
