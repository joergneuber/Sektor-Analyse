#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Offene Positionen+Check

Eigenstaendiger technischer Check fuer AUSSCHLIESSLICH offene Positionen.
Geschlossene Positionen werden erst nach erfolgreicher Historien-/Google-Uebergabe aus Offene_Positionen.csv entfernt.

Feste Regeln:
- Steuerungsart kennt nur "Aktiver Trade" und "Buy & Hold".
- Technische Analyse nur bei Status == "Offen".
- Breakout aktiviert NICHT automatisch Fibonacci.
- Fibonacci/Fibonacci-Extension erst nach bestaetigter A-B-C-Struktur.
- Historische Widerstaende (insbesondere Mehrjahreshochs/ATH) bleiben unabhaengig erhalten.
- Ein gebrochener Widerstand wird als moegliche Retest-/Supportzone weitergefuehrt.
- Keine technischen Zielwerte werden in TP1/TP2 der Originaldatei geschrieben.
- Letzter abgeschlossener Tages-Schluss wird fuer aktuelle technische Werte verwendet.
- Fehlende/duenne Daten fuehren zu einer expliziten Datenqualitaetsmeldung statt
  zu erfundenen Zielzonen.
- Die Ausgabe ist eine neue Datei / ein neues Google Sheet "Offene Positionen+Check".
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import stat
import sys
import re
import ast
import time
import tempfile
import requests
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np
import pandas as pd

from positionen_datum import parse_position_date, position_date_to_sheets_serial, reject_excel_date_serial_price
from positions_drive_backups import archive_drive_backup, cleanup_expired_drive_backups
from positions_drive_content import google_sheet_content_sha256
import yfinance as yf
from scipy.signal import argrelextrema

# Optional: Google Sheets/Drive nur fuer die Ausgabe. Der lokale Check funktioniert
# auch ohne Google-Credentials und erzeugt dann die CSV-Ausgabe.
try:
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseUpload
    GOOGLE_AVAILABLE = True
except Exception:
    GOOGLE_AVAILABLE = False


INPUT_FILE = "Offene_Positionen.csv"
DRIVE_BASELINE_FILE = ".offene_positionen_drive_baseline.json"
OUTPUT_CSV = "Offene Positionen+Check.csv"
DRIVE_NAME = "Offene Positionen+Check"
# Legacy-Fallback nur solange kein recovery/recovery_manifest.json vorhanden ist.
RECOVERY_HISTORY_SHA256 = "78937e29edd19050c1dc024f1b8ce28a945f872f379570b1be59250ae36cf648"
RECOVERY_HISTORY_ENV = "CLOSED_POSITIONS_INITIAL_HISTORY_B64"
MASTER_INIT_PREFIX = f"{DRIVE_NAME}.__INIT_"
FOLDER_ID = "1BaKFsiqVVOP3uOrYDYXV4PPnFnWZBnjL"
GOOGLE_SHEETS_MIME_TYPE = "application/vnd.google-apps.spreadsheet"
GOLD_FUTURES_TICKER = "GC=F"
GOLD_SPOT_TICKER = "XAU/USD"
GOLD_SPOT_TICKER_ALIASES = {"XAU/USD", "XAUUSD"}
TWELVEDATA_BASE_URL = "https://api.twelvedata.com"


def _ist_gold_spot_ticker(ticker: str) -> bool:
    """Erkennt XAU/USD und die gebräuchliche Eingabevariante XAUUSD."""
    return str(ticker or "").strip().upper() in GOLD_SPOT_TICKER_ALIASES
# Ein Widerstand kann die Fibonacci-Sperre nur dann beeinflussen, wenn er
# maximal 10 % oberhalb des aktuellen Kurses liegt. Weiter entfernte
# laengerfristige/historische Widerstaende bleiben eigenstaendige Referenzen
# und blockieren Fibonacci nicht.
IMMEDIATE_RESISTANCE_MAX_DISTANCE = 0.10

HEADERS = [
    "Ticker", "Name", "Steuerungsart", "Sektor", "Markt", "Waehrung", "Richtung",
    "Status", "Einstiegsdatum", "Einstieg", "Stop", "Aktueller_Kurs", "Performance_Seit_Einstieg%",
    "Technischer_Zustand", "Trendrichtung", "Technische_Lage",
    "Support_1", "Support_2", "Widerstand_1", "Widerstand_2",
    "Widerstand_1_Label", "Widerstand_2_Label",
    "Breakout_Status", "A-B-C_Status", "Fibonacci_Status",
    "Fibonacci_Ziel_1", "Fibonacci_Ziel_2", "Fibonacci_Ziel_3", "Trendkanal_Obergrenze",
    "Measured_Move_Ziel", "Formation", "Round_Number_Zone", "Uebergeordneter_Widerstand",
    "Uebergeordneter_Widerstand_Label",
    "Ueberdehnung", "Relative_Staerke_Sektor", "Konfluenz", "Retest_Support",
    "Technische_Zielzone", "Datenqualitaet", "Analysehinweis",
    "OS_WKN", "OS_Einstiegskurs", "OS_Aktueller_Kurs", "OS_Performance%",
    "OS_Quelle", "OS_Kurszeit",
]

NUMERIC_COLUMNS = {
    "Einstieg", "Stop", "Aktueller_Kurs", "Performance_Seit_Einstieg%",
    "Support_1", "Support_2", "Widerstand_1", "Widerstand_2",
    "Fibonacci_Ziel_1", "Fibonacci_Ziel_2", "Fibonacci_Ziel_3", "Trendkanal_Obergrenze",
    "Measured_Move_Ziel", "Round_Number_Zone", "Uebergeordneter_Widerstand",
}

HISTORY_HEADERS = [
    "Ticker", "Name", "Sektor", "Markt", "Waehrung", "Richtung",
    "Ideen_Quelle", "Einstiegsdatum", "Einstieg", "Aktueller_Kurs",
    "Stop", "TP1", "TP2", "Status", "Ausstiegsdatum", "Ausstiegskurs",
    "Performance_Seit_Einstieg%", "TP_Hinweis", "Alert_Hinweis",
    "Produkt_Typ", "OS_WKN", "OS_Einstiegskurs", "OS_Aktueller_Kurs",
    "OS_Performance%", "OS_Quelle", "OS_Kurszeit",
]

# Reine Anzeige-Erweiterung für den Google-Sheet-Tab 2. HISTORY_HEADERS
# bleibt als kanonischer Archiv-/Recovery-Datenvertrag unverändert.
HISTORY_DISPLAY_HEADERS = HISTORY_HEADERS + ["Nr."]


MINIMUM_PROTECTED_HISTORY_ROWS = 51

HISTORY_NUMERIC_COLUMNS = {
    "Einstieg", "Aktueller_Kurs", "Stop", "TP1", "TP2", "Ausstiegskurs",
    "Performance_Seit_Einstieg%", "OS_Einstiegskurs", "OS_Aktueller_Kurs",
    "OS_Performance%",
}


@dataclass
class TechnicalResult:
    close: Optional[float] = None
    ema20: Optional[float] = None
    ema50: Optional[float] = None
    ema200: Optional[float] = None
    rsi: Optional[float] = None
    trend: str = "Nicht bestimmbar"
    state: str = "Nicht bestimmbar"
    support1: Optional[float] = None
    support2: Optional[float] = None
    resistance1: Optional[float] = None
    resistance2: Optional[float] = None
    resistance1_label: str = "Widerstand"
    resistance2_label: str = "Widerstand"
    breakout_status: str = "Kein bestätigter Breakout"
    abc_status: str = "Nicht bestätigt"
    fib_status: str = "Nicht aktiv"
    fib1: Optional[float] = None
    fib2: Optional[float] = None
    fib3: Optional[float] = None
    channel_upper: Optional[float] = None
    measured_move: Optional[float] = None
    formation: str = "Keine belastbare Formation"
    round_number: Optional[float] = None
    overextension: str = "Nicht bestimmbar"
    sector_rs: str = "Nicht bestimmbar"
    major_resistance: Optional[float] = None
    major_resistance_label: str = ""
    confluence: str = "Keine"
    retest_support: Optional[float] = None
    data_quality: str = ""
    note: str = ""


def parse_number(value) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float, np.number)):
        try:
            return float(value) if math.isfinite(float(value)) else None
        except Exception:
            return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "nat"}:
        return None
    text = text.replace("%", "").replace("€", "").replace("$", "").strip()
    # Projektdateien verwenden deutsche Dezimal-Kommas.
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except Exception:
        return None


def fmt_num(value, decimals: int = 2):
    # Projektdateien verwenden deutsche Dezimal-Kommas; daher dieselbe
    # robuste Normalisierung wie parse_number() verwenden.
    number = parse_number(value)
    if number is None or not math.isfinite(number):
        return ""
    return round(number, decimals)


def steuerungsart(ideen_quelle: str) -> str:
    # "Zielorientiert" ist bewusst KEINE eigene Steuerungsart mehr.
    # Langfrist = Buy & Hold; alle aktiven Setup-Quellen = Aktiver Trade.
    return "Buy & Hold" if str(ideen_quelle or "").strip().lower() == "langfrist" else "Aktiver Trade"


def read_positions(path: str) -> pd.DataFrame:
    """Read the canonical positions CSV and fail closed for actionable open rows.

    Historical closed rows and the non-trading ANLEITUNG sheet row remain
    compatible; they do not acquire open-position entry/stop requirements.
    """
    # pandas mangles duplicate CSV headers (for example Ticker -> Ticker.1)
    # before exposing DataFrame.columns. Inspect the raw header first so a
    # duplicate cannot silently become a different, apparently valid schema.
    with open(path, "r", encoding="utf-8-sig", newline="") as header_file:
        raw_header = next(csv.reader(header_file, delimiter=";"), [])
    normalized_header = [str(column).strip() for column in raw_header]
    folded_header = [column.casefold() for column in normalized_header]
    if not normalized_header or any(not column for column in normalized_header):
        raise ValueError("Offene_Positionen.csv enthält einen leeren oder fehlenden Spaltennamen.")
    if len(folded_header) != len(set(folded_header)):
        raise ValueError("Offene_Positionen.csv enthält doppelte Spaltennamen.")

    df = pd.read_csv(path, sep=";", dtype=str, encoding="utf-8-sig", keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    folded_columns = [str(column).casefold() for column in df.columns]
    if len(folded_columns) != len(set(folded_columns)):
        raise ValueError("Offene_Positionen.csv enthält doppelte Spaltennamen.")

    # Status and Ticker are needed to distinguish live trades from the
    # instruction row and historical closed records. Other mandatory fields
    # are enforced only when at least one genuine open position exists.
    base_missing = sorted({"Ticker", "Status"}.difference(df.columns))
    if base_missing:
        raise ValueError(
            "Offene_Positionen.csv hat kein erkennbares Positionsschema; "
            f"Pflichtspalten fehlen: {', '.join(base_missing)}."
        )

    df["Status"] = df["Status"].astype(str).str.strip()
    tickers = df["Ticker"].astype(str).str.strip()
    instruction_rows = tickers.str.upper().eq("ANLEITUNG")
    open_rows = df["Status"].str.casefold().eq("offen")
    actionable_open_rows = open_rows & ~instruction_rows

    if actionable_open_rows.any():
        required_open_columns = {
            "Ticker", "Name", "Status", "Einstiegsdatum", "Einstieg", "Stop"
        }
        missing_columns = sorted(required_open_columns.difference(df.columns))
        if missing_columns:
            raise ValueError(
                "Offene_Positionen.csv hat ein unvollständiges Positionsschema für offene Positionen; "
                f"Pflichtspalten fehlen: {', '.join(missing_columns)}."
            )

        required_values = ("Ticker", "Name", "Einstiegsdatum", "Einstieg", "Stop")
        for column in required_values:
            values = df.loc[actionable_open_rows, column].astype(str).str.strip()
            missing_mask = values.str.casefold().isin({
                "", "-", "—", "n/a", "na", "nan", "none", "null", "nat",
                "tbd", "tba", "unbekannt", "fehlt", "unklar",
                "nicht verfügbar", "nicht verfuegbar",
            })
            if missing_mask.any():
                bad_indices = values.index[missing_mask].tolist()
                csv_rows = [str(index + 2) for index in bad_indices]
                raise ValueError(
                    "Offene Position(en) ohne Pflichtwert in Offene_Positionen.csv: "
                    f"{column} (CSV-Zeilen: {', '.join(csv_rows)})."
                )

        for column in ("Einstieg", "Stop"):
            for row_index in df.index[actionable_open_rows]:
                value = df.at[row_index, column]
                ticker = df.at[row_index, "Ticker"]
                reject_excel_date_serial_price(
                    value, field=f"Offene_Positionen.csv Zeile {row_index + 2}: {column}",
                    ticker=ticker,
                )
                number = parse_number(value)
                if number is None or not math.isfinite(number) or number <= 0:
                    raise ValueError(
                        "Offene Position mit ungültigem Preis-Pflichtwert in "
                        f"Offene_Positionen.csv Zeile {row_index + 2}: {column}={value!r}."
                    )

        for row_index in df.index[actionable_open_rows]:
            raw_date = df.at[row_index, "Einstiegsdatum"]
            parsed_date = parse_position_date(
                raw_date, field=f"Offene_Positionen.csv Zeile {row_index + 2}: Einstiegsdatum"
            )
            if parsed_date is None:
                raise ValueError(
                    "Offene Position ohne gültiges Einstiegsdatum in "
                    f"Offene_Positionen.csv Zeile {row_index + 2}."
                )

    return df


def is_open(row) -> bool:
    return str(row.get("Status", "")).strip().lower() == "offen"


def select_open_positions(df: pd.DataFrame) -> pd.DataFrame:
    """Liefert ausschließlich die offenen Positionen aus dem aktuellen Laufbestand.

    Die Funktion kennt bewusst keine feste Symbol- oder Positionsliste. Sie wird
    von run_local() auf der Datei ausgeführt, die der Positionen-Tracker direkt
    zuvor im Workflow aktualisiert hat. Mehrere Positionen desselben Tickers
    bleiben als separate Positionen erhalten.
    """
    if not isinstance(df, pd.DataFrame):
        raise TypeError("Positionsbestand muss ein pandas.DataFrame sein.")
    if "Status" not in df.columns or "Ticker" not in df.columns:
        raise ValueError("Positionsbestand benötigt die Spalten 'Status' und 'Ticker'.")

    open_df = df[df.apply(is_open, axis=1)].copy()
    if open_df.empty:
        return open_df

    raw_tickers = open_df["Ticker"]
    tickers = raw_tickers.fillna("").astype(str).str.strip()
    is_instruction_row = tickers.str.upper().eq("ANLEITUNG")
    # pandas liest leere CSV-Zellen standardmäßig als NaN. Diese müssen
    # genauso als fehlender Ticker behandelt werden wie leere Textfelder.
    missing_ticker = (raw_tickers.isna() | tickers.eq("")) & ~is_instruction_row
    if missing_ticker.any():
        row_numbers = [str(i + 2) for i in open_df.index[missing_ticker]]
        raise ValueError(
            "Offene Position(en) ohne Ticker in Offene_Positionen.csv "
            f"(CSV-Zeilen: {', '.join(row_numbers)}); technischer Check abgebrochen."
        )

    # Die ANLEITUNG-Zeile ist ein Sheet-Hinweis, keine handelbare Position.
    open_df = open_df.loc[~is_instruction_row].copy()
    open_df["Ticker"] = open_df["Ticker"].astype(str).str.strip()
    return open_df


def clean_history(hist: pd.DataFrame) -> pd.DataFrame:
    if hist is None or hist.empty:
        return pd.DataFrame()
    data = hist.copy()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    required = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in data.columns]
    if "Close" not in required or "High" not in required or "Low" not in required:
        return pd.DataFrame()
    # Keine OHLCV-dropna-Kompression: fehlerhafte Bars bleiben als NaN-Zeilen
    # sichtbar und werden anschließend durch das Quality-Gate bewertet.
    data.index = pd.to_datetime(data.index, errors="coerce")
    data = data.loc[~data.index.isna()]
    data = data[~data.index.duplicated(keep="last")].sort_index()
    return data


def _ppfd_yahoo_raw_diagnostics(raw: pd.DataFrame, expected_latest) -> dict:
    """Return exact raw Yahoo date coverage before the OHLCV quality gate."""
    dates = pd.DatetimeIndex(pd.to_datetime(raw.index, errors="coerce")).normalize()
    dates = dates[~dates.isna()]
    return {
        "raw_first_date": dates.min().date().isoformat() if len(dates) else None,
        "raw_last_date": dates.max().date().isoformat() if len(dates) else None,
        "raw_tail_dates": [value.date().isoformat() for value in dates[-5:]],
        "expected_latest_completed_session": pd.Timestamp(expected_latest).date().isoformat(),
    }


def _fetch_yahoo_ppfd_history() -> pd.DataFrame:
    """Lädt PPFD.SG direkt von Yahoo und validiert die konkrete Notierung.

    Es wird exakt das Yahoo-Symbol PPFD.SG verwendet. Es gibt weder Provider-
    noch Symbol-Fallbacks und insbesondere keine Twelve-Data-Abfrage. Yahoo-
    Reparaturfunktionen bleiben deaktiviert; fehlende Bars bleiben fehlend.
    """
    from zoneinfo import ZoneInfo

    symbol = "PPFD.SG"
    exchange_timezone = "Europe/Berlin"
    ticker = yf.Ticker(symbol)

    try:
        get_info = getattr(ticker, "get_info", None)
        metadata = get_info() if callable(get_info) else ticker.info
    except Exception as exc:
        raise RuntimeError(
            f"Yahoo-Metadaten fuer {symbol} nicht verfuegbar: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(metadata, dict) or not metadata:
        raise RuntimeError(f"Yahoo-PPFD-Metadaten fehlen fuer {symbol}.")

    actual_symbol = str(metadata.get("symbol") or "").strip().upper()
    actual_currency = str(metadata.get("currency") or "").strip().upper()
    actual_exchange = str(metadata.get("exchange") or "").strip().upper()
    actual_exchange_name = str(metadata.get("fullExchangeName") or "").strip().casefold()
    actual_timezone = str(metadata.get("exchangeTimezoneName") or "").strip()
    exchange_ok = actual_exchange in {"STU", "STUTTGART"} or "stuttgart" in actual_exchange_name
    if (actual_symbol != symbol or actual_currency != "EUR" or not exchange_ok
            or actual_timezone != exchange_timezone):
        raise RuntimeError(
            "Yahoo-PPFD-Metadaten stimmen nicht mit der Zielnotierung ueberein "
            f"(symbol={actual_symbol or 'FEHLT'}, exchange={actual_exchange or 'FEHLT'}, "
            f"exchange_name={actual_exchange_name or 'FEHLT'}, "
            f"currency={actual_currency or 'FEHLT'}, "
            f"exchange_timezone={actual_timezone or 'FEHLT'}; erwartet "
            "PPFD.SG/Stuttgart/EUR/Europe/Berlin)."
        )

    try:
        raw = ticker.history(period="max", auto_adjust=False, actions=False, repair=False)
    except Exception as exc:
        raise RuntimeError(
            f"Yahoo-Historie fuer {symbol} fehlgeschlagen: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        raise RuntimeError(f"Yahoo lieferte keine OHLCV-Bars fuer {symbol}.")

    data = raw.copy()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    index = pd.DatetimeIndex(pd.to_datetime(data.index, errors="coerce"))
    if index.isna().any():
        raise RuntimeError("Yahoo-PPFD-Antwort enthaelt ungueltige Datumszeitstempel.")
    if index.has_duplicates:
        raise RuntimeError("Yahoo-PPFD-Antwort enthaelt doppelte Tagesbars.")
    required_columns = {"Open", "High", "Low", "Close", "Volume"}
    if not required_columns.issubset(set(map(str, data.columns))):
        missing = sorted(required_columns - set(map(str, data.columns)))
        raise RuntimeError(f"Yahoo-PPFD-Antwort enthaelt keine vollstaendige OHLCV-Struktur: {missing}.")
    if index.tz is None:
        raise RuntimeError("Yahoo-PPFD-Zeitstempel sind timezone-naiv; Daten werden abgewiesen.")
    try:
        local_index = index.tz_convert(ZoneInfo(exchange_timezone))
    except Exception as exc:
        raise RuntimeError(f"Yahoo-PPFD-Zeitzone nicht konvertierbar: {exc}") from exc
    if str(local_index.tz) != exchange_timezone:
        raise RuntimeError(
            f"Yahoo-PPFD-Zeitstempel haben unerwartete Zeitzone {local_index.tz}; "
            f"erwartet {exchange_timezone}."
        )
    data.index = pd.DatetimeIndex([pd.Timestamp(value.date()) for value in local_index])
    data = clean_history(data)
    if data.empty:
        raise RuntimeError("Yahoo-PPFD-Antwort enthaelt keine verwendbaren OHLC-Felder.")
    data.attrs["history_source"] = "Yahoo:yfinance:PPFD.SG"
    data.attrs["provider_metadata"] = {
        "symbol": actual_symbol,
        "exchange": actual_exchange,
        "fullExchangeName": str(metadata.get("fullExchangeName") or ""),
        "currency": actual_currency,
        "exchangeTimezoneName": actual_timezone,
    }
    return data

def _fetch_twelvedata_gold_spot_history() -> pd.DataFrame:
    """Lädt XAU/USD-Tageshistorie von Twelve Data; ohne Futures-Fallback."""
    api_key = str(os.getenv("TWELVEDATA_API_KEY", "")).strip()
    if not api_key:
        raise RuntimeError("TWELVEDATA_API_KEY fehlt in den Repository-Secrets.")
    params = {
        "symbol": GOLD_SPOT_TICKER,
        "interval": "1day",
        "outputsize": 5000,
        "order": "ASC",
        "apikey": api_key,
    }
    for attempt in range(1, 5):
        try:
            response = requests.get(
                f"{TWELVEDATA_BASE_URL}/time_series",
                params=params,
                timeout=60,
                headers={"User-Agent": "Sektor-Analyse/1.0"},
            )
        except requests.RequestException:
            if attempt < 4:
                time.sleep(10 * (2 ** (attempt - 1)))
                continue
            raise
        if response.status_code == 429:
            time.sleep(65)
            continue
        if response.status_code in (500, 502, 503, 504, 522) and attempt < 4:
            time.sleep(10 * (2 ** (attempt - 1)))
            continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Twelve Data lieferte kein JSON-Objekt.")
        if payload.get("status") == "error" or "values" not in payload:
            raise RuntimeError(f"Twelve Data API-Fehler: {payload.get('message') or payload.get('status')}")
        break
    else:
        raise RuntimeError("Twelve Data: Rate-Limit/Serverfehler nach 4 Versuchen (time_series).")

    # Wie im Gold-Mini-Daily-Projekt: kurze Pause nach erfolgreichem Call,
    # Wochenendbars entfernen und nur vollständig abgeschlossene Tage nutzen.
    time.sleep(8)
    values = payload.get("values")
    if not isinstance(values, list) or not values:
        raise RuntimeError("Twelve Data lieferte keine XAU/USD-Tageshistorie.")
    hist = pd.DataFrame(values)
    required = {"datetime", "open", "high", "low", "close"}
    if not required.issubset(hist.columns):
        raise RuntimeError("XAU/USD-Historie enthält nicht alle benötigten OHLC-Felder.")
    hist = hist.rename(
        columns={"datetime": "Date", "open": "Open", "high": "High", "low": "Low",
                 "close": "Close", "volume": "Volume"}
    )
    hist["Date"] = pd.to_datetime(hist["Date"], errors="coerce")
    if hist["Date"].dt.tz is not None:
        hist["Date"] = hist["Date"].dt.tz_localize(None)
    hist["Date"] = hist["Date"].dt.normalize()
    for column in ("Open", "High", "Low", "Close"):
        hist[column] = pd.to_numeric(hist[column], errors="coerce")
    hist = hist.dropna(subset=["Date", "High", "Low", "Close"]).copy()
    hist = hist.sort_values("Date").drop_duplicates("Date", keep="last")
    hist = hist[hist["Date"].dt.dayofweek < 5]
    last_completed_spot_date = (
        pd.Timestamp.now(tz="Australia/Sydney").tz_localize(None).normalize()
        - pd.Timedelta(days=1)
    )
    hist = hist[hist["Date"] <= last_completed_spot_date]
    if hist.empty:
        raise RuntimeError("Keine abgeschlossenen XAU/USD-Tagesbars verfügbar.")
    if "Volume" not in hist.columns:
        hist["Volume"] = 0
    cleaned = clean_history(hist.set_index("Date"))
    from ohlcv_quality_gate import quality_checked_frame
    return quality_checked_frame(
        cleaned, GOLD_SPOT_TICKER, window_sessions=252,
        require_structure=True, preserve_expected_sessions=True,
    )


def _valid_ohlc_history(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate bars without compressing the expected-session time axis.

    Invalid/missing sessions remain represented as NaN. Only the contiguous
    valid tail after the most recent invalid session is returned for indicators.
    Quality/source metadata is retained even for empty results.
    """
    attrs = dict(getattr(frame, "attrs", {}) or {}) if isinstance(frame, pd.DataFrame) else {}
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        empty = pd.DataFrame()
        empty.attrs.update(attrs)
        return empty
    data = clean_history(frame)
    if data.empty:
        data.attrs.update(attrs)
        return data
    required = ["Open", "High", "Low", "Close"]
    if not set(required).issubset(data.columns):
        empty = pd.DataFrame()
        empty.attrs.update(attrs)
        return empty
    for column in required:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    values = data[required]
    valid = values.notna().all(axis=1)
    valid &= np.isfinite(values).all(axis=1)
    valid &= (values > 0).all(axis=1)
    valid &= (data["High"] >= data["Low"])
    valid &= (data["High"] >= data[["Open", "Close"]].max(axis=1))
    valid &= (data["Low"] <= data[["Open", "Close"]].min(axis=1))
    # Do not drop invalid rows: that would make non-adjacent sessions look
    # consecutive to EMA/RSI/swing calculations.
    for column in required:
        data.loc[~valid, column] = np.nan
    # Only a gap inside the current 252-session analysis window requires
    # shortening the usable tail. Older gaps stay as NaN rows: pandas'
    # time-aware rolling/ewm logic can see the missing observation, while the
    # current swing/structure window remains uninterrupted.
    recent_start = max(0, len(data) - 252)
    invalid_positions = np.flatnonzero(~valid.to_numpy()[recent_start:])
    if len(invalid_positions):
        last_invalid_position = recent_start + int(invalid_positions[-1])
        data = data.iloc[last_invalid_position + 1:].copy()
    data.attrs.update(attrs)
    return data


def _quality_payload(frame: pd.DataFrame) -> dict:
    quality = (getattr(frame, "attrs", {}) or {}).get("ohlcv_quality", {})
    return quality if isinstance(quality, dict) else {}


def _is_etf_or_etc(instrument_type=None, instrument_name=None) -> bool:
    """Zentrale Klassifikation aus dem OHLCV-Stammdatenmodul."""
    try:
        from historical_ohlcv import _is_etf_or_etc as classify
        return bool(classify(instrument_type, instrument_name))
    except Exception:
        return False


def _etf_etc_freshness_grace_is_active(
    ticker: str, actual_latest, expected_latest, *, as_of=None
) -> bool:
    """Nutzt die zentrale, kalenderbasierte ETF/ETC-48h-Regel."""
    try:
        from historical_ohlcv import _etf_etc_freshness_grace_is_active as grace
        return bool(grace(ticker, actual_latest, expected_latest, as_of=as_of))
    except Exception:
        return False


def _quality_is_current_and_usable(
    frame: pd.DataFrame,
    ticker: str,
    *,
    instrument_type=None,
    instrument_name=None,
    as_of=None,
) -> tuple[bool, str]:
    """Require a current last session and three valid final sessions.

    ETFs/ETCs may use exactly the immediately previous exchange session for
    up to 48h after the expected session's official close. Structural quality,
    history depth and the last-three-valid-bars checks remain unchanged.
    """
    quality = _quality_payload(frame)
    status = str(quality.get("quality_status") or "").upper()
    reasons = quality.get("reason_codes") or []
    if status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
        return False, f"Quality-Gate={status or 'UNBEKANNT'} ({', '.join(map(str, reasons[:5]))})"
    if quality.get("latest_bar_valid") is not True:
        return False, "LATEST_EXPECTED_BAR_INVALID"
    if quality.get("last_3_bars_valid") is not True:
        return False, "LAST_3_EXPECTED_BARS_INVALID"
    if frame is None or frame.empty:
        return False, "NO_VALID_HISTORY"
    try:
        from ohlcv_quality_gate import _last_completed_session_date
        expected_latest = (
            _last_completed_session_date(ticker)
            if as_of is None
            else _last_completed_session_date(ticker, as_of=as_of)
        )
    except Exception as exc:
        return False, f"EXPECTED_SESSION_LOOKUP_ERROR:{type(exc).__name__}"
    if expected_latest is None:
        return False, "EXPECTED_LATEST_SESSION_UNAVAILABLE"

    frame_attrs = getattr(frame, "attrs", {}) if isinstance(frame, pd.DataFrame) else {}
    instrument_type = instrument_type or frame_attrs.get("ohlcv_instrument_type")
    instrument_name = instrument_name or frame_attrs.get("ohlcv_instrument_name")
    actual_latest = pd.Timestamp(frame.index.max()).date()
    expected_latest = pd.Timestamp(expected_latest).date()
    if actual_latest < expected_latest:
        if not (
            _is_etf_or_etc(instrument_type, instrument_name)
            and _etf_etc_freshness_grace_is_active(
                ticker, actual_latest, expected_latest, as_of=as_of
            )
        ):
            return False, (
                f"STALE_HISTORY: letzter Kurs {actual_latest.isoformat()}, "
                f"erwartete abgeschlossene Session {expected_latest.isoformat()}"
            )
        print(
            f"INFO-OHLCV-FRESHNESS: {ticker}: ETF/ETC-Kurs "
            "innerhalb der zusaetzlichen 48h-Gueltigkeit akzeptiert."
        )
    if len(frame) < 60:
        return False, f"INSUFFICIENT_CONTIGUOUS_HISTORY ({len(frame)} Bars)"
    tail = frame[["Open", "High", "Low", "Close"]].tail(3)
    if tail.isna().any().any() or not np.isfinite(tail.to_numpy(dtype=float)).all():
        return False, "LAST_3_BARS_CONTAIN_INVALID_OHLC"
    return True, ""


def _quality_diagnostic(frame: pd.DataFrame) -> str:
    quality = _quality_payload(frame)
    status = str(quality.get("quality_status") or "").upper()
    reasons = quality.get("reason_codes") or []
    if status and status != "PASS":
        reason_text = ", ".join(str(reason) for reason in reasons[:5]) or "keine Detailcodes"
        return f"Quality-Gate={status} ({reason_text})"
    if not status:
        return "Quality-Gate=UNBEKANNT"
    return ""


def _empty_history_with_diagnostics(source: str, quality: dict | None = None,
                                    error: str | None = None) -> pd.DataFrame:
    frame = pd.DataFrame()
    frame.attrs["history_source"] = source
    if quality:
        frame.attrs["ohlcv_quality"] = dict(quality)
    if error:
        frame.attrs["history_error"] = str(error)
    return frame


def _persist_usable_provider_history(ticker: str, frame: pd.DataFrame, source: str) -> int:
    """Persistiert Provider-Historie erst nach bestandenem Nutzbarkeits-Gate."""
    from historical_ohlcv import persist_quality_accepted_history
    rows = persist_quality_accepted_history(ticker, frame, source=source)
    if rows <= 0:
        raise RuntimeError(f"Provider-Historie fuer {ticker} wurde nicht dauerhaft gespeichert.")
    return rows


PPFD_YAHOO_DB_SOURCES = frozenset({"Yahoo:yfinance:PPFD.SG"})


def _ppfd_db_yahoo_only(frame: pd.DataFrame) -> pd.DataFrame:
    """Keep only per-bar SQLite rows whose persisted provenance is Yahoo."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    attrs = getattr(frame, "attrs", {}) or {}
    sources = attrs.get("history_sources")
    if not isinstance(sources, dict) or not sources:
        return pd.DataFrame()
    keep = []
    for index in frame.index:
        key = pd.Timestamp(index).strftime("%Y-%m-%d")
        source = str(sources.get(key) or "").strip()
        if source in PPFD_YAHOO_DB_SOURCES:
            keep.append(index)
    result = frame.loc[keep].copy()
    result.attrs.update(attrs)
    result.attrs["history_source"] = "historical_ohlcv.sqlite:Yahoo-verified"
    result.attrs["history_sources"] = {key: value for key, value in sources.items()
                                        if value in PPFD_YAHOO_DB_SOURCES}
    return result


def _fetch_ppfd_history_quality_gated(
    ticker: str, *, instrument_type=None, instrument_name=None,
) -> pd.DataFrame:
    """Yahoo-first PPFD history; SQLite is a provenance-checked fallback only."""
    from ohlcv_quality_gate import (
        apply_ohlcv_quality_gate, historical_frame_as_of,
        _last_completed_session_date,
    )

    errors = []
    try:
        raw = _fetch_yahoo_ppfd_history()
        expected_latest = _last_completed_session_date(ticker)
        if expected_latest is None:
            raise RuntimeError("Letzte abgeschlossene PPFD-Handelssitzung nicht bestimmbar.")
        expected_latest = pd.Timestamp(expected_latest).normalize()
        provider_metadata = dict(raw.attrs.get("provider_metadata") or {})
        provider_metadata.update(_ppfd_yahoo_raw_diagnostics(raw, expected_latest))
        raw.attrs["provider_metadata"] = provider_metadata
        # Yahoo may expose the current, still-forming daily candle before the
        # Stuttgart close. It is not a completed OHLCV bar and must not enter
        # the analysis or persistence path.
        raw = raw.loc[pd.DatetimeIndex(raw.index).normalize() <= expected_latest].copy()
        if raw.empty:
            raise RuntimeError(
                f"Yahoo lieferte keine abgeschlossene PPFD-Bar bis {expected_latest.date()}."
            )
        gate_kwargs = {
            "instrument_type": instrument_type,
            "instrument_name": instrument_name,
            **({"as_of": historical_frame_as_of(raw, ticker)}
               if _is_etf_or_etc(instrument_type, instrument_name) else {}),
        }
        gated, quality = apply_ohlcv_quality_gate(
            raw, ticker, window_sessions=252, require_structure=True,
            preserve_expected_sessions=True, **gate_kwargs,
        )
        gated.attrs["ohlcv_quality"] = quality.to_dict()
        gated.attrs["history_source"] = "Yahoo:yfinance:PPFD.SG"
        gated.attrs["provider_metadata"] = dict(raw.attrs.get("provider_metadata") or {})
        frame = _valid_ohlc_history(gated)
        frame.attrs.update(getattr(gated, "attrs", {}) or {})
        frame.attrs["history_source"] = "Yahoo:yfinance:PPFD.SG"
        frame.attrs["ohlcv_instrument_type"] = instrument_type
        frame.attrs["ohlcv_instrument_name"] = instrument_name
        usable, reason = _quality_is_current_and_usable(frame, ticker)
        if usable:
            try:
                _persist_usable_provider_history(ticker, gated, "Yahoo:yfinance:PPFD.SG")
            except Exception as persist_exc:
                return _empty_history_with_diagnostics(
                    "Yahoo:yfinance:PPFD.SG", quality.to_dict(),
                    f"PERSISTENCE_ERROR:{type(persist_exc).__name__}:{persist_exc}",
                )
            return frame
        errors.append(
            "Yahoo nicht freigegeben: "
            f"{reason}; Rohdaten-Metadaten={json.dumps(provider_metadata, sort_keys=True, ensure_ascii=False)}"
        )
    except Exception as exc:
        errors.append(f"Yahoo_ERROR:{type(exc).__name__}:{exc}")

    # SQLite is eligible only when every retained bar has an explicitly
    # recorded Yahoo provenance. Twelve Data and unknown/legacy sources are
    # excluded before the unchanged quality gate is applied again.
    try:
        from historical_ohlcv import load_history
        raw_db = load_history(ticker)
        db_frame = _ppfd_db_yahoo_only(raw_db)
        if not db_frame.empty:
            gated_db, db_quality = apply_ohlcv_quality_gate(
                db_frame, ticker, window_sessions=252, require_structure=True,
                preserve_expected_sessions=True,
                instrument_type=instrument_type, instrument_name=instrument_name,
            )
            gated_db.attrs["ohlcv_quality"] = db_quality.to_dict()
            gated_db.attrs["history_source"] = "historical_ohlcv.sqlite:Yahoo-verified"
            usable, reason = _quality_is_current_and_usable(
                _valid_ohlc_history(gated_db), ticker,
                instrument_type=instrument_type, instrument_name=instrument_name,
            )
            if usable:
                frame = _valid_ohlc_history(gated_db)
                frame.attrs.update(gated_db.attrs)
                frame.attrs["history_source"] = "historical_ohlcv.sqlite:Yahoo-verified"
                return frame
            errors.append(f"Yahoo-SQLite nicht freigegeben: {reason}")
        else:
            errors.append("SQLite enthaelt keine PPFD-Bars mit freigegebener Yahoo-Provenienz")
    except Exception as exc:
        errors.append(f"SQLite_ERROR:{type(exc).__name__}:{exc}")

    return _empty_history_with_diagnostics(
        "Yahoo:yfinance:PPFD.SG", error="; ".join(errors)
    )


def fetch_history(
    ticker: str,
    *,
    instrument_type=None,
    instrument_name=None,
) -> pd.DataFrame:
    """Load quality-gated history with a PPFD-specific Yahoo-first contract.

    PPFD.SG is acquired directly from Yahoo; SQLite is only a fallback when
    every retained bar has exact, verified Yahoo provenance. Other instruments
    retain the project-wide DB-first/provider-fallback flow. A source is
    accepted only when the latest expected session and the last three expected
    sessions are valid.
    """
    etf_etc = _is_etf_or_etc(instrument_type, instrument_name)
    db_quality = {}
    db_error = ""
    if _ist_gold_spot_ticker(ticker):
        try:
            raw = _fetch_twelvedata_gold_spot_history()
            quality = _quality_payload(raw)
            quality_frame = raw.copy()
            quality_frame.attrs.update(getattr(raw, "attrs", {}) or {})
            frame = _valid_ohlc_history(raw)
            frame.attrs["history_source"] = "TwelveData"
            usable, reason = _quality_is_current_and_usable(frame, ticker)
            if usable:
                try:
                    _persist_usable_provider_history(ticker, quality_frame, "TwelveData")
                except Exception as persist_exc:
                    print(
                        f"WARNUNG-HIST-OHLCV: {ticker}: TwelveData-Historie "
                        f"Quality-Gate bestanden, Persistierung fehlgeschlagen: {persist_exc}"
                    )
                    return _empty_history_with_diagnostics(
                        "TwelveData", quality,
                        f"PERSISTENCE_ERROR:{type(persist_exc).__name__}:{persist_exc}",
                    )
                return frame
            return _empty_history_with_diagnostics(
                "TwelveData", quality, reason or "TwelveData-Historie nicht aktuell/vollständig"
            )
        except Exception as exc:
            return _empty_history_with_diagnostics("TwelveData", error=str(exc))

    if str(ticker or "").strip().upper() == "PPFD.SG":
        return _fetch_ppfd_history_quality_gated(
            ticker, instrument_type=instrument_type, instrument_name=instrument_name,
        )

    # 1) Persistent OHLCV database is the canonical project-wide source.
    try:
        from historical_ohlcv import load_history
        raw_db = load_history(ticker)
        db_quality = dict(_quality_payload(raw_db))
        db_frame = _valid_ohlc_history(raw_db)
        db_frame.attrs["history_source"] = "historical_ohlcv.sqlite"
        db_frame.attrs["ohlcv_instrument_type"] = instrument_type
        db_frame.attrs["ohlcv_instrument_name"] = instrument_name
        usable, reason = _quality_is_current_and_usable(db_frame, ticker)
        if usable:
            print(
                f"DATENQUELLE: {ticker}: historical_ohlcv.sqlite | "
                f"{len(db_frame)} zusammenhängende gültige OHLC-Bars"
                + (f" | {_quality_diagnostic(db_frame)}" if _quality_diagnostic(db_frame) else "")
            )
            return db_frame
        db_error = reason or "SQLite-Historie nicht aktuell/vollständig"
        print(f"WARNUNG: {ticker}: SQLite nicht freigegeben: {db_error}")
    except Exception as exc:
        db_error = f"SQLite_LOAD_ERROR:{type(exc).__name__}:{exc}"
        print(f"WARNUNG: {ticker}: SQLite-Historie nicht lesbar: {exc}")

    # 3) Yahoo fallback is subjected to the same strict quality contract.
    try:
        hist = yf.Ticker(ticker).history(
            period="max", auto_adjust=False, actions=False
        )
        cleaned = clean_history(hist)
        from ohlcv_quality_gate import apply_ohlcv_quality_gate, historical_frame_as_of
        gate_kwargs = {
            "instrument_type": instrument_type,
            "instrument_name": instrument_name,
            **({"as_of": historical_frame_as_of(cleaned, ticker)} if etf_etc else {}),
        }
        gated, quality = apply_ohlcv_quality_gate(
            cleaned, ticker, window_sessions=252,
            require_structure=True, preserve_expected_sessions=True,
            **gate_kwargs,
        )
        gated.attrs["ohlcv_quality"] = quality.to_dict()
        gated.attrs["history_source"] = "Yahoo-Fallback"
        quality_frame = gated.copy()
        quality_frame.attrs.update(getattr(gated, "attrs", {}) or {})
        frame = _valid_ohlc_history(gated)
        frame.attrs["ohlcv_instrument_type"] = instrument_type
        frame.attrs["ohlcv_instrument_name"] = instrument_name
        usable, reason = _quality_is_current_and_usable(frame, ticker)
        if usable:
            try:
                _persist_usable_provider_history(ticker, quality_frame, "Yahoo-Fallback")
            except Exception as persist_exc:
                print(
                    f"WARNUNG-HIST-OHLCV: {ticker}: Yahoo-Fallback "
                    f"Quality-Gate bestanden, Persistierung fehlgeschlagen: {persist_exc}"
                )
                return _empty_history_with_diagnostics(
                    "Yahoo-Fallback", quality.to_dict(),
                    f"PERSISTENCE_ERROR:{type(persist_exc).__name__}:{persist_exc}; SQLite: {db_error or 'nicht verfügbar'}",
                )
            print(
                f"DATENQUELLE: {ticker}: Yahoo-Fallback | "
                f"{len(frame)} zusammenhängende gültige OHLC-Bars"
                + (f" | {_quality_diagnostic(frame)}" if _quality_diagnostic(frame) else "")
            )
            return frame
        diagnostic = dict(_quality_payload(frame) or quality.to_dict())
        return _empty_history_with_diagnostics(
            "Yahoo-Fallback", diagnostic,
            f"Yahoo nicht freigegeben: {reason}; SQLite: {db_error or 'nicht verfügbar'}"
        )
    except Exception as exc:
        return _empty_history_with_diagnostics(
            "Yahoo-Fallback", db_quality,
            f"Yahoo_ERROR:{type(exc).__name__}:{exc}; SQLite: {db_error or 'nicht verfügbar'}"
        )


def last_completed_close(data: pd.DataFrame) -> Optional[float]:
    if data.empty:
        return None
    return parse_number(data["Close"].iloc[-1])


def cluster_levels(levels: Iterable[float], tolerance: float = 0.015) -> list[float]:
    vals = sorted({round(float(x), 8) for x in levels if x is not None and math.isfinite(float(x)) and float(x) > 0})
    if not vals:
        return []
    clusters: list[list[float]] = [[vals[0]]]
    for val in vals[1:]:
        center = float(np.mean(clusters[-1]))
        if abs(val - center) / center <= tolerance:
            clusters[-1].append(val)
        else:
            clusters.append([val])
    return [float(np.mean(c)) for c in clusters]


def swing_levels(data: pd.DataFrame, order: int = 5) -> tuple[list[float], list[float]]:
    recent = data.iloc[-252:].copy()
    if len(recent) < max(30, order * 3):
        return [], []
    highs = recent["High"].to_numpy(dtype=float)
    lows = recent["Low"].to_numpy(dtype=float)
    hi_idx = argrelextrema(highs, np.greater_equal, order=order)[0]
    lo_idx = argrelextrema(lows, np.less_equal, order=order)[0]
    return [float(highs[i]) for i in hi_idx], [float(lows[i]) for i in lo_idx]


def long_term_resistance_levels(data: pd.DataFrame, close: float) -> list[float]:
    """Findet längerfristige Widerstände.

    Ein Level gilt hier nur dann als längerfristiger Widerstand, wenn:
    - sein Ursprung mindestens 12 Monate zurückliegt,
    - es ein markantes Swing-High ist und
    - mindestens zwei zeitlich getrennte Swing-Highs in derselben Preiszone
      (1,5 % Toleranz, mindestens 30 Tage Abstand) liegen.
    """
    if data.empty or len(data) < 300:
        return []

    try:
        idx = pd.to_datetime(data.index)
        cutoff = idx[-1] - pd.Timedelta(days=365)
        recent = data.loc[idx <= cutoff].copy()
    except Exception:
        return []

    if len(recent) < 60:
        return []

    highs = recent["High"].to_numpy(dtype=float)
    hi_idx = argrelextrema(highs, np.greater_equal, order=5)[0]
    if len(hi_idx) == 0:
        return []

    pivots = [(recent.index[i], float(highs[i])) for i in hi_idx if float(highs[i]) > close * 1.002]
    if not pivots:
        return []

    qualified = []
    for date_i, value_i in pivots:
        matches = [(d, v) for d, v in pivots if abs(v - value_i) / value_i <= 0.015]
        distinct_dates = []
        for d, _ in sorted(matches, key=lambda x: x[0]):
            if not distinct_dates or (d - distinct_dates[-1]).days >= 30:
                distinct_dates.append(d)
        if len(distinct_dates) >= 2:
            qualified.append(value_i)

    return sorted(cluster_levels(qualified))


def resistance_label(value: Optional[float], data: pd.DataFrame, close: Optional[float]) -> str:
    """Klassifiziert einen berechneten Widerstand.

    Echtes ATH hat Vorrang. Fuer Nicht-ATH-Widerstaende gilt: Ursprung
    mindestens 51 Wochen zurueck = Historischer Widerstand, sonst Widerstand.
    Der Widerstandswert selbst wird nicht veraendert.
    """
    if value is None or data is None or data.empty:
        return ""
    value = float(value)
    highs = data["High"].astype(float)
    ath = float(highs.max())
    if (close is not None and
            math.isclose(float(close), ath, rel_tol=1e-10, abs_tol=1e-10) and
            math.isclose(value, ath, rel_tol=0.015, abs_tol=1e-9)):
        return "ATH / Historischer Widerstand"
    try:
        idx = pd.to_datetime(data.index)
        cutoff = idx[-1] - pd.Timedelta(weeks=51)
    except Exception:
        return "Widerstand"
    h = highs.to_numpy(dtype=float)
    if len(h) >= 11:
        pivots = argrelextrema(h, np.greater_equal, order=5)[0]
        for i in pivots:
            pivot_value = float(h[i])
            if (abs(pivot_value - value) / max(abs(value), 1e-9) <= 0.015
                    and idx[i] <= cutoff):
                return "Historischer Widerstand"
    return "Widerstand"


def find_nearest(levels: Iterable[float], close: float, above: bool, count: int = 2) -> list[float]:
    vals = [float(x) for x in levels if x is not None]
    if above:
        vals = [x for x in vals if x > close * 1.002]
        vals.sort()
    else:
        vals = [x for x in vals if x < close * 0.998]
        vals.sort(reverse=True)
    return vals[:count]


def detect_abc(data: pd.DataFrame, close: float, direction: str) -> tuple[bool, str, Optional[tuple[float, float]], Optional[tuple[float, float, float]]]:
    """A-B-C nur fuer eine klar erkennbare letzte Swing-Struktur.

    Long: A = Swing-Low, B = nachfolgendes Swing-High, C = hoeheres Swing-Low.
    Fuer eine aktive Extension wird zusaetzlich verlangt, dass der aktuelle
    Schlusskurs B ueberwunden hat. Ein einfacher Breakout allein reicht nicht.
    Short wird spiegelbildlich behandelt.
    """
    if len(data) < 60:
        return False, "Zu wenig Daten fuer A-B-C", None, None
    d = data.iloc[-180:].copy()
    h = d["High"].to_numpy(dtype=float)
    l = d["Low"].to_numpy(dtype=float)
    order = 5
    hi_idx = list(argrelextrema(h, np.greater_equal, order=order)[0])
    lo_idx = list(argrelextrema(l, np.less_equal, order=order)[0])
    pivots = [(i, "H", float(h[i])) for i in hi_idx] + [(i, "L", float(l[i])) for i in lo_idx]
    pivots.sort(key=lambda x: x[0])
    # Komprimiere auf alternierende Pivottypen, behalte den extremeren Punkt.
    alt = []
    for p in pivots:
        if alt and alt[-1][1] == p[1]:
            if (p[2] > alt[-1][2]) if p[1] == "H" else (p[2] < alt[-1][2]):
                alt[-1] = p
        else:
            alt.append(p)
    # Immer die JÜNGSTE qualifizierte A-B-C-Struktur verwenden.
    # Wichtig: Eine ältere bereits bestätigte Struktur darf eine jüngere,
    # noch nicht bestätigte Struktur niemals überstimmen (Look-ahead-/
    # Zustandsfehler). Deshalb rückwärts durch die Kandidaten suchen und
    # beim ersten qualifizierten Kandidaten stoppen.
    if direction == "bullisch":
        for i in range(len(alt) - 3, -1, -1):
            a, b, c = alt[i:i+3]
            if (a[1], b[1], c[1]) == ("L", "H", "L") and c[2] > a[2] and b[2] > a[2]:
                # C muss abgeschlossen sein und der Kurs darf noch nicht unter C liegen.
                if c[0] < len(d) - 1 and close >= c[2] * 0.995:
                    confirmed = close > b[2] * 1.002
                    status = "Bestätigt" if confirmed else "Struktur vorhanden – noch kein A-B-C-Breakout"
                    return confirmed, status, (a[2], b[2]), (a[2], b[2], c[2])
    elif direction == "baerisch":
        for i in range(len(alt) - 3, -1, -1):
            a, b, c = alt[i:i+3]
            if (a[1], b[1], c[1]) == ("H", "L", "H") and c[2] < a[2] and b[2] < a[2]:
                if c[0] < len(d) - 1 and close <= c[2] * 1.005:
                    confirmed = close < b[2] * 0.998
                    status = "Bestätigt" if confirmed else "Struktur vorhanden – noch kein A-B-C-Breakdown"
                    return confirmed, status, (a[2], b[2]), (a[2], b[2], c[2])
    return False, "Keine qualifizierte A-B-C-Struktur", None, None


def fibonacci_extension(data: pd.DataFrame, abc: tuple[float, float, float], direction: str) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """A-B-C-Extension: 127,2 / 161,8 / 261,8 Prozent des AB-Impulses."""
    a, b, c = abc
    if direction == "bullisch":
        move = b - a
        if move <= 0:
            return None, None, None
        return c + move * 1.272, c + move * 1.618, c + move * 2.618
    if direction == "baerisch":
        move = a - b
        if move <= 0:
            return None, None, None
        return c - move * 1.272, c - move * 1.618, c - move * 2.618
    return None, None, None


def trend_channel_upper(data: pd.DataFrame, close: float) -> Optional[float]:
    """Robuste obere Trendkanal-Projektion aus mindestens drei Swing-Hochs.
    Es wird bewusst nur projiziert, wenn die Hochpunkte eine steigende Geometrie
    bilden; bei zu wenig/instabilen Punkten bleibt das Feld leer."""
    d = data.iloc[-180:].copy()
    if len(d) < 60:
        return None
    hi = d["High"].to_numpy(float)
    idx = argrelextrema(hi, np.greater_equal, order=5)[0]
    if len(idx) < 3:
        return None
    idx = idx[-6:]
    y = hi[idx]
    x = idx.astype(float)
    slope, intercept = np.polyfit(x, y, 1)
    if slope <= 0:
        return None
    fitted = slope * x + intercept
    if np.max(np.abs(y - fitted) / np.maximum(y, 1e-9)) > 0.04:
        return None
    proj = slope * (len(d) - 1) + intercept
    return float(proj) if proj > close * 1.005 else None


def detect_formation(data: pd.DataFrame, close: float, direction: str) -> tuple[str, Optional[float]]:
    """Konservative Measured-Move-Erkennung für Range/Dreieck/Flaggen-ähnliche
    Konsolidierungen. Keine Formation wird erzwungen."""
    d = data.iloc[-80:].copy()
    if len(d) < 40:
        return "Keine belastbare Formation", None
    hi = float(d["High"].max()); lo = float(d["Low"].min())
    width = hi - lo
    if width <= 0 or close <= 0:
        return "Keine belastbare Formation", None
    recent = d.iloc[-20:]
    recent_width = float(recent["High"].max() - recent["Low"].min())
    # Kompakte Konsolidierung nach vorheriger Bewegung -> konservativer Range measured move.
    if recent_width <= width * 0.55:
        prior = d.iloc[:-20]
        if len(prior) >= 15:
            ph = float(prior["High"].max()); pl = float(prior["Low"].min())
            impulse = ph - pl
            if impulse > close * 0.08:
                if direction == "bullisch" and close >= float(recent["Low"].min()):
                    return "Konsolidierung / Flaggen-ähnlich", float(close + impulse)
                if direction == "baerisch":
                    return "Konsolidierung / Flaggen-ähnlich", float(close - impulse)
    # Dreieck: schrumpfende Bandbreite in der zweiten Hälfte.
    first = d.iloc[:40]; second = d.iloc[-40:]
    w1 = float(first["High"].max() - first["Low"].min())
    w2 = float(second["High"].max() - second["Low"].min())
    if w1 > 0 and w2 < w1 * 0.65:
        return "Dreieck/Konsolidierung", float(close + w1 if direction == "bullisch" else close - w1)
    return "Keine belastbare Formation", None


def round_number_zone(close: float) -> Optional[float]:
    if close <= 0:
        return None
    # Psychologische Marken passend zur Größenordnung des Instruments.
    step = 0.01 if close < 1 else 0.05 if close < 10 else 1 if close < 100 else 5 if close < 1000 else 50
    candidate = round(close / step) * step
    if abs(candidate - close) / close <= 0.025:
        return float(candidate)
    return None


def overextension_signal(data: pd.DataFrame, close: float, ema200: Optional[float]) -> str:
    if ema200 is None or ema200 <= 0:
        return "Nicht bestimmbar – GD200 fehlt"
    dist = abs(close - ema200) / ema200 * 100
    bb_mid = data["Close"].rolling(20).mean().iloc[-1]
    bb_std = data["Close"].rolling(20).std(ddof=0).iloc[-1]
    if pd.notna(bb_mid) and pd.notna(bb_std) and bb_std > 0:
        z = abs(close - bb_mid) / (2 * bb_std)
        if dist >= 25 or z >= 1.8:
            return f"Hoch – GD200-Abstand {dist:.1f}% / BB-Ausdehnung {z:.1f}x"
        if dist >= 15 or z >= 1.3:
            return f"Moderat – GD200-Abstand {dist:.1f}% / BB-Ausdehnung {z:.1f}x"
    if dist >= 15:
        return f"Moderat – GD200-Abstand {dist:.1f}%"
    return f"Keine markante Überdehnung – GD200-Abstand {dist:.1f}%"


_SECTOR_MAP_CACHE = None

def _load_sector_maps() -> tuple[dict, dict, dict, dict]:
    """Liest die bereits im Projekt vorhandenen Sektor-Mappings aus analyse.py,
    ohne analyse.py zu importieren/auszuführen. Damit bleibt die Check-Datei
    unabhängig von API-Keys und übernimmt trotzdem die Projektquelle der Wahrheit."""
    global _SECTOR_MAP_CACHE
    if _SECTOR_MAP_CACHE is not None:
        return _SECTOR_MAP_CACHE
    maps = ({}, {}, {}, {})
    path = os.path.join(os.path.dirname(__file__), "analyse.py")
    try:
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
        names = {"sektoren_map": 0, "sektoren_aktien": 1, "eu_sektoren_etf": 2, "dax_aktien": 3}
        values = [None] * 4
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                idx = names.get(node.targets[0].id)
                if idx is not None:
                    try:
                        values[idx] = ast.literal_eval(node.value)
                    except Exception:
                        pass
        maps = tuple(v if isinstance(v, dict) else {} for v in values)
    except Exception:
        pass
    _SECTOR_MAP_CACHE = maps
    return maps


def _sector_etf_for_row(row) -> tuple[Optional[str], Optional[str]]:
    ticker = str(row.get("Ticker", "")).strip()
    sector = str(row.get("Sektor", "")).strip()
    sector_map, us_stocks, eu_etfs, eu_stocks = _load_sector_maps()
    if "." in ticker:
        for sec, tickers in eu_stocks.items():
            if ticker in tickers:
                for etf, etf_sector in eu_etfs.items():
                    if etf_sector == sec:
                        return etf, sec
    else:
        for etf, tickers in us_stocks.items():
            if ticker in tickers:
                return etf, sector_map.get(etf, sector)

    # Robuster Fallback: Wenn der Ticker noch nicht explizit im Projekt-Mapping
    # steht, verwenden wir das bereits in Offene_Positionen.csv vorhandene
    # Sektor-Feld und suchen dazu den passenden Sektor-ETF. Dadurch gehen
    # vorhandene Sektordaten nicht verloren, nur weil ein neuer Titel noch
    # nicht in der Ticker-Liste des Scanners hinterlegt wurde.
    if sector:
        for etf, etf_sector in eu_etfs.items():
            if str(etf_sector).strip().lower() == sector.lower():
                return etf, sector
        for etf, mapped_sector in sector_map.items():
            if str(mapped_sector).strip().lower() == sector.lower():
                return etf, sector

    return None, sector or None


def sector_relative_strength(row, close: float, data: pd.DataFrame) -> str:
    """Berechnet die bestehende Projektdefinition der Sektor-RS: 5T-Aktie
    gegen den passenden Sektor-ETF. Keine neue Rotationslogik, sondern die
    bereits vorhandene Projektlogik als Kontextsignal."""
    if row is None or data.empty or len(data) < 6:
        return "Nicht verfügbar – zu wenig Daten"
    etf, sector = _sector_etf_for_row(row)
    if not etf:
        return "Nicht verfügbar – kein Sektor-ETF im Projekt-Mapping"
    try:
        stock_5d = (float(data["Close"].iloc[-1]) / float(data["Close"].iloc[-6]) - 1) * 100
        etf_data = fetch_history(etf, instrument_type="ETF")
        if etf_data.empty or len(etf_data) < 6:
            return f"Nicht verfügbar – {etf}: keine ausreichenden ETF-Daten"
        etf_5d = (float(etf_data["Close"].iloc[-1]) / float(etf_data["Close"].iloc[-6]) - 1) * 100
        diff = stock_5d - etf_5d
        if diff >= 3:
            label = "Stark positiv"
        elif diff > 0:
            label = "Positiv"
        elif diff <= -3:
            label = "Negativ"
        else:
            label = "Leicht negativ"
        return f"{label} ({diff:+.1f} %-Pkt.; Aktie {stock_5d:+.1f}% vs. {sector or 'Sektor'} {etf_5d:+.1f}%)"
    except Exception as exc:
        return f"Nicht verfügbar – Berechnung fehlgeschlagen ({type(exc).__name__})"

def determine_state(data: pd.DataFrame, close: float, resistances: list[float], supports: list[float], abc_status: str) -> tuple[str, str, str]:
    ema20 = data["Close"].ewm(span=20, adjust=False).mean().iloc[-1]
    ema50 = data["Close"].ewm(span=50, adjust=False).mean().iloc[-1]
    ema200 = data["Close"].ewm(span=200, adjust=False).mean().iloc[-1] if len(data) >= 200 else None
    ema50_prev = data["Close"].ewm(span=50, adjust=False).mean().iloc[-6] if len(data) >= 205 else data["Close"].ewm(span=50, adjust=False).mean().iloc[max(0, len(data)-6)]
    slope_up = ema50 > ema50_prev
    slope_down = ema50 < ema50_prev
    if ema200 is not None and close > ema50 > ema200 and slope_up:
        trend = "Bullisch"
    elif ema200 is not None and close < ema50 < ema200 and slope_down:
        trend = "Baerisch"
    elif close > ema50 and slope_up:
        trend = "Leicht bullisch"
    elif close < ema50 and slope_down:
        trend = "Leicht baerisch"
    else:
        trend = "Seitwaerts/neutral"

    if resistances and close >= resistances[0] * 0.995:
        state = "Widerstandstest"
        # bestätigter Breakout = Schluss über der nächsten markanten Zone.
        if close > resistances[0] * 1.002:
            state = "Breakout / Aufwaertszustand"
    elif supports and close <= supports[0] * 1.005:
        state = "Supporttest"
    elif trend in {"Bullisch", "Leicht bullisch"}:
        state = "Aufwaertstrend"
    elif trend in {"Baerisch", "Leicht baerisch"}:
        state = "Abwaertstrend"
    else:
        state = "Seitwaerts/neutral"

    if abc_status == "Bestätigt":
        state += " + A-B-C bestätigt"
    lage = f"{state}; Trend={trend}"
    return trend, state, lage


def immediate_resistance_within_10pct(future_highs: Iterable[float], close: float) -> Optional[float]:
    """Naechster relevanter Widerstand <= 10 % oberhalb des Kurses.
    Genau 10,0 % blockiert Fibonacci; >10 % ist ein entfernter langfristiger/historischer Referenzlevel.
    """
    if close is None or close <= 0:
        return None
    upper = close * (1.0 + IMMEDIATE_RESISTANCE_MAX_DISTANCE)
    candidates = [
        float(level) for level in future_highs
        if level > close * 1.002
        and level <= upper + max(1e-12, abs(upper) * 1e-10)
    ]
    return min(candidates) if candidates else None


def analyze_technical(data: pd.DataFrame, row=None) -> TechnicalResult:
    result = TechnicalResult()
    quality_diagnostic = _quality_diagnostic(data)
    history_source = str((getattr(data, "attrs", {}) or {}).get("history_source") or "")
    quality_payload = _quality_payload(data)
    quality_status = str(quality_payload.get("quality_status") or "").upper()
    if quality_status == "INCOMPLETE":
        result.data_quality = "Datenqualität unvollständig – Chartanalyse gesperrt"
        error = str((getattr(data, "attrs", {}) or {}).get("history_error") or "")
        result.note = "Keine technische Zustandsbewertung: Die aktuelle Kursreihe hat die Qualitäts- oder Aktualitätsprüfung nicht bestanden."
        if quality_diagnostic:
            result.note += f" Datenprüfung: {quality_diagnostic}."
        if error:
            result.note += f" Abrufdiagnose: {error}."
        if history_source:
            result.note += f" Quelle geprüft: {history_source}."
        return result
    if data.empty:
        result.data_quality = "Keine Kursdaten"
        result.note = "Technische Analyse nicht möglich; keine belastbare Kursreihe verfügbar."
        if quality_diagnostic:
            result.note += f" Datenprüfung: {quality_diagnostic}."
        history_error = str((getattr(data, "attrs", {}) or {}).get("history_error") or "")
        if history_error:
            result.note += f" Abrufdiagnose: {history_error}."
        if history_source:
            result.note += f" Quelle geprüft: {history_source}."
        return result
    if len(data) < 60:
        result.data_quality = f"Zu wenig Kursdaten ({len(data)} Handelstage)"
        result.close = last_completed_close(data)
        result.note = "Für eine vollständige technische Zustandsanalyse sind mindestens 60 Handelstage erforderlich."
        if quality_diagnostic:
            result.note += f" Datenprüfung: {quality_diagnostic}."
        if history_source:
            result.note += f" Quelle: {history_source}."
        return result

    close = last_completed_close(data)
    result.close = close
    if close is None or close <= 0:
        result.data_quality = "Ungültiger Schlusskurs"
        return result

    closes = data["Close"].astype(float)
    result.ema20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
    result.ema50 = float(closes.ewm(span=50, adjust=False).mean().iloc[-1])
    result.ema200 = float(closes.ewm(span=200, adjust=False).mean().iloc[-1]) if len(data) >= 200 else None
    delta = closes.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    rs = gain / loss.clip(lower=1e-9)
    result.rsi = float((100 - 100/(1+rs)).iloc[-1])

    swing_hi, swing_lo = swing_levels(data)
    # Zwei getrennte Ebenen: aktuelle Zonen oberhalb des Kurses UND die
    # zuletzt gebrochene Widerstandszone. Dadurch kann ein echter Breakout
    # erkannt werden, ohne den gebrochenen Widerstand aus dem Datenmodell
    # zu verlieren.
    prior_highs = [x for x in swing_hi if x < close * 1.002]
    future_highs = [x for x in swing_hi if x > close * 1.002]
    prior_resistance = max(prior_highs) if prior_highs else None
    supports = cluster_levels(find_nearest(swing_lo, close, above=False, count=8))
    current_resistances = cluster_levels(find_nearest(future_highs, close, above=True, count=8))
    long_term_resistances = long_term_resistance_levels(data, close)
    resistances = cluster_levels(current_resistances + long_term_resistances)
    # Direkte EMA-Supports werden nur aufgenommen, wenn sie unter dem Kurs liegen.
    if result.ema20 < close * 0.998:
        supports.append(result.ema20)
    if result.ema50 < close * 0.998:
        supports.append(result.ema50)
    supports = sorted(cluster_levels(supports), reverse=True)
    resistances = sorted(cluster_levels(resistances))

    # Uebergeordneter Widerstand: Das echte ATH wird nur dann als Referenz
    # aufgenommen, wenn der aktuelle Schlusskurs selbst das ATH erreicht. Ein
    # weit entferntes ATH wird nicht automatisch als Major-Level verwendet.
    # Die bestehende 52W-Major-Logik bleibt fuer Nicht-ATH-Level erhalten.
    high_52w = float(data["High"].iloc[-252:].max())
    all_time_high = float(data["High"].max())
    if math.isclose(close, all_time_high, rel_tol=1e-10, abs_tol=1e-10):
        major = all_time_high
    elif math.isclose(high_52w, all_time_high, rel_tol=1e-10, abs_tol=1e-10):
        major = None
    else:
        major = high_52w if high_52w > close * 1.01 else None

    # Vorläufige Trendrichtung fuer A-B-C.
    ema50_prev = float(closes.ewm(span=50, adjust=False).mean().iloc[-6])
    if result.ema200 is not None and close > result.ema50 > result.ema200 and result.ema50 > ema50_prev:
        direction = "bullisch"
    elif result.ema200 is not None and close < result.ema50 < result.ema200 and result.ema50 < ema50_prev:
        direction = "baerisch"
    elif close >= result.ema50:
        direction = "bullisch"
    else:
        direction = "baerisch"

    abc_ok, abc_status, abc_range, abc_points = detect_abc(data, close, direction)
    result.abc_status = abc_status

    # V2 Zielzonen: Fibonacci wird NUR nach Breakout + bestätigter A-B-C-Struktur
    # aktiviert. Ein Breakout allein reicht ausdrücklich nicht.
    # Ein bestätigtes A-B-C enthält bereits den strukturellen Break über B.
    # Falls kein relevanter Widerstand oberhalb vorhanden ist, darf dieser
    # Fall ausdrücklich NICHT Fibonacci blockieren. Existiert ein relevanter
    # Widerstand, muss dieser zusätzlich überwunden sein.
    # Fibonacci wird NUR nach bestaetigtem A-B-C + strukturellem Breakout
    # aktiviert. Ein weiter oben liegendes historischer Widerstand/ATH blockiert Fibonacci
    # NICHT: es bleibt als Historischer Widerstand separat bestehen. Damit bleiben
    # unsere beiden Faelle konsistent:
    #   Fall A: kein unmittelbarer Widerstand oberhalb ->
    #           bestaetigtes A-B-C reicht fuer Fibonacci.
    #   Fall B: ein unmittelbarer Widerstand wurde gerade getestet
    #           bzw. gebrochen -> erst deren Breakout muss bestaetigt sein;
    #           danach darf Fibonacci aktiv werden, auch wenn ein weiter
    #           entfernter historischer Widerstand/ATH noch oberhalb liegt.
    # `abc_ok` bestaetigt bereits den Break ueber B. `prior_resistance` ist die
    # letzte markante Widerstandszone VOR dem aktuellen Kurs und wird deshalb
    # zusaetzlich abgesichert. `resistances` oberhalb bleiben Ziel-/Kontextzonen,
    # blockieren Fibonacci aber nicht.
    # Fall A: Kein unmittelbarer Widerstand oberhalb -> ein
    # bestaetigtes A-B-C mit B-Bruch reicht fuer Fibonacci.
    # Fall B: Ein unmittelbarer Widerstand oberhalb des Kurses
    # existiert noch -> sie muss zuerst gebrochen sein. Weiter entfernte
    # historischer Widerstand/ATH (>10 %) blockieren Fibonacci nicht.
    immediate_resistance = immediate_resistance_within_10pct(future_highs, close)

    breakout_for_fib = bool(
        abc_ok and abc_points and immediate_resistance is None
    )
    if breakout_for_fib:
        result.fib1, result.fib2, result.fib3 = fibonacci_extension(data, abc_points, direction)
        result.fib_status = "Aktiv – Breakout + A-B-C bestätigt"
    elif abc_ok and abc_points and immediate_resistance is not None:
        result.fib_status = (
            f"Nicht aktiv – unmittelbarer Widerstand "
            f"bei {immediate_resistance:.2f} noch nicht gebrochen"
        )
    elif abc_ok and abc_points:
        result.fib_status = "Nicht aktiv – A-B-C-Breakout nicht bestätigt"
    else:
        result.fib_status = "Nicht aktiv – bestätigte A-B-C-Struktur fehlt"

    # V2 parallel: dynamische Referenzen und Kontextsignale werden unabhängig
    # von Fibonacci berechnet. Sie sind keine automatischen Kursziele, wenn die
    # Datenqualität/Struktur sie nicht belastbar hergibt.
    result.channel_upper = trend_channel_upper(data, close)
    result.formation, result.measured_move = detect_formation(data, close, direction)
    result.round_number = round_number_zone(close)
    result.overextension = overextension_signal(data, close, result.ema200)
    result.sector_rs = sector_relative_strength(row, close, data)

    result.support1 = supports[0] if len(supports) > 0 else None
    result.support2 = supports[1] if len(supports) > 1 else None
    result.resistance1 = resistances[0] if len(resistances) > 0 else None
    result.resistance2 = resistances[1] if len(resistances) > 1 else None
    result.resistance1_label = resistance_label(result.resistance1, data, close)
    result.resistance2_label = resistance_label(result.resistance2, data, close)

    # Breakout: gegen die letzte markante Widerstandszone VOR dem aktuellen
    # Kurs pruefen. Nach dem Breakout wird genau diese Zone als Retest-Support
    # erhalten. Ein Widerstand oberhalb des aktuellen Kurses bleibt dagegen
    # ein kommendes Ziel und ist kein bereits bestaetigter Breakout.
    if prior_resistance is not None and close > prior_resistance * 1.002:
        result.breakout_status = "Bestätigter Breakout"
        result.retest_support = prior_resistance
    elif prior_resistance is not None and close >= prior_resistance * 0.995:
        result.breakout_status = "Widerstand wird getestet"
    else:
        result.breakout_status = "Kein bestätigter Breakout"

    state_resistances = resistances if resistances else ([prior_resistance] if prior_resistance is not None else [])
    result.trend, result.state, _ = determine_state(data, close, state_resistances, supports, result.abc_status)
    if result.breakout_status == "Bestätigter Breakout":
        result.state = "Breakout / Aufwaertszustand" + (" + A-B-C bestätigt" if result.abc_status == "Bestätigt" else "")

    # Historischen Widerstand vor der Konfluenz festlegen. Das ATH/52W-Hoch bleibt
    # unabhängig erhalten und darf nie durch eine Fibonacci-Projektion überschrieben werden.
    result.major_resistance = major
    result.major_resistance_label = resistance_label(major, data, close) if major is not None else ""

    # Konfluenzanalyse: mehrere unabhängige Referenzen in einer Zone bündeln.
    # Fibonacci ist dabei nur aktiv, wenn Breakout + A-B-C bestätigt wurden.
    refs = []
    for label, value in [
        ("Fibonacci 127,2%", result.fib1),
        ("Fibonacci 161,8%", result.fib2),
        ("Fibonacci 261,8%", result.fib3),
        ("Trendkanal", result.channel_upper),
        ("Measured Move", result.measured_move),
        ("Round Number", result.round_number),
        ("Historischer Widerstand", result.major_resistance),
    ]:
        if value is not None and value > close:
            refs.append((label, float(value)))

    groups = []
    for label, value in refs:
        placed = False
        for group in groups:
            center = float(np.mean([v for _, v in group]))
            if abs(value - center) / center <= 0.02:
                group.append((label, value))
                placed = True
                break
        if not placed:
            groups.append([(label, value)])

    strong = [g for g in groups if len(g) >= 2]
    if strong:
        g = max(strong, key=len)
        lo = min(v for _, v in g)
        hi = max(v for _, v in g)
        result.confluence = (f"{lo:.2f}-{hi:.2f}: " +
                             ", ".join(label for label, _ in g))
    elif refs:
        result.confluence = "Keine Mehrfach-Konfluenz; Referenzen: " + ", ".join(label for label, _ in refs[:6])

    # Primärlogik der Zielzone:
    # 1) technische Widerstände oberhalb haben Vorrang, wenn vorhanden;
    # 2) fehlt ein relevanter Widerstand, werden aktive Fibonacci-
    #    Extensions als primäre Projektion verwendet;
    # 3) parallel bleiben Kanal, Formation und Round Number als Bestätigung;
    # 4) Historischer Widerstand bleibt immer separat.
    if resistances:
        primary = [(v, resistance_label(v, data, close)) for v in resistances if v > close]
    else:
        primary = []

    if not primary and result.fib_status.startswith("Aktiv"):
        primary = [(v, label) for v, label in [
            (result.fib1, "Fibonacci 127,2%"),
            (result.fib2, "Fibonacci 161,8%"),
            (result.fib3, "Fibonacci 261,8%"),
        ] if v is not None and v > close]

    # Konfluenzzone hat Vorrang vor einer einzelnen Referenz, sofern sie nicht
    # ausschließlich aus dem historischen Widerstand besteht.
    if strong:
        g = min(strong, key=lambda group: min(v for _, v in group))
        non_major = [(label, value) for label, value in g if label != "Historischer Widerstand"]
        if len(non_major) >= 2:
            lo = min(v for _, v in non_major)
            hi = max(v for _, v in non_major)
            result.note = f"Konfluenzzone {lo:.2f}-{hi:.2f}: " + ", ".join(label for label, _ in non_major)
        elif primary:
            value, label = min(primary, key=lambda x: x[0])
            result.note = f"Nächste technische Referenz: {value:.2f} ({label})."
    elif primary:
        value, label = min(primary, key=lambda x: x[0])
        result.note = f"Nächste technische Referenz: {value:.2f} ({label})."
    else:
        # Kein relevanter Widerstand: Kanal/Formation/Round Number dienen als
        # sekundäre Referenzen. Das ist ausdrücklich kein erzwungenes Kursziel.
        secondary = [(v, label) for v, label in [
            (result.channel_upper, "Trendkanal"),
            (result.measured_move, "Measured Move"),
            (result.round_number, "Round Number"),
        ] if v is not None and v > close]
        if secondary:
            value, label = min(secondary, key=lambda x: x[0])
            result.note = f"Keine relevante Resistance oberhalb; nächste Referenz: {value:.2f} ({label})."
        else:
            result.note = "Keine belastbare Zielreferenz oberhalb des aktuellen Kurses."

    quality = "hoch" if len(data) >= 200 else "mittel"
    # yfinance liefert einen DatetimeIndex; Offline-/Testreihen können jedoch
    # auch einen numerischen Index haben. Die Datenqualitaetsmeldung darf
    # deshalb niemals am Index-Typ scheitern.
    try:
        last_date = pd.Timestamp(data.index[-1]).date().isoformat()
    except Exception:
        last_date = str(data.index[-1])
    result.data_quality = f"{quality}; {len(data)} Handelstage; letzter Schluss {last_date}"
    if quality_diagnostic:
        result.data_quality += f"; {quality_diagnostic}"
    if history_source:
        result.data_quality += f"; Quelle={history_source}"
    # Der bereits berechnete Zielzonen-/Konfluenzhinweis bleibt erhalten.
    # Nur wenn noch kein spezifischer Hinweis gesetzt wurde, verwenden wir
    # die allgemeine Regelmeldung.
    if not result.note:
        result.note = (
            "Breakout aktiviert Fibonacci nicht automatisch. "
            "Fibonacci nur bei bestätigter A-B-C-Struktur. "
            "historischer Widerstand bleibt separat erhalten."
        )
    if quality_diagnostic:
        result.note += f" Datenhinweis: {quality_diagnostic}; technische Werte sind entsprechend vorläufig."
    return result


def performance(entry: Optional[float], close: Optional[float], direction: str) -> Optional[float]:
    if entry is None or close is None or entry == 0:
        return None
    raw = (close - entry) / entry * 100
    return -raw if str(direction).strip().lower() == "short" else raw


def canonical_closed_performance_points(row) -> float:
    """Validiert und liefert Performance in Prozentpunkten für eine neue Archivzeile.

    Die Einheit wird ausschließlich durch den Vergleich beider möglichen
    Darstellungen mit der unabhängigen Long-/Short-Neuberechnung erkannt.
    Es gibt keine Betragsschwelle oder automatische Skalierungsheuristik.
    """
    entry = parse_number(row.get("Einstieg"))
    close = parse_number(row.get("Ausstiegskurs"))
    direction = str(row.get("Richtung", "")).strip().lower()
    stored = parse_number(row.get("Performance_Seit_Einstieg%"))
    if (
        entry is None or close is None
        or not math.isfinite(entry) or not math.isfinite(close)
        or entry <= 0 or close <= 0
    ):
        raise RuntimeError(
            "Sicherheitsabbruch: neue Historienzeile benötigt gültige endliche "
            "positive Einstiegs- und Ausstiegskurse."
        )
    if direction not in {"long", "short"}:
        raise RuntimeError("Sicherheitsabbruch: neue Historienzeile benötigt Richtung Long oder Short.")
    raw_expected = performance(entry, close, direction)
    if raw_expected is None or not math.isfinite(raw_expected):
        raise RuntimeError(
            "Sicherheitsabbruch: neu berechnete Performance ist nicht endlich."
        )
    expected = round(raw_expected, 2)
    # Bei vollständigen, bestätigten Exit-Fakten ist die Performance direkt
    # berechenbar. Ein Live-Kurs ist für einen geschlossenen Trade ausdrücklich
    # nicht erforderlich. Ein fehlender gespeicherter Wert wird daher kanonisch
    # aus Einstieg/Ausstieg/Richtung ergänzt; vorhandene Werte bleiben streng
    # auf Einheit und rechnerische Übereinstimmung geprüft.
    if stored is None:
        return expected
    # Bei exakt 0 % sind Prozentverhältnis und Prozentpunkte numerisch identisch.
    # Ein gespeicherter Nullwert ist deshalb nicht mehrdeutig, sondern korrekt.
    if math.isfinite(stored) and round(float(stored), 2) == 0.0 and expected == 0.0:
        return expected
    ratio_matches = round(float(stored) * 100.0, 2) == expected
    points_match = round(float(stored), 2) == expected
    if ratio_matches == points_match:
        reason = "mehrdeutig" if ratio_matches else "weder Verhältniswert noch Prozentpunktwert"
        raise RuntimeError(
            f"Sicherheitsabbruch: neue Historienzeile hat einen {reason} "
            f"(gespeichert={stored!r}, Soll={expected:.2f})."
        )
    return expected


def make_row(row, tech: TechnicalResult) -> dict:
    ticker = str(row.get("Ticker", "")).strip()
    name = str(row.get("Name", "")).strip() or ticker
    if _ist_gold_spot_ticker(ticker):
        ticker = GOLD_SPOT_TICKER
        if not str(row.get("Name", "")).strip():
            name = "Gold Spot"
    entry = parse_number(row.get("Einstieg"))
    # Die technische Analyse bleibt strikt an tech.close (Quality-Gate)
    # gebunden. Für die sichtbare Kurs-/Performance-Spalte hat der vom
    # unmittelbar vorherigen Tracker gelieferte aktuelle Kurs Vorrang.
    technical_close = tech.close
    tracker_close = parse_number(row.get("Aktueller_Kurs"))
    display_close = (
        tracker_close if tracker_close is not None and tracker_close > 0
        else technical_close
    )
    direction = str(row.get("Richtung", "")).strip().capitalize()
    if direction not in {"Long", "Short"}:
        raise RuntimeError(
            f"Sicherheitsabbruch: {ticker} besitzt keine gültige Richtung Long/Short "
            "aus dem Positionen-Tracker."
        )
    perf = performance(entry, display_close, direction)
    close = technical_close
    if tech.close is None:
        quality = tech.data_quality
    else:
        quality = tech.data_quality

    sector = str(row.get("Sektor", "")).strip()
    if ticker.upper() == "PPFD.SG":
        sector = "Edelmetalle / Silber"
    elif ticker.upper() == GOLD_FUTURES_TICKER:
        sector = "Edelmetalle / Gold (Future)"
    elif _ist_gold_spot_ticker(ticker):
        sector = "Edelmetalle / Gold (Spot)"

    target_zone = ""
    # Feste Zielzonen-Hierarchie:
    # 1. bestaetigte Mehrfach-Konfluenz
    # 2. naechster Widerstand 1
    # 3. aktives Fibonacci-Ziel
    # 4. Trendkanal-Obergrenze
    # 5. Measured Move
    # 6. Round Number
    # Uebergeordneter Widerstand / ATH bleibt separat und wird NICHT angehaengt.
    if tech.confluence and "Keine Mehrfach-Konfluenz" not in tech.confluence and "Keine" not in tech.confluence:
        target_zone = tech.confluence
    elif tech.resistance1 is not None and tech.close is not None and tech.resistance1 > tech.close:
        target_zone = f"{tech.resistance1:.2f} ({tech.resistance1_label})"
    elif tech.fib_status.startswith("Aktiv"):
        fibs = [(v, label) for v, label in [
            (tech.fib1, "Fibonacci 127,2%"), (tech.fib2, "Fibonacci 161,8%"),
            (tech.fib3, "Fibonacci 261,8%"),
        ] if v is not None and tech.close is not None and v > tech.close]
        if fibs:
            value, label = min(fibs, key=lambda x: x[0])
            target_zone = f"{value:.2f} ({label})"
    elif tech.channel_upper is not None and tech.close is not None and tech.channel_upper > tech.close:
        target_zone = f"{tech.channel_upper:.2f} (Trendkanal)"
    elif tech.measured_move is not None and tech.close is not None and tech.measured_move > tech.close:
        target_zone = f"{tech.measured_move:.2f} (Measured Move)"
    elif tech.round_number is not None and tech.close is not None and tech.round_number > tech.close:
        target_zone = f"{tech.round_number:.2f} (Round Number)"

    return {
        "Ticker": ticker,
        "Name": name,
        "Steuerungsart": steuerungsart(row.get("Ideen_Quelle", "")),
        "Sektor": sector,
        "Markt": str(row.get("Markt", "")).strip(),
        "Waehrung": str(row.get("Waehrung", "")).strip(),
        "Richtung": direction,
        "Status": "Offen",
        "Einstiegsdatum": str(row.get("Einstiegsdatum", "")).strip(),
        "Einstieg": fmt_num(entry),
        # Ausschließlich den validierten Quellwert sichtbar machen; keine Stop-Neuberechnung.
        "Stop": fmt_num(row.get("Stop")),
        "Aktueller_Kurs": fmt_num(display_close),
        "Performance_Seit_Einstieg%": fmt_num(perf),
        "Technischer_Zustand": tech.state,
        "Trendrichtung": tech.trend,
        "Technische_Lage": tech.state,
        "Support_1": fmt_num(tech.support1),
        "Support_2": fmt_num(tech.support2),
        "Widerstand_1": fmt_num(tech.resistance1),
        "Widerstand_2": fmt_num(tech.resistance2),
        "Widerstand_1_Label": tech.resistance1_label,
        "Widerstand_2_Label": tech.resistance2_label,
        "Breakout_Status": tech.breakout_status,
        "A-B-C_Status": tech.abc_status,
        "Fibonacci_Status": tech.fib_status,
        "Fibonacci_Ziel_1": fmt_num(tech.fib1),
        "Fibonacci_Ziel_2": fmt_num(tech.fib2),
        "Fibonacci_Ziel_3": fmt_num(tech.fib3),
        "Trendkanal_Obergrenze": fmt_num(tech.channel_upper),
        "Measured_Move_Ziel": fmt_num(tech.measured_move),
        "Formation": tech.formation,
        "Round_Number_Zone": fmt_num(tech.round_number),
        "Uebergeordneter_Widerstand": fmt_num(tech.major_resistance),
        "Uebergeordneter_Widerstand_Label": tech.major_resistance_label,
        "Ueberdehnung": tech.overextension,
        "Relative_Staerke_Sektor": tech.sector_rs,
        "Konfluenz": tech.confluence,
        "Retest_Support": fmt_num(tech.retest_support),
        "Technische_Zielzone": target_zone,
        "Datenqualitaet": quality,
        "Analysehinweis": tech.note,
        "OS_WKN": str(row.get("OS_WKN", "")).strip(),
        "OS_Einstiegskurs": fmt_num(row.get("OS_Einstiegskurs", "")),
        "OS_Aktueller_Kurs": fmt_num(row.get("OS_Aktueller_Kurs", "")),
        "OS_Performance%": fmt_num(row.get("OS_Performance%", "")),
        "OS_Quelle": str(row.get("OS_Quelle", "")).strip(),
        "OS_Kurszeit": str(row.get("OS_Kurszeit", "")).strip(),
    }


def extract_closed_history(df: pd.DataFrame) -> pd.DataFrame:
    """Uebernimmt Gestoppt/Verkauft als historische Faktenbasis.
    Keine aktuelle technische Neuberechnung fuer geschlossene Positionen.
    """
    closed = df[df["Status"].astype(str).str.strip().str.lower().isin({"gestoppt", "verkauft"})].copy()
    for col in HISTORY_HEADERS:
        if col not in closed.columns:
            closed[col] = ""
    return closed[HISTORY_HEADERS].copy()


def sort_closed_history_by_exit_date(df: pd.DataFrame) -> pd.DataFrame:
    """Sortiert geschlossene Positionen deterministisch nach Ausstieg, Ticker, Einstieg.

    Alle drei Schlüssel werden aufsteigend sortiert. Fehlende Datumswerte stehen
    jeweils zuerst; identische vollständige Schlüssel behalten ihre Eingangsreihenfolge.
    Historische Fakten werden nicht verändert.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=HISTORY_HEADERS) if df is None else df.copy()
    result = df.copy()
    required = ("Ausstiegsdatum", "Ticker", "Einstiegsdatum")
    missing = [column for column in required if column not in result.columns]
    if missing:
        raise ValueError(f"Historie benötigt für die Sortierung die Spalten: {', '.join(missing)}.")

    def _sort_date(value, field):
        if value is None or str(value).strip() == "":
            return pd.NaT
        parsed = parse_position_date(value, field=f"Historie: {field}")
        return pd.Timestamp(parsed) if parsed is not None else pd.NaT

    result["__sort_exit_date"] = result["Ausstiegsdatum"].apply(
        lambda value: _sort_date(value, "Ausstiegsdatum")
    )
    result["__sort_ticker"] = result["Ticker"].fillna("").astype(str).str.strip().str.casefold()
    result["__sort_entry_date"] = result["Einstiegsdatum"].apply(
        lambda value: _sort_date(value, "Einstiegsdatum")
    )
    result["__stable_order"] = range(len(result))
    result = result.sort_values(
        ["__sort_exit_date", "__sort_ticker", "__sort_entry_date", "__stable_order"],
        ascending=[True, True, True, True],
        na_position="first", kind="mergesort",
    ).drop(columns=["__sort_exit_date", "__sort_ticker", "__sort_entry_date", "__stable_order"])
    return result.reset_index(drop=True)


def numbered_closed_history_rows(df: pd.DataFrame) -> list[list]:
    """Erzeugt die sichtbaren Tab-2-Datenzeilen mit Nummer 1..N."""
    ordered = sort_closed_history_by_exit_date(df)
    return [
        [row.get(column, "") for column in HISTORY_HEADERS] + [number]
        for number, (_, row) in enumerate(ordered.iterrows(), start=1)
    ]


def _load_private_recovery_history(
    encoded_payload: str,
    *,
    expected_sha256: str | None = None,
    minimum_rows: int | None = None,
) -> pd.DataFrame:
    """Lädt die private Wiederherstellung aus einem Actions-Secret.

    Standardaufrufe behalten den bisherigen Hash und Mindestbestand. Der
    dedizierte Recovery-Workflow darf beides ausschließlich aus seinem
    versionierten Recovery-Manifest übergeben.
    """
    compact = re.sub(r"\s+", "", str(encoded_payload or ""))
    if not compact:
        raise RuntimeError("Privater Wiederherstellungsbestand ist leer.")
    try:
        raw = base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise RuntimeError("Privater Wiederherstellungsbestand ist kein gültiges Base64.") from exc

    actual_sha256 = hashlib.sha256(raw).hexdigest()
    expected_sha256 = expected_sha256 or RECOVERY_HISTORY_SHA256
    minimum_rows = max(
        MINIMUM_PROTECTED_HISTORY_ROWS,
        MINIMUM_PROTECTED_HISTORY_ROWS if minimum_rows is None else int(minimum_rows),
    )
    if actual_sha256 != expected_sha256:
        raise RuntimeError(
            "Privater Wiederherstellungsbestand hat einen unerwarteten SHA-256-Hash; "
            "Import aus Sicherheitsgründen abgebrochen."
        )

    try:
        initial = pd.read_csv(
            io.BytesIO(raw), sep=";", dtype=str, encoding="utf-8-sig",
            keep_default_na=False,
        )
    except Exception as exc:
        raise RuntimeError("Private Wiederherstellungs-CSV konnte nicht gelesen werden.") from exc

    initial.columns = [str(column).strip() for column in initial.columns]
    if initial.columns.tolist() != HISTORY_HEADERS:
        raise RuntimeError(
            "Private Wiederherstellungs-CSV besitzt nicht exakt das erwartete "
            "Positionsschema/Spaltenlayout."
        )
    initial = initial[
        initial["Status"].astype(str).str.strip().str.lower().isin({"gestoppt", "verkauft"})
    ].copy()
    if len(initial) < minimum_rows:
        raise RuntimeError(
            "Private Wiederherstellungs-CSV enthält weniger als den geschützten "
            f"Mindestbestand ({len(initial)} < {minimum_rows})."
        )
    _closed_position_keys(initial)
    print(
        "HISTORIE: privater Wiederherstellungsbestand geladen und SHA-256 verifiziert | "
        f"{len(initial)} geschlossene Positionen"
    )
    return initial[HISTORY_HEADERS].copy()


def _private_recovery_integrity_config() -> tuple[str, int]:
    """Liefert Hash und exakte Anzahl aus dem Recovery-Manifest.

    Das Manifest ist nach Installation des Recovery-Pakets die gemeinsame
    Quelle für den Recovery-Workflow und spätere reguläre Läufe. Ohne Manifest
    bleibt die bisherige Hash-/Mindestbestandsregel als Rückwärtskompatibilität.
    """
    manifest_path = os.path.join("recovery", "recovery_manifest.json")
    if not os.path.isfile(manifest_path):
        return RECOVERY_HISTORY_SHA256, MINIMUM_PROTECTED_HISTORY_ROWS
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        if manifest.get("schema_version") != 1:
            raise ValueError("unbekannte schema_version")
        closed = manifest["closed_positions"]
        expected_hash = str(closed["sha256"]).lower()
        expected_count = closed["expected_count"]
        safety = manifest.get("safety") or {}
        if (
            safety.get("minimum_closed_positions") != MINIMUM_PROTECTED_HISTORY_ROWS
            or safety.get("require_unique_position_keys") is not True
            or safety.get("require_exact_source_hashes") is not True
            or safety.get("append_only_history") is not True
        ):
            raise ValueError("Sicherheitsregeln im Manifest sind nicht unverändert")
    except Exception as exc:
        raise RuntimeError("Recovery-Manifest für private Historie ist ungültig oder unvollständig.") from exc
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise RuntimeError("Recovery-Manifest enthält keinen gültigen SHA-256-Hash der privaten Historie.")
    if (
        not isinstance(expected_count, int)
        or isinstance(expected_count, bool)
        or expected_count < MINIMUM_PROTECTED_HISTORY_ROWS
    ):
        raise RuntimeError(
            "Recovery-Manifest unterschreitet den geschützten Mindestbestand "
            f"von {MINIMUM_PROTECTED_HISTORY_ROWS} geschlossenen Positionen."
        )
    return expected_hash, expected_count

def load_initial_history(initial_csv: str = "Geschlossene Positionen_Initialbestand.csv") -> pd.DataFrame:
    """Lädt die private Wiederherstellung, sofern per Secret bereitgestellt, sonst den Repo-Bestand."""
    private_payload = os.getenv(RECOVERY_HISTORY_ENV, "").strip()
    if private_payload:
        expected_hash, expected_count = _private_recovery_integrity_config()
        initial = _load_private_recovery_history(
            private_payload,
            expected_sha256=expected_hash,
            minimum_rows=expected_count,
        )
        if len(initial) != expected_count:
            raise RuntimeError(
                "Private Wiederherstellungshistorie weicht in der Anzahl vom "
                f"Recovery-Manifest ab ({len(initial)} != {expected_count})."
            )
        return initial

    if not os.path.exists(initial_csv):
        print(f"HISTORIE: Initialbestand nicht vorhanden: {initial_csv}")
        return pd.DataFrame(columns=HISTORY_HEADERS)
    initial = read_positions(initial_csv)
    for col in HISTORY_HEADERS:
        if col not in initial.columns:
            initial[col] = ""
    initial = initial[HISTORY_HEADERS].copy()
    initial = initial[
        initial["Status"].astype(str).str.strip().str.lower().isin({"gestoppt", "verkauft"})
    ].copy()
    print(f"HISTORIE: Initialbestand geladen | {len(initial)} geschlossene Positionen")
    return initial


def run_local(input_file: str = INPUT_FILE, output_csv: str = OUTPUT_CSV,
              history_csv: str = "Geschlossene Positionen.csv",
              include_history: bool = True):
    # input_file ist im GitHub-Workflow die vom unmittelbar vorherigen
    # positionen_tracker.py erzeugte/aktualisierte Laufzeitdatei – keine
    # historische CSV aus dem Repository.
    df = read_positions(input_file)
    if "Einstiegsdatum" not in df.columns:
        raise ValueError("Offene_Positionen.csv enthält keine Spalte 'Einstiegsdatum'.")
    open_df = select_open_positions(df)
    if include_history:
        current_closed_df = extract_closed_history(df)
        initial_closed_df = load_initial_history()
        closed_df = pd.concat([initial_closed_df, current_closed_df], ignore_index=True)
    else:
        # The post-OHLCV technical refresh is a read-only projection of OPEN
        # positions. It must not load or validate the unrelated closed-history
        # recovery corpus, which may contain legacy rows without entry dates.
        current_closed_df = pd.DataFrame(columns=HISTORY_HEADERS)
        initial_closed_df = pd.DataFrame(columns=HISTORY_HEADERS)
        closed_df = pd.DataFrame(columns=HISTORY_HEADERS)
        print("HISTORIE: fuer technischen OHLCV-Refresh bewusst nicht geladen.")

    if include_history and not closed_df.empty:
        keep, seen = [], set()
        for _, row in closed_df.iterrows():
            key = _history_key(row)
            if key in seen:
                continue
            seen.add(key)
            keep.append(row.to_dict())
        closed_df = pd.DataFrame(keep, columns=HISTORY_HEADERS).fillna("")
    closed_df = sort_closed_history_by_exit_date(closed_df)

    results = []
    runtime_tickers = list(dict.fromkeys(
        str(value).strip() for value in open_df["Ticker"].tolist()
        if str(value).strip()
    ))
    print(
        "OFFENE POSITIONEN+CHECK: "
        f"{len(open_df)} offene Position(en) aus {input_file} geladen | "
        f"{len(runtime_tickers)} unterschiedliche Symbole: "
        f"{', '.join(runtime_tickers) if runtime_tickers else '(keine)'}"
    )
    print(
        f"HISTORIE: {len(closed_df)} geschlossene Positionen uebernommen "
        f"(Initialbestand={len(initial_closed_df)}, aktuell={len(current_closed_df)})."
    )
    print("Gestoppte/verkaufte Positionen werden NICHT technisch neu berechnet.")

    for _, row in open_df.iterrows():
        ticker = str(row.get("Ticker", "")).strip()
        # select_open_positions() garantiert einen verwertbaren Ticker.
        # Nicht stillschweigend überspringen: jede offene Position muss in
        # diesem Lauf sichtbar durch den Daten-/Quality-Gate-Pfad laufen.
        if not ticker:
            raise RuntimeError("Interner Fehler: offene Position ohne Ticker nach Validierung.")
        print(f"CHECK: {ticker} | {row.get('Name','')}")
        instrument_type = row.get("Produkt_Typ", "")
        instrument_name = row.get("Name", "")
        if _is_etf_or_etc(instrument_type, instrument_name):
            hist = fetch_history(
                ticker, instrument_type=instrument_type,
                instrument_name=instrument_name,
            )
        else:
            hist = fetch_history(ticker)
        tech = analyze_technical(hist, row)
        if not hist.empty and tech.close is not None:
            ath = float(hist["High"].max())
            if ath > tech.close * 1.01:
                tech.major_resistance = ath
        results.append(make_row(row, tech))

    out = pd.DataFrame(results, columns=HEADERS)
    out.to_csv(output_csv, sep=";", decimal=",", index=False, encoding="utf-8-sig")
    closed_df.to_csv(history_csv, sep=";", decimal=",", index=False, encoding="utf-8-sig")
    print(f"LOKAL ERSTELLT: {output_csv} | {len(out)} offene Positionen")
    print(f"HISTORIE ERSTELLT: {history_csv} | {len(closed_df)} geschlossene Positionen")
    return out, closed_df


def google_credentials():
    """Verwendet exakt den bestehenden Projekt-OAuth-Mechanismus.

    Der im GDRIVE_TOKEN gespeicherte Scope wird übernommen; es werden KEINE
    eigenen Scopes erzwungen. Der Token wird einmal geladen und fuer den
    gesamten Drive/Sheets-Lauf wiederverwendet.
    """
    if not GOOGLE_AVAILABLE:
        raise RuntimeError("Google-Credentials/Client-Bibliotheken sind nicht verfügbar.")

    token = os.getenv("GDRIVE_TOKEN")
    if not token:
        raise RuntimeError("GDRIVE_TOKEN fehlt.")

    try:
        info = json.loads(token)
        creds = Credentials.from_authorized_user_info(info)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        if not creds.valid:
            raise RuntimeError("GDRIVE_TOKEN ist nach Laden/Refresh nicht gültig.")
        return creds
    except Exception as exc:
        raise RuntimeError(f"GDRIVE_TOKEN konnte nicht verwendet werden: {exc}") from exc

def _google_batch_update_with_retry(sheets, spreadsheet_id: str, body: dict, context: str = "Google-Sheets batchUpdate", max_attempts: int = 4):
    """Fuehrt batchUpdate mit begrenztem Retry nur fuer transiente 5xx-Fehler aus.

    4xx-Fehler (z.B. fehlerhafte mergeCells-Anfragen) werden sofort weitergereicht.
    Bei 503 wird mit exponentiellem Backoff erneut versucht; produktive Swap-Logik
    und Dateninhalt bleiben unveraendert.
    """
    delays = (2, 5, 10)
    for attempt in range(1, max_attempts + 1):
        try:
            return sheets.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id, body=body
            ).execute()
        except Exception as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status is None:
                m = re.search(r"(?:HttpError|HTTP)\s*([45]\d\d)", str(exc))
                status = int(m.group(1)) if m else None
            if status not in (500, 502, 503, 504) or attempt >= max_attempts:
                raise
            delay = delays[min(attempt - 1, len(delays) - 1)]
            print(f"GOOGLE-RETRY: {context} -> HTTP {status}, Versuch {attempt}/{max_attempts}; warte {delay}s.")
            time.sleep(delay)
    raise RuntimeError(f"{context}: unerwarteter Retry-Abbruch.")


def _write_sheet(sheets, spreadsheet_id: str, title: str, values: list[list],
                 widths: dict[str, int], freeze_rows: int = 2,
                 target_title: Optional[str] = None):
    """Schreibt in einen Ziel- oder temporären Tab.

    Sicherheitsregel:
    - Für produktive Updates wird zunächst in einen temporären Tab geschrieben.
    - Der bestehende produktive Tab wird erst nach erfolgreichem vollständigem
      Schreiben/Formatieren per Batch-Rename ausgetauscht.
    - Schlägt das Schreiben vorher fehl, bleibt der bestehende Tab unverändert.
    """
    actual_title = target_title or title
    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    props = {x["properties"]["title"]: x["properties"] for x in ss["sheets"]}

    if actual_title not in props:
        created = _google_batch_update_with_retry(sheets, spreadsheet_id, {"requests": [{"addSheet": {"properties": {"title": title}}}]}, context=f"AddSheet {title}")
        sheet_id = created["replies"][0]["addSheet"]["properties"]["sheetId"]
    else:
        sheet_id = props[actual_title]["sheetId"]

    # Bei einem temporären Tab ist `title` der tatsächliche Tabname.
    write_title = title

    # Ein vorhandener Zieltab wird hier NICHT geleert. Nur der temporäre Tab
    # wird beschrieben. Das ist der zentrale Datenverlustschutz.
    if write_title != actual_title:
        if write_title in props:
            # Kollision mit einem alten temporären Rest -> neuen eindeutigen Namen
            # erzeugen; der alte Rest bleibt unangetastet.
            write_title = f"{title}_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
            created = _google_batch_update_with_retry(sheets, spreadsheet_id, {"requests": [{"addSheet": {"properties": {"title": write_title}}}]}, context=f"AddSheet {write_title}")
            sheet_id = created["replies"][0]["addSheet"]["properties"]["sheetId"]
        else:
            created = _google_batch_update_with_retry(sheets, spreadsheet_id, {"requests": [{"addSheet": {"properties": {"title": write_title}}}]}, context=f"AddSheet {write_title}")
            sheet_id = created["replies"][0]["addSheet"]["properties"]["sheetId"]

    # Nur der temporäre Tab wird geleert; ein eventueller produktiver Tab bleibt
    # bis zum erfolgreichen Austausch unangetastet.
    sheets.spreadsheets().values().clear(
        spreadsheetId=spreadsheet_id, range=f"'{write_title}'!A:AZ", body={}
    ).execute()
    is_history_sheet = len(values) >= 2 and list(values[1][:len(HISTORY_HEADERS)]) == HISTORY_HEADERS
    if is_history_sheet and len(values[1]) >= len(HISTORY_DISPLAY_HEADERS):
        _google_batch_update_with_retry(
            sheets, spreadsheet_id,
            {"requests": [{
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {"columnCount": len(HISTORY_DISPLAY_HEADERS)},
                    },
                    "fields": "gridProperties.columnCount",
                }
            }]},
            context="Historien-Anzeigespalte AA vorbereiten",
        )
    upload_values = _canonicalize_history_values(values) if is_history_sheet else values
    upload_values = _canonicalize_sheet_dates(upload_values)
    # Bewährter Zahlenpfad: echte numerische Werte an Google Sheets übergeben.
    # RAW verhindert lokale String-Interpretation; das de_DE-Sheet-Locale steuert
    # anschließend die Anzeige als deutsches Dezimalkomma.
    sheets.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id, range=f"'{write_title}'!A1",
        valueInputOption="RAW",
        body={"values": upload_values}
    ).execute()

    ncols = len(values[0])
    requests = [
        {"updateSheetProperties":{"properties":{"sheetId":sheet_id,"gridProperties":{"frozenRowCount":freeze_rows}},"fields":"gridProperties.frozenRowCount"}},
        {"mergeCells":{"range":{"sheetId":sheet_id,"startRowIndex":0,"endRowIndex":1,"startColumnIndex":0,"endColumnIndex":ncols},"mergeType":"MERGE_ALL"}},
        {"repeatCell":{"range":{"sheetId":sheet_id,"startRowIndex":0,"endRowIndex":1,"startColumnIndex":0,"endColumnIndex":ncols},"cell":{"userEnteredFormat":{"textFormat":{"bold":True,"fontSize":14}}},"fields":"userEnteredFormat.textFormat"}},
        {"repeatCell":{"range":{"sheetId":sheet_id,"startRowIndex":1,"endRowIndex":2,"startColumnIndex":0,"endColumnIndex":ncols},"cell":{"userEnteredFormat":{"textFormat":{"bold":True},"wrapStrategy":"WRAP"}},"fields":"userEnteredFormat.textFormat,userEnteredFormat.wrapStrategy"}},
        {"updateDimensionProperties":{"range":{"sheetId":sheet_id,"dimension":"ROWS","startIndex":0,"endIndex":2},"properties":{"pixelSize":34},"fields":"pixelSize"}},
        {"setBasicFilter":{"filter":{"range":{"sheetId":sheet_id,"startRowIndex":1,"endRowIndex":len(values),"startColumnIndex":0,"endColumnIndex":ncols}}}},
    ]
    format_numeric = HISTORY_NUMERIC_COLUMNS if is_history_sheet else NUMERIC_COLUMNS
    for i,col in enumerate(values[1]):
        if col in {"Einstiegsdatum", "Ausstiegsdatum"}:
            requests.append({"repeatCell":{"range":{"sheetId":sheet_id,"startRowIndex":2,"endRowIndex":len(values),"startColumnIndex":i,"endColumnIndex":i+1},"cell":{"userEnteredFormat":{"numberFormat":{"type":"DATE","pattern":"dd.MM.yyyy"},"horizontalAlignment":"LEFT"}},"fields":"userEnteredFormat.numberFormat,userEnteredFormat.horizontalAlignment"}})
        if col == "Nr.":
            requests.append({"repeatCell":{"range":{"sheetId":sheet_id,"startRowIndex":2,"endRowIndex":len(values),"startColumnIndex":i,"endColumnIndex":i+1},"cell":{"userEnteredFormat":{"numberFormat":{"type":"NUMBER","pattern":"0"}}},"fields":"userEnteredFormat.numberFormat"}})
        elif col in format_numeric or col.endswith("%"):
            requests.append({"repeatCell":{"range":{"sheetId":sheet_id,"startRowIndex":2,"endRowIndex":len(values),"startColumnIndex":i,"endColumnIndex":i+1},"cell":{"userEnteredFormat":{"numberFormat":{"type":"NUMBER","pattern":'0.00" %"' if col.endswith("%") else "0.00"}}},"fields":"userEnteredFormat.numberFormat"}})
        requests.append({"updateDimensionProperties":{"range":{"sheetId":sheet_id,"dimension":"COLUMNS","startIndex":i,"endIndex":i+1},"properties":{"pixelSize":widths.get(col,120)},"fields":"pixelSize"}})
    _google_batch_update_with_retry(sheets, spreadsheet_id, {"requests": requests}, context=f"Format {write_title}")
    return sheet_id


def _swap_temp_tabs(sheets, spreadsheet_id: str, temp_to_target: dict[str, str]) -> dict[str, str]:
    """Tauscht vollständig vorbereitete temporäre Tabs gegen Produktivtabs.

    Der Austausch erfolgt in EINEM batchUpdate. Bei einem Fehler vor diesem
    Punkt bleiben die bisherigen Produktivtabs unverändert.
    Die alten Tabs werden zunächst nur in Backup-Namen umbenannt; sie werden
    bewusst NICHT sofort gelöscht. So bleibt im Fehlerfall ein Wiederherstellungs-
    stand innerhalb desselben Google Sheets erhalten.
    """
    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    props = {x["properties"]["title"]: x["properties"] for x in ss["sheets"]}
    requests = []
    backup_titles: dict[str, str] = {}

    for temp_title, target_title in temp_to_target.items():
        temp = props.get(temp_title)
        if temp is None:
            raise RuntimeError(f"Temporärer Tab fehlt vor dem Austausch: {temp_title}")
        old = props.get(target_title)
        if old is not None:
            # Den tatsächlich vergebenen Backup-Namen zurückgeben. Der Aufrufer
            # darf den Namen nicht mit einem zweiten Zeitstempel nachbilden.
            backup_title = f"_BACKUP_{target_title}_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
            if backup_title in props or backup_title in backup_titles.values():
                raise RuntimeError(f"Backup-Tabname ist bereits vergeben: {backup_title}")
            requests.append({"updateSheetProperties": {
                "properties": {"sheetId": old["sheetId"], "title": backup_title},
                "fields": "title"
            }})
            backup_titles[target_title] = backup_title
        requests.append({"updateSheetProperties": {
            "properties": {"sheetId": temp["sheetId"], "title": target_title},
            "fields": "title"
        }})

    _google_batch_update_with_retry(sheets, spreadsheet_id, {"requests": requests}, context="Produktiver Swap")
    return backup_titles


def _enforce_productive_tab_order(sheets, spreadsheet_id: str):
    """Stellt die verbindliche Reihenfolge der beiden Produktiv-Tabs sicher.

    Fachliche Zuordnung:
      Index 0 = Offene Positionen+Check
      Index 1 = Geschlossene Positionen

    Die Sheet-IDs und Inhalte bleiben dabei unverändert; nur die Reihenfolge
    der Tabellenreiter wird per updateSheetProperties korrigiert.
    """
    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    props = {x["properties"]["title"]: x["properties"] for x in ss.get("sheets", [])}

    open_props = props.get("Offene Positionen+Check")
    closed_props = props.get("Geschlossene Positionen")
    if open_props is None or closed_props is None:
        raise RuntimeError(
            "Produktiv-Tab-Reihenfolge kann nicht hergestellt werden: "
            "Offene Positionen+Check oder Geschlossene Positionen fehlt."
        )

    requests = [
        {"updateSheetProperties": {
            "properties": {"sheetId": open_props["sheetId"], "index": 0},
            "fields": "index"
        }},
        {"updateSheetProperties": {
            "properties": {"sheetId": closed_props["sheetId"], "index": 1},
            "fields": "index"
        }},
    ]
    _google_batch_update_with_retry(
        sheets, spreadsheet_id, {"requests": requests}, context="Produktiv-Tab-Reihenfolge"
    )

    verify = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    ordered = sorted(
        (x["properties"] for x in verify.get("sheets", [])),
        key=lambda x: x.get("index", 0),
    )
    titles = [x["title"] for x in ordered[:2]]
    expected = ["Offene Positionen+Check", "Geschlossene Positionen"]
    if titles != expected:
        raise RuntimeError(
            "Produktiv-Tab-Reihenfolge-Verifikation fehlgeschlagen: "
            f"erhalten={titles}, erwartet={expected}."
        )

    print("PERSISTENZ: Tabellenreiter verifiziert | 1=Offene Positionen+Check | 2=Geschlossene Positionen")


def _prepare_closed_history_for_archive(closed_df: pd.DataFrame) -> pd.DataFrame:
    """Validiert und vervollständigt neue Abschlussdatensätze vor jedem Google-Schreibzugriff.

    Die Performance wird ausschließlich aus Einstieg, tatsächlichem Ausstiegskurs
    und Long-/Short-Richtung berechnet. Aktueller_Kurs ist für geschlossene Trades
    weder Eingabe noch Voraussetzung. Fehlende/ungültige Exit-Fakten bleiben ein
    harter Sicherheitsfehler; es werden keine Daten erfunden.
    """
    if closed_df is None or not isinstance(closed_df, pd.DataFrame):
        raise RuntimeError("Historien-Ausgabe ist keine gültige Tabelle.")

    prepared = closed_df.copy()
    if prepared.empty:
        return prepared

    # Performance is a mixed input/output column: source values may be text
    # (or empty), while validated archive values are floats. Pandas 3 infers
    # StringDtype for all-text input and rejects assigning the computed float.
    # Object storage preserves the original values and permits the canonical
    # numeric result without coercing or losing comma-decimal source strings.
    if (
        "Performance_Seit_Einstieg%" in prepared.columns
        and pd.api.types.is_string_dtype(prepared["Performance_Seit_Einstieg%"].dtype)
    ):
        prepared["Performance_Seit_Einstieg%"] = prepared[
            "Performance_Seit_Einstieg%"
        ].astype(object)

    required = {
        "Ticker", "Name", "Status", "Richtung", "Einstiegsdatum", "Einstieg",
        "Ausstiegsdatum", "Ausstiegskurs", "Performance_Seit_Einstieg%",
    }
    missing_columns = sorted(required - set(prepared.columns))
    if missing_columns:
        raise RuntimeError(
            "Sicherheitsabbruch: Historien-Ausgabe hat Pflichtspalten nicht: "
            + ", ".join(missing_columns)
        )

    seen_keys = set()
    for row_number, (index, source_row) in enumerate(prepared.iterrows(), start=1):
        ticker = str(source_row.get("Ticker", "")).strip()
        if not ticker or ticker.lower() in {"nan", "none", "nat"}:
            raise RuntimeError(
                f"Sicherheitsabbruch: Historienzeile {row_number} besitzt keinen gültigen Ticker."
            )
        status = str(source_row.get("Status", "")).strip().lower()
        if status not in {"gestoppt", "verkauft"}:
            raise RuntimeError(
                f"Sicherheitsabbruch: {ticker} hat unzulässigen Historienstatus {status!r}."
            )
        name_value = str(source_row.get("Name", "")).strip()
        if not name_value or name_value.lower() in {"nan", "none", "nat"}:
            raise RuntimeError(
                f"Sicherheitsabbruch: {ticker} besitzt keinen aufgelösten Namen."
            )

        date_serials = {}
        for date_column in ("Einstiegsdatum", "Ausstiegsdatum"):
            raw_date = source_row.get(date_column, "")
            if raw_date is None or not str(raw_date).strip() or str(raw_date).strip().lower() in {"nan", "nat"}:
                raise RuntimeError(
                    f"Sicherheitsabbruch: {ticker} – {date_column} fehlt; "
                    "die Position wird nicht archiviert."
                )
            try:
                date_serials[date_column] = _date_to_sheets_serial(
                    raw_date, date_column, row_number, strict=True
                )
            except RuntimeError as exc:
                raise RuntimeError(f"Sicherheitsabbruch: {ticker} – {exc}") from exc
        if date_serials["Ausstiegsdatum"] < date_serials["Einstiegsdatum"]:
            raise RuntimeError(
                f"Sicherheitsabbruch: {ticker} – Ausstiegsdatum liegt vor dem Einstiegsdatum; "
                "die Position wird nicht archiviert."
            )

        try:
            performance_points = canonical_closed_performance_points(source_row)
            key = _history_key(source_row)
        except RuntimeError as exc:
            raise RuntimeError(f"Sicherheitsabbruch: {ticker} – {exc}") from exc
        if key in seen_keys:
            raise RuntimeError(
                f"Sicherheitsabbruch: doppelter Positionsschlüssel in Eingangsdaten: {key}"
            )
        seen_keys.add(key)
        prepared.at[index, "Performance_Seit_Einstieg%"] = performance_points

    return prepared


def _validate_output_before_upload(df: pd.DataFrame, closed_df: pd.DataFrame):
    """Lokale Plausibilitätsprüfung als letzte Schranke vor Google-Änderungen."""
    if df is None or not isinstance(df, pd.DataFrame):
        raise RuntimeError("Offene Check-Ausgabe ist keine gültige Tabelle.")
    if len(df) == 0:
        raise RuntimeError("Sicherheitsabbruch: 0 offene Positionen würden hochgeladen.")
    required_open = {"Ticker", "Status"}
    if not required_open.issubset(df.columns):
        raise RuntimeError("Sicherheitsabbruch: offene Check-Ausgabe hat Pflichtspalten nicht.")
    if not (df["Status"].astype(str).str.strip().str.lower() == "offen").all():
        raise RuntimeError("Sicherheitsabbruch: Tab 1 enthält eine Position, die nicht 'Offen' ist.")
    return _prepare_closed_history_for_archive(closed_df)


def _snapshot_google_sheet(drive, spreadsheet_id: str, sheets=None) -> Optional[str]:
    """Erstellt und verifiziert vor dem produktiven Austausch eine Drive-Kopie.

    Die Kopie bleibt als eigenständige Notfallsicherung in Google Drive erhalten.
    Ein bloß erfolgreicher Drive-copy-Aufruf genügt nicht: Der vollständige
    Tabelleninhalt muss über die Sheets API denselben SHA-256-Fingerprint haben.
    """
    if sheets is None:
        raise RuntimeError(
            "Drive-Snapshot kann ohne Sheets-Service nicht inhaltlich verifiziert werden."
        )
    source_fingerprint = google_sheet_content_sha256(sheets, spreadsheet_id)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    copied = drive.files().copy(
        fileId=spreadsheet_id,
        body={"name": f"{DRIVE_NAME} - Backup {stamp}", "parents": [FOLDER_ID]}
    ).execute()
    backup_id = str((copied or {}).get("id") or "").strip()
    if not backup_id:
        raise RuntimeError("Google-Drive-Backup wurde ohne Datei-ID zurückgegeben.")
    backup_fingerprint = google_sheet_content_sha256(sheets, backup_id)
    if backup_fingerprint != source_fingerprint:
        raise RuntimeError(
            "Google-Drive-Backup konnte nicht verifiziert werden: "
            "Inhalt/Fingerprint der Kopie stimmt nicht mit dem Quell-Sheet überein. "
            f"Backup-ID={backup_id}"
        )
    return backup_id


def _cleanup_nonproductive_tabs(sheets, spreadsheet_id: str) -> list[str]:
    """Entfernt nach erfolgreichem Upload alle Tabs außer den zwei Produktiv-Tabs.

    Die Drive-Sicherung muss zu diesem Zeitpunkt bereits erstellt und verifiziert
    sein. Die Löschung erfolgt atomar in einem batchUpdate; anschließend wird die
    vollständige Tab-Liste erneut gelesen und exakt geprüft.
    """
    required_titles = ("Offene Positionen+Check", "Geschlossene Positionen")
    response = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    sheet_items = response.get("sheets", [])
    properties = [
        item.get("properties", {}) for item in sheet_items
        if isinstance(item, dict) and isinstance(item.get("properties"), dict)
    ]
    titles = [str(item.get("title") or "") for item in properties]
    for title in required_titles:
        if titles.count(title) != 1:
            raise RuntimeError(
                "Tab-Bereinigung abgebrochen: Produktiv-Tab "
                f"{title!r} ist nicht genau einmal vorhanden."
            )
    delete_items = [
        item for item in properties
        if item.get("title") not in required_titles
    ]
    if delete_items:
        requests = [
            {"deleteSheet": {"sheetId": item["sheetId"]}}
            for item in delete_items
            if item.get("sheetId") is not None
        ]
        if len(requests) != len(delete_items):
            raise RuntimeError(
                "Tab-Bereinigung abgebrochen: Ein zusätzlicher Tab besitzt keine Sheet-ID."
            )
        _google_batch_update_with_retry(
            sheets, spreadsheet_id, {"requests": requests},
            context="Entfernen temporärer und historischer Backup-Tabs",
        )

    verified = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    final_properties = [
        item.get("properties", {}) for item in verified.get("sheets", [])
        if isinstance(item, dict) and isinstance(item.get("properties"), dict)
    ]
    final_titles = [str(item.get("title") or "") for item in final_properties]
    if final_titles.count(required_titles[0]) != 1 or final_titles.count(required_titles[1]) != 1:
        raise RuntimeError(
            "Tab-Bereinigung fehlgeschlagen: Die beiden Produktiv-Tabs sind nicht eindeutig vorhanden."
        )
    if set(final_titles) != set(required_titles) or len(final_titles) != 2:
        raise RuntimeError(
            "Tab-Bereinigung fehlgeschlagen: Es sind weiterhin zusätzliche Tabs vorhanden: "
            f"{final_titles}"
        )
    return [str(item.get("title") or "") for item in delete_items]



def _sheet_cell_fingerprint(value):
    """Normalize Sheets API scalar values without hiding content differences."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ("blank", "")
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float, np.number)):
        number = float(value)
        if not math.isfinite(number):
            return ("number", str(value))
        return ("number", round(number, 10))
    return ("text", str(value))


def _normalized_sheet_matrix(rows, width: int) -> list[list[tuple]]:
    """Return a rectangular, trailing-blank-insensitive but cell-exact matrix."""
    normalized = []
    for raw in rows or []:
        row = list(raw[:width])
        row.extend([""] * (width - len(row)))
        cells = [_sheet_cell_fingerprint(value) for value in row]
        while cells and cells[-1] == ("blank", ""):
            cells.pop()
        normalized.append(cells)
    while normalized and not normalized[-1]:
        normalized.pop()
    return normalized


def _verify_open_tab_full_content(sheets, spreadsheet_id: str, expected_upload_values: list[list]) -> list[list]:
    """Compare every cell of the productive open tab against the upload payload."""
    response = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Offene Positionen+Check'!A:ZZZ",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    ).execute()
    actual = response.get("values", [])
    expected = _normalized_sheet_matrix(expected_upload_values, len(HEADERS))
    observed = _normalized_sheet_matrix(actual, len(HEADERS))
    if observed != expected:
        max_rows = max(len(expected), len(observed))
        mismatch = None
        for row_index in range(max_rows):
            exp_row = expected[row_index] if row_index < len(expected) else None
            got_row = observed[row_index] if row_index < len(observed) else None
            if exp_row != got_row:
                mismatch = row_index + 1
                break
        raise RuntimeError(
            "Vollständige Tab-1-Inhaltsprüfung fehlgeschlagen: mindestens eine Zelle "
            f"weicht vom erwarteten Upload ab (erste abweichende Zeile={mismatch})."
        )
    # The full-width read also rejects unexpected non-empty cells beyond HEADERS.
    for row_number, row in enumerate(actual, start=1):
        if len(row) > len(HEADERS) and any(
            _sheet_cell_fingerprint(value) != ("blank", "")
            for value in row[len(HEADERS):]
        ):
            raise RuntimeError(
                "Vollständige Tab-1-Inhaltsprüfung fehlgeschlagen: "
                f"unerwartete Zusatzwerte hinter Spalte {len(HEADERS)} in Zeile {row_number}."
            )
    # Preserve the established consumer-CSV contract: export the formatted
    # values (German dates/decimal presentation), not raw Sheets serials.
    formatted = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range="'Offene Positionen+Check'!A:ZZZ"
    ).execute().get("values", [])
    if len(formatted) != len(expected):
        raise RuntimeError(
            "Tab-1-Readback änderte seine Zeilenanzahl zwischen Inhaltsprüfung "
            "und formatiertem CSV-Export."
        )
    return formatted



def _expected_history_records(preflight_rows, incoming_df: pd.DataFrame) -> dict[tuple, list]:
    """Build the full append-only expected archive, preserving old rows on key collisions."""
    expected: dict[tuple, list] = {}
    if preflight_rows and len(preflight_rows) >= 2:
        header = [str(value).strip() for value in preflight_rows[1]]
        if header not in (HISTORY_HEADERS, HISTORY_DISPLAY_HEADERS):
            raise RuntimeError("Historien-Sollbestand kann wegen eines ungültigen Preflight-Headers nicht gebildet werden.")
        for raw in preflight_rows[2:]:
            if not any(str(value).strip() for value in raw):
                continue
            item = {column: (raw[index] if index < len(raw) else "")
                    for index, column in enumerate(HISTORY_HEADERS)}
            key = _history_key(item)
            if key in expected:
                raise RuntimeError(f"Historien-Sollbestand enthält doppelte Identität: {key}")
            expected[key] = [item[column] for column in HISTORY_HEADERS]

    if incoming_df is not None and not incoming_df.empty:
        for _, source_row in incoming_df.iterrows():
            item = {column: source_row.get(column, "") for column in HISTORY_HEADERS}
            key = _history_key(item)
            if key in expected:
                continue  # append-only contract: existing historical facts win
            item["Performance_Seit_Einstieg%"] = canonical_closed_performance_points(item)
            expected[key] = [item[column] for column in HISTORY_HEADERS]
    return expected


def _canonical_history_cell(value, column: str, row_number: int):
    if column in {"Einstiegsdatum", "Ausstiegsdatum"}:
        if value is None or str(value).strip() == "":
            return ""
        return _date_to_sheets_serial(value, column, row_number, strict=True)
    if column in HISTORY_NUMERIC_COLUMNS:
        if value is None or str(value).strip() == "":
            return ""
        parsed = parse_number(value)
        return parsed if parsed is not None else value
    return "" if value is None else str(value)


def _verify_history_full_content(
    sheets, spreadsheet_id: str, expected_records: dict[tuple, list],
    expected_order: Optional[list[tuple]] = None,
) -> list[list]:
    """Compare every persisted history field, keyed by immutable trade identity."""
    response = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Geschlossene Positionen'!A1:AA",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    ).execute()
    rows = response.get("values", [])
    if len(rows) < 2 or [str(value).strip() for value in rows[1][:len(HISTORY_DISPLAY_HEADERS)]] != HISTORY_DISPLAY_HEADERS:
        raise RuntimeError("Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: Header/Spaltenvertrag stimmt nicht.")
    observed: dict[tuple, list] = {}
    observed_order = []
    observed_rows = []
    _validate_history_rows_contiguous(
        rows, context="Vollständige Tab-2-Inhaltsprüfung"
    )
    for row_number, raw in enumerate(rows[2:], start=3):
        item = {column: (raw[index] if index < len(raw) else "")
                for index, column in enumerate(HISTORY_HEADERS)}
        key = _history_key(item)
        if key in observed:
            raise RuntimeError(f"Vollständige Tab-2-Inhaltsprüfung: doppelter Trade {key}.")
        observed[key] = [item[column] for column in HISTORY_HEADERS]
        observed_order.append(key)
        observed_rows.append(raw)

    if set(observed) != set(expected_records):
        missing = len(set(expected_records) - set(observed))
        unexpected = len(set(observed) - set(expected_records))
        raise RuntimeError(
            "Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: "
            f"fehlende Trades={missing}, unerwartete Trades={unexpected}."
        )

    required_order = list(expected_order) if expected_order is not None else list(expected_records)
    if observed_order != required_order:
        first_difference = next(
            (
                index for index, (actual, expected) in enumerate(
                    zip(observed_order, required_order)
                ) if actual != expected
            ),
            min(len(observed_order), len(required_order)),
        )
        raise RuntimeError(
            "Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: "
            "physische Reihenfolge des Archivs wurde verändert "
            f"(erste Abweichung bei Datenposition {first_difference + 1})."
        )

    for key, expected_row in expected_records.items():
        actual_row = observed[key]
        for index, column in enumerate(HISTORY_HEADERS):
            expected_value = _canonical_history_cell(expected_row[index], column, 0)
            actual_value = _canonical_history_cell(actual_row[index], column, 0)
            if _sheet_cell_fingerprint(expected_value) != _sheet_cell_fingerprint(actual_value):
                raise RuntimeError(
                    "Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: "
                    f"Trade {key}, Spalte {column!r} enthält einen abweichenden Wert."
                )

    # Nr. is a display index: it must be contiguous and mirror the existing
    # physical row order. The historical rows themselves are never sorted.
    for expected_number, raw in enumerate(observed_rows, start=1):
        actual_number = raw[len(HISTORY_HEADERS)] if len(raw) > len(HISTORY_HEADERS) else None
        if parse_number(actual_number) != float(expected_number):
            raise RuntimeError(
                "Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: "
                f"Nr. in Datenzeile {expected_number} ist nicht fortlaufend."
            )
    if len(observed) != len(expected_records):
        raise RuntimeError("Vollständige Tab-2-Inhaltsprüfung fehlgeschlagen: Zeilenanzahl stimmt nicht.")
    return rows


def _verify_tabs_after_cleanup(
    sheets, spreadsheet_id: str, expected_open_values: list[list],
    expected_history_readback: list[list],
) -> None:
    """Re-read both complete productive tabs after deleting all extra tabs."""
    _verify_open_tab_full_content(sheets, spreadsheet_id, expected_open_values)
    history_width = len(HISTORY_DISPLAY_HEADERS)
    response = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Geschlossene Positionen'!A1:AA",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    ).execute()
    actual_history = response.get("values", [])
    expected_matrix = _normalized_sheet_matrix(expected_history_readback, history_width)
    actual_matrix = _normalized_sheet_matrix(actual_history, history_width)
    if actual_matrix != expected_matrix:
        raise RuntimeError(
            "Vollständige Tab-2-Nachprüfung nach Bereinigung fehlgeschlagen: "
            "mindestens eine Zelle weicht vom unmittelbar zuvor verifizierten "
            "append-only Historienstand ab."
        )
    if len(actual_history) < 2 or [str(x).strip() for x in actual_history[1][:history_width]] != HISTORY_DISPLAY_HEADERS:
        raise RuntimeError("Tab-2-Nachprüfung fehlgeschlagen: Header oder Nr.-Spalte ist verändert.")


def _column_letter(n: int) -> str:
    result = ""
    while n:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _history_key(row) -> tuple:
    """Verbindlicher Positionsschlüssel der historischen Faktenbasis.
    Name + Ticker + Einstieg + Einstiegsdatum identifizieren einen Trade.
    Ausstiegsdatum/Status dürfen NICHT zur Identität gehören.
    """
    return _position_key(row)


def merge_closed_history(existing_rows: list[list] | pd.DataFrame, new_df: pd.DataFrame) -> pd.DataFrame:
    """Merge historical closed-position snapshots append-only.

    ``existing_rows`` may be either a DataFrame or the raw Google-Sheets
    representation. The latter normally contains a metadata row followed by
    ``HISTORY_HEADERS`` and the data rows. Existing history is the durable
    facts basis and is never replaced by a smaller current snapshot. New rows
    are appended and deduplicated by the canonical trade identity
    (``_history_key``); existing rows always win on duplicates.
    """
    def _as_history_df(source) -> pd.DataFrame:
        if isinstance(source, pd.DataFrame):
            frame = source.copy()
        else:
            values = [list(row) for row in (source or []) if isinstance(row, (list, tuple))]
            if not values:
                return pd.DataFrame(columns=HISTORY_HEADERS)

            # Google Sheets output is commonly:
            #   row 0 = metadata/stand
            #   row 1 = exact HISTORY_HEADERS
            #   row 2... = data
            header_index = next(
                (i for i, row in enumerate(values[:3])
                 if [str(x).strip() for x in row[:len(HISTORY_HEADERS)]] == HISTORY_HEADERS),
                None,
            )
            if header_index is not None:
                data = [list(row[:len(HISTORY_HEADERS)]) for row in values[header_index + 1:]]
                frame = pd.DataFrame(data, columns=HISTORY_HEADERS)
            elif [str(x).strip() for x in values[0][:len(HISTORY_HEADERS)]] == HISTORY_HEADERS:
                data = [list(row[:len(HISTORY_HEADERS)]) for row in values[1:]]
                frame = pd.DataFrame(data, columns=HISTORY_HEADERS)
            else:
                # Headerless list input is accepted only when every row has the
                # exact history width; this keeps the positional contract explicit.
                frame = pd.DataFrame(values, columns=HISTORY_HEADERS)

        for col in HISTORY_HEADERS:
            if col not in frame.columns:
                frame[col] = ""
        return frame[HISTORY_HEADERS].fillna("")

    existing_df = _as_history_df(existing_rows)
    incoming = _as_history_df(new_df)

    rows: list[dict] = []
    seen: set[tuple] = set()

    for frame in (existing_df, incoming):
        for _, row in frame.iterrows():
            item = row.to_dict()
            if not any(str(item.get(c, "")).strip() for c in HISTORY_HEADERS):
                continue
            key = _history_key(item)
            if key in seen:
                continue
            seen.add(key)
            rows.append(item)

    return pd.DataFrame(rows, columns=HISTORY_HEADERS).fillna("")


def _date_to_sheets_serial(value, column: str, row_number: int, *, strict: bool = False):
    """Konvertiert ein Positionsdatum mit dem zentralen Parser in eine Sheets-Seriennummer.

    ``strict`` bleibt als kompatibler Parameter erhalten. Nichtleere ungültige
    Werte werden in allen Pfaden abgelehnt, damit sie nie als Positionsschlüssel
    oder Rohwert weiterverwendet werden.
    """
    try:
        serial = position_date_to_sheets_serial(value, field=column)
    except ValueError as exc:
        if "Zeitzonenangaben" in str(exc):
            raise RuntimeError(
                f"Zeitzonenangaben sind in {column!r}, Datenzeile {row_number}, "
                f"nicht zulaessig: {value!r}. Bitte ein Kalenderdatum bzw. "
                "eine Datums-/Zeitangabe ohne Zeitzone verwenden."
            ) from exc
        raise RuntimeError(
            f"Ungueltiges Datum in {column!r}, Datenzeile {row_number}: {value!r}"
        ) from exc
    return "" if serial is None else float(serial)


def _canonicalize_history_values(values: list[list]) -> list[list]:
    """Kanonisiert Zahlen und Datumswerte fuer den Google-Sheet-Upload."""
    if len(values) < 2:
        return values

    headers = [str(x).strip() for x in values[1]]
    numeric_indices = {i for i, col in enumerate(headers) if col in HISTORY_NUMERIC_COLUMNS}
    result = [list(row) for row in values[:2]]
    for row in values[2:]:
        normalized = list(row)
        for i in numeric_indices:
            if i >= len(normalized):
                continue
            raw = normalized[i]
            if raw is None or str(raw).strip() == "":
                continue
            parsed = parse_number(raw)
            if parsed is not None:
                # RAW + echter Python-float => Google Sheets erhält einen
                # numerischen JSON-Wert statt eines lokalisierten Strings.
                normalized[i] = float(parsed)
        result.append(normalized)
    return result


def _canonicalize_sheet_dates(values: list[list]) -> list[list]:
    """Wandelt Datumsfelder unmittelbar vor dem Sheets-Write in Seriennummern."""
    if len(values) < 2:
        return values
    headers = [str(x).strip() for x in values[1]]
    date_indices = {i: col for i, col in enumerate(headers)
                    if col in {"Einstiegsdatum", "Ausstiegsdatum"}}
    result = [list(row) for row in values[:2]]
    for row_number, row in enumerate(values[2:], start=3):
        normalized = list(row)
        for index, column in date_indices.items():
            if index < len(normalized):
                normalized[index] = _date_to_sheets_serial(
                    normalized[index], column, row_number, strict=True
                )
        result.append(normalized)
    return result


def _parse_sheet_stand_date(rows: list[list]) -> str:
    """Ermittelt das Datum des letzten gespeicherten offenen Sheet-Stands."""
    if not rows or not rows[0]:
        return ""
    text = str(rows[0][0])
    m = re.search(r"Stand\s+(.+?)\s*$", text)
    if not m:
        return ""
    raw_date = m.group(1).strip()
    try:
        parsed = parse_position_date(raw_date, field="Sheet-Standdatum")
    except ValueError as exc:
        raise RuntimeError(
            f"Ungueltiges Sheet-Standdatum in Metazeile: {raw_date!r}"
        ) from exc
    if parsed is None:
        raise RuntimeError(
            f"Ungueltiges Sheet-Standdatum in Metazeile: {raw_date!r} (leerer/NaN-Wert)"
        )
    return parsed.strftime("%d.%m.%Y")


def read_existing_open_rows(sheets, spreadsheet_id: str) -> list[list]:
    """Liest den bisherigen Tab 1 als Snapshot des letzten offenen Bestands."""
    try:
        existing = sheets.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets.properties",
        ).execute().get("sheets", [])
        titles = {str(s.get("properties", {}).get("title", "")).strip() for s in existing}
        if "Offene Positionen+Check" not in titles:
            return []
        response = sheets.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range="'Offene Positionen+Check'!A:AZ",
        ).execute()
        return response.get("values", [])
    except Exception as exc:
        print(f"WARNUNG: Vorheriger offener Bestand konnte nicht gelesen werden: {exc}")
        return []


def extract_disappeared_open_positions(existing_open_rows: list[list], current_df: pd.DataFrame) -> pd.DataFrame:
    """Archiviert Positionen, die seit dem letzten Sheet-Stand aus Tab 1 verschwunden sind.

    Das ist der entscheidende Persistenzpfad, wenn die Masterquelle eine geschlossene
    Position bereits entfernt hat: Der letzte offene Snapshot ist die einzige lokale
    Faktenbasis. Es werden keine technischen Werte neu berechnet und keine Stop-/Verkaufs-
    kurswerte erfunden. Das Standdatum des letzten Snapshots wird als Ausstiegsdatum
    verwendet; der letzte bekannte Kurs bleibt der letzte bekannte Kurs.
    """
    if not existing_open_rows or current_df is None:
        return pd.DataFrame(columns=HISTORY_HEADERS)
    headers = [str(x).strip() for x in existing_open_rows[1]] if len(existing_open_rows) > 1 else []
    if not headers or not {"Name", "Ticker", "Einstieg", "Einstiegsdatum", "Status"}.issubset(headers):
        return pd.DataFrame(columns=HISTORY_HEADERS)

    old_rows = []
    for raw in existing_open_rows[2:]:
        if not any(str(x).strip() for x in raw):
            continue
        item = {headers[i]: raw[i] if i < len(raw) else "" for i in range(len(headers))}
        if str(item.get("Status", "")).strip().lower() in {"offen", "open"}:
            old_rows.append(item)

    current_keys = set()
    for _, row in current_df.iterrows():
        current_keys.add(_position_key(row))

    snapshot_date = _parse_sheet_stand_date(existing_open_rows)
    disappeared = []
    for row in old_rows:
        key = _position_key(row)
        if key in current_keys:
            continue
        item = {c: row.get(c, "") for c in HISTORY_HEADERS}
        item["Status"] = "Geschlossen"
        item["Ausstiegsdatum"] = snapshot_date
        # Keine Erfindung eines Ausstiegskurses: nur übernehmen, falls der letzte
        # offene Snapshot bereits einen Kurswert enthielt.
        item["Ausstiegskurs"] = row.get("Aktueller_Kurs", "")
        disappeared.append(item)

    return pd.DataFrame(disappeared, columns=HISTORY_HEADERS).fillna("")


def read_existing_history(sheets, spreadsheet_id: str, *, allow_missing: bool = False) -> list[list]:
    """Liest Tab 2 fail-closed: Fehler/fehlender Tab sind kein leeres Archiv."""
    try:
        existing = sheets.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets.properties",
        ).execute().get("sheets", [])
        titles = [
            str(item.get("properties", {}).get("title", "")).strip()
            for item in existing
        ]
        if titles.count("Geschlossene Positionen") > 1:
            raise RuntimeError("Mehrere Tabs 'Geschlossene Positionen' gefunden.")
        if "Geschlossene Positionen" not in titles:
            if allow_missing:
                return []
            raise RuntimeError("Sicherheitsabbruch: Tab 'Geschlossene Positionen' fehlt im bestehenden Master.")

        response = sheets.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range="'Geschlossene Positionen'!A:AA",
            # Historische Zahlenwerte muessen in ihrer tatsaechlichen
            # gespeicherten Praezision gelesen werden. FORMATTED_VALUE
            # rundet z.B. 0.001 bei einem Zahlenformat 0.00 zu 0,00.
            # Das Archiv wird ausschliesslich gegen seine Rohwerte geprueft.
            valueRenderOption="UNFORMATTED_VALUE",
            dateTimeRenderOption="SERIAL_NUMBER",
        ).execute()
        values = response.get("values")
        if values is None:
            raise RuntimeError("Google Sheets lieferte für Tab 2 keine Werte-Struktur.")
        return values
    except Exception as exc:
        if isinstance(exc, RuntimeError) and str(exc).startswith("Sicherheitsabbruch"):
            raise
        raise RuntimeError(f"Sicherheitsabbruch: Bestehende Historie konnte nicht zuverlässig gelesen werden: {exc}") from exc


def _format_history_range(sheets, spreadsheet_id: str, sheet_id: int, start_row_index: int, end_row_index: int):
    """Formatiert neu geschriebene Historienzeilen numerisch und ihre Datumsfelder linksbündig."""
    if end_row_index <= start_row_index:
        return
    requests = []
    for i, col in enumerate(HISTORY_HEADERS):
        if col in {"Einstiegsdatum", "Ausstiegsdatum"}:
            number_format = {"type": "DATE", "pattern": "dd.MM.yyyy"}
        elif col in HISTORY_NUMERIC_COLUMNS:
            pattern = '0.00" %"' if col.endswith('%') else '0.00'
            number_format = {"type": "NUMBER", "pattern": pattern}
        else:
            continue
        requests.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": start_row_index,
                    "endRowIndex": end_row_index,
                    "startColumnIndex": i,
                    "endColumnIndex": i + 1,
                },
                "cell": {"userEnteredFormat": {
                    "numberFormat": number_format,
                    **({"horizontalAlignment": "LEFT"} if col in {"Einstiegsdatum", "Ausstiegsdatum"} else {}),
                }},
                "fields": (
                    "userEnteredFormat.numberFormat,userEnteredFormat.horizontalAlignment"
                    if col in {"Einstiegsdatum", "Ausstiegsdatum"}
                    else "userEnteredFormat.numberFormat"
                ),
            }
        })
    if requests:
        _google_batch_update_with_retry(
            sheets, spreadsheet_id, {"requests": requests}, context="Format neue Historienzeilen"
        )


def _validate_history_rows_contiguous(rows: list[list], *, context: str) -> None:
    """Fail before any write if the existing archive contains a blank/malformed row.

    Google Sheets omits trailing empty rows from Values.get. Therefore every
    returned data row after the header must represent a real trade and must
    have its identifying first cell populated. A gap is never compacted or
    silently skipped.
    """
    for offset, raw in enumerate((rows or [])[2:], start=3):
        if not any(str(value).strip() for value in raw):
            raise RuntimeError(
                f"{context}: leere Zwischenzeile im Historienbestand "
                f"(Tabellenzeile {offset}); Schreibvorgang wurde vor dem Append abgebrochen."
            )
        if not raw or not str(raw[0]).strip():
            raise RuntimeError(
                f"{context}: Historienzeile {offset} besitzt keinen Eintrag in Spalte A; "
                "Schreibvorgang wurde vor dem Append abgebrochen."
            )



def _append_missing_history_rows(sheets, spreadsheet_id: str, new_closed_df: pd.DataFrame, *, allow_initialize: bool = False) -> int:
    """Fügt neue Gestoppt/Verkauft-Positionen dauerhaft an Tab 2 an.

    Tab 2 ist unverlierbares APPEND-ONLY-Archiv. Bestehende Zeilen werden niemals
    ersetzt, gekürzt oder gelöscht. Die Identität eines Trades ist ausschließlich
    der verbindliche Positionsschlüssel (Name, Ticker, Einstieg, Einstiegsdatum).
    """
    if new_closed_df is None or new_closed_df.empty:
        return 0

    for row_number, (_, row) in enumerate(new_closed_df.iterrows(), start=1):
        for date_column in ("Einstiegsdatum", "Ausstiegsdatum"):
            raw_date = row.get(date_column, "")
            if str(raw_date).strip():
                _date_to_sheets_serial(
                    raw_date, date_column, row_number, strict=True
                )

    existing_rows = read_existing_history(sheets, spreadsheet_id, allow_missing=allow_initialize)
    existing_keys = set()
    existing_data_count = 0
    history_sheet_id = None

    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    props = {x["properties"]["title"]: x["properties"] for x in ss.get("sheets", [])}
    hist_props = props.get("Geschlossene Positionen")
    if hist_props:
        history_sheet_id = hist_props["sheetId"]

    if not allow_initialize:
        if history_sheet_id is None:
            raise RuntimeError("Sicherheitsabbruch: Historien-Tab fehlt im bestehenden Master.")
        if len(existing_rows) < 2:
            raise RuntimeError("Sicherheitsabbruch: Historien-Tab ist leer oder hat keinen Header.")
        existing_header = [str(x).strip() for x in existing_rows[1]]
        if existing_header not in (HISTORY_HEADERS, HISTORY_DISPLAY_HEADERS):
            raise RuntimeError("Sicherheitsabbruch: Historien-Header stimmt nicht exakt.")
        _validate_history_rows_contiguous(
            existing_rows, context="Sicherheitsabbruch"
        )

    if existing_rows and len(existing_rows) >= 2:
        for raw in existing_rows[2:]:
            if not any(str(x).strip() for x in raw):
                continue
            existing_data_count += 1
            item = {col: (raw[i] if i < len(raw) else "") for i, col in enumerate(HISTORY_HEADERS)}
            key = _history_key(item)
            if key in existing_keys:
                raise RuntimeError(f"Sicherheitsabbruch: doppelter Positionsschlüssel in Tab 2: {key}")
            existing_keys.add(key)

    if not allow_initialize and existing_data_count < MINIMUM_PROTECTED_HISTORY_ROWS:
        raise RuntimeError(
            "Sicherheitsabbruch: Historie unter Mindestbestand "
            f"({existing_data_count} < {MINIMUM_PROTECTED_HISTORY_ROWS}); kein Schreiben erlaubt."
        )

    incoming_keys = set()
    for _, row in new_closed_df.iterrows():
        key = _history_key({c: row.get(c, "") for c in HISTORY_HEADERS})
        if key in incoming_keys:
            raise RuntimeError(f"Sicherheitsabbruch: doppelter Positionsschlüssel in Eingangsdaten: {key}")
        incoming_keys.add(key)

    rows_to_append = []
    seen_new = set()
    for _, row in new_closed_df.iterrows():
        item = {c: row.get(c, "") for c in HISTORY_HEADERS}
        key = _history_key(item)
        if key in existing_keys or key in seen_new:
            continue
        item["Performance_Seit_Einstieg%"] = canonical_closed_performance_points(item)
        seen_new.add(key)
        rows_to_append.append(item)

    # Erstaufbau von Tab 2: einmalig vollständig anlegen. Danach ausschließlich Append.
    if not existing_rows or len(existing_rows) < 2 or history_sheet_id is None:
        all_items = []
        seen = set()
        for _, row in new_closed_df.iterrows():
            item = {c: row.get(c, "") for c in HISTORY_HEADERS}
            key = _history_key(item)
            if not str(item.get("Ticker", "")).strip() or key in seen:
                continue
            item["Performance_Seit_Einstieg%"] = canonical_closed_performance_points(item)
            seen.add(key)
            all_items.append(item)
        if not all_items:
            return 0

        values = [
            [f"Geschlossene Positionen | historische Faktenbasis | Stand {dt.datetime.now().strftime('%d.%m.%Y %H:%M')}"] + [""] * len(HISTORY_HEADERS),
            HISTORY_DISPLAY_HEADERS,
        ]
        values.extend(numbered_closed_history_rows(
            pd.DataFrame(all_items, columns=HISTORY_HEADERS)
        ))
        _write_sheet(
            sheets, spreadsheet_id, "Geschlossene Positionen", values,
            {**{c: 140 for c in HISTORY_HEADERS}, "Nr.": 55}, 2,
            target_title="Geschlossene Positionen",
        )
        return len(all_items)

    if not rows_to_append:
        return 0

    values = [[item.get(c, "") for c in HISTORY_HEADERS] for item in rows_to_append]
    payload = _canonicalize_history_values(
        [[f"Geschlossene Positionen | historische Faktenbasis"] + [""] * (len(HISTORY_HEADERS)-1), HISTORY_HEADERS] + values
    )
    payload = _canonicalize_sheet_dates(payload)[2:]
    response = sheets.spreadsheets().values().append(
        spreadsheetId=spreadsheet_id,
        range="'Geschlossene Positionen'!A:Z",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": payload},
    ).execute()

    if history_sheet_id is not None:
        start_row = 2 + existing_data_count
        end_row = start_row + len(rows_to_append)
        _format_history_range(sheets, spreadsheet_id, history_sheet_id, start_row, end_row)

    return len(rows_to_append)


def _update_closed_history_timestamp(sheets, spreadsheet_id) -> str:
    """Aktualisiert ausschließlich A1 von Tab 2 und verifiziert den Schreibvorgang.

    Der Aufruf erfolgt erst nach erfolgreicher Archiv-, Tab-1- und Tab-Reihenfolge-
    Verifikation. Bei einem fehlgeschlagenen Update/Read-back wird der bisherige
    A1-Wert nach Möglichkeit wiederhergestellt.
    """
    title = (
        "Geschlossene Positionen | historische Faktenbasis | Stand "
        f"{dt.datetime.now().strftime('%d.%m.%Y %H:%M')}"
    )
    values_api = sheets.spreadsheets().values()
    title_range = "'Geschlossene Positionen'!A1"

    previous_response = values_api.get(
        spreadsheetId=spreadsheet_id, range=title_range
    ).execute()
    previous_values = previous_response.get("values", [])
    previous_title = (
        previous_values[0][0]
        if previous_values and previous_values[0]
        else ""
    )

    try:
        values_api.update(
            spreadsheetId=spreadsheet_id,
            range=title_range,
            valueInputOption="RAW",
            body={"values": [[title]]},
        ).execute()
        verified_response = values_api.get(
            spreadsheetId=spreadsheet_id, range=title_range
        ).execute()
        verified_values = verified_response.get("values", [])
        actual_title = (
            verified_values[0][0]
            if verified_values and verified_values[0]
            else ""
        )
        if actual_title != title:
            raise RuntimeError(
                "A1-Read-back stimmt nicht mit dem geschriebenen Zeitstempel überein."
            )
    except Exception as exc:
        try:
            if previous_title:
                values_api.update(
                    spreadsheetId=spreadsheet_id,
                    range=title_range,
                    valueInputOption="RAW",
                    body={"values": [[previous_title]]},
                ).execute()
            else:
                values_api.clear(
                    spreadsheetId=spreadsheet_id, range=title_range, body={}
                ).execute()
        except Exception as restore_exc:
            raise RuntimeError(
                "Tab-2-Zeitstempel konnte nicht verifiziert werden; "
                f"Wiederherstellung des vorherigen A1-Werts fehlgeschlagen: {restore_exc}"
            ) from exc
        raise RuntimeError(
            f"Tab-2-Zeitstempel konnte nicht zuverlässig aktualisiert werden: {exc}"
        ) from exc

    return title


def _sort_and_number_closed_history(sheets, spreadsheet_id: str) -> int:
    """Nummeriert das append-only Archiv ausschliesslich in Spalte AA.

    Die Reihenfolge bestehender Trades ist Teil des Archivs und bleibt
    unveraendert. Es werden weder A:Z sortiert noch andere Archivspalten
    beschrieben oder geleert. Neue Trades stehen bereits durch
    _append_missing_history_rows am Ende; AA bildet nur die Zeilenfolge ab.
    """
    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    history = next(
        (
            item["properties"]
            for item in ss.get("sheets", [])
            if item.get("properties", {}).get("title") == "Geschlossene Positionen"
        ),
        None,
    )
    if history is None:
        raise RuntimeError("Historien-Nummerierung fehlgeschlagen: Tab 2 fehlt.")

    sheet_id = history["sheetId"]
    grid = history.get("gridProperties", {}) or {}
    column_count = int(grid.get("columnCount", 0) or 0)

    # Zuerst den gesamten vorhandenen Datenbereich prüfen. Bei einer Lücke
    # darf nicht einmal AA erweitert oder ein Header geschrieben werden.
    values = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Geschlossene Positionen'!A1:AA",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    ).execute().get("values", [])
    if len(values) < 2:
        raise RuntimeError("Historien-Nummerierung fehlgeschlagen: Tab 2 hat keinen Header.")

    header = [str(value).strip() for value in values[1][:len(HISTORY_DISPLAY_HEADERS)]]
    if header not in (HISTORY_HEADERS, HISTORY_DISPLAY_HEADERS):
        raise RuntimeError("Historien-Nummerierung fehlgeschlagen: Tab-2-Header ist unbekannt.")

    _validate_history_rows_contiguous(
        values, context="Historien-Nummerierung fehlgeschlagen"
    )

    # AA ist die einzige zulaessige Anzeige-Erweiterung. Erst nach erfolgreicher
    # Integritätsprüfung wird die Anzeige-Spalte vorbereitet.
    if column_count < len(HISTORY_DISPLAY_HEADERS):
        _google_batch_update_with_retry(
            sheets,
            spreadsheet_id,
            {"requests": [{
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {"columnCount": len(HISTORY_DISPLAY_HEADERS)},
                    },
                    "fields": "gridProperties.columnCount",
                }
            }]},
            context="Historien-Nummerierungsspalte AA vorbereiten",
        )

    if header == HISTORY_HEADERS:
        sheets.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range="'Geschlossene Positionen'!AA2",
            valueInputOption="RAW",
            body={"values": [["Nr."]]},
        ).execute()

    data_rows = values[2:]
    count = len(data_rows)
    if count:
        expected_numbers = [[number] for number in range(1, count + 1)]
        actual_numbers = [
            [row[len(HISTORY_HEADERS)] if len(row) > len(HISTORY_HEADERS) else None]
            for row in data_rows
        ]
        if actual_numbers != expected_numbers:
            sheets.spreadsheets().values().update(
                spreadsheetId=spreadsheet_id,
                range=f"'Geschlossene Positionen'!AA3:AA{count + 2}",
                valueInputOption="RAW",
                body={"values": expected_numbers},
            ).execute()

        _google_batch_update_with_retry(
            sheets,
            spreadsheet_id,
            {"requests": [{
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 2,
                        "endRowIndex": 2 + count,
                        "startColumnIndex": len(HISTORY_HEADERS),
                        "endColumnIndex": len(HISTORY_DISPLAY_HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "NUMBER", "pattern": "0"}
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            }]},
            context="Historien-Nummerierungsspalte AA formatieren",
        )

    print(
        "HISTORIE: append-only Reihenfolge unveraendert | "
        f"Nummerierung AA: 1..{count}"
    )
    return count


def _rollback_productive_swap(sheets, spreadsheet_id: str, target_title: str, backup_title: str) -> None:
    """Stellt nach einem bereits erfolgreichen Swap den vorherigen Produktivtab wieder her."""
    ss = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    props = {x["properties"]["title"]: x["properties"] for x in ss.get("sheets", [])}
    current = props.get(target_title)
    backup = props.get(backup_title)
    if current is None or backup is None:
        raise RuntimeError(
            f"Rollback nicht möglich: target={target_title!r}, backup={backup_title!r} nicht vollständig vorhanden."
        )

    rollback_title = f"__ROLLBACK_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    requests = [
        {"updateSheetProperties": {
            "properties": {"sheetId": current["sheetId"], "title": rollback_title},
            "fields": "title",
        }},
        {"updateSheetProperties": {
            "properties": {"sheetId": backup["sheetId"], "title": target_title},
            "fields": "title",
        }},
    ]
    _google_batch_update_with_retry(
        sheets, spreadsheet_id, {"requests": requests}, context="Rollback Produktiv-Swap"
    )
    # Die fehlerhafte neue Version ist nun nur noch temporärer Schrott und darf gelöscht werden.
    ss2 = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute()
    rb = next(
        (x["properties"]["sheetId"] for x in ss2.get("sheets", []) if x["properties"]["title"] == rollback_title),
        None,
    )
    if rb is not None:
        _google_batch_update_with_retry(
            sheets, spreadsheet_id, {"requests": [{"deleteSheet": {"sheetId": rb}}]},
            context="Rollback Altprodukt löschen",
        )

def _validate_new_master_history(closed_df: pd.DataFrame) -> None:
    """Verhindert neue Master ohne den geschützten Mindestbestand an Historie."""
    if closed_df is None or len(closed_df) < MINIMUM_PROTECTED_HISTORY_ROWS:
        count = 0 if closed_df is None else len(closed_df)
        raise RuntimeError(
            "Sicherheitsabbruch: neuer Google-Master darf nur mit vollständigem "
            f"historischem Initialbestand angelegt werden ({count} < "
            f"{MINIMUM_PROTECTED_HISTORY_ROWS}); Google Drive bleibt unverändert."
        )
    # Auch beim Erstaufbau muss jeder historische Trade eindeutig identifizierbar sein.
    statuses = closed_df["Status"].astype(str).str.strip().str.lower()
    if not statuses.isin({"gestoppt", "verkauft"}).all():
        raise RuntimeError(
            "Sicherheitsabbruch: Initialhistorie enthält Positionen ohne abgeschlossenen Status."
        )
    _closed_position_keys(closed_df)


def _assert_no_incomplete_master_initializations(drive) -> None:
    """Blockiert einen neuen Aufbau, solange ein abgebrochener INIT-Master existiert."""
    query = (
        f"name contains '{MASTER_INIT_PREFIX}' and '{FOLDER_ID}' in parents "
        f"and trashed=false and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    pending = drive.files().list(
        q=query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    pending = [item for item in pending if item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE]
    if pending:
        details = ", ".join(
            f"{item.get('name', '(ohne Namen)')} [{item.get('id', 'ohne ID')}]"
            for item in pending
        )
        raise RuntimeError(
            "Sicherheitsabbruch: unvollständige Master-Erstinitialisierung(en) vorhanden; "
            f"keinen weiteren Master anlegen. Erstinitialisierung manuell prüfen: {details}"
        )


def _find_or_initialize_master(drive, closed_df: pd.DataFrame):
    """Findet den produktiven Master oder initialisiert sicher einen neuen.

    INIT-Reste blockieren ausschließlich eine neue Erstinitialisierung. Ein bereits
    vorhandener produktiver Master darf trotz solcher Reste normal weiterlaufen.
    """
    query = (
        f"name='{DRIVE_NAME}' and '{FOLDER_ID}' in parents and trashed=false "
        f"and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    files = drive.files().list(
        q=query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    # Drive-Suchabfragen sind die erste Schranke; die Antwort wird zusätzlich
    # lokal geprüft, damit gleichnamige Nicht-Sheets niemals als Master gelten.
    files = [item for item in files if item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE]
    if len(files) > 1:
        raise RuntimeError(
            "Sicherheitsabbruch: mehrere gleichnamige Master-Sheets gefunden; "
            "es wird keines davon automatisch ausgewählt."
        )
    if files:
        return files[0]["id"], False, None

    # Erst wenn kein produktiver Master existiert, dürfen INIT-Reste die
    # Erstellung eines neuen Masters blockieren.
    _assert_no_incomplete_master_initializations(drive)
    _validate_new_master_history(closed_df)
    init_name = f"{MASTER_INIT_PREFIX}{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    created = drive.files().create(
        body={
            "name": init_name,
            "mimeType": "application/vnd.google-apps.spreadsheet",
            "parents": [FOLDER_ID],
        },
        fields="id,name",
    ).execute()
    return created["id"], True, init_name


def _finalize_new_master(drive, spreadsheet_id: str, init_name: str) -> None:
    """Veröffentlicht einen neu aufgebauten Master erst nach vollständiger Verifikation."""
    query = (
        f"name='{DRIVE_NAME}' and '{FOLDER_ID}' in parents and trashed=false "
        f"and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    current = drive.files().list(
        q=query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    current = [item for item in current if item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE]
    conflicts = [item for item in current if item.get("id") != spreadsheet_id]
    if conflicts:
        raise RuntimeError(
            "Sicherheitsabbruch: während der Erstinitialisierung ist ein anderer "
            "gleichnamiger Master entstanden; INIT-Datei bleibt unveröffentlicht."
        )

    try:
        drive.files().update(
            fileId=spreadsheet_id,
            body={"name": DRIVE_NAME},
            fields="id,name",
        ).execute()

        verified = drive.files().list(
            q=query, fields="files(id,name,mimeType)"
        ).execute().get("files", [])
        verified = [item for item in verified if item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE]
        if len(verified) != 1 or verified[0].get("id") != spreadsheet_id:
            raise RuntimeError(
                "Produktiver Mastername konnte nach der Umbenennung nicht eindeutig "
                "anhand der Drive-Datei-ID bestätigt werden."
            )
    except Exception as finalize_exc:
        quarantine_name = f"{MASTER_INIT_PREFIX}FAILED_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}"
        try:
            drive.files().update(
                fileId=spreadsheet_id,
                body={"name": quarantine_name},
                fields="id,name",
            ).execute()
        except Exception as quarantine_exc:
            raise RuntimeError(
                "Master-Erstinitialisierung konnte nicht eindeutig verifiziert werden; "
                f"Quarantäne-Umbenennung fehlgeschlagen. Datei-ID={spreadsheet_id}; "
                f"INIT-Name={init_name}; Freigabefehler={finalize_exc}; "
                f"Quarantänefehler={quarantine_exc}"
            ) from finalize_exc
        raise RuntimeError(
            "Master-Erstinitialisierung konnte nicht sicher freigegeben werden; "
            f"Datei bleibt als {quarantine_name} erhalten. Ursache: {finalize_exc}"
        ) from finalize_exc


def _quarantine_finalized_new_master(drive, spreadsheet_id: str, init_name: str) -> str:
    """Nimmt einen bereits veröffentlichten INIT-Master bei A1-Fehlern wieder aus dem Produktivnamen.

    Die Datei bleibt vollständig erhalten, wird aber unter einem eindeutigen FAILED-
    Namen abgelegt. Die Umbenennung wird anschließend über Drive-Listen verifiziert.
    """
    quarantine_name = (
        f"{MASTER_INIT_PREFIX}FAILED_TIMESTAMP_"
        f"{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    )
    rename_error = None
    try:
        drive.files().update(
            fileId=spreadsheet_id,
            body={"name": quarantine_name},
            fields="id,name",
        ).execute()
    except Exception as exc:
        # Ein Timeout kann auftreten, obwohl Drive die Umbenennung serverseitig
        # bereits ausgeführt hat. Deshalb entscheidet der anschließende Read-back.
        rename_error = exc

    quarantine_query = (
        f"name='{quarantine_name}' and '{FOLDER_ID}' in parents and trashed=false "
        f"and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    quarantined = drive.files().list(
        q=quarantine_query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    quarantined = [
        item for item in quarantined
        if item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE
    ]

    active_query = (
        f"name='{DRIVE_NAME}' and '{FOLDER_ID}' in parents and trashed=false "
        f"and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    active = drive.files().list(
        q=active_query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    still_active = any(item.get("id") == spreadsheet_id for item in active)

    if (
        len(quarantined) == 1
        and quarantined[0].get("id") == spreadsheet_id
        and not still_active
    ):
        return quarantine_name

    raise RuntimeError(
        "Veröffentlichter INIT-Master konnte nach dem Zeitstempel-Fehler nicht "
        "eindeutig aus dem Produktivnamen entfernt und in Quarantäne bestätigt "
        "werden; "
        f"Datei-ID={spreadsheet_id}; INIT-Name={init_name}; "
        f"Quarantäne-Name={quarantine_name}; "
        f"weiterhin_produktiv={still_active}; "
        f"Umbenennungsfehler={rename_error or 'keiner'}."
    )


def _stage_verified_open_tab_csv(
    verify_rows: list[list], spreadsheet_id: str, output_path: Optional[str] = None
) -> tuple[str, str, int]:
    """Stage the local consumer CSV from verified Drive read-back without publishing it."""
    expected_header = [str(value).strip() for value in HEADERS]
    if len(verify_rows) < 2:
        raise RuntimeError("Drive-Read-back für Offene Positionen+Check enthält keinen Header.")
    actual_header = [str(value).strip() for value in verify_rows[1]]
    if actual_header != expected_header:
        raise RuntimeError("Drive-Read-back für Offene Positionen+Check besitzt einen unerwarteten Header.")

    normalized_rows = []
    ticker_index = expected_header.index("Ticker")
    status_index = expected_header.index("Status")
    for row_number, raw in enumerate(verify_rows[2:], start=3):
        if not any(value is not None and str(value).strip() for value in raw):
            continue
        extra_values = raw[len(expected_header):]
        if any(value is not None and str(value).strip() for value in extra_values):
            raise RuntimeError(
                f"Drive-Read-back enthält in Zeile {row_number} nichtleere Werte "
                "außerhalb des erwarteten Headers."
            )
        row = ["" if value is None else str(value) for value in raw[:len(expected_header)]]
        row.extend([""] * (len(expected_header) - len(row)))
        if not str(row[ticker_index]).strip():
            raise RuntimeError("Drive-Read-back enthält eine offene Zeile ohne Ticker.")
        if str(row[status_index]).strip().casefold() != "offen":
            raise RuntimeError("Drive-Read-back enthält im offenen Tab einen nicht offenen Status.")
        normalized_rows.append(row)

    target = output_path or os.path.join(os.getcwd(), OUTPUT_CSV)
    target_dir = os.path.dirname(os.path.abspath(target))
    os.makedirs(target_dir, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=os.path.basename(target) + ".staged.",
        suffix=".tmp",
        dir=target_dir,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(expected_header)
            writer.writerows(normalized_rows)

        # Verify the staged artifact before any publication of the consumer CSV.
        with open(temporary, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, delimiter=";"))
        if not rows or rows[0] != expected_header or rows[1:] != normalized_rows:
            raise RuntimeError("Lokaler Positions-CSV-Export stimmt nicht exakt mit dem Drive-Read-back überein.")
    except Exception:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise

    print(
        "TRADING_RADAR_OPEN_TAB_DRIVE_READBACK=STAGED | "
        f"drive_file_id={spreadsheet_id} | file={os.path.basename(target)} | rows={len(normalized_rows)}"
    )
    return temporary, target, len(normalized_rows)


def _publish_staged_open_tab_csv(temporary: str, target: str) -> None:
    """Atomically publish a staged Drive-derived CSV after all Google rollback gates passed."""
    try:
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def upsert_google_sheet(df: pd.DataFrame, closed_df: pd.DataFrame, creds) -> Optional[str]:
    if creds is None:
        print("INFO: Keine Google-Credentials – lokale CSVs bleiben die Ausgabe.")
        return None

    # Sämtliche Abschlussdaten einschließlich Performance und Datumswerte
    # werden lokal geprüft, bevor Drive-/Sheets-Services aufgerufen werden.
    validated_closed = _validate_output_before_upload(df, closed_df)
    # Der Fallback erhält Kompatibilität zu bestehenden Test-Doubles/externen
    # Aufrufern, die den Validator ohne Rückgabewert ersetzen; produktiv liefert
    # der Validator immer den bereits normalisierten DataFrame.
    closed_for_append = (
        validated_closed if isinstance(validated_closed, pd.DataFrame)
        else _prepare_closed_history_for_archive(closed_df)
    )

    drive = build("drive", "v3", credentials=creds)
    sheets = build("sheets", "v4", credentials=creds)
    spreadsheet_id, is_new_master, init_name = _find_or_initialize_master(
        drive, closed_for_append
    )

    existing = sheets.spreadsheets().get(
        spreadsheetId=spreadsheet_id, fields="sheets.properties"
    ).execute().get("sheets", [])
    existing_titles = [s["properties"]["title"] for s in existing]

    # Fail-closed Preflight: vor Snapshot, Locale-Update oder irgendeinem Sheet-Schreibzugriff.
    preflight_rows = []
    preflight_keys = set()
    preflight_order = []
    if not is_new_master:
        if existing_titles.count("Geschlossene Positionen") != 1:
            raise RuntimeError(
                "Sicherheitsabbruch: bestehender Master besitzt nicht genau einen Tab "
                "'Geschlossene Positionen'."
            )
        preflight_rows = read_existing_history(sheets, spreadsheet_id, allow_missing=False)
        preflight_header = [str(x).strip() for x in preflight_rows[1]] if len(preflight_rows) >= 2 else []
        if preflight_header not in (HISTORY_HEADERS, HISTORY_DISPLAY_HEADERS):
            raise RuntimeError("Sicherheitsabbruch: Tab-2-Header fehlt oder ist nicht exakt.")
        _validate_history_rows_contiguous(
            preflight_rows, context="Sicherheitsabbruch im Historien-Preflight"
        )
        preflight_count = 0
        for raw in preflight_rows[2:]:
            if not any(str(value).strip() for value in raw):
                continue
            preflight_count += 1
            item = {col: (raw[i] if i < len(raw) else "") for i, col in enumerate(HISTORY_HEADERS)}
            key = _history_key(item)
            if key in preflight_keys:
                raise RuntimeError(f"Sicherheitsabbruch: doppelter Positionsschlüssel in Tab 2: {key}")
            preflight_keys.add(key)
            preflight_order.append(key)
        if preflight_count < MINIMUM_PROTECTED_HISTORY_ROWS:
            raise RuntimeError(
                "Sicherheitsabbruch: Historie unter Mindestbestand "
                f"({preflight_count} < {MINIMUM_PROTECTED_HISTORY_ROWS}); Google-Sheet bleibt unverändert."
            )

    # Erwarteten vollständigen Archivbestand ebenfalls vor dem ersten
    # Google-Schreibzugriff bilden. Dadurch können unvollständige Exit-Daten
    # weder Locale noch Snapshot/Temporär-Tabs verändern.
    expected_history_records = _expected_history_records(preflight_rows, closed_for_append)

    # Deutsches Locale + echte numerische Werte = stabile Anzeige ohne String-Parsing.
    sheets.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": [{"updateSpreadsheetProperties": {
            "properties": {"locale": "de_DE"}, "fields": "locale"
        }}]},
    ).execute()

    # Verbindliche Abschlussquelle: ausschließlich aktuell Gestoppt/Verkauft in der Masterquelle.
    # Ein bloßes Verschwinden aus Tab 1 ist niemals ein Abschlussereignis.

    old_main_title = None
    if "Offene Positionen+Check" not in existing_titles and existing:
        old_main_title = existing[0]["properties"]["title"]

    now = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
    values = [[f"Offene Positionen+Check | Stand {now}"] + [""] * (len(HEADERS)-1), HEADERS]
    values.extend([[r.get(c, "") for c in HEADERS] for _, r in df.iterrows()])
    widths = {
        "Ticker": 95, "Name": 240, "Steuerungsart": 125, "Sektor": 150,
        "Markt": 65, "Waehrung": 75, "Richtung": 75, "Status": 75, "Einstieg": 85, "Stop": 85,
        "Aktueller_Kurs": 105, "Performance_Seit_Einstieg%": 120,
        "Technischer_Zustand": 190, "Trendrichtung": 125, "Technische_Lage": 220,
        "Support_1": 90, "Support_2": 90, "Widerstand_1": 100, "Widerstand_2": 100,
        "Widerstand_1_Label": 170, "Widerstand_2_Label": 170,
        "Breakout_Status": 180, "A-B-C_Status": 260, "Fibonacci_Status": 260,
        "Fibonacci_Ziel_1": 120, "Fibonacci_Ziel_2": 120, "Fibonacci_Ziel_3": 120,
        "Trendkanal_Obergrenze": 130, "Measured_Move_Ziel": 130, "Formation": 220,
        "Round_Number_Zone": 130, "Uebergeordneter_Widerstand": 150,
        "Uebergeordneter_Widerstand_Label": 190, "Ueberdehnung": 300,
        "Relative_Staerke_Sektor": 300, "Konfluenz": 300, "Retest_Support": 120,
        "Technische_Zielzone": 220, "Datenqualitaet": 220, "Analysehinweis": 360,
    }

    temp_suffix = f"__TMP_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    temp_open = f"__TMP_OFFEN_{temp_suffix}"
    backup_id = None
    backup_tab_title = None
    swapped = False
    timestamp_update_failed = False
    staged_open_csv = None

    try:
        if existing and not is_new_master:
            backup_id = _snapshot_google_sheet(drive, spreadsheet_id, sheets=sheets)
            print(f"DATENSCHUTZ: Backup des bisherigen Google Sheets erstellt | ID={backup_id}")

        # 1) Tab 1 vollständig vorbereiten – produktiver Tab bleibt unberührt.
        _write_sheet(sheets, spreadsheet_id, temp_open, values, widths, 2, target_title=temp_open)
        # Keep the exact canonical payload used by _write_sheet for a later
        # all-cell comparison against the productive tab (including date serials).
        expected_open_upload_values = _canonicalize_sheet_dates(values)

        # 2) Historie append-only vorbereiten/verifizieren – niemals durch Snapshot ersetzen.
        appended_history = _append_missing_history_rows(
            sheets, spreadsheet_id, closed_for_append, allow_initialize=is_new_master
        )
        if appended_history:
            print(f"PERSISTENZ: {appended_history} neue geschlossene Position(en) in Tab 2 archiviert.")

        _sort_and_number_closed_history(sheets, spreadsheet_id)
        # Bestehende Historienzellen (auch Datumsformatierungen) bleiben unangetastet.
        # Erlaubte Historien-Schreibvorgaenge sind nur A1, AA und neue Append-Zeilen.

        # 3) Tab 2 VOR dem produktiven Tab-1-Swap verifizieren.
        hist_ss = sheets.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"Geschlossene Positionen!A1:{_column_letter(len(HISTORY_DISPLAY_HEADERS))}",
            valueRenderOption="UNFORMATTED_VALUE",
            dateTimeRenderOption="SERIAL_NUMBER",
        ).execute()
        hist_rows = hist_ss.get("values", [])
        # Fachliche Vollprüfung aller Archivfelder gegen den unveränderlichen
        # Altbestand plus die erwarteten neuen Trades. Die Anzeige-Nummerierung
        # wird separat auf lückenlose Reihenfolge geprüft.
        _verify_history_full_content(
            sheets, spreadsheet_id, expected_history_records,
            expected_order=list(expected_history_records),
        )
        if len(hist_rows) < 2:
            raise RuntimeError("Historien-Verifikation fehlgeschlagen: Geschlossene Positionen ist leer oder unvollständig.")
        expected_hist_header = [str(x).strip() for x in HISTORY_HEADERS]
        actual_hist_header = [str(x).strip() for x in hist_rows[1]]
        if actual_hist_header not in (expected_hist_header, HISTORY_DISPLAY_HEADERS):
            raise RuntimeError("Historien-Verifikation fehlgeschlagen: Header der Historie stimmt nicht.")
        if actual_hist_header != HISTORY_DISPLAY_HEADERS:
            raise RuntimeError("Historien-Verifikation fehlgeschlagen: Nummerierungsspalte 'Nr.' fehlt.")

        # Vollständigen append-only Tab 2 lokal exportieren. Die lokale
        # Initialhistorie kann älter/kleiner sein als die produktive Historie
        # im Google Sheet; der Trading Radar muss deshalb exakt den verifizierten
        # produktiven Tab-2-Bestand als Performance-Eingabe verwenden.
        tab2_export_path = os.path.join(os.getcwd(), "Geschlossene Positionen_Tab2.csv")
        with open(tab2_export_path, "w", encoding="utf-8-sig", newline="") as export_handle:
            writer = csv.writer(export_handle, delimiter=";")
            writer.writerow(expected_hist_header)
            exported_rows = 0
            for raw in hist_rows[2:]:
                normalized_row = list(raw[:len(expected_hist_header)])
                normalized_row.extend([""] * (len(expected_hist_header) - len(normalized_row)))
                if not str(normalized_row[0] if normalized_row else "").strip():
                    continue
                writer.writerow(normalized_row)
                exported_rows += 1
        expected_export_rows = sum(
            1 for raw in hist_rows[2:]
            if raw and str(raw[0]).strip()
        )
        if exported_rows != expected_export_rows or exported_rows <= 0:
            raise RuntimeError(
                "Tab-2-CSV-Export unvollständig: "
                f"exportiert={exported_rows}, erwartet={expected_export_rows}"
            )
        print(
            "TRADING_RADAR_TAB2_EXPORT=AVAILABLE | "
            f"path={os.path.basename(tab2_export_path)} | rows={exported_rows}"
        )

        hist_keys = []
        for raw in hist_rows[2:]:
            if not any(str(value).strip() for value in raw):
                continue
            item = {col: (raw[i] if i < len(raw) else "") for i, col in enumerate(expected_hist_header)}
            hist_keys.append(_history_key(item))
        persisted_counts = Counter(hist_keys)
        if len(persisted_counts) != len(hist_keys):
            raise RuntimeError("Historien-Verifikation fehlgeschlagen: doppelte Positionsschlüssel nach dem Schreiben.")
        if not is_new_master and hist_keys[:len(preflight_order)] != preflight_order:
            raise RuntimeError(
                "Historien-Verifikation fehlgeschlagen: die physische Reihenfolge "
                "des bestehenden Archivs wurde verändert."
            )
        if not is_new_master:
            missing_existing = preflight_keys - set(hist_keys)
            if missing_existing:
                raise RuntimeError(
                    "Historien-Verifikation fehlgeschlagen: bestehende Trades sind nach dem Append verschwunden: "
                    f"{len(missing_existing)} Schlüssel."
                )
        for _, closed_row in closed_for_append.iterrows():
            key = _history_key(closed_row)
            if persisted_counts.get(key, 0) != 1:
                raise RuntimeError(
                    "Historien-Verifikation fehlgeschlagen: aktuell geschlossene Position "
                    f"nicht genau einmal in Tab 2 archiviert: {key}"
                )

        # 4) Erst jetzt Tab 1 produktiv tauschen. _swap_temp_tabs hinterlegt den alten Tab als Backup-Tab.
        backup_titles = _swap_temp_tabs(
            sheets, spreadsheet_id, {temp_open: "Offene Positionen+Check"}
        )
        backup_tab_title = backup_titles.get("Offene Positionen+Check")
        swapped = True

        # 5) Produktiven Tab 1 direkt nach dem Swap prüfen.
        # Vollständiger Zellvergleich gegen den kanonischen Upload, nicht nur
        # Header/Ticker/Status-Stichproben. Der breite Read erkennt Zusatzspalten.
        verify_rows = _verify_open_tab_full_content(
            sheets, spreadsheet_id, expected_open_upload_values
        )
        if len(verify_rows) < 2:
            raise RuntimeError("Produktiv-Verifikation fehlgeschlagen: Offene Positionen+Check ist leer oder unvollständig.")
        expected_header = [str(x).strip() for x in HEADERS]
        verify_header = [str(x).strip() for x in verify_rows[1]]
        if verify_header != expected_header:
            raise RuntimeError("Produktiv-Verifikation fehlgeschlagen: Header von Offene Positionen+Check stimmt nicht.")

        verify_data = verify_rows[2:]
        if len(verify_data) != len(df):
            raise RuntimeError(
                "Produktiv-Verifikation fehlgeschlagen: Tab 1 enthält "
                f"{len(verify_data)} Datenzeilen statt {len(df)}."
            )
        status_idx = expected_header.index("Status")
        non_open = [
            str(row[status_idx]).strip() for row in verify_data
            if len(row) > status_idx and str(row[status_idx]).strip().lower() != "offen"
        ]
        if non_open:
            raise RuntimeError(
                "Produktiv-Verifikation fehlgeschlagen: Tab 1 enthält nicht-offene Statuswerte: "
                f"{non_open[:5]}"
            )

        direction_idx = expected_header.index("Richtung")
        expected_directions = [str(x).strip().capitalize() for x in df["Richtung"].tolist()]
        actual_directions = [
            str(row[direction_idx]).strip().capitalize()
            if len(row) > direction_idx else ""
            for row in verify_data
        ]
        if actual_directions != expected_directions or any(
            value not in {"Long", "Short"} for value in actual_directions
        ):
            raise RuntimeError(
                "Produktiv-Verifikation fehlgeschlagen: Richtung Long/Short wurde in Tab 1 "
                "nicht vollständig und positionsgenau gespeichert."
            )

        ticker_idx = expected_header.index("Ticker")
        expected_tickers = [str(x).strip().upper() for x in df["Ticker"].tolist() if str(x).strip()]
        actual_tickers = [
            str(row[ticker_idx]).strip().upper() for row in verify_data
            if len(row) > ticker_idx and str(row[ticker_idx]).strip()
        ]
        if actual_tickers != expected_tickers:
            raise RuntimeError(
                "Produktiv-Verifikation fehlgeschlagen: Tickerbestand des produktiven "
                "Offene-Positionen-Tabs stimmt nicht mit dem geprüften Datenbestand überein."
            )

        print(
            f"DATENSCHUTZ: Produktivstand verifiziert | offene={len(verify_data)} | "
            f"historisch={max(0, len(hist_rows)-2)}"
        )
        # Stage the consumer CSV now, but do not publish it until every
        # remaining Google check and rollback-capable operation has succeeded.
        staged_open_csv = _stage_verified_open_tab_csv(verify_rows, spreadsheet_id)

        # 6) Verbindliche Reihenfolge der beiden produktiven Tabellenreiter herstellen
        #    und unmittelbar danach verifizieren. Die Sheet-Inhalte/IDs bleiben erhalten.
        _enforce_productive_tab_order(sheets, spreadsheet_id)

        # Erst nach vollständiger Sheets-Verifikation wird ein neuer Master produktiv benannt.
        if is_new_master:
            _finalize_new_master(drive, spreadsheet_id, init_name)
            print("SICHERHEIT: neuer Google-Master vollständig verifiziert und produktiv freigegeben.")

        # 7) A1 erst nach vollständig erfolgreicher Archiv- und Produktivverifikation
        #    aktualisieren. Ein Fehler hier darf einen bereits verifizierten Tab-1-Swap
        #    eines bestehenden Masters nicht zurückrollen: Tab 1 und Tab 2 sind fachlich
        #    bereits konsistent, nur der Metadaten-Zeitstempel bleibt ggf. alt.
        try:
            verified_history_timestamp = _update_closed_history_timestamp(sheets, spreadsheet_id)
            # hist_rows is the full pre-cleanup archive snapshot; account for the
            # one intentional A1 metadata change before comparing after cleanup.
            if hist_rows and hist_rows[0]:
                hist_rows[0][0] = verified_history_timestamp
            else:
                hist_rows = [[verified_history_timestamp]]
        except Exception as timestamp_exc:
            timestamp_update_failed = True
            if is_new_master:
                # Ein INIT-Master wurde unmittelbar zuvor veröffentlicht. Wenn A1
                # danach nicht sicher aktualisiert werden kann, darf er nicht unter
                # dem produktiven Drive-Namen verbleiben.
                try:
                    quarantine_name = _quarantine_finalized_new_master(
                        drive, spreadsheet_id, init_name
                    )
                    print(
                        "SICHERHEIT: INIT-Master nach fehlgeschlagenem Tab-2-Zeitstempel "
                        f"in Quarantäne verschoben | name={quarantine_name}"
                    )
                except Exception as quarantine_exc:
                    raise RuntimeError(
                        "Tab-2-Zeitstempel nach Master-Veröffentlichung fehlgeschlagen; "
                        "zusätzlich konnte der veröffentlichte INIT-Master nicht sicher "
                        f"quarantänisiert werden: {quarantine_exc}"
                    ) from timestamp_exc
            raise RuntimeError(
                "Tab-2-Zeitstempel fehlgeschlagen, nachdem Archiv und produktiver "
                "Tab 1 bereits erfolgreich verifiziert wurden. Der verifizierte "
                "Datenstand bleibt erhalten; es erfolgt kein Tab-1-Rollback. "
                f"Ursache: {timestamp_exc}"
            ) from timestamp_exc

        # 8) Die eigenständige Drive-Sicherung bleibt erhalten. Backup-Tabs
        #    werden erst nach vollständiger Upload-/Readback-Verifikation entfernt.
        print("SICHERUNG: Google-Drive-Backup bleibt als eigenständige Datei erhalten.")

    except Exception as exc:
        if staged_open_csv:
            try:
                os.remove(staged_open_csv[0])
            except OSError:
                pass
        # Ein reiner A1-Metadatenfehler kommt NACH erfolgreicher Tab-1-Verifikation.
        # In diesem Sonderfall würde ein Rollback Tab 1 unnötig hinter den bereits
        # append-only aktualisierten Tab 2 zurücksetzen.
        if swapped and backup_tab_title and not timestamp_update_failed:
            try:
                _rollback_productive_swap(sheets, spreadsheet_id, "Offene Positionen+Check", backup_tab_title)
                print("SICHERHEIT: Produktiver Tab 1 auf den vorherigen Stand zurückgerollt.")
            except Exception as rollback_exc:
                raise RuntimeError(
                    "Sicherheitsabbruch: Verifikation fehlgeschlagen UND Rollback von "
                    f"Offene Positionen+Check war nicht möglich: {rollback_exc}"
                ) from exc
        if backup_id:
            print(f"DATENSCHUTZ: Notfall-Backup bleibt erhalten | ID={backup_id}")
        if timestamp_update_failed:
            raise RuntimeError(
                "Google-Sheet-Daten wurden erfolgreich aktualisiert und verifiziert, "
                "aber der Tab-2-Zeitstempel konnte nicht bestätigt werden. "
                f"Der verifizierte Tab-1-Stand wurde nicht zurückgerollt: {exc}"
            ) from exc
        raise RuntimeError(f"Google-Upload sicher abgebrochen: {exc}") from exc

    # Jede Bereinigung benötigt eine verifizierte unabhängige Drive-Kopie.
    # Bei bestehenden Mastern sichert sie den vorherigen Stand (vor dem Update);
    # bei einer INIT-Neuanlage wird nach erfolgreichem Aufbau der fertige Stand
    # gesichert, bevor temporäre Tabs entfernt werden.
    if not backup_id:
        backup_id = _snapshot_google_sheet(drive, spreadsheet_id, sheets=sheets)
        print(f"DATENSCHUTZ: Verifiziertes Drive-Backup vor Tab-Bereinigung erstellt | ID={backup_id}")
    if not backup_id:
        raise RuntimeError(
            "Tab-Bereinigung gesperrt: Es liegt keine verifizierte Google-Drive-Sicherung vor."
        )

    # Die Drive-Kopie wurde inhaltlich verifiziert. Erst
    # nachdem beide Produktiv-Tabs und der Zeitstempel erfolgreich geprüft sind,
    # werden sämtliche zusätzlichen Tabs aus dem Master entfernt.
    removed_tabs = _cleanup_nonproductive_tabs(sheets, spreadsheet_id)
    # Final readback after deletion: verify both complete tab matrices again.
    # The independent Drive backup remains untouched if this final gate fails.
    _verify_tabs_after_cleanup(
        sheets, spreadsheet_id, expected_open_upload_values, hist_rows
    )
    print(
        "SICHERHEIT: Beide Produktiv-Tabs nach Bereinigung vollständig erneut "
        "eingelesen und zellweise verifiziert. "
        "Google-Sheet enthält ausschließlich "
        "'Offene Positionen+Check' und 'Geschlossene Positionen'. "
        f"Entfernte zusätzliche Tabs={len(removed_tabs)}"
    )

    # Reaching this point means all Sheets/Drive checks, timestamp handling,
    # master finalization and rollback-capable operations completed successfully.
    if staged_open_csv:
        temporary, target, exported_rows = staged_open_csv
        try:
            _publish_staged_open_tab_csv(temporary, target)
        except Exception as publish_exc:
            raise RuntimeError(
                "Google-Sheet wurde erfolgreich verifiziert, aber die lokale "
                f"Drive-Readback-CSV konnte nicht atomar veröffentlicht werden: {publish_exc}"
            ) from publish_exc
        print(
            "TRADING_RADAR_OPEN_TAB_DRIVE_READBACK=AVAILABLE | "
            f"drive_file_id={spreadsheet_id} | file={os.path.basename(target)} | rows={exported_rows}"
        )

    print(
        f"GOOGLE SHEET AKTUALISIERT: {DRIVE_NAME} | offene={len(df)} | "
        f"historisch={max(0, len(hist_rows)-2)} | 2 produktive Tabs (Tab2 APPEND-ONLY)"
    )
    return spreadsheet_id


def _position_key(row) -> tuple:
    """Eindeutiger Positionsschlüssel für das sichere Entfernen geschlossener Trades."""
    required = ("Name", "Ticker", "Einstieg", "Einstiegsdatum")
    missing = [c for c in required if c not in row]
    if missing:
        raise RuntimeError(
            "Positionsschlüssel nicht bildbar; fehlende Spalten: " + ", ".join(missing)
        )

    name = re.sub(r"\s+", " ", str(row.get("Name", "")).strip()).casefold()
    ticker = str(row.get("Ticker", "")).strip().upper()
    entry_raw = str(row.get("Einstieg", "")).strip()
    date_raw = row.get("Einstiegsdatum", "")
    date_value = _date_to_sheets_serial(date_raw, "Einstiegsdatum", 0, strict=True)
    if date_value == "":
        date = ""
    else:
        try:
            serial = float(date_value)
            date = (dt.datetime(1899, 12, 30) + dt.timedelta(days=serial)).strftime("%d.%m.%Y")
        except (TypeError, ValueError, OverflowError):
            date = str(date_value).strip()

    if not name or not ticker or not entry_raw or not date:
        raise RuntimeError(
            "Positionsschlüssel nicht bildbar: Name, Ticker, Einstieg und "
            "Einstiegsdatum müssen vorhanden sein."
        )

    entry = parse_number(entry_raw)
    if entry is None:
        raise RuntimeError(f"Positionsschlüssel: Einstieg ist nicht numerisch: {entry_raw!r}")

    return (name, ticker, round(float(entry), 10), date)


def _is_blank_market_value(value) -> bool:
    """True only for genuinely empty market-data cells, not malformed values."""
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().casefold() in {"", "nan", "none", "null", "nat"}


def backfill_missing_market_data_to_source(
    source_file: str,
    checked_open_df: pd.DataFrame,
    snapshot_path: Optional[str] = None,
) -> int:
    """Backfills only missing quote/performance cells from the checked output.

    The check output prefers the tracker quote and otherwise uses the last
    completed close that passed the OHLCV quality gate. Existing non-empty
    source values, entry facts, stops, targets, statuses and all other fields
    are preserved. Rows are matched by the canonical position identity, not
    ticker alone, so separate trades in the same instrument remain distinct.
    """
    if checked_open_df is None or not isinstance(checked_open_df, pd.DataFrame):
        raise TypeError("Geprüfte Positionsausgabe muss ein pandas.DataFrame sein.")
    if snapshot_path:
        _assert_source_matches_known_snapshot_state(snapshot_path, source_file)
    # Bind the read/modify/write operation to the exact source version read.
    # Internal workflow concurrency cannot prevent manual/external Drive edits.
    source_stat_before_read = os.stat(source_file)
    source_digest_before_read = _sha256_file(source_file)
    source_stat_after_read_hash = os.stat(source_file)
    if (
        source_stat_before_read.st_size != source_stat_after_read_hash.st_size
        or source_stat_before_read.st_mtime_ns != source_stat_after_read_hash.st_mtime_ns
        or stat.S_IMODE(source_stat_before_read.st_mode)
        != stat.S_IMODE(source_stat_after_read_hash.st_mode)
    ):
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Offene_Positionen.csv änderte sich "
            "während der initialen Integritätsprüfung."
        )
    source = read_positions(source_file)
    source_stat_after_read = os.stat(source_file)
    source_digest_after_read = _sha256_file(source_file)
    if (
        source_digest_after_read != source_digest_before_read
        or source_stat_after_read.st_size != source_stat_before_read.st_size
        or source_stat_after_read.st_mtime_ns != source_stat_before_read.st_mtime_ns
        or stat.S_IMODE(source_stat_after_read.st_mode)
        != stat.S_IMODE(source_stat_before_read.st_mode)
    ):
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Offene_Positionen.csv änderte sich "
            "während des Einlesens."
        )
    if snapshot_path:
        _assert_source_matches_known_snapshot_state(snapshot_path, source_file)
    required = {
        "Ticker", "Name", "Einstiegsdatum", "Einstieg", "Status",
        "Aktueller_Kurs", "Performance_Seit_Einstieg%",
    }
    missing = sorted(required.difference(source.columns))
    if missing:
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Pflichtspalten fehlen: " + ", ".join(missing)
        )
    source_open = source[
        source["Status"].astype(str).str.strip().str.casefold().eq("offen")
        & ~source["Ticker"].astype(str).str.strip().str.upper().eq("ANLEITUNG")
    ]
    if checked_open_df.empty:
        if not source_open.empty:
            raise RuntimeError(
                "Quell-Backfill abgebrochen; Check-Ausgabe ist leer, "
                "obwohl die Quelldatei offene Positionen enthält."
            )
        print(
            "QUELL-KURSBACKFILL: keine offenen Positionen in Quelle und "
            "Check-Ausgabe; nichts zu ergänzen."
        )
        return 0

    missing_output = sorted(
        {"Ticker", "Name", "Einstiegsdatum", "Einstieg", "Status",
         "Aktueller_Kurs", "Performance_Seit_Einstieg%"}.difference(checked_open_df.columns)
    )
    if missing_output:
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Check-Ausgabe hat Pflichtspalten nicht: "
            + ", ".join(missing_output)
        )

    checked_by_key = {}
    for _, checked_row in checked_open_df.iterrows():
        if str(checked_row.get("Status", "")).strip().casefold() != "offen":
            continue
        key = _position_key(checked_row)
        if key in checked_by_key:
            raise RuntimeError(
                "Quell-Backfill abgebrochen; Check-Ausgabe enthält einen "
                f"doppelten Positionsschlüssel: {key}"
            )
        checked_by_key[key] = checked_row

    source_keys = [_position_key(row) for _, row in source_open.iterrows()]
    if len(source_keys) != len(set(source_keys)):
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Offene_Positionen.csv enthält "
            "doppelte Positionsschlüssel."
        )
    if set(checked_by_key) != set(source_keys):
        raise RuntimeError(
            "Quell-Backfill abgebrochen; Check-Ausgabe und Quelldatei enthalten "
            "nicht denselben Satz offener Positionsschlüssel."
        )

    changed_rows = 0
    changed_cells = 0
    for source_index, source_row in source_open.iterrows():
        key = _position_key(source_row)
        checked_row = checked_by_key.get(key)
        if checked_row is None:
            raise RuntimeError(
                "Quell-Backfill abgebrochen; offene Position fehlt in der "
                f"Check-Ausgabe: {key}"
            )

        row_changed = False
        current_source = source.at[source_index, "Aktueller_Kurs"]
        current_checked = parse_number(checked_row.get("Aktueller_Kurs"))
        quote_was_backfilled = False
        if _is_blank_market_value(current_source):
            if (
                current_checked is not None
                and math.isfinite(float(current_checked))
                and float(current_checked) > 0
            ):
                source.at[source_index, "Aktueller_Kurs"] = (
                    f"{float(current_checked):.2f}".replace(".", ",")
                )
                changed_cells += 1
                row_changed = True
                quote_was_backfilled = True

        performance_source = source.at[source_index, "Performance_Seit_Einstieg%"]
        # Kurs und Performance sind ein untrennbares Datenpaar. Die Performance
        # aus der Check-Ausgabe wird nie blind übernommen. Wenn ein bisher
        # fehlender Kurs ergänzt wird, muss ein bereits vorhandener Performance-
        # Wert rechnerisch zu genau diesem gespeicherten Kurs passen. Andernfalls
        # brechen wir fail-closed ab, statt einen inkonsistenten Datensatz zu
        # persistieren oder einen vorhandenen Quellwert still zu überschreiben.
        stored_quote = parse_number(source.at[source_index, "Aktueller_Kurs"])
        entry_price = parse_number(source.at[source_index, "Einstieg"])
        valid_quote_and_entry = (
            stored_quote is not None
            and math.isfinite(float(stored_quote))
            and float(stored_quote) > 0
            and entry_price is not None
            and math.isfinite(float(entry_price))
            and float(entry_price) > 0
        )
        if quote_was_backfilled and not _is_blank_market_value(performance_source):
            if not valid_quote_and_entry:
                raise RuntimeError(
                    "Quell-Backfill abgebrochen; vorhandene Performance kann nicht "
                    "gegen den neu zu speichernden Kurs und Einstieg geprüft werden."
                )

        if valid_quote_and_entry and (
            _is_blank_market_value(performance_source) or quote_was_backfilled
        ):
            direction = str(source_row.get("Richtung", "")).strip().casefold()
            if direction == "short":
                is_short = True
            elif direction == "long":
                is_short = False
            else:
                stop_price = parse_number(source_row.get("Stop"))
                is_short = stop_price is not None and float(stop_price) > float(entry_price)
            performance_value = (
                (float(entry_price) - float(stored_quote)) / float(entry_price) * 100
                if is_short
                else (float(stored_quote) - float(entry_price)) / float(entry_price) * 100
            )
            rounded_performance = round(performance_value, 2)
            if not _is_blank_market_value(performance_source):
                existing_performance = parse_number(performance_source)
                if (
                    existing_performance is None
                    or not math.isfinite(float(existing_performance))
                    or round(float(existing_performance), 2) != rounded_performance
                ):
                    raise RuntimeError(
                        "Quell-Backfill abgebrochen; vorhandene Performance "
                        f"({performance_source!r}) passt nicht zum neu zu speichernden "
                        f"Kurs ({float(stored_quote):.2f}) und Einstieg "
                        f"({float(entry_price):.2f}); rechnerisch erwartet werden "
                        f"{rounded_performance:.2f} %. Die Quelldatei bleibt unverändert."
                    )
            else:
                source.at[source_index, "Performance_Seit_Einstieg%"] = (
                    f"{rounded_performance:.2f}".replace(".", ",")
                )
                changed_cells += 1
                row_changed = True

        if row_changed:
            changed_rows += 1

    if not changed_cells:
        source_stat_final = os.stat(source_file)
        if (
            _sha256_file(source_file) != source_digest_before_read
            or source_stat_final.st_size != source_stat_before_read.st_size
            or source_stat_final.st_mtime_ns != source_stat_before_read.st_mtime_ns
            or stat.S_IMODE(source_stat_final.st_mode) != stat.S_IMODE(source_stat_before_read.st_mode)
        ):
            raise RuntimeError(
                "Quell-Backfill abgebrochen; Offene_Positionen.csv wurde während "
                "der Prüfung extern verändert. Die Fremdänderung bleibt erhalten."
            )
        print(
            "QUELL-KURSBACKFILL: keine fehlenden Kurs-/Performancewerte "
            "mit einem gültigen Check-Kurs ergänzbar."
        )
        return 0

    # Atomarer lokaler Austausch mit Read-back und Wiederherstellungspfad.
    import hashlib
    import shutil
    import tempfile

    directory = os.path.dirname(os.path.abspath(source_file)) or "."
    source_mode = stat.S_IMODE(os.stat(source_file).st_mode)
    fd, temp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(source_file)}.backfill_",
        suffix=".tmp",
        dir=directory,
    )
    os.close(fd)
    backup_path = temp_path + ".bak"
    backup_complete = False
    preserve_backup = False
    source_swapped = False
    expected_backfill_digest = None
    backup_digest = None
    try:
        source.to_csv(
            temp_path, sep=";", decimal=",", index=False, encoding="utf-8-sig"
        )
        verified_temp = read_positions(temp_path)
        if not source.reset_index(drop=True).equals(
            verified_temp.reset_index(drop=True)
        ):
            raise RuntimeError(
                "Quell-Backfill abgebrochen; temporäre Datei stimmt nicht "
                "mit dem geprüften DataFrame überein."
            )
        # mkstemp creates mode 0600 by design. Preserve the source file's
        # permission bits before the atomic replacement.
        os.chmod(temp_path, source_mode)

        # Never treat a partially written backup as a valid restore source.
        # Verify both the copy and that the source stayed unchanged while copying.
        source_stat_before_backup = os.stat(source_file)
        source_digest_before = _sha256_file(source_file)
        shutil.copy2(source_file, backup_path)
        backup_digest = _sha256_file(backup_path)
        source_digest_after = _sha256_file(source_file)
        source_stat_after_backup = os.stat(source_file)
        stable_source = (
            source_stat_before_backup.st_size == source_stat_after_backup.st_size
            and source_stat_before_backup.st_mtime_ns == source_stat_after_backup.st_mtime_ns
            and stat.S_IMODE(source_stat_before_backup.st_mode)
            == stat.S_IMODE(source_stat_after_backup.st_mode)
        )
        if not (
            stable_source
            and source_digest_before_read == source_digest_before
            == backup_digest == source_digest_after
        ):
            raise RuntimeError(
                "Quell-Backfill abgebrochen; Quelldatei änderte sich seit dem "
                "Einlesen oder das Original-Backup konnte nicht bytegenau "
                "verifiziert werden. Die externe Quelldatei wird nicht überschrieben."
            )
        backup_complete = True

        # Register the exact transaction-produced bytes before replacement.
        # The outer rollback may restore only one of these known local states.
        expected_backfill_digest = _sha256_file(temp_path)
        if snapshot_path:
            _register_snapshot_source_state(
                snapshot_path, expected_backfill_digest, source_mode
            )
        if _sha256_file(source_file) != backup_digest:
            raise RuntimeError(
                "Quell-Backfill abgebrochen; lokale Quelldatei änderte sich unmittelbar "
                "vor dem atomaren Austausch. Externe Änderung bleibt erhalten."
            )
        os.replace(temp_path, source_file)
        source_swapped = True
        if _sha256_file(source_file) != expected_backfill_digest:
            raise RuntimeError(
                "Quell-Backfill fehlgeschlagen; Quelldatei stimmt nach dem atomaren Austausch "
                "nicht mit dem verifizierten Transaktionsstand überein."
            )
        if stat.S_IMODE(os.stat(source_file).st_mode) != source_mode:
            raise RuntimeError(
                "Quell-Backfill fehlgeschlagen; Dateiberechtigungen wurden "
                "beim atomaren Austausch nicht erhalten."
            )
        verified_source = read_positions(source_file)
        if not source.reset_index(drop=True).equals(
            verified_source.reset_index(drop=True)
        ):
            raise RuntimeError(
                "Quell-Backfill fehlgeschlagen; Read-back stimmt nicht mit dem "
                "Transaktionsstand überein."
            )
        os.remove(backup_path)
    except Exception as original_exc:
        if backup_complete and os.path.exists(backup_path):
            if source_swapped:
                try:
                    current_digest = _sha256_file(source_file)
                except OSError:
                    current_digest = None
                if current_digest != expected_backfill_digest:
                    preserve_backup = True
                    raise RuntimeError(
                        "Quell-Backfill fehlgeschlagen; Rollback abgebrochen, weil "
                        "die Quelldatei seit dem eigenen Austausch extern verändert "
                        "wurde. Fremdänderung bleibt erhalten; Original-Backup "
                        f"bleibt erhalten unter '{backup_path}'."
                    ) from original_exc
                if _sha256_file(backup_path) != backup_digest:
                    preserve_backup = True
                    raise RuntimeError(
                        "Quell-Backfill fehlgeschlagen; Original-Backup ist nicht "
                        "mehr byteidentisch und bleibt zur Diagnose erhalten unter "
                        f"'{backup_path}'."
                    ) from original_exc
                try:
                    # Best-effort compare-before-restore. Lokale Dateisysteme
                    # bieten hier kein portables atomisches Hash-CAS; das kurze
                    # Zeitfenster wird durch die unmittelbar vorherige Prüfung
                    # minimiert und als Restrisiko dokumentiert.
                    if _sha256_file(source_file) != expected_backfill_digest:
                        raise RuntimeError("Quelldatei änderte sich unmittelbar vor Restore.")
                    os.replace(backup_path, source_file)
                except Exception as restore_exc:
                    preserve_backup = True
                    raise RuntimeError(
                        "Quell-Backfill fehlgeschlagen; konfliktbewusster Rollback "
                        "konnte nicht abgeschlossen werden. Original-Backup bleibt "
                        f"erhalten unter '{backup_path}'. Ursache: {restore_exc}"
                    ) from restore_exc
            elif _sha256_file(source_file) != backup_digest:
                preserve_backup = True
                raise RuntimeError(
                    "Quell-Backfill fehlgeschlagen; Quelle weicht vom gesicherten "
                    "Original ab. Backup bleibt erhalten unter "
                    f"'{backup_path}'."
                ) from original_exc
        raise
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        if not preserve_backup and os.path.exists(backup_path):
            try:
                os.remove(backup_path)
            except OSError:
                pass

    print(
        "QUELL-KURSBACKFILL: fehlende Kurs-/Performancewerte ergänzt | "
        f"Positionen={changed_rows} | Zellen={changed_cells} | "
        "bestehende Werte und Positionsparameter unverändert."
    )
    return changed_rows


def _closed_position_keys(closed_df: pd.DataFrame) -> list[tuple]:
    """Liefert eindeutige Schlüssel der aktuell zu archivierenden Positionen."""
    if closed_df is None or closed_df.empty:
        return []

    required = {"Name", "Ticker", "Einstieg", "Einstiegsdatum"}
    if not required.issubset(closed_df.columns):
        raise RuntimeError(
            "Geschlossene Positionen enthalten nicht alle Felder für die eindeutige "
            "Identifikation."
        )

    keys = [_position_key(row) for _, row in closed_df.iterrows()]
    if len(keys) != len(set(keys)):
        duplicates = []
        seen = set()
        for key in keys:
            if key in seen and key not in duplicates:
                duplicates.append(key)
            seen.add(key)
        raise RuntimeError(
            "Doppelte identische geschlossene Position in der Eingabemenge: "
            + "; ".join(map(str, duplicates))
        )
    return keys


def _load_drive_source_baseline(source_file: str) -> dict:
    """Load the exact Drive version written by the immediately preceding tracker."""
    try:
        with open(DRIVE_BASELINE_FILE, "r", encoding="utf-8") as handle:
            baseline = json.load(handle)
    except Exception as exc:
        raise RuntimeError(
            "Drive-Sicherheitsabbruch: Tracker-Remote-Baseline fehlt oder ist "
            f"unlesbar ({DRIVE_BASELINE_FILE})."
        ) from exc
    required = {
        "schema_version", "file_id", "version", "modified_time", "mime_type",
        "local_source_sha256", "remote_content_sha256",
    }
    if not isinstance(baseline, dict) or not required.issubset(baseline) or baseline.get("schema_version") != 2:
        raise RuntimeError(
            "Drive-Sicherheitsabbruch: Remote-Baseline fehlt der Zellinhalt-Fingerprint "
            "(Schema 2). Der Positions-Tracker muss vor dem Check erfolgreich laufen."
        )
    if not baseline.get("file_id") or baseline.get("version") in (None, "") or not baseline.get("modified_time"):
        raise RuntimeError("Drive-Sicherheitsabbruch: Remote-Baseline enthält keine belastbare Version.")
    if not re.fullmatch(r"[0-9a-f]{64}", str(baseline.get("remote_content_sha256") or "")):
        raise RuntimeError("Drive-Sicherheitsabbruch: Zellinhalt-Fingerprint ist ungültig.")
    local_digest = _sha256_file(source_file)
    if local_digest != baseline.get("local_source_sha256"):
        raise RuntimeError(
            "Drive-Sicherheitsabbruch: lokale Positionsdatei stimmt nicht mehr mit "
            "dem beim Tracker-Upload gesicherten Stand überein."
        )
    return baseline


def _drive_metadata_matches(metadata: dict, baseline: dict) -> bool:
    """Check immutable file identity; revision number is validated via cell hash."""
    if not isinstance(metadata, dict):
        return False
    return (
        str(metadata.get("id")) == str(baseline.get("file_id"))
        and bool(metadata.get("version"))
        and str(metadata.get("mimeType")) == str(baseline.get("mime_type"))
        and (not baseline.get("md5_checksum") or str(metadata.get("md5Checksum") or "") == str(baseline.get("md5_checksum")))
    )


def _verify_drive_source_baseline_with_service(drive, baseline: dict, sheets=None) -> dict:
    metadata = drive.files().get(
        fileId=baseline["file_id"],
        fields="id,name,mimeType,parents,version,modifiedTime,md5Checksum,trashed",
    ).execute()
    if metadata.get("trashed") or not _drive_metadata_matches(metadata, baseline):
        expected_fields = {
            "id": baseline.get("file_id"),
            "mimeType": baseline.get("mime_type"),
        }
        if baseline.get("md5_checksum"):
            expected_fields["md5Checksum"] = baseline["md5_checksum"]
        mismatches = [
            f"{field}: erwartet={expected!r}, aktuell={metadata.get(field)!r}"
            for field, expected in expected_fields.items()
            if str(metadata.get(field) or "") != str(expected or "")
        ]
        if not metadata.get("version"):
            mismatches.append("version: fehlt")
        if metadata.get("trashed"):
            mismatches.append("trashed=True")
        raise RuntimeError(
            "Drive-Konflikt: Die Positionsquelle wurde ersetzt, entfernt oder hat "
            "einen unzulässigen Metadatenzustand. Der alte lokale Stand wird nicht "
            "hochgeladen; die aktuelle Drive-Datei bleibt unangetastet. "
            "Abweichende Schutzfelder: " + "; ".join(mismatches)
        )

    if sheets is None:
        raise RuntimeError("Drive-Sicherheitsabbruch: Sheets-Service für Zellinhalt-Prüfung fehlt.")
    actual_content_sha256 = google_sheet_content_sha256(sheets, baseline["file_id"])
    expected_content_sha256 = str(baseline.get("remote_content_sha256") or "")
    if actual_content_sha256 != expected_content_sha256:
        raise RuntimeError(
            "Drive-Konflikt: Zellinhalte der Positionsquelle haben sich seit dem "
            "Tracker-Upload geändert. Der alte lokale Stand wird nicht hochgeladen; "
            "die aktuelle Drive-Datei bleibt unangetastet. "
            f"Zellinhalt-SHA256 erwartet={expected_content_sha256}, "
            f"aktuell={actual_content_sha256}."
        )

    if str(metadata.get("version")) != str(baseline.get("version")):
        print(
            "DRIVE-HINWEIS: Drive-Version hat sich geändert, aber alle Zellwerte "
            "sind identisch; Metadaten-/Formatrevision wird akzeptiert. "
            f"Tracker-Version={baseline.get('version')!r}, aktuell={metadata.get('version')!r}."
        )
    if str(metadata.get("modifiedTime")) != str(baseline.get("modified_time")):
        print(
            "DRIVE-HINWEIS: modifiedTime weicht vom Tracker-Zeitpunkt ab; "
            "Zellinhalt-Fingerprint ist unverändert. "
            f"Erwartet={baseline.get('modified_time')!r}, "
            f"aktuell={metadata.get('modifiedTime')!r}."
        )
    return metadata


def _verify_drive_source_baseline(creds, baseline: dict) -> dict:
    drive = build("drive", "v3", credentials=creds)
    sheets = build("sheets", "v4", credentials=creds)
    return _verify_drive_source_baseline_with_service(drive, baseline, sheets=sheets)


def _sync_cleaned_source_to_drive(
    source_file: str, creds, expected_drive_state: Optional[dict] = None,
    expected_local_sha256: Optional[str] = None,
) -> None:
    """Persistiert die bereits lokal bereinigte Quelle sicher im Drive-Master.

    Die neue Google-Sheet-Datei wird zunächst unter einem temporären Namen
    erstellt und vollständig verifiziert. Erst danach wird die bisherige
    Quelldatei auf einen Backup-Namen verschoben und die verifizierte neue
    Datei auf den produktiven Namen 'Offene_Positionen' gesetzt. Bei einem
    Fehler bleibt die bisherige Drive-Quelldatei erhalten bzw. wird auf ihren
    ursprünglichen Namen zurückgesetzt.
    """
    if creds is None:
        raise RuntimeError(
            "Bereinigte Offene_Positionen.csv kann nicht nach Google Drive "
            "synchronisiert werden: keine Google-Credentials vorhanden."
        )

    if not isinstance(expected_drive_state, dict):
        raise RuntimeError(
            "Drive-Synchronisierung verweigert: kein beim Tracker-Upload "
            "erfasster Remote-Baseline-Stand vorhanden."
        )
    if not expected_local_sha256 or _sha256_file(source_file) != expected_local_sha256:
        raise RuntimeError(
            "Drive-Synchronisierung verweigert: lokale Positionsdatei änderte sich "
            "vor dem Upload gegenüber dem freigegebenen Transaktionsstand."
        )
    drive = build("drive", "v3", credentials=creds)
    sheets = build("sheets", "v4", credentials=creds)

    _verify_drive_source_baseline_with_service(drive, expected_drive_state, sheets=sheets)

    q = (
        "(name='Offene_Positionen' or name='Offene_Positionen.csv') "
        f"and '{FOLDER_ID}' in parents and trashed=false"
    )
    files = drive.files().list(
        q=q,
        fields="files(id,name,mimeType,parents,version,modifiedTime,md5Checksum)",
    ).execute().get("files", [])

    sheet_files = [
        f for f in files
        if f.get("mimeType") == "application/vnd.google-apps.spreadsheet"
    ]
    # Bereits zwei Treffer sind mehrdeutig – auch Google-Sheet + CSV.
    # Ein MIME-Vorrang würde eine konkurrierende Quelle verdecken und kann
    # beim anschließenden Backup/Swap die falsche Datei unangetastet lassen.
    if len(files) > 1:
        raise RuntimeError(
            "Sicherheitsabbruch: mehrere gleichnamige Quelldateien in Google Drive; "
            "es wird keine Datei willkürlich ausgewählt."
        )
    old_file = sheet_files[0] if sheet_files else (files[0] if files else None)
    if old_file is None or str(old_file.get("id")) != str(expected_drive_state.get("file_id")):
        raise RuntimeError(
            "Drive-Sicherheitsabbruch: Die aktuelle Quelldatei entspricht nicht "
            "der beim Tracker-Upload erfassten Datei-ID. Keine Datei wird ersetzt."
        )

    # Die exakt bereinigte CSV als Zellmatrix lesen.
    with open(source_file, "r", encoding="utf-8-sig", newline="") as fh:
        values = list(csv.reader(fh, delimiter=";"))
    if not values:
        raise RuntimeError(
            "Bereinigte Offene_Positionen.csv ist leer; Drive-Synchronisierung abgebrochen."
        )
    if _sha256_file(source_file) != expected_local_sha256:
        raise RuntimeError(
            "Drive-Synchronisierung abgebrochen: lokale Quelldatei änderte sich "
            "während des Einlesens; externe Änderung bleibt erhalten."
        )

    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    temp_name = f"Offene_Positionen.__SYNC_{stamp}"
    backup_name = None

    old_id = old_file["id"] if old_file is not None else None
    temp_id = None
    backup_id = None
    swapped = False

    try:
        created = drive.files().create(
            body={
                "name": temp_name,
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "parents": [FOLDER_ID],
            },
            fields="id,name,mimeType",
        ).execute()
        temp_id = created["id"]

        temp_meta = sheets.spreadsheets().get(
            spreadsheetId=temp_id,
            fields="sheets.properties",
        ).execute()
        temp_sheets = temp_meta.get("sheets", [])
        if not temp_sheets:
            raise RuntimeError("Temporäre Drive-Quelldatei enthält keinen Tabellen-Tab.")
        temp_title = temp_sheets[0]["properties"]["title"]

        sheets.spreadsheets().values().update(
            spreadsheetId=temp_id,
            range=f"'{temp_title}'!A1",
            valueInputOption="RAW",
            body={"values": values},
        ).execute()

        verified_temp = sheets.spreadsheets().values().get(
            spreadsheetId=temp_id,
            range=f"'{temp_title}'!A:ZZZ",
            valueRenderOption="FORMATTED_VALUE",
        ).execute().get("values", [])

        def _trim(row):
            row = list(row)
            while row and str(row[-1]).strip() == "":
                row.pop()
            return row

        if [_trim(r) for r in values] != [_trim(r) for r in verified_temp]:
            raise RuntimeError(
                "Temporäre Google-Drive-Quelldatei stimmt nicht mit der "
                "bereinigten CSV überein."
            )

        # Unmittelbar vor dem Remote-Swap müssen der beim Tracker-Upload
        # gespeicherte Zellinhalt-Fingerprint und der lokale Transaktionsstand stimmen.
        if _sha256_file(source_file) != expected_local_sha256:
            raise RuntimeError(
                "Drive-Synchronisierung abgebrochen: lokale Quelldatei änderte sich "
                "vor dem Remote-Swap; externe Änderung bleibt erhalten."
            )
        expected_drive_state = _verify_drive_source_baseline_with_service(
            drive, expected_drive_state, sheets=sheets
        )

        # Erst jetzt den produktiven Namen freimachen. Die alte Quelle bleibt
        # unter einem Backup-Namen erhalten, bis der neue Stand verifiziert ist.
        if old_file is not None:
            archived = archive_drive_backup(
                drive, old_id, FOLDER_ID,
                prefix="Offene_Positionen.__BACKUP_",
                # expected_drive_state now holds the exact revision just
                # revalidated against the baseline cell fingerprint. The backup
                # helper closes the race window from here to its rename request.
                expected_revision=expected_drive_state,
            )
            backup_id = old_id
            backup_name = archived["name"]

        drive.files().update(
            fileId=temp_id,
            body={"name": "Offene_Positionen"},
            fields="id,name",
        ).execute()
        swapped = True

        # Produktiven Namen und Inhalt nach dem Swap erneut verifizieren.
        q_final = (
            "name='Offene_Positionen' "
            f"and '{FOLDER_ID}' in parents and trashed=false"
        )
        final_files = drive.files().list(
            q=q_final,
            fields="files(id,name,mimeType)",
        ).execute().get("files", [])
        final_file = next(
            (f for f in final_files if f["id"] == temp_id),
            None,
        )
        if final_file is None:
            raise RuntimeError(
                "Nach dem Drive-Swap wurde die neue Quelldatei "
                "'Offene_Positionen' nicht gefunden."
            )

        final_meta = sheets.spreadsheets().get(
            spreadsheetId=temp_id,
            fields="sheets.properties",
        ).execute()
        final_title = final_meta["sheets"][0]["properties"]["title"]
        verified_final = sheets.spreadsheets().values().get(
            spreadsheetId=temp_id,
            range=f"'{final_title}'!A:ZZZ",
            valueRenderOption="FORMATTED_VALUE",
        ).execute().get("values", [])

        if [_trim(r) for r in values] != [_trim(r) for r in verified_final]:
            raise RuntimeError(
                "Nachkontrolle der produktiven Drive-Quelldatei fehlgeschlagen."
            )

        # Die bisherige Quelle bleibt mindestens 14 Tage als markiertes
        # Backup erhalten. Nur eindeutig markierte, abgelaufene Backups werden
        # nach erfolgreicher Verifikation des neuen Masters bereinigt.
        if backup_id:
            print(
                "DATENSCHUTZ: Drive-Quellbackup 14 Tage aufbewahren | "
                f"ID={backup_id} | Name={backup_name}"
            )
        try:
            cleanup = cleanup_expired_drive_backups(drive, FOLDER_ID)
            if cleanup["trashed_ids"]:
                print(
                    "DRIVE-BACKUP-RETENTION: Abgelaufene Backups in den Papierkorb verschoben | "
                    f"Anzahl={len(cleanup['trashed_ids'])}"
                )
        except Exception as cleanup_error:
            # Retention cleanup must never roll back a successfully verified
            # master swap. A failed cleanup only extends retention.
            print(
                "WARNUNG: 14-Tage-Backup-Bereinigung fehlgeschlagen; "
                f"Backups bleiben sicherheitshalber erhalten: {cleanup_error}"
            )

        print(
            "GOOGLE DRIVE QUELLE AKTUALISIERT: Offene_Positionen | "
            f"Datei-ID={temp_id} | Zeilen={len(values)}"
        )

    except Exception as original_exc:
        try:
            _reconcile_failed_drive_source_swap(drive, old_id, temp_id)
        except Exception as reconcile_exc:
            raise RuntimeError(
                "Drive-Synchronisierung fehlgeschlagen; der tatsächliche "
                "Remote-Zustand konnte nicht sicher reconciliert werden. "
                "Dateien bleiben zur manuellen Abstimmung erhalten: "
                f"{reconcile_exc}"
            ) from original_exc
        raise


def _reconcile_failed_drive_source_swap(drive, old_id: Optional[str], temp_id: Optional[str]) -> None:
    """Reconcile an ambiguous Drive rename/swap using immutable file IDs.

    Never delete a candidate based solely on whether an API response was
    received. Unknown states are preserved for manual reconciliation.
    """
    def _remote_state(file_id):
        if not file_id:
            return None
        try:
            return drive.files().get(
                fileId=file_id,
                fields="id,name,mimeType,parents,appProperties,trashed,version,modifiedTime,md5Checksum",
            ).execute()
        except Exception:
            return None

    old_state = _remote_state(old_id)
    temp_state = _remote_state(temp_id)
    old_is_original = bool(
        old_state and not old_state.get("trashed")
        and old_state.get("name") in {"Offene_Positionen", "Offene_Positionen.csv"}
    )
    old_is_marked_backup = bool(
        old_state and not old_state.get("trashed")
        and str(old_state.get("name") or "").startswith("Offene_Positionen.__BACKUP_")
        and (old_state.get("appProperties") or {}).get("nmm_backup_purpose") == "positions-master-v1"
    )
    temp_is_sync = bool(
        temp_state and not temp_state.get("trashed")
        and str(temp_state.get("name") or "").startswith("Offene_Positionen.__SYNC_")
    )
    temp_is_master = bool(
        temp_state and not temp_state.get("trashed")
        and temp_state.get("name") == "Offene_Positionen"
    )

    if temp_is_master and old_is_marked_backup:
        raise RuntimeError(
            "Der neue Master wurde serverseitig bereits aktiviert, die "
            "Abschlussprüfung meldete jedoch einen Fehler. Beide Dateien "
            "bleiben erhalten (neuer Master=%s, Backup=%s); manuelle Abstimmung erforderlich."
            % (temp_id, old_id)
        )

    if old_is_marked_backup and temp_is_sync:
        try:
            drive.files().update(
                fileId=old_id,
                body={"name": "Offene_Positionen"},
                fields="id,name",
            ).execute()
            restored = _remote_state(old_id)
            if not (
                restored and restored.get("name") == "Offene_Positionen"
                and not restored.get("trashed")
            ):
                raise RuntimeError("Rückbenennung der alten Drive-Quelle nicht verifizierbar.")
            old_is_original = True
        except Exception as restore_exc:
            raise RuntimeError(
                "Alte Quelle wurde möglicherweise archiviert, konnte aber "
                f"nicht sicher wiederhergestellt werden: {restore_exc}"
            ) from restore_exc

    if old_is_original and temp_is_sync:
        latest_temp = _remote_state(temp_id)
        if latest_temp and str(latest_temp.get("name") or "").startswith("Offene_Positionen.__SYNC_"):
            try:
                drive.files().delete(fileId=temp_id).execute()
            except Exception:
                # The temporary upload remains recoverable; never hide the
                # original sync failure by deleting or retrying blindly.
                pass
    elif temp_id and not (old_is_original or old_is_marked_backup or temp_is_master):
        raise RuntimeError(
            "Remote-Zustand ist nicht eindeutig. Temporäre Datei und mögliche "
            "alte Quelle bleiben zur manuellen Abstimmung erhalten."
        )


def _remove_closed_from_source(
    source_file: str,
    closed_df: pd.DataFrame,
    drive_creds=None,
    sync_status: Optional[dict] = None,
    snapshot_path: Optional[str] = None,
    expected_drive_state: Optional[dict] = None,
) -> int:
    """Entfernt geschlossene Positionen atomar aus der Quelldatei.

    Die Originaldatei wird erst ersetzt, wenn alle Vorprüfungen bestanden haben.
    Bei jedem Fehler wird der bisherige Stand wiederhergestellt.
    """
    if closed_df is None or closed_df.empty:
        return 0

    if snapshot_path:
        _assert_source_matches_known_snapshot_state(snapshot_path, source_file)
    source_digest_before_read = _sha256_file(source_file)
    source_stat_before_read = os.stat(source_file)
    source = read_positions(source_file)
    source_stat_after_read = os.stat(source_file)
    if (
        _sha256_file(source_file) != source_digest_before_read
        or source_stat_after_read.st_size != source_stat_before_read.st_size
        or source_stat_after_read.st_mtime_ns != source_stat_before_read.st_mtime_ns
    ):
        raise RuntimeError(
            "Archivierung abgebrochen: lokale Positionsquelle änderte sich während "
            "des Einlesens; externe Änderung bleibt erhalten."
        )
    if snapshot_path:
        _assert_source_matches_known_snapshot_state(snapshot_path, source_file)
    if "Name" not in source.columns or "Einstieg" not in source.columns or "Einstiegsdatum" not in source.columns:
        raise RuntimeError(
            "Offene_Positionen.csv enthält nicht alle Felder für den sicheren Positionsschlüssel."
        )

    closed_keys = _closed_position_keys(closed_df)
    if not closed_keys:
        return 0

    # Die erste Datenzeile ist die feste ANLEITUNG-Zeile (CSV-Zeile 2).
    # Positionsprüfung und automatisches Entfernen beginnen deshalb erst ab CSV-Zeile 3.
    position_source = source.iloc[1:].copy()
    prefix = source.iloc[:1].copy()

    source_keys = [_position_key(row) for _, row in position_source.iterrows()]
    if len(source_keys) != len(set(source_keys)):
        raise RuntimeError(
            "Offene_Positionen.csv enthält doppelte identische Positionsschlüssel; "
            "kein automatisches Entfernen wird durchgeführt."
        )

    source_key_set = set(source_keys)
    # WICHTIG: `closed_df` kann neben aktuell geschlossenen Positionen auch
    # den historischen Initialbestand enthalten. Historische Datensätze müssen
    # NICHT in der aktuellen Offene_Positionen.csv vorhanden sein und dürfen
    # deshalb keinen Abbruch auslösen. Entfernt werden ausschließlich jene
    # geschlossenen Positionen, die tatsächlich noch in der aktuellen Quelle
    # stehen.
    removable_keys = [key for key in closed_keys if key in source_key_set]
    missing_historical = [key for key in closed_keys if key not in source_key_set]
    if missing_historical:
        print(
            "PERSISTENZ: Historische Position(en) nicht in aktueller Quelle "
            f"vorhanden; bleiben ausschließlich in der Historie. Anzahl={len(missing_historical)}"
        )

    key_set = set(removable_keys)
    matches = [key in key_set for key in source_keys]
    match_count = sum(matches)

    # Jede tatsächlich in der Quelle vorhandene geschlossene Position muss
    # eindeutig entfernt werden. Nicht vorhandene historische Positionen sind
    # dagegen erwartbar und werden bewusst nicht als Fehler behandelt.
    if match_count != len(removable_keys):
        missing_current = [k for k in removable_keys if k not in set(source_keys)]
        raise RuntimeError(
            "Nicht alle aktuell zu entfernenden geschlossenen Positionen konnten "
            "in Offene_Positionen.csv eindeutig gefunden werden. "
            f"Gefunden={match_count}, erwartet={len(removable_keys)}; "
            f"fehlend={missing_current}"
        )

    if not removable_keys:
        print(
            "PERSISTENZ: Keine der übergebenen Historienpositionen steht aktuell "
            "als geschlossene Position in der Quelle; Quelle bleibt unverändert."
        )
        return 0

    # Nur Status "gestoppt"/"verkauft" darf automatisiert entfernt werden.
    for row, is_match in zip(position_source.to_dict("records"), matches):
        if is_match and str(row.get("Status", "")).strip().lower() not in {"gestoppt", "verkauft"}:
            raise RuntimeError(
                "Sicherheitsabbruch: eine zu entfernende Position hat keinen "
                f"Status 'gestoppt'/'verkauft': {row}"
            )

    remaining_positions = position_source.loc[[not x for x in matches]].copy()
    remaining = pd.concat([prefix, remaining_positions], ignore_index=True)

    # Vor dem atomaren Austausch muss bewiesen sein, dass:
    # - genau die geschlossenen Positionen entfernt werden,
    # - alle offenen Positionen byte-/wertseitig unverändert bleiben.
    expected_open = position_source[
        position_source["Status"].astype(str).str.strip().str.lower() == "offen"
    ].copy()
    actual_open = remaining_positions[
        remaining_positions["Status"].astype(str).str.strip().str.lower() == "offen"
    ].copy()

    if len(remaining) != len(source) - len(removable_keys):
        raise RuntimeError("Sicherheitsabbruch: Anzahl der verbleibenden Zeilen stimmt nicht.")
    if not expected_open.reset_index(drop=True).equals(actual_open.reset_index(drop=True)):
        raise RuntimeError(
            "Sicherheitsabbruch: Mindestens eine offene Position würde verändert."
        )

    # Noch einmal prüfen: Jede geschlossene Position ist tatsächlich verschwunden.
    remaining_keys = {_position_key(row) for _, row in remaining_positions.iterrows()}
    if remaining_keys.intersection(key_set):
        raise RuntimeError(
            "Sicherheitsabbruch: Mindestens eine geschlossene Position wäre weiterhin vorhanden."
        )

    directory = os.path.dirname(os.path.abspath(source_file)) or "."
    stem = os.path.basename(source_file)
    temp_path = os.path.join(
        directory, f".{stem}.tmp_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    )
    backup_path = os.path.join(
        directory, f".{stem}.bak_{dt.datetime.now().strftime('%Y%m%d%H%M%S%f')}"
    )

    source_mode = stat.S_IMODE(os.stat(source_file).st_mode)
    source_swapped = False
    expected_cleaned_digest = None
    backup_digest = None
    preserve_backup = False
    try:
        # Temporär schreiben und sofort wieder einlesen.
        remaining.to_csv(
            temp_path, sep=";", decimal=",", index=False, encoding="utf-8-sig"
        )
        written = read_positions(temp_path)

        if not expected_open.reset_index(drop=True).equals(
            written[written["Status"].astype(str).str.strip().str.lower() == "offen"]
            .reset_index(drop=True)
        ):
            raise RuntimeError(
                "Sicherheitsabbruch: temporär geschriebene Datei verändert offene Positionen."
            )

        written_positions = written.iloc[1:].copy()
        written_keys = {_position_key(row) for _, row in written_positions.iterrows()}
        if written_keys.intersection(key_set):
            raise RuntimeError(
                "Sicherheitsabbruch: temporäre Datei enthält weiterhin geschlossene Position."
            )

        if len(written) != len(source) - len(removable_keys):
            raise RuntimeError("Sicherheitsabbruch: temporäre Datei hat falsche Zeilenanzahl.")

        # Sicherung der Originaldatei im selben Dateisystem.
        import shutil
        shutil.copy2(source_file, backup_path)
        backup_digest = _sha256_file(backup_path)
        # Preserve the source permissions rather than inheriting the temp
        # file's default mode (which depends on umask).
        os.chmod(temp_path, source_mode)

        # Erst jetzt erfolgt der atomare Austausch. Ein zwischenzeitlicher
        # lokaler Fremd-Edit darf nicht durch die vorbereitete Datei ersetzt werden.
        source_digest_before_swap = _sha256_file(source_file)
        if _sha256_file(backup_path) != source_digest_before_swap:
            raise RuntimeError(
                "Sicherheitsabbruch: lokale Quelldatei änderte sich während der "
                "Archivierung; externe Änderung bleibt erhalten."
            )
        expected_cleaned_digest = _sha256_file(temp_path)
        if snapshot_path:
            _register_snapshot_source_state(
                snapshot_path, expected_cleaned_digest, source_mode
            )
        if _sha256_file(source_file) != source_digest_before_swap:
            raise RuntimeError(
                "Sicherheitsabbruch: lokale Quelldatei änderte sich unmittelbar "
                "vor dem atomaren Archivierungs-Austausch."
            )
        os.replace(temp_path, source_file)
        source_swapped = True
        if _sha256_file(source_file) != expected_cleaned_digest:
            raise RuntimeError(
                "Nachkontrolle fehlgeschlagen: atomar eingesetzte Quelldatei "
                "weicht vom vorbereiteten Archivierungsstand ab."
            )
        if stat.S_IMODE(os.stat(source_file).st_mode) != source_mode:
            raise RuntimeError(
                "Nachkontrolle fehlgeschlagen: Dateiberechtigungen der "
                "Quelldatei wurden nicht erhalten."
            )

        # Nachkontrolle des tatsächlich ersetzten Originals.
        verified = read_positions(source_file)
        verified_positions = verified.iloc[1:].copy()
        verified_keys = [_position_key(row) for _, row in verified_positions.iterrows()]
        if set(verified_keys).intersection(key_set):
            raise RuntimeError(
                "Nachkontrolle fehlgeschlagen: geschlossene Position weiterhin in Quelle."
            )
        verified_open = verified_positions[
            verified_positions["Status"].astype(str).str.strip().str.lower() == "offen"
        ].reset_index(drop=True)
        if not expected_open.reset_index(drop=True).equals(verified_open):
            raise RuntimeError(
                "Nachkontrolle fehlgeschlagen: offene Positionen wurden verändert."
            )
        if len(source) - len(verified) != len(removable_keys):
            raise RuntimeError(
                "Nachkontrolle fehlgeschlagen: Anzahl entfernter Positionen stimmt nicht."
            )

        # Die lokale Quelle ist jetzt atomar ersetzt und nachkontrolliert.
        # Erst danach wird genau diese bereinigte Quelle in den Drive-Master
        # 'Offene_Positionen' synchronisiert. Scheitert die Synchronisierung,
        # greift der bestehende Except-Block und stellt die lokale Quelle aus
        # dem Backup wieder her.
        if sync_status is not None:
            sync_status["attempted"] = True
        _sync_cleaned_source_to_drive(
            source_file, drive_creds, expected_drive_state=expected_drive_state,
            expected_local_sha256=expected_cleaned_digest,
        )
        if sync_status is not None:
            sync_status["completed"] = True

        # Remote commit is already verified. A local backup unlink failure is
        # housekeeping only and must not trigger rollback to a stale local
        # source while Drive contains the cleaned master.
        try:
            os.remove(backup_path)
        except OSError as cleanup_error:
            preserve_backup = True
            print(
                "WARNUNG: Drive-Synchronisierung ist abgeschlossen, aber das "
                "lokale Transaktionsbackup konnte nicht entfernt werden und "
                f"bleibt zur manuellen Bereinigung erhalten: {backup_path} | "
                f"{cleanup_error}"
            )
        print(
            f"QUELLDATEI BEREINIGT: {len(removable_keys)} aktuell vorhandene gestoppte/verkaufte Position(en) "
            "nach erfolgreicher Historien-/Google-Übergabe entfernt."
        )
        return len(removable_keys)

    except Exception as original_exc:
        # Niemals eine Datei zurücksetzen, die nach unserem atomaren Austausch
        # inzwischen von einem anderen Prozess geändert wurde.
        if source_swapped and os.path.exists(backup_path):
            try:
                current_digest = _sha256_file(source_file)
            except OSError:
                current_digest = None
            if current_digest != expected_cleaned_digest:
                preserve_backup = True
                raise RuntimeError(
                    "Archivierung fehlgeschlagen; Rollback abgebrochen, weil "
                    "Offene_Positionen.csv seit dem eigenen Austausch extern "
                    "verändert wurde. Fremdänderung bleibt erhalten; Original-"
                    f"Backup bleibt erhalten unter '{backup_path}'."
                ) from original_exc
            if _sha256_file(backup_path) != backup_digest:
                preserve_backup = True
                raise RuntimeError(
                    "Archivierung fehlgeschlagen; Original-Backup ist nicht "
                    "byteidentisch und bleibt erhalten unter "
                    f"'{backup_path}'."
                ) from original_exc
            try:
                if _sha256_file(source_file) != expected_cleaned_digest:
                    raise RuntimeError("Quelldatei änderte sich unmittelbar vor Restore.")
                os.replace(backup_path, source_file)
                print("SICHERHEIT: Offene_Positionen.csv konfliktbewusst zurückgesetzt.")
            except Exception as restore_exc:
                preserve_backup = True
                raise RuntimeError(
                    "Fehler beim konfliktbewussten Zurücksetzen von "
                    f"Offene_Positionen.csv; Backup bleibt erhalten: {restore_exc}"
                ) from restore_exc
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise
    finally:
        if not preserve_backup and os.path.exists(backup_path):
            try:
                os.remove(backup_path)
            except OSError:
                pass


def _selftest_closed_position_removal():
    """Schneller Selbsttest ausschließlich für die neue Archivierungslogik."""
    import tempfile

    columns = ["Ticker", "Name", "Einstiegsdatum", "Einstieg", "Status"]
    rows = [
        ["ANLEITUNG", "NEUE POSITION - Pflichtfelder ...", "", "", ""],
        ["NEM", "Newmont Corporation", "01.08.2026", "45,20", "gestoppt"],
        ["NEM", "Newmont Corporation", "19.08.2026", "52,10", "Offen"],
        ["FCX", "Freeport-McMoRan", "10.08.2026", "66,32", "verkauft"],
        ["FCX", "Freeport-McMoRan", "20.08.2026", "70,00", "Offen"],
        ["AEM", "Agnico Eagle Mines Limited", "01.08.2026", "100,00", "Offen"],
    ]
    source_df = pd.DataFrame(rows, columns=columns)

    with tempfile.TemporaryDirectory() as tmp:
        source_path = os.path.join(tmp, INPUT_FILE)
        source_df.to_csv(source_path, sep=";", index=False, encoding="utf-8-sig")

        closed = source_df[
            source_df["Status"].str.lower().isin({"gestoppt", "verkauft"})
        ].copy()
        assert _remove_closed_from_source(source_path, closed) == 2

        after = read_positions(source_path)
        assert len(after) == 4
        assert after.iloc[0]["Ticker"] == "ANLEITUNG"
        assert after.iloc[0]["Name"].startswith("NEUE POSITION")
        assert set(after.iloc[1:]["Ticker"]) == {"NEM", "FCX", "AEM"}
        assert len(after.iloc[1:][after.iloc[1:]["Status"].str.lower() == "offen"]) == 3

        # Fehlende Position muss hart scheitern und die Quelle unverändert lassen.
        missing = pd.DataFrame(
            [["XYZ", "Nicht vorhanden", "01.01.2026", "1,00", "verkauft"]],
            columns=columns,
        )
        before = open(source_path, "rb").read()
        try:
            _remove_closed_from_source(source_path, missing)
            raise AssertionError("Fehlende Position wurde nicht abgewiesen.")
        except RuntimeError:
            pass
        assert open(source_path, "rb").read() == before

        # Doppelte identische Position muss hart scheitern.
        duplicate = pd.concat([closed.iloc[[0]], closed.iloc[[0]]], ignore_index=True)
        try:
            _remove_closed_from_source(source_path, duplicate)
            raise AssertionError("Doppelte Position wurde nicht abgewiesen.")
        except RuntimeError:
            pass

        # Alle Offen: nichts darf verändert werden.
        open_only = source_df[source_df["Status"].str.lower() == "offen"].copy()
        before = open_only.to_csv(sep=";", index=False)
        temp_open_path = os.path.join(tmp, "open_only.csv")
        open_only.to_csv(temp_open_path, sep=";", index=False, encoding="utf-8-sig")
        empty_closed = source_df.iloc[0:0].copy()
        assert _remove_closed_from_source(temp_open_path, empty_closed) == 0
        assert read_positions(temp_open_path).to_csv(sep=";", index=False) == before

    print("SELFTEST Archivierung geschlossener Positionen: PASS")


def _selftest_closed_position_removal():
    """Schneller Selbsttest ausschließlich für die neue Archivierungslogik."""
    import tempfile

    columns = ["Ticker", "Name", "Einstiegsdatum", "Einstieg", "Status"]
    rows = [
        ["ANLEITUNG", "NEUE POSITION - Pflichtfelder ...", "", "", ""],
        ["NEM", "Newmont Corporation", "01.08.2026", "45,20", "gestoppt"],
        ["NEM", "Newmont Corporation", "19.08.2026", "52,10", "Offen"],
        ["FCX", "Freeport-McMoRan", "10.08.2026", "66,32", "verkauft"],
        ["FCX", "Freeport-McMoRan", "20.08.2026", "70,00", "Offen"],
        ["AEM", "Agnico Eagle Mines Limited", "01.08.2026", "100,00", "Offen"],
    ]
    source_df = pd.DataFrame(rows, columns=columns)

    with tempfile.TemporaryDirectory() as tmp:
        source_path = os.path.join(tmp, INPUT_FILE)
        source_df.to_csv(source_path, sep=";", index=False, encoding="utf-8-sig")

        closed = source_df[
            source_df["Status"].str.lower().isin({"gestoppt", "verkauft"})
        ].copy()
        assert _remove_closed_from_source(source_path, closed) == 2

        after = read_positions(source_path)
        assert len(after) == 4
        assert after.iloc[0]["Ticker"] == "ANLEITUNG"
        assert after.iloc[0]["Name"].startswith("NEUE POSITION")
        assert set(after.iloc[1:]["Ticker"]) == {"NEM", "FCX", "AEM"}
        assert len(after.iloc[1:][after.iloc[1:]["Status"].str.lower() == "offen"]) == 3

        # Fehlende Position muss hart scheitern und die Quelle unverändert lassen.
        missing = pd.DataFrame(
            [["XYZ", "Nicht vorhanden", "01.01.2026", "1,00", "verkauft"]],
            columns=columns,
        )
        before = open(source_path, "rb").read()
        try:
            _remove_closed_from_source(source_path, missing)
            raise AssertionError("Fehlende Position wurde nicht abgewiesen.")
        except RuntimeError:
            pass
        assert open(source_path, "rb").read() == before

        # Doppelte identische Position muss hart scheitern.
        duplicate = pd.concat([closed.iloc[[0]], closed.iloc[[0]]], ignore_index=True)
        try:
            _remove_closed_from_source(source_path, duplicate)
            raise AssertionError("Doppelte Position wurde nicht abgewiesen.")
        except RuntimeError:
            pass

        # Regression: 3 historische Positionen sind bereits aus der Quelle
        # verschwunden; nur 1 neu geschlossene Position ist noch vorhanden.
        source_mixed = pd.DataFrame(
            [
                rows[0],
                rows[2],
                rows[4],
                rows[5],
                ["ALB", "Albemarle Corporation", "01.09.2026", "180,00", "verkauft"],
            ],
            columns=columns,
        )
        mixed_path = os.path.join(tmp, "mixed_history.csv")
        source_mixed.to_csv(
            mixed_path, sep=";", index=False, encoding="utf-8-sig"
        )
        historical_absent = pd.DataFrame(
            [
                ["OLD1", "Alte Position", "01.01.2026", "10,00", "gestoppt"],
                ["OLD2", "Alte Position", "02.01.2026", "20,00", "verkauft"],
                ["OLD3", "Alte Position", "03.01.2026", "30,00", "gestoppt"],
            ],
            columns=columns,
        )
        mixed_closed = pd.concat(
            [historical_absent, source_mixed.iloc[4:5]],
            ignore_index=True,
        )
        assert _remove_closed_from_source(mixed_path, mixed_closed) == 1
        mixed_after = read_positions(mixed_path)
        assert len(mixed_after) == 4
        assert "ALB" not in set(mixed_after.iloc[1:]["Ticker"])
        assert set(mixed_after.iloc[1:]["Ticker"]) == {"NEM", "FCX", "AEM"}

        # Alle Offen: nichts darf verändert werden.
        open_only = source_df[source_df["Status"].str.lower() == "offen"].copy()
        before = open_only.to_csv(sep=";", index=False)
        temp_open_path = os.path.join(tmp, "open_only.csv")
        open_only.to_csv(temp_open_path, sep=";", index=False, encoding="utf-8-sig")
        empty_closed = source_df.iloc[0:0].copy()
        assert _remove_closed_from_source(temp_open_path, empty_closed) == 0
        assert read_positions(temp_open_path).to_csv(sep=";", index=False) == before

    print("SELFTEST Archivierung geschlossener Positionen: PASS")


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_manifest_path(snapshot_path: str) -> str:
    return snapshot_path + ".manifest.json"


def _atomic_write_json(path: str, payload: dict) -> None:
    """Persist recovery metadata atomically in the same directory."""
    import tempfile

    directory = os.path.dirname(os.path.abspath(path)) or "."
    fd, temp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=directory
    )
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def _read_snapshot_manifest(snapshot_path: str) -> dict:
    manifest_path = _snapshot_manifest_path(snapshot_path)
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except Exception as exc:
        raise RuntimeError(
            "Persistentes Rollback-Manifest fehlt oder ist unlesbar; "
            f"Snapshot bleibt erhalten: {snapshot_path}"
        ) from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise RuntimeError(
            "Rollback-Manifest hat ein unbekanntes Schema; "
            f"Snapshot bleibt erhalten: {snapshot_path}"
        )
    if os.path.abspath(manifest.get("snapshot_path", "")) != os.path.abspath(snapshot_path):
        raise RuntimeError("Rollback-Manifest verweist auf einen anderen Snapshot.")
    return manifest


def _write_snapshot_manifest(snapshot_path: str, manifest: dict) -> None:
    _atomic_write_json(_snapshot_manifest_path(snapshot_path), manifest)


def _register_snapshot_source_state(
    snapshot_path: str, source_digest: str, source_mode: int
) -> None:
    """Add a transaction-produced local state that outer rollback may replace."""
    manifest = _read_snapshot_manifest(snapshot_path)
    states = manifest.setdefault("allowed_source_states", [])
    state = {"sha256": str(source_digest), "mode": int(source_mode)}
    if state not in states:
        states.append(state)
        _write_snapshot_manifest(snapshot_path, manifest)


def _assert_source_matches_known_snapshot_state(snapshot_path: str, source_file: str) -> None:
    manifest = _read_snapshot_manifest(snapshot_path)
    current = {
        "sha256": _sha256_file(source_file),
        "mode": stat.S_IMODE(os.stat(source_file).st_mode),
    }
    if current not in manifest.get("allowed_source_states", []):
        raise RuntimeError(
            "Lokaler Transaktionskonflikt: Offene_Positionen.csv wurde außerhalb "
            "des bekannten Workflow-Schreibpfads geändert; Verarbeitung wird "
            "abgebrochen und die Fremdänderung bleibt erhalten."
        )


def _snapshot_source_file(source_file: str) -> str:
    """Create a verified snapshot and durable independent recovery manifest."""
    import shutil
    import tempfile

    if not os.path.isfile(source_file):
        raise FileNotFoundError(
            f"Pflicht-Snapshot nicht möglich; Quelldatei fehlt oder ist keine Datei: {source_file}"
        )

    directory = os.path.dirname(os.path.abspath(source_file)) or "."
    fd, snapshot_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(source_file)}.google_rollback_",
        suffix=".bak", dir=directory,
    )
    os.close(fd)
    manifest_path = _snapshot_manifest_path(snapshot_path)
    try:
        source_stat_before = os.stat(source_file)
        digest_before = _sha256_file(source_file)
        shutil.copy2(source_file, snapshot_path)
        digest_snapshot = _sha256_file(snapshot_path)
        digest_after = _sha256_file(source_file)
        source_stat_after = os.stat(source_file)
        source_mode = stat.S_IMODE(source_stat_before.st_mode)
        stable_source = (
            source_stat_before.st_size == source_stat_after.st_size
            and source_stat_before.st_mtime_ns == source_stat_after.st_mtime_ns
            and source_mode == stat.S_IMODE(source_stat_after.st_mode)
        )
        if not stable_source or not (digest_before == digest_snapshot == digest_after):
            raise RuntimeError(
                "Lokaler Rollback-Snapshot konnte nicht bytegenau/stabil verifiziert werden."
            )
        if stat.S_IMODE(os.stat(snapshot_path).st_mode) != source_mode:
            raise RuntimeError("Lokaler Rollback-Snapshot hat die POSIX-Modusbits nicht erhalten.")
        with open(snapshot_path, "rb") as snapshot_handle:
            os.fsync(snapshot_handle.fileno())
        manifest = {
            "schema_version": 1,
            "snapshot_path": os.path.abspath(snapshot_path),
            "source_path": os.path.abspath(source_file),
            "original_sha256": digest_before,
            "source_mode": source_mode,
            "allowed_source_states": [{"sha256": digest_before, "mode": source_mode}],
            "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        _write_snapshot_manifest(snapshot_path, manifest)
        return snapshot_path
    except Exception:
        for candidate in (snapshot_path, manifest_path):
            try:
                os.remove(candidate)
            except OSError:
                pass
        raise


def _restore_source_file_snapshot(snapshot_path: Optional[str], source_file: str) -> None:
    """Restore only over a known transaction state; never erase a foreign edit."""
    import shutil
    import tempfile

    if not snapshot_path or not os.path.isfile(snapshot_path):
        raise RuntimeError(
            "Lokaler Rollback-Snapshot fehlt; Wiederherstellung nicht möglich: "
            f"{snapshot_path or '(kein Pfad)'}"
        )
    manifest = _read_snapshot_manifest(snapshot_path)
    if os.path.abspath(manifest.get("source_path", "")) != os.path.abspath(source_file):
        raise RuntimeError("Rollback-Manifest gehört zu einer anderen Quelldatei.")
    expected_digest = str(manifest.get("original_sha256", ""))
    expected_mode = int(manifest.get("source_mode", -1))
    if (
        _sha256_file(snapshot_path) != expected_digest
        or stat.S_IMODE(os.stat(snapshot_path).st_mode) != expected_mode
    ):
        raise RuntimeError(
            "Rollback-Snapshot stimmt nicht mit dem persistenten SHA-256-/"
            "Berechtigungsmanifest überein; Wiederherstellung verweigert, "
            f"Snapshot bleibt erhalten: {snapshot_path}"
        )

    if not os.path.isfile(source_file):
        raise RuntimeError(
            "Aktuelle Quelldatei fehlt; sicherer Rollback ohne Überschreiben "
            f"eines unbekannten Zustands nicht möglich. Snapshot bleibt: {snapshot_path}"
        )
    current_state = {
        "sha256": _sha256_file(source_file),
        "mode": stat.S_IMODE(os.stat(source_file).st_mode),
    }
    allowed_states = manifest.get("allowed_source_states", [])
    if current_state not in allowed_states:
        raise RuntimeError(
            "Rollback-Konflikt: Offene_Positionen.csv wurde seit dem letzten "
            "bekannten Transaktionsstand extern verändert. Fremdänderung wird "
            "nicht überschrieben; Snapshot und Manifest bleiben erhalten. "
            f"Aktuell SHA256={current_state['sha256']} Modus={current_state['mode']}; "
            f"Snapshot={snapshot_path}"
        )

    directory = os.path.dirname(os.path.abspath(source_file)) or "."
    fd, restore_temp = tempfile.mkstemp(
        prefix=f".{os.path.basename(source_file)}.rollback_restore_",
        suffix=".tmp", dir=directory,
    )
    os.close(fd)
    try:
        shutil.copy2(snapshot_path, restore_temp)
        if _sha256_file(restore_temp) != expected_digest:
            raise RuntimeError("Temporäre Rollback-Kopie besteht die SHA-256-Prüfung nicht.")
        if stat.S_IMODE(os.stat(restore_temp).st_mode) != expected_mode:
            raise RuntimeError("Temporäre Rollback-Kopie hat die POSIX-Modusbits nicht erhalten.")
        # Re-check immediately before replacement to close the validation/use race.
        current_again = {
            "sha256": _sha256_file(source_file),
            "mode": stat.S_IMODE(os.stat(source_file).st_mode),
        }
        if current_again != current_state:
            raise RuntimeError(
                "Rollback-Konflikt: Quelldatei änderte sich während der Restore-Prüfung; "
                "Fremdänderung bleibt erhalten."
            )
        with open(restore_temp, "rb") as restored_file:
            os.fsync(restored_file.fileno())
        os.replace(restore_temp, source_file)
        actual_digest = _sha256_file(source_file)
        actual_mode = stat.S_IMODE(os.stat(source_file).st_mode)
        if actual_digest != expected_digest or actual_mode != expected_mode:
            raise RuntimeError(
                "Lokaler Rollback wurde eingesetzt, aber SHA-256-/Berechtigungs-"
                f"Nachkontrolle fehlgeschlagen; Snapshot bleibt erhalten: {snapshot_path}"
            )
    finally:
        if os.path.exists(restore_temp):
            try:
                os.remove(restore_temp)
            except OSError:
                pass


def _discard_source_file_snapshot(snapshot_path: Optional[str]) -> None:
    if not snapshot_path:
        return
    manifest_path = _snapshot_manifest_path(snapshot_path)
    errors = []
    for candidate in (snapshot_path, manifest_path):
        if os.path.exists(candidate):
            try:
                os.remove(candidate)
            except OSError as exc:
                errors.append(f"{candidate}: {exc}")
    if errors:
        print(
            "WARNUNG: Rollback-Snapshot/Manifest konnten nach erfolgreichem "
            "Ablauf nicht vollständig entfernt werden: " + "; ".join(errors)
        )

def main():
    # run_local() reads the source and writes only derived local output files.
    # Establish the mandatory rollback point before any source mutation or
    # Google Sheets/Drive write can occur.
    source_snapshot = _snapshot_source_file(INPUT_FILE)
    google_sheet_attempted = False
    google_sheet_completed = False
    google_master_id = None
    drive_source_sync_attempted = False
    drive_source_sync_completed = False
    closed_source_sync_state = {"attempted": False, "completed": False}
    calculation_output_stage = None
    try:
        creds = google_credentials()
        drive_baseline = _load_drive_source_baseline(INPUT_FILE)
        _verify_drive_source_baseline(creds, drive_baseline)

        # run_local() must never overwrite the consumer-facing CSV: that file
        # is reserved for the verified Google Sheets readback published by
        # upsert_google_sheet(). Keep the calculation artifact beside the
        # destination so any later os.replace remains on the same filesystem.
        output_dir = os.path.dirname(os.path.abspath(OUTPUT_CSV))
        output_prefix = f".{os.path.basename(OUTPUT_CSV)}.calculation."
        stage_fd, calculation_output_stage = tempfile.mkstemp(
            prefix=output_prefix, suffix=".tmp", dir=output_dir
        )
        os.close(stage_fd)
        output, closed_history = run_local(INPUT_FILE, calculation_output_stage)
        source_backfill_rows = backfill_missing_market_data_to_source(
            INPUT_FILE, output, snapshot_path=source_snapshot
        )
        _assert_source_matches_known_snapshot_state(source_snapshot, INPUT_FILE)
        google_sheet_attempted = True
        google_master_id = upsert_google_sheet(output, closed_history, creds)
        google_sheet_completed = True
        _assert_source_matches_known_snapshot_state(source_snapshot, INPUT_FILE)

        # The Google master update and local/Drive source synchronization are
        # separate remote operations, not one distributed transaction.
        # The local snapshot can restore only INPUT_FILE; it cannot undo an
        # already committed Sheets history append/tab swap or a Drive rename.
        removed = _remove_closed_from_source(
            INPUT_FILE, closed_history, drive_creds=creds,
            sync_status=closed_source_sync_state,
            snapshot_path=source_snapshot,
            expected_drive_state=drive_baseline,
        )
        drive_source_sync_attempted = bool(closed_source_sync_state["attempted"])
        drive_source_sync_completed = bool(closed_source_sync_state["completed"])

        # If no closed source row was removed, synchronize the backfilled CSV.
        if source_backfill_rows and removed == 0:
            expected_local_digest = _sha256_file(INPUT_FILE)
            _assert_source_matches_known_snapshot_state(source_snapshot, INPUT_FILE)
            drive_source_sync_attempted = True
            _sync_cleaned_source_to_drive(
                INPUT_FILE, creds, expected_drive_state=drive_baseline,
                expected_local_sha256=expected_local_digest,
            )
            drive_source_sync_completed = True
            print(
                "GOOGLE DRIVE QUELL-SYNC: Backfill der fehlenden Kurs-/Performancewerte "
                "in Offene_Positionen bestätigt."
            )
    except Exception as exc:
        # The calculation artifact is disposable and must never be mistaken
        # for the verified Google readback CSV.
        if calculation_output_stage and os.path.exists(calculation_output_stage):
            try:
                os.remove(calculation_output_stage)
            except OSError as cleanup_exc:
                print(
                    "WARNUNG: lokale Berechnungs-Stagingdatei konnte nicht entfernt "
                    f"werden: {calculation_output_stage} | {cleanup_exc}"
                )
        # Preserve the state even if _remove_closed_from_source raises during Drive sync.
        drive_source_sync_attempted = (
            drive_source_sync_attempted or bool(closed_source_sync_state["attempted"])
        )
        drive_source_sync_completed = (
            drive_source_sync_completed or bool(closed_source_sync_state["completed"])
        )
        try:
            _restore_source_file_snapshot(source_snapshot, INPUT_FILE)
        except Exception as restore_exc:
            # _restore_source_file_snapshot never consumes the original snapshot.
            raise RuntimeError(
                "Google-/Drive-Ablauf fehlgeschlagen und die lokale Quelldatei "
                "konnte nicht verifiziert wiederhergestellt werden. "
                f"Rollback-Snapshot bleibt erhalten (Notfallkopie): {source_snapshot}. "
                f"Ursache: {restore_exc}"
            ) from restore_exc

        # If no remote write was even attempted, the verified local restore is
        # complete and the temporary snapshot can be cleaned up. Once a Sheets
        # or Drive write has started, retain it for reconciliation/manual recovery.
        if not google_sheet_attempted and not drive_source_sync_attempted:
            _discard_source_file_snapshot(source_snapshot)
            source_snapshot = None

        remote_state = [
            "LOKALER ROLLBACK: Offene_Positionen.csv wurde aus dem unveränderten "
            "Notfall-Snapshot wiederhergestellt und SHA-256-/Modusbits-geprüft."
        ]
        if google_sheet_completed:
            remote_state.append(
                "GOOGLE SHEETS: Der Master-Update-Aufruf war erfolgreich. "
                "Dieser lokale Rollback nimmt den bereits bestätigten Sheets-Stand "
                f"nicht zurück (Master-ID: {google_master_id or 'vom Adapter nicht zurückgegeben'}). "
                "Das von upsert_google_sheet angelegte Drive-Backup bleibt der separate Remote-Rollback-Punkt."
            )
        elif google_sheet_attempted:
            remote_state.append(
                "GOOGLE SHEETS: Der Update-Aufruf wurde begonnen, sein Remote-Endzustand "
                "ist wegen des Fehlers nicht sicher bestimmbar. Der lokale Rollback "
                "stellt Google Sheets nicht zurück; das interne Sheets-Backup ist separat zu prüfen."
            )
        else:
            remote_state.append("GOOGLE SHEETS: Es wurde kein Master-Update begonnen.")
        if drive_source_sync_completed:
            remote_state.append(
                "GOOGLE DRIVE QUELLE: Die Drive-Quellsynchronisierung war bereits "
                "erfolgreich. Der lokale Rollback ändert diese Remote-Datei nicht; "
                "das Drive-Quellbackup bleibt separat erhalten."
            )
        elif drive_source_sync_attempted:
            remote_state.append(
                "GOOGLE DRIVE QUELLE: Synchronisierung wurde begonnen, aber nicht "
                "als erfolgreich bestätigt. Die Funktion versucht ihren eigenen "
                "Drive-Namens-Rollback; Remote-Zustand muss separat kontrolliert werden."
            )
        else:
            remote_state.append(
                "GOOGLE DRIVE QUELLE: Keine separat erfolgreiche abschließende "
                "Quell-Synchronisierung durch main() bestätigt."
            )
        if source_snapshot and os.path.isfile(source_snapshot):
            remote_state.append(
                "NOTFALL-SNAPSHOT: bleibt für die Remote-Abstimmung erhalten: "
                f"{source_snapshot} | SHA256={_sha256_file(source_snapshot)}"
            )
        print("FEHLER: Google Drive/Sheets-Ablauf nicht vollständig: " + str(exc))
        for state_line in remote_state:
            print("TRANSAKTIONSGRENZE: " + state_line)
        print(
            "ABBRUCH: Nur die lokale Quelldatei wurde durch den äußeren Snapshot "
            "zurückgesetzt. Es wird ausdrücklich kein vollständiger Google-Sheets-/"
            "Drive-Rollback behauptet."
        )
        raise RuntimeError(
            "Google-/Drive-Ablauf fehlgeschlagen; lokaler Rollback erfolgreich. "
            "Remote-Schreibstände sind davon getrennt und müssen gemäß den "
            f"TRANSAKTIONSGRENZE-Meldungen beurteilt werden. Ursache: {exc}"
        ) from exc
    else:
        # The calculation CSV is never the consumer output. After the verified
        # Google readback has been published by upsert_google_sheet(), discard
        # the temporary local calculation artifact.
        if calculation_output_stage and os.path.exists(calculation_output_stage):
            try:
                os.remove(calculation_output_stage)
            except OSError as cleanup_exc:
                print(
                    "WARNUNG: lokale Berechnungs-Stagingdatei konnte nach "
                    "erfolgreichem Google-Readback nicht entfernt werden: "
                    f"{calculation_output_stage} | {cleanup_exc}"
                )
        # The recovery point is discarded only after all requested operations
        # returned successfully. A cleanup failure is logged, not fatal.
        _discard_source_file_snapshot(source_snapshot)

    print("GOOGLE DRIVE: Offene Positionen+Check erfolgreich erstellt/aktualisiert.")
    print(
        f"FERTIG: Offen={len(output)} | Historie={len(closed_history)} | "
        f"Geschlossen aus Quelle entfernt={removed}"
    )


def technical_refresh_only():
    """Rebuild the local technical CSV from the final persisted OHLCV state.

    This mode deliberately avoids Google Sheets/Drive and source-file mutation.
    """
    if not os.path.isfile(INPUT_FILE):
        raise SystemExit(f"Positionsdatei fehlt: {INPUT_FILE}")
    run_local(INPUT_FILE, OUTPUT_CSV, history_csv=os.devnull, include_history=False)
    if not os.path.isfile(OUTPUT_CSV) or os.path.getsize(OUTPUT_CSV) <= 0:
        raise SystemExit("Technischer Positionscheck wurde nicht geschrieben.")
    print("OHLCV_FINAL_POSITION_ANALYSIS=SUCCESS")


if __name__ == "__main__":
    if "--technical-refresh-only" in sys.argv[1:]:
        technical_refresh_only()
    else:
        main()
