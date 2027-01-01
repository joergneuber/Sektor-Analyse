import os
import io
import csv
import json
import hashlib
import tempfile
import datetime
import re
import smtplib
import socket
import time
import uuid
import requests
import numpy as np
from email.message import EmailMessage
from zoneinfo import ZoneInfo
import pandas as pd
from positionen_sheet_upload import erstelle_sheet_upload_stream
from positionen_datum import parse_position_date, reject_excel_date_serial_price
from positions_drive_content import google_sheet_content_sha256, sheet_values_sha256
from positions_drive_backups import (
    DriveBackupArchiveMutationError,
    archive_drive_backup,
    cleanup_expired_drive_backups,
)
import yfinance as yf
from scipy.signal import argrelextrema
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

from alpaca.data.historical import StockHistoricalDataClient, CryptoHistoricalDataClient
from alpaca.data.enums import Adjustment
from alpaca.data.requests import StockBarsRequest, CryptoBarsRequest
from alpaca.data.timeframe import TimeFrame
from os_kurse import aktualisiere_optionsscheine

# --- KONFIGURATION ---
FOLDER_ID = '1BaKFsiqVVOP3uOrYDYXV4PPnFnWZBnjL'
LOKALE_DATEI = 'Offene_Positionen.csv'          # lokale Arbeitsdatei (für analyse.py)
DRIVE_NAME = 'Offene_Positionen'                # Anzeigename in Drive (native Google-Sheets-Datei,
                                                 # ohne .csv-Endung, damit sie sich direkt per Doppelklick
                                                 # in Sheets öffnen und bearbeiten lässt - keine separate
                                                 # Kopie mehr, wie es bei einer echten .csv-Datei passiert)
DRIVE_NAME_ALT = 'Offene_Positionen.csv'        # Alter Name (Übergang von der ersten Version)
DRIVE_BASELINE_FILE = '.offene_positionen_drive_baseline.json'
SHEET_MIME = 'application/vnd.google-apps.spreadsheet'
XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
GOLD_FUTURES_TICKER = 'GC=F'  # Yahoo Finance: Gold Future (COMEX) / USD
GOLD_SPOT_TICKER = 'XAU/USD'  # Twelve Data: Gold Spot / USD
GOLD_SPOT_TICKER_ALIASES = {'XAU/USD', 'XAUUSD'}
TWELVEDATA_BASE_URL = 'https://api.twelvedata.com'


def _ist_gold_spot_ticker(ticker):
    """Erkennt XAU/USD und die gebräuchliche Eingabevariante XAUUSD."""
    return str(ticker or '').strip().upper() in GOLD_SPOT_TICKER_ALIASES


# Verlässliche Stammdaten-Aliase für Ticker, deren Yahoo-Symbolname kein
# brauchbarer Unternehmensname ist oder deren yfinance-Auflösung ausfällt.
TICKER_NAME_ALIASES = {
    '1ANT.F': 'Anthropic PBC',
}


def _bekannter_ticker_name(ticker):
    """Liefert einen explizit gepflegten Unternehmensnamen für bekannte Aliase."""
    return TICKER_NAME_ALIASES.get(str(ticker or '').strip().upper())
ANLEITUNG_TICKER = 'ANLEITUNG'  # Sentinel-Wert: Zeilen mit diesem Ticker werden
                                 # nie als echte Position verarbeitet, dienen nur
                                 # als sichtbarer Hinweistext im Sheet selbst
SPALTEN = [
    'Ticker', 'Name', 'Sektor', 'Markt', 'Waehrung', 'Richtung', 'Ideen_Quelle',
    'Einstiegsdatum', 'Einstieg', 'Aktueller_Kurs', 'Stop', 'TP1', 'TP2',
    'Status', 'Ausstiegsdatum', 'Ausstiegskurs',
    'Performance_Seit_Einstieg%', 'TP_Hinweis', 'Alert_Hinweis',
    # Einzige persistente Trendfolge-Managementspalte.
    # Alle Berechnungsgrößen bleiben intern.
    'TF_Management',
    'Produkt_Typ',
    'OS_WKN', 'OS_Einstiegskurs', 'OS_Aktueller_Kurs',
    'OS_Performance%', 'OS_Quelle', 'OS_Kurszeit'
]
NUMERISCHE_SPALTEN = [
    'Einstieg', 'Stop', 'TP1', 'TP2', 'Ausstiegskurs', 'Aktueller_Kurs', 'Performance_Seit_Einstieg%',
    'OS_Einstiegskurs', 'OS_Aktueller_Kurs', 'OS_Performance%'
]


# Pixelbreiten an die Darstellung von "Offene Positionen+Check" angelehnt.
# Alle vorhandenen Quellspalten bleiben in ihrer bisherigen Reihenfolge.
SPALTENBREITEN = {
    'Ticker': 95, 'Name': 240, 'Sektor': 150, 'Markt': 65, 'Waehrung': 75,
    'Richtung': 75, 'Ideen_Quelle': 140, 'Einstiegsdatum': 110, 'Einstieg': 85,
    'Aktueller_Kurs': 105, 'Stop': 85, 'TP1': 85, 'TP2': 85, 'Status': 75,
    'Ausstiegsdatum': 110, 'Ausstiegskurs': 105,
    'Performance_Seit_Einstieg%': 120, 'TP_Hinweis': 300, 'Alert_Hinweis': 300,
    'TF_Management': 360, 'Produkt_Typ': 140, 'OS_WKN': 100,
    'OS_Einstiegskurs': 120, 'OS_Aktueller_Kurs': 130,
    'OS_Performance%': 120, 'OS_Quelle': 150, 'OS_Kurszeit': 150,
}

# Alpaca-Clients erst bei echtem Datenabruf initialisieren.
# Dadurch können reine Berechnungs-/Regressionstests das Modul ohne API-Secrets importieren.
_alpaca_client = None
_crypto_client = None


def _get_alpaca_client():
    global _alpaca_client
    if _alpaca_client is None:
        _alpaca_client = StockHistoricalDataClient(
            os.getenv('ALPACA_KEY'), os.getenv('ALPACA_SECRET')
        )
    return _alpaca_client


def _get_crypto_client():
    global _crypto_client
    if _crypto_client is None:
        _crypto_client = CryptoHistoricalDataClient(
            os.getenv('ALPACA_KEY'), os.getenv('ALPACA_SECRET')
        )
    return _crypto_client


def sicheres_float(val, ticker="?", feldname="?"):
    """Wie clean_num in analyse.py: robuste Float-Konvertierung, die bei
    einem fehlerhaften/leeren manuellen Eintrag (z.B. beim Nachziehen des
    Stops in Google Sheets) NICHT den kompletten Lauf abstuerzen laesst,
    sondern None zurueckgibt - die aufrufende Stelle ueberspringt die
    betroffene Zeile dann gezielt."""
    try:
        if val is None:
            return None
        # pandas.read_csv liest leere numerische Zellen als NaN. float(nan)
        # liefert jedoch erneut NaN statt None; dadurch wurde ein fehlender
        # Ausstiegskurs bei bereits GESTOPPTen Positionen faelschlich als
        # vorhanden behandelt und die bestehende Fallback-Kette nie ausgefuehrt.
        try:
            if pd.isna(val):
                return None
        except (TypeError, ValueError):
            pass
        if isinstance(val, str) and val.strip() in ("", "nan"):
            return None
        return float(val)
    except (ValueError, TypeError) as e:
        print(f"WARNUNG: {ticker} -> Feld '{feldname}' enthaelt keinen gueltigen Zahlenwert ({val!r}: {e}) - Zeile wird uebersprungen, andere Positionen laufen normal weiter.")
        return None


def ermittle_richtung(row, stop, einstieg):
    """Ermittelt die Positionsrichtung einheitlich fuer alle Tracker-Stufen.

    Explizite Spalte 'Richtung' hat Vorrang. Ist sie leer oder enthaelt
    einen anderen Wert, wird aus der Stop-Seite abgeleitet:
    Stop oberhalb Einstieg = Short, sonst Long.
    """
    richtung = str(row.get('Richtung', '')).strip().lower()
    if richtung == 'short':
        return True
    if richtung == 'long':
        return False
    return stop > einstieg


def get_drive_service():
    """Baut den Drive-Service auf und erneuert den Access-Token aktiv,
    falls abgelaufen (siehe upload_to_drive.py für ausführliche Begründung)."""
    token_str = os.environ.get("GDRIVE_TOKEN")
    if not token_str:
        print("FEHLER: Umgebungsvariable GDRIVE_TOKEN nicht gefunden!")
        raise EnvironmentError("GDRIVE_TOKEN ist nicht gesetzt.")

    try:
        token_data = json.loads(token_str)
    except Exception as e:
        print(f"FEHLER beim Parsen des Tokens: {e}")
        raise

    required_fields = ["refresh_token", "client_id", "client_secret", "token_uri"]
    fehlende_felder = [f for f in required_fields if not token_data.get(f)]
    if fehlende_felder:
        print(f"FEHLER: GDRIVE_TOKEN fehlen folgende Felder: {fehlende_felder}")
        raise EnvironmentError(f"GDRIVE_TOKEN unvollständig: {fehlende_felder} fehlen.")

    creds = Credentials.from_authorized_user_info(token_data)

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            print("Access-Token abgelaufen - versuche Refresh...")
            creds.refresh(Request())
            print("Token-Refresh erfolgreich.")
        else:
            raise EnvironmentError("GDRIVE_TOKEN: Credentials ungültig, kein Refresh möglich.")

    return build('drive', 'v3', credentials=creds), creds


def friere_erste_zwei_zeilen_ein(creds, spreadsheet_id):
    """Fixiert im neu angelegten Google Sheet die obersten zwei Zeilen."""
    try:
        sheets_service = build('sheets', 'v4', credentials=creds)
        spreadsheet = sheets_service.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields='sheets.properties.sheetId,sheets.properties.title'
        ).execute()

        sheets = spreadsheet.get('sheets', [])
        if not sheets:
            raise RuntimeError("Google Sheet enthält kein Tabellenblatt.")

        sheet_id = sheets[0]['properties']['sheetId']
        sheet_title = sheets[0]['properties'].get('title', 'unbekannt')

        # Einheitliche Darstellung der Datums-, Kurs- und Prozentfelder im
        # neu angelegten nativen Google Sheet. Die Performance-Werte werden im
        # DataFrame als Prozentpunkte gespeichert (z.B. -11.87), daher ist das
        # Prozentzeichen hier ein Literal und KEINE Prozent-Skalierung.
        spalten_index = {spalte: i for i, spalte in enumerate(SPALTEN)}
        requests = [{
            'updateSheetProperties': {
                'properties': {
                    'sheetId': sheet_id,
                    'gridProperties': {
                        'frozenRowCount': 2
                    }
                },
                'fields': 'gridProperties.frozenRowCount'
            }
        }]

        # Optische Annäherung an "Offene Positionen+Check": klarer grüner
        # Tabellenkopf, dezente zweite Zeile und ausgeblendete Gitternetzlinien.
        # Die bestehende CSV-Zeilenstruktur (Header in Zeile 1, Anleitung in
        # Zeile 2) bleibt unverändert, damit Tracker/Archiv kompatibel bleiben.
        requests.extend([
            {
                'updateSheetProperties': {
                    'properties': {
                        'sheetId': sheet_id,
                        'gridProperties': {'hideGridlines': True}
                    },
                    'fields': 'gridProperties.hideGridlines'
                }
            },
            {
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id, 'startRowIndex': 0,
                        'endRowIndex': 1, 'startColumnIndex': 0,
                        'endColumnIndex': len(SPALTEN)
                    },
                    'cell': {'userEnteredFormat': {
                        'backgroundColor': {'red': 0.89, 'green': 0.96, 'blue': 0.93},
                        'horizontalAlignment': 'LEFT',
                        'verticalAlignment': 'MIDDLE',
                        'textFormat': {'bold': True, 'foregroundColor': {
                            'red': 0.08, 'green': 0.36, 'blue': 0.22}, 'fontSize': 11}
                    }},
                    'fields': 'userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,textFormat)'
                }
            },
            {
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id, 'startRowIndex': 1,
                        'endRowIndex': 2, 'startColumnIndex': 0,
                        'endColumnIndex': len(SPALTEN)
                    },
                    'cell': {'userEnteredFormat': {
                        'backgroundColor': {'red': 0.89, 'green': 0.95, 'blue': 0.92},
                        'textFormat': {'italic': True, 'foregroundColor': {
                            'red': 0.20, 'green': 0.30, 'blue': 0.25}, 'fontSize': 9},
                        'verticalAlignment': 'MIDDLE'
                    }},
                    'fields': 'userEnteredFormat(backgroundColor,textFormat,verticalAlignment)'
                }
            }
        ])

        for spalte in NUMERISCHE_SPALTEN:
            if spalte not in spalten_index:
                continue
            requests.append({
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id,
                        'startRowIndex': 1,
                        'startColumnIndex': spalten_index[spalte],
                        'endColumnIndex': spalten_index[spalte] + 1
                    },
                    'cell': {
                        'userEnteredFormat': {
                            'numberFormat': {
                                'type': 'NUMBER',
                                'pattern': '0.00" %"' if spalte in ('Performance_Seit_Einstieg%', 'OS_Performance%') else '0.00'
                            }
                        }
                    },
                    'fields': 'userEnteredFormat.numberFormat'
                }
            })

        for spalte in ('Einstiegsdatum', 'Ausstiegsdatum'):
            if spalte not in spalten_index:
                continue
            requests.append({
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id,
                        'startRowIndex': 1,
                        'startColumnIndex': spalten_index[spalte],
                        'endColumnIndex': spalten_index[spalte] + 1
                    },
                    'cell': {
                        'userEnteredFormat': {
                            'numberFormat': {
                                'type': 'DATE',
                                'pattern': 'dd.MM.yyyy'
                            }
                        }
                    },
                    'fields': 'userEnteredFormat.numberFormat'
                }
            })

        # Spaltenbreiten werden bei JEDEM regulären Upload neu gesetzt.
        # Damit bleiben sie auch erhalten, wenn der Tracker den Sheet-Inhalt
        # durch eine neu hochgeladene Google-Sheets-Datei ersetzt.
        for spalte, pixel_breite in SPALTENBREITEN.items():
            requests.append({
                'updateDimensionProperties': {
                    'range': {
                        'sheetId': sheet_id,
                        'dimension': 'COLUMNS',
                        'startIndex': spalten_index[spalte],
                        'endIndex': spalten_index[spalte] + 1
                    },
                    'properties': {'pixelSize': pixel_breite},
                    'fields': 'pixelSize'
                }
            })

        # Lange manuelle Hinweise und Managementtexte sollen lesbar umbrechen.
        for spalte in ('TP_Hinweis', 'Alert_Hinweis', 'TF_Management'):
            requests.append({
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id,
                        'startRowIndex': 1,
                        'startColumnIndex': spalten_index[spalte],
                        'endColumnIndex': spalten_index[spalte] + 1
                    },
                    'cell': {'userEnteredFormat': {'wrapStrategy': 'WRAP'}},
                    'fields': 'userEnteredFormat.wrapStrategy'
                }
            })

        sheets_service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={'requests': requests}
        ).execute()
        print(f"DEBUG: Google Sheet: oberste 2 Zeilen fixiert und Zahlen-/Datumsformate vereinheitlicht (Tab: {sheet_title}, ID: {sheet_id}).")
    except Exception as e:
        print(f"WARNUNG: Oberste 2 Zeilen konnten nicht fixiert werden: {e}")


def finde_datei(service, folder_id):
    """Sucht nach der Positionen-Datei unter dem aktuellen (native Sheet) oder
    dem alten Namen (rohe .csv aus der ersten Version). Gibt (file_id, mime_type)
    zurück, oder (None, None), falls noch keine Datei existiert."""
    query = (
        f"(name='{DRIVE_NAME}' or name='{DRIVE_NAME_ALT}') "
        f"and '{folder_id}' in parents and trashed=false"
    )
    treffer = []
    page_token = None
    while True:
        ergebnis = service.files().list(
            q=query,
            pageSize=1000,
            pageToken=page_token,
            fields="nextPageToken,files(id,name,mimeType)",
        ).execute()
        treffer.extend(ergebnis.get('files', []))
        page_token = ergebnis.get("nextPageToken")
        if not page_token:
            break
    if not treffer:
        return None, None

    native_sheets = [f for f in treffer if f.get('mimeType') == SHEET_MIME]
    if len(native_sheets) > 1:
        ids = [str(f.get('id') or '<ohne ID>') for f in native_sheets]
        raise RuntimeError(
            "Mehrere aktive native Positionsmaster in Google Drive gefunden "
            f"(IDs: {', '.join(ids)}). Auswahl wird fail-closed abgebrochen; "
            "bitte den produktiven Master manuell eindeutig festlegen."
        )

    if len(treffer) == 1:
        return treffer[0]['id'], treffer[0]['mimeType']

    # Der einzige weiterhin erlaubte Mehrfachtreffer ist der dokumentierte
    # Migrationsfall: genau ein natives Sheet plus genau eine alte CSV-Datei.
    legacy_csv = [
        f for f in treffer
        if f.get('name') == DRIVE_NAME_ALT
        and f.get('mimeType') in {"text/csv", "application/csv"}
    ]
    if (
        len(native_sheets) == 1
        and len(treffer) == 2
        and len(legacy_csv) == 1
    ):
        return native_sheets[0]['id'], native_sheets[0]['mimeType']

    ids = [str(f.get('id') or '<ohne ID>') for f in treffer]
    raise RuntimeError(
        "Mehrere aktive Dateien mit produktivem Positionsnamen in Google Drive "
        f"gefunden (IDs: {', '.join(ids)}). Auswahl wird fail-closed abgebrochen."
    )


def _datum_vereinheitlichen(wert):
    """Normalisiert Kalenderdaten deterministisch auf TT.MM.JJJJ.

    Unbekannte Werte und Zeitzonen werden nicht stillschweigend durchgereicht:
    ein fehlerhaftes Positionsdatum muss vor dem Upload sichtbar scheitern.
    """
    parsed = parse_position_date(wert, field="Einstiegs-/Ausstiegsdatum")
    return "" if parsed is None else parsed.strftime("%d.%m.%Y")


def normalisiere_daten(df):
    """Vereinheitlicht Einstiegsdatum/Ausstiegsdatum auf TT.MM.JJJJ, egal wie
    Google Sheets sie exportiert hat - sonst wechselt die Anzeige im Briefing
    je nach Gebietsschema-Einstellung des Sheets (z.B. '15/7' statt einem
    festen, lesbaren Format)."""
    for spalte in ['Einstiegsdatum', 'Ausstiegsdatum']:
        if spalte in df.columns:
            df[spalte] = df[spalte].apply(_datum_vereinheitlichen)
    return df


def normalisiere_zahlen(df):
    """Wandelt Zahlen mit Komma als Dezimaltrennzeichen (z.B. '47,77' aus einem
    deutsch lokalisierten Google Sheet exportiert) ins Punkt-Format um, das
    Python für float()-Umwandlungen braucht. Ohne diese Bereinigung schlägt
    jede float()-Umwandlung fehl, sobald das Sheet auf ein Gebietsschema mit
    Komma-Dezimaltrennzeichen eingestellt ist - unabhängig davon, ob die
    Zahlen manuell eingetragen oder vom Skript selbst geschrieben wurden."""
    for spalte in NUMERISCHE_SPALTEN:
        if spalte in df.columns:
            df[spalte] = df[spalte].apply(
                lambda v: str(v).replace(',', '.') if isinstance(v, str) and v.strip() != "" else v
            )
    return df


def _twelvedata_api_key():
    """Liest den repository-eigenen Twelve-Data-Key, ohne ihn auszugeben."""
    return str(os.getenv("TWELVEDATA_API_KEY", "")).strip()


def _twelvedata_json(endpoint, params, max_attempts=4):
    """Twelve-Data-GET mit Retry für Rate-Limits und temporäre Serverfehler."""
    api_key = _twelvedata_api_key()
    if not api_key:
        raise RuntimeError("TWELVEDATA_API_KEY fehlt in den Repository-Secrets.")
    request_params = dict(params)
    request_params["apikey"] = api_key

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(
                f"{TWELVEDATA_BASE_URL}/{endpoint.lstrip('/')}",
                params=request_params,
                timeout=60,
                headers={"User-Agent": "Sektor-Analyse/1.0"},
            )
        except requests.RequestException:
            if attempt < max_attempts:
                time.sleep(10 * (2 ** (attempt - 1)))
                continue
            raise

        if response.status_code == 429:
            time.sleep(65)
            continue
        if response.status_code in (500, 502, 503, 504, 522) and attempt < max_attempts:
            time.sleep(10 * (2 ** (attempt - 1)))
            continue

        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Twelve Data lieferte kein JSON-Objekt.")
        expected_field = "price" if endpoint.strip("/") == "price" else "values"
        if payload.get("status") == "error" or expected_field not in payload:
            message = str(payload.get("message") or payload.get("status") or "unbekannter API-Fehler")
            raise RuntimeError(f"Twelve Data API-Fehler: {message}")
        # Wie im Gold-Mini-Projekt: erfolgreiche Calls takten, damit mehrere
        # Abrufe desselben API-Accounts nicht unmittelbar ins Minutenlimit laufen.
        time.sleep(8)
        return payload

    raise RuntimeError(f"Twelve Data: Rate-Limit/Serverfehler nach {max_attempts} Versuchen ({endpoint}).")


def _hole_gold_spot_kurs():
    """Liefert den aktuellen XAU/USD-Spotpreis; kein Futures-Fallback."""
    payload = _twelvedata_json("price", {"symbol": GOLD_SPOT_TICKER})
    value = pd.to_numeric(payload.get("price"), errors="coerce")
    if pd.isna(value) or not np.isfinite(float(value)) or float(value) <= 0:
        raise RuntimeError("Twelve Data lieferte keinen gültigen XAU/USD-Spotpreis.")
    return float(value)


def _hole_gold_spot_tageshistorie(tage=45):
    """Liefert abgeschlossene XAU/USD-Tagesbars im Schema des Trendfolge-Moduls."""
    outputsize = min(5000, max(60, int(tage) + 20))
    payload = _twelvedata_json(
        "time_series",
        {
            "symbol": GOLD_SPOT_TICKER,
            "interval": "1day",
            "outputsize": outputsize,
            "order": "ASC",
        },
    )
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
    # Gleiche Wochenendbereinigung wie im Gold-Mini-Daily-Projekt: Twelve Data
    # kann am Wochenende Tageszeilen mit unplausibel breiten Ranges liefern.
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
    return hist.reset_index(drop=True)


def vervollstaendige_stammdaten(df):
    """Füllt fehlende Stammdaten (Markt, Waehrung, ggf. Name, ggf. Sektor) für
    ALLE echten Positionszeilen nach - auch für bereits aktive (Status Offen/
    Gestoppt). Hintergrund: ergaenze_neue_zeilen greift nur bei leerem Status
    (Neuanlage); korrigiert der Nutzer nachträglich einen Ticker und leert
    dabei die Markt-/Waehrung-Felder, blieben diese sonst dauerhaft leer und
    das Briefing zeigt 'Markt: nan' bzw. das falsche Währungssymbol ($ statt €).
    Ableitung wie bei der Neuanlage: Punkt-Suffix = EU/EUR (.L = GBP),
    suffixlos = US/USD. Name/Sektor nur nachschlagen, wenn komplett leer.

    Sektor (NEU, 28.07.2026, Nutzerwunsch): per yfinance-Branchenfeld
    (info['sector']) automatisch befüllt statt dauerhaft 'N/A' in der
    Auswertung zu zeigen - bewusst NICHT die kuratierte deutsche Sektor-
    Taxonomie aus analyse.py (sektoren_map/sektoren_aktien/dax_aktien)
    wiederverwendet: ein Import von analyse.py würde dessen kompletten
    Modul-Code ausführen (inkl. Groq-Client-Initialisierung), aber weder
    main.yml's "Offene Positionen aktualisieren"-Schritt noch stop_check.yml
    übergeben GROQ_API_KEY an dieses Skript - das hätte den bestehenden,
    schlanken Lauf unnötig kompliziert/riskant gemacht. yfinance liefert
    stattdessen einen englischen GICS-Sektornamen (z. B. 'Real Estate',
    'Technology') - nicht identisch mit der deutschen Taxonomie der
    Setups-Positionen, aber automatisch und ohne Zusatz-Abhängigkeit best
    effort besser als das bisherige durchgängige 'N/A'. Bei ETFs (kein
    'sector'-Feld, z. B. NRJ.PA) bleibt das Feld leer -> weiterhin 'N/A'
    im Briefing, kein Fehler."""
    for idx, row in df.iterrows():
        ticker = str(row['Ticker']).strip()
        if not ticker or ticker.lower() == 'nan' or ticker.upper() == ANLEITUNG_TICKER:
            continue

        ticker_upper = ticker.upper()
        if _ist_gold_spot_ticker(ticker_upper):
            ticker = GOLD_SPOT_TICKER
            ticker_upper = GOLD_SPOT_TICKER
            df.at[idx, 'Ticker'] = GOLD_SPOT_TICKER
        markt_leer = str(row['Markt']).strip() in ("", "nan")
        waehrung_leer = str(row['Waehrung']).strip() in ("", "nan")
        name_roh = str(row['Name']).strip()
        name_leer = name_roh in ("", "nan")
        # Ein unveränderter Ticker in der Namensspalte ist kein aufgelöster
        # Unternehmensname, sondern ein Platzhalter aus einem früheren Fallback.
        name_ist_ticker = bool(name_roh) and name_roh.upper() == ticker_upper
        name_aufloesen = name_leer or name_ist_ticker
        sektor_leer = str(row.get('Sektor', '')).strip() in ("", "nan")

        if ticker_upper == GOLD_FUTURES_TICKER:
            # GC=F bleibt eindeutig ein Gold-Future.
            df.at[idx, 'Markt'] = 'FUTURES'
            df.at[idx, 'Waehrung'] = 'USD'
            df.at[idx, 'Name'] = 'Gold Future'
            df.at[idx, 'Produkt_Typ'] = 'Gold Future'
        elif _ist_gold_spot_ticker(ticker_upper):
            # XAU/USD ist Spotpreis, ausdrücklich kein Futures-Ersatz.
            df.at[idx, 'Markt'] = 'SPOT'
            df.at[idx, 'Waehrung'] = 'USD'
            df.at[idx, 'Name'] = 'Gold Spot'
            df.at[idx, 'Sektor'] = 'Edelmetalle / Gold (Spot)'
            df.at[idx, 'Produkt_Typ'] = 'Gold Spot'
        else:
            if markt_leer:
                df.at[idx, 'Markt'] = 'EU' if '.' in ticker_upper else 'US'
            if waehrung_leer:
                if '.' in ticker_upper:
                    df.at[idx, 'Waehrung'] = 'GBP' if ticker_upper.endswith('.L') else 'EUR'
                else:
                    df.at[idx, 'Waehrung'] = 'USD'
        bekannter_name = _bekannter_ticker_name(ticker_upper)
        if name_aufloesen and bekannter_name:
            df.at[idx, 'Name'] = bekannter_name

        if ((name_aufloesen and not bekannter_name) or sektor_leer) and ticker_upper != GOLD_FUTURES_TICKER and not _ist_gold_spot_ticker(ticker_upper):
            try:
                info = yf.Ticker(ticker).info
            except Exception:
                info = {}
            if name_aufloesen and not bekannter_name:
                df.at[idx, 'Name'] = info.get('longName') or ticker
            if sektor_leer:
                sektor = info.get('sector')
                if sektor:
                    df.at[idx, 'Sektor'] = sektor
                elif str(info.get('quoteType', '')).strip().upper() == 'ETF':
                    # ETFs haben kein 'sector'-Feld (kein Einzelunternehmen) -
                    # NEU (28.07.2026, Nutzerwunsch): statt weiterhin leer zu
                    # bleiben (-> 'N/A' im Briefing) wenigstens 'ETF' als
                    # Kennzeichnung eintragen, klar erkennbar als Fonds statt
                    # als "keine Daten verfügbar" misszuverstehen.
                    df.at[idx, 'Sektor'] = 'ETF'

    return df


def ergaenze_neue_zeilen(df):
    """Vervollständigt Zeilen, bei denen nur Ticker, Einstieg und Stop manuell
    eingetragen wurden (Status-Feld noch leer). Automatisch abgeleitet:
    - Markt: aus dem Ticker-Suffix (.DE -> DAX, sonst US)
    - Waehrung: aus dem Markt (US -> USD, DAX -> EUR)
    - Name: per yfinance-Firmennamen-Abruf (best effort, Fallback: Ticker)
    - Einstiegsdatum: heutiges Datum
    - Status: 'Offen'
    - TP1/TP2 (NUR falls leer): grobe 2:1/3:1-Chance-Risiko-Schätzung aus
      Einstieg/Stop - KEINE echte technische Zielberechnung wie im Scanner
      (dort EMA/Fib/Realitäts-Deckel-basiert), nur ein Platzhalter, damit das
      Briefing nicht leer bleibt. Bei Bedarf manuell überschreiben.
    Sektor wird bewusst NICHT automatisch ermittelt (keine zuverlässige
    Zuordnung ohne Duplizierung der kompletten Sektor-Listen aus analyse.py).
    Die Anleitungszeile (Ticker == ANLEITUNG_TICKER) wird dabei ignoriert."""
    heute = datetime.datetime.now().strftime("%d.%m.%Y")
    alert_events = []

    # Pandas 3 infers the dedicated StringDtype for columns containing only
    # strings (for example empty TP cells from Google Sheets). TP1/TP2 later
    # receive calculated floats, which StringArray rejects. These are mixed
    # numeric/empty cells by contract, so use object storage before mutation.
    for numeric_target in ("TP1", "TP2"):
        if (
            numeric_target in df.columns
            and pd.api.types.is_string_dtype(df[numeric_target].dtype)
        ):
            df[numeric_target] = df[numeric_target].astype(object)

    for idx, row in df.iterrows():
        ticker = str(row['Ticker']).strip()
        if not ticker or ticker.lower() == 'nan' or ticker.upper() == ANLEITUNG_TICKER:
            continue

        status_leer = str(row['Status']).strip() == "" or str(row['Status']).strip().lower() == "nan"
        if not status_leer:
            continue  # Zeile schon aktiviert (offen/gestoppt) oder manuell gepflegt - nicht anfassen

        einstieg_vorhanden = not pd.isna(row['Einstieg']) and str(row['Einstieg']).strip() not in ("", "nan")
        stop_vorhanden = not pd.isna(row['Stop']) and str(row['Stop']).strip() not in ("", "nan")
        if not (einstieg_vorhanden and stop_vorhanden):
            continue  # Noch nicht genug für eine neue Position (Einstieg/Stop fehlen)

        print(f"DEBUG: Neue Zeile erkannt für {ticker} - ergänze automatisch ableitbare Felder...")

        # Markt-Erkennung über das Ticker-Suffix: Jeder Ticker MIT Punkt-Suffix
        # (.DE Xetra, .PA Paris, .AS Amsterdam, .MI Mailand, .L London, ...)
        # ist ein europäischer Titel und läuft über yfinance. Nur suffixlose
        # Ticker gelten als US-Titel (Alpaca). Die Waehrung wird grob aus dem
        # Suffix abgeleitet (.L = GBP-Sonderfall, sonst EUR fuer EU-Boersen).
        ticker_upper = ticker.upper()
        if _ist_gold_spot_ticker(ticker_upper):
            ticker = GOLD_SPOT_TICKER
            ticker_upper = GOLD_SPOT_TICKER
            df.at[idx, 'Ticker'] = GOLD_SPOT_TICKER

        if ticker_upper == GOLD_FUTURES_TICKER:
            markt = 'FUTURES'
            waehrung = 'USD'
            name = 'Gold Future'
            if str(row.get('Produkt_Typ', '')).strip() in ("", "nan"):
                df.at[idx, 'Produkt_Typ'] = 'Gold Future'
        elif _ist_gold_spot_ticker(ticker_upper):
            markt = 'SPOT'
            waehrung = 'USD'
            name = 'Gold Spot'
            df.at[idx, 'Sektor'] = 'Edelmetalle / Gold (Spot)'
            df.at[idx, 'Produkt_Typ'] = 'Gold Spot'
        else:
            if '.' in ticker_upper:
                markt = 'EU'
                waehrung = 'GBP' if ticker_upper.endswith('.L') else 'EUR'
            else:
                markt = 'US'
                waehrung = 'USD'

            bekannter_name = _bekannter_ticker_name(ticker_upper)
            if bekannter_name:
                # Ein gepflegter Alias ist bereits die autoritative Stammdatenquelle;
                # dafür ist kein zusätzlicher Yahoo-Aufruf erforderlich.
                name = bekannter_name
            else:
                try:
                    info = yf.Ticker(ticker).info
                    name = info.get('longName') or ticker
                except Exception as e:
                    print(f"DEBUG: Firmenname für {ticker} konnte nicht ermittelt werden ({e}) - nutze Ticker als Name.")
                    name = ticker

        einstieg = sicheres_float(row['Einstieg'], ticker, 'Einstieg')
        stop = sicheres_float(row['Stop'], ticker, 'Stop')
        if einstieg is None or stop is None:
            print(f"DEBUG: {ticker} -> Einstieg/Stop nicht als Zahl lesbar - Zeile wird uebersprungen, bis der Wert korrigiert ist.")
            continue

        # Richtung (NEU, 21.07.2026): explizite Eintragung in der Spalte
        # 'Richtung' hat Vorrang. Ist sie leer, wird automatisch erkannt -
        # Stop UEBER dem Einstieg kann nur eine Short-Position sein (bei
        # Long liegt der Stop immer darunter). So muss nicht extra "Short"
        # eingetragen werden, es reicht, Stop oberhalb von Einstieg zu setzen.
        richtung_manuell = str(row.get('Richtung', '')).strip().lower()
        if richtung_manuell == 'short':
            ist_short = True
        elif richtung_manuell == 'long':
            ist_short = False
        else:
            ist_short = stop > einstieg
        df.at[idx, 'Richtung'] = 'Short' if ist_short else 'Long'

        # Risiko und TP1/TP2-Schaetzung GESPIEGELT bei Short (Ziele
        # UNTERHALB statt oberhalb des Einstiegs)
        risiko = (stop - einstieg) if ist_short else (einstieg - stop)

        tp1_leer = pd.isna(row['TP1']) or str(row['TP1']).strip() in ("", "nan")
        tp2_leer = pd.isna(row['TP2']) or str(row['TP2']).strip() in ("", "nan")
        if risiko > 0:
            if ist_short:
                if tp1_leer:
                    df.at[idx, 'TP1'] = round(einstieg - 2 * risiko, 2)
                if tp2_leer and not _ist_trendfolge_position(row):
                    df.at[idx, 'TP2'] = round(einstieg - 3 * risiko, 2)
            else:
                if tp1_leer:
                    df.at[idx, 'TP1'] = round(einstieg + 2 * risiko, 2)
                if tp2_leer and not _ist_trendfolge_position(row):
                    df.at[idx, 'TP2'] = round(einstieg + 3 * risiko, 2)
        elif tp1_leer or tp2_leer:
            richtung_label = "Short" if ist_short else "Long"
            print(f"DEBUG: {ticker} ({richtung_label}) -> Stop liegt nicht auf der erwarteten Seite des Einstiegs, TP1/TP2 können nicht geschätzt werden.")

        df.at[idx, 'Markt'] = markt
        df.at[idx, 'Waehrung'] = waehrung
        df.at[idx, 'Name'] = name
        if pd.isna(row['Einstiegsdatum']) or str(row['Einstiegsdatum']).strip() in ("", "nan"):
            df.at[idx, 'Einstiegsdatum'] = heute
        df.at[idx, 'Status'] = 'Offen'

    return df


def stelle_anleitung_sicher(df):
    """Stellt sicher, dass die Hinweiszeile (Ticker == ANLEITUNG_TICKER) an
    erster Stelle steht - unabhängig davon, ob die Datei ganz neu angelegt
    wurde oder schon vor Einführung dieser Funktion existierte. Läuft bei
    JEDEM Aufruf, nicht nur bei der Erstanlage, damit bestehende Dateien
    (wie die aus früheren Versionen) die Anleitung nachträglich bekommen."""
    # Defensiv: fehlende Spalten (z.B. neue Optionsschein-Felder bei einer
    # Datei mit altem Schema) hier zentral nachrüsten, bevor irgendein
    # Spaltenzugriff stattfindet
    for spalte in SPALTEN:
        if spalte not in df.columns:
            df[spalte] = ""
    df = df[SPALTEN]

    # Typ-Absicherung in BEIDE Richtungen (neuere Pandas-Versionen verweigern
    # dtype-fremde Zuweisungen hart statt still zu konvertieren):
    # 1. Nicht-Zahlen-Spalten -> object, NaN -> "" (String-Zuweisungen wie
    #    Datum '15.07.2026' in leere float64-NaN-Spalten crashen sonst)
    # 2. Zahlen-Spalten -> explizit numerisch (der Sheets-Export liefert alles
    #    als Text; eine spätere float-Zuweisung wie Aktueller_Kurs = 53.77 in
    #    eine str-typisierte Spalte crasht sonst genauso). errors='coerce'
    #    macht Leerstrings/Unlesbares zu NaN - beim CSV-Schreiben wieder leer.
    for spalte in df.columns:
        if spalte not in NUMERISCHE_SPALTEN:
            df[spalte] = df[spalte].astype(object)
            df[spalte] = df[spalte].where(pd.notna(df[spalte]), "")
        else:
            df[spalte] = pd.to_numeric(df[spalte], errors='coerce')

    # Aktuelle Anleitungstexte - werden bei JEDEM Lauf in die ANLEITUNG-Zeile
    # geschrieben (nicht nur bei Erstanlage), damit Text-Verbesserungen auch
    # in bestehenden Dateien ankommen. Verteilt auf drei Felder, damit die
    # Spalten im Sheet nicht zu breit werden:
    anleitung_name = (
        "NEUE POSITION - Pflichtfelder: 1. Ticker  2. Einstieg  3. Stop. "
        "EMPFOHLEN zusaetzlich auszufuellen: TP1 und TP2 aus der echten technischen "
        "Zielberechnung (z.B. direkt aus Setups.csv/Short_Setups.csv/Briefing.txt kopieren) "
        "- werden nie automatisch ueberschrieben, sobald sie einmal eingetragen sind. Bleiben "
        "TP1/TP2 leer, greift ersatzweise eine grobe automatische 2:1/3:1-Chance/Risiko-Schaetzung "
        "(kein echtes Kursziel, nur ein Platzhalter). Alle UEBRIGEN Felder LEER lassen, besonders "
        "Status! Leerer Status = Signal fuer die Automatik, die dann Name, Markt, Waehrung, "
        "Einstiegsdatum und Status=Offen selbst ergaenzt. "
        "TICKER-FORMAT: US-Aktien ohne Zusatz (z.B. NVDA, OXY) - europaeische Aktien IMMER "
        "mit Boersen-Suffix: .DE Xetra (RWE.DE), .PA Paris (AI.PA), .F Frankfurt (5LA1.F), "
        ".AS Amsterdam, .MI Mailand. Ohne Suffix wird der Ticker als US-Wert interpretiert. GOLD FUTURE: fuer eine Gold-Future-Position Ticker 'GC=F' verwenden; Produkt_Typ='Gold Future' wird automatisch gesetzt und der Kurs via yfinance aktualisiert. "
        "Sektor: optional, rein informativ. Ideen_Quelle: optional (Trendfolge/Trendwende/"
        "Short/Langfrist/Edelmetalle/Manuell) - leer wird als Manuell gewertet; wird nie "
        "automatisch ueberschrieben."
    )
    anleitung_sektor = (
        "OPTIONSSCHEIN (zusaetzlich zu Ticker/Einstieg/Stop): Produkt_Typ = 'Optionsschein', "
        "OS_WKN und OS_Einstiegskurs (dein Kaufkurs des SCHEINS) ausfuellen. WICHTIG: "
        "Ticker/Einstieg/Stop/TP beziehen sich IMMER auf den BASISWERT (die Aktie), NIE auf "
        "WKN oder Kurs des Scheins selbst! Der aktuelle Optionsschein-Kurs wird automatisch "
        "ueber die Boerse Stuttgart anhand der OS_WKN abgerufen. OS_Performance% wird nur aus "
        "OS_Einstiegskurs und dem echten OS_Aktueller_Kurs berechnet. OS_Quelle lautet bei "
        "erfolgreichem Abruf 'Boerse Stuttgart'; bei nicht verfuegbarem Kurs 'nicht_verfuegbar'. "
        "OS_Kurszeit enthaelt die Kurszeit der Quelle. MANUELLE PFLEGE: Wenn kein "
        "Stuttgart-Kurs verfuegbar ist, darfst du OS_Aktueller_Kurs selbst mit einem "
        "tatsaechlich beobachteten Optionsschein-Kurs befuellen, OS_Quelle exakt auf "
        "'Manuell' setzen und OS_Kurszeit mit Datum/Uhrzeit des beobachteten Kurses "
        "eintragen (Format TT.MM.JJJJ / HH:MM:SS). Der manuelle Kurs bleibt erhalten; "
        "er wird nur bei gueltigem, hoechstens 48 Stunden altem Zeitstempel verwendet. "
        "Keine Underlying- oder Hebel-Schaetzung verwenden."
    )
    anleitung_markt = (
        "AUTOMATISCH BEFUELLT (nicht anfassen): Aktueller_Kurs, Performance_Seit_Einstieg%. "
        "Bei Optionsscheinen werden OS_Aktueller_Kurs, OS_Performance%, OS_Quelle und "
        "OS_Kurszeit automatisch befuellt, ausser OS_Quelle steht bewusst auf 'Manuell' "
        "(siehe Optionsschein-Anleitung). Bei Stop-Beruehrung: Status -> 'Gestoppt' + Ausstiegsdatum/"
        "-kurs automatisch. POSITION SELBST VERKAUFT (vor TP1 oder Stop): Status auf "
        "'Verkauft' setzen und Ausstiegsdatum + Ausstiegskurs von Hand eintragen - dann "
        "erscheint sie dauerhaft im Abschnitt 'Geschlossene Positionen' mit dem "
        "Vermerk 'manuell verkauft' und wird nicht mehr gegen den Stop geprueft. "
        "-kurs automatisch. STUFENREGEL (28.07.2026): nach TP1 wird der Stop EINMALIG auf "
        "Breakeven (Einstiegskurs) nachgezogen, nach TP2 EINMALIG auf TP1 - jeweils nur bei "
        "Stop > 0, nie verschlechternd; manuelles Absenken danach wird respektiert. "
        "Position entfernen = Zeile loeschen. Wieder aktivieren = Status auf "
        "'Offen', Ausstiegsdatum/-kurs leeren. Diese ANLEITUNG-Zeile bitte stehen lassen."
    )

    maske = df['Ticker'].astype(str).str.strip().str.upper() == ANLEITUNG_TICKER
    vorhanden = bool(maske.any()) if not df.empty else False

    if vorhanden:
        # Texte auf den neuesten Stand bringen (idempotent)
        df.loc[maske, 'Name'] = anleitung_name
        df.loc[maske, 'Sektor'] = anleitung_sektor
        df.loc[maske, 'Markt'] = anleitung_markt
        return df

    print("DEBUG: Anleitungszeile fehlt - wird ergänzt.")
    anleitung = {spalte: "" for spalte in SPALTEN}
    anleitung['Ticker'] = ANLEITUNG_TICKER
    anleitung['Name'] = anleitung_name
    anleitung['Sektor'] = anleitung_sektor
    anleitung['Markt'] = anleitung_markt
    return pd.concat([pd.DataFrame([anleitung]), df], ignore_index=True)[SPALTEN]



def validate_position_source_schema(df):
    """Fail closed for incomplete open positions while retaining closed history."""
    normalized_columns = [str(column).strip() for column in df.columns]
    folded_columns = [column.casefold() for column in normalized_columns]
    if any(not column for column in normalized_columns):
        raise ValueError("Positionsquelle enthält einen leeren Spaltennamen.")
    if len(folded_columns) != len(set(folded_columns)):
        raise ValueError("Positionsquelle enthält doppelte Spaltennamen.")
    df.columns = normalized_columns
    required = {"Ticker", "Status"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(
            "Positionsquelle unvollstaendig; essentielle Spalten fehlen: "
            + ", ".join(missing)
        )
    if df.empty:
        raise ValueError("Positionsquelle enthält keine Datenzeilen.")

    tickers = df["Ticker"].fillna("").astype(str).str.strip()
    instruction_rows = tickers.str.upper().eq("ANLEITUNG")
    missing_tokens = {
        "", "nan", "none", "null", "na", "n/a", "nicht verfügbar",
        "nicht verfuegbar", "-", "—", "tbd", "tba", "unbekannt", "fehlt", "unklar",
    }
    for column in ("Ticker", "Status"):
        values = df[column]
        absent = values.isna() | values.astype(str).str.strip().str.casefold().isin(missing_tokens)
        absent &= ~instruction_rows
        if absent.any():
            rows = ", ".join(str(index + 2) for index in df.index[absent])
            raise ValueError(
                f"Positionsquelle mit fehlenden Pflichtwerten in {column} "
                f"(CSV-Zeilen: {rows})"
            )

    open_rows = df["Status"].fillna("").astype(str).str.strip().str.casefold().eq("offen")
    open_rows &= ~instruction_rows
    if open_rows.any():
        required_open_columns = {"Ticker", "Name", "Status", "Einstiegsdatum", "Einstieg", "Stop"}
        missing_open_columns = sorted(required_open_columns - set(df.columns))
        if missing_open_columns:
            raise ValueError(
                "Positionsquelle unvollständig für offene Positionen; Pflichtspalten fehlen: "
                + ", ".join(missing_open_columns)
            )
    if open_rows.any():
        required_open_values = ("Ticker", "Name", "Einstiegsdatum", "Einstieg", "Stop")
        for column in required_open_values:
            values = df.loc[open_rows, column]
            absent = values.isna() | values.astype(str).str.strip().str.casefold().isin(missing_tokens)
            if absent.any():
                rows = ", ".join(str(index + 2) for index in values.index[absent])
                raise ValueError(
                    f"Offene Position ohne Pflichtwert in {column} (CSV-Zeilen: {rows})"
                )

    for row_index in df.index[open_rows]:
        ticker = df.at[row_index, "Ticker"]
        raw_date = df.at[row_index, "Einstiegsdatum"]
        try:
            parsed_date = parse_position_date(
                raw_date, field=f"Positionsquelle Zeile {row_index + 2}: Einstiegsdatum"
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if parsed_date is None:
            raise ValueError(
                f"Offene Position ohne gültiges Einstiegsdatum (CSV-Zeile {row_index + 2})"
            )
        for column in ("Einstieg", "Stop"):
            raw_value = df.at[row_index, column]
            reject_excel_date_serial_price(
                raw_value, field=f"Positionsquelle Zeile {row_index + 2}: {column}",
                ticker=ticker,
            )
            # Validate with the same conversion used by the downstream
            # position-management code. A value accepted here must not later
            # turn into None and silently skip the open position.
            numeric = sicheres_float(raw_value, ticker, column)
            if numeric is None or not np.isfinite(numeric) or numeric <= 0:
                raise ValueError(
                    f"Offene Position mit ungültigem numerischem Pflichtwert "
                    f"in {column} (CSV-Zeile {row_index + 2}): {raw_value!r}"
                )

    return df


def lade_positionen_herunter(service, file_id, mime_type):
    """Lädt die bestehende Positionen-Datei aus Drive herunter und gibt sie als
    DataFrame zurück. Bei einer nativen Google-Sheets-Datei wird der Inhalt per
    Export als CSV abgerufen (get_media funktioniert bei nativen Google-Typen
    nicht); bei einer rohen .csv (Übergangsfall von der ersten Version) wird
    stattdessen direkt heruntergeladen. Eine leere Struktur wird nur angelegt,
    wenn noch keine Datei existiert (erster Lauf). Eine vorhandene, aber leere,
    beschädigte oder nicht lesbare Quelle bricht fail-closed ab, damit ein
    vorhandener Positionsbestand nicht durch einen leeren Upload ersetzt wird."""
    if file_id is None:
        print(f"DEBUG: {DRIVE_NAME} existiert noch nicht in Drive - starte mit leerer Liste.")
        return pd.DataFrame(columns=SPALTEN)

    try:
        if mime_type == SHEET_MIME:
            request = service.files().export(fileId=file_id, mimeType='text/csv')
        else:
            request = service.files().get_media(fileId=file_id)

        buffer = io.BytesIO()
        downloader = MediaIoBaseDownload(buffer, request)
        fertig = False
        while not fertig:
            _, fertig = downloader.next_chunk()
        buffer.seek(0)

        # Native Sheets-Exporte sind komma-getrennt, die alte rohe CSV war
        # semikolon-getrennt - beides abfangen
        inhalt = buffer.getvalue().decode('utf-8-sig')
        sep = ';' if inhalt.count(';') > inhalt.count(',') else ','
        raw_header = next(csv.reader(io.StringIO(inhalt), delimiter=sep), [])
        normalized_header = [str(column).strip() for column in raw_header]
        folded_header = [column.casefold() for column in normalized_header]
        if not normalized_header or any(not column for column in normalized_header):
            raise ValueError("Positionsquelle enthält einen leeren oder fehlenden Header.")
        if len(folded_header) != len(set(folded_header)):
            raise ValueError("Positionsquelle enthält doppelte Spaltennamen.")
        df = pd.read_csv(io.StringIO(inhalt), sep=sep)
        normalized_columns = [str(column).strip() for column in df.columns]
        if len(normalized_columns) != len(set(normalized_columns)):
            raise ValueError("Positionsquelle enthält doppelte Spaltennamen.")
        df.columns = normalized_columns
        # Google-Sheets-CSV kann deutsche Dezimalkommas als Text exportieren.
        # Vor der Pflichtwert-Validierung normalisieren, damit z.B. "26,14"
        # als gueltiger Kurs erkannt wird und nicht erst spaeter im Hauptlauf.
        df = normalisiere_zahlen(df)
        validate_position_source_schema(df)

        for spalte in SPALTEN:
            if spalte not in df.columns:
                df[spalte] = ""
        return df[SPALTEN]
    except Exception as e:
        raise RuntimeError(
            f"Positionsquelle {DRIVE_NAME} konnte nicht sicher gelesen werden; "
            "bestehender Bestand wird nicht durch eine leere Datei ersetzt."
        ) from e


def hole_aktuellen_kurs(ticker, markt):
    """Holt den letzten verfügbaren Schlusskurs - via Alpaca für US-Werte
    (suffixlose Ticker), via yfinance für europäische Titel und Gold Future
    (GC=F), sowie Twelve Data für Gold Spot (XAU/USD), inkl. NaN-Bereinigung."""
    try:
        ticker_upper = str(ticker).strip().upper()
        if _ist_gold_spot_ticker(ticker_upper):
            return _hole_gold_spot_kurs()
        if ticker_upper in {"BTC-USD", "ETH-USD"}:
            crypto_ticker = str(ticker).upper().replace("-", "/")
            start_date = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=10)
            request = CryptoBarsRequest(
                symbol_or_symbols=[crypto_ticker],
                start=start_date,
                timeframe=TimeFrame.Day
            )
            bars = _get_crypto_client().get_crypto_bars(request)
            hist = bars.df
            if hist.empty:
                return None
            hist = hist.reset_index()
            if 'symbol' in hist.columns:
                hist = hist.drop(columns=['symbol'])
            if 'close' in hist.columns:
                hist = hist.rename(columns={'close': 'Close', 'high': 'High', 'low': 'Low', 'open': 'Open', 'volume': 'Volume'})
            if "timestamp" in hist.columns:
                hist.index = pd.to_datetime(hist["timestamp"], utc=True).dt.tz_localize(None).dt.normalize()
                hist = hist.drop(columns=["timestamp"])
            from ohlcv_quality_gate import apply_ohlcv_quality_gate
            hist, quality = apply_ohlcv_quality_gate(
                hist, ticker, window_sessions=10,
                preserve_expected_sessions=True, full_history=True,
            )
            if quality.quality_status == "INCOMPLETE" or hist.empty:
                return None
            return float(hist['Close'].iloc[-1])
        if str(ticker).upper() == GOLD_FUTURES_TICKER:
            # 30 Kalendertage liefern genügend Abdeckung für das unveränderte
            # 10-Handelssitzungen-Quality-Gate (Wochenenden/Feiertage inklusive).
            yahoo_start = datetime.datetime.now() - datetime.timedelta(days=30)
            hist = yf.Ticker(ticker).history(start=yahoo_start, interval="1d")
            if hist.empty:
                return None
            from ohlcv_quality_gate import apply_ohlcv_quality_gate
            hist, quality = apply_ohlcv_quality_gate(
                hist, ticker, window_sessions=10,
                preserve_expected_sessions=True, full_history=True,
            )
            if quality.quality_status == "INCOMPLETE" or hist.empty:
                return None
            return float(hist['Close'].iloc[-1])
        if markt == 'US' and '.' not in str(ticker):
            # Historische Alpaca-Bars werden auf die aktuelle Aktien-Stueckelung
            # split-adjustiert. Manuell gespeicherte Einstieg-/Stop-/TP-Werte in
            # Offene_Positionen.csv werden hier NICHT automatisch umgeschrieben;
            # Positionen, die einen Split ueberspannen, muessen mechanisch auf die
            # neue Stueckelungsbasis umgestellt werden (siehe README).
            # 30 Kalendertage liefern auch über Wochenenden und US-Feiertage
            # genügend Provider-Historie. Das Quality Gate bewertet weiterhin
            # ausschließlich die unveränderten letzten 10 Handelssitzungen.
            start_date = datetime.datetime.now() - datetime.timedelta(days=30)
            request = StockBarsRequest(
                symbol_or_symbols=[ticker], start=start_date,
                timeframe=TimeFrame.Day, adjustment=Adjustment.SPLIT
            )
            bars = _get_alpaca_client().get_stock_bars(request)
            hist = bars.df
            if hist.empty:
                print(
                    f"ALPACA_PROVIDER_EMPTY: ticker={ticker} "
                    "window_calendar_days=30; Quality Gate nicht ausführbar."
                )
                return None
            hist = hist.reset_index(level=0, drop=True)
            if 'close' in hist.columns:
                hist = hist.rename(columns={'close': 'Close', 'high': 'High', 'low': 'Low',
                                            'open': 'Open', 'volume': 'Volume'})
            from ohlcv_quality_gate import apply_ohlcv_quality_gate
            hist, quality = apply_ohlcv_quality_gate(
                hist, ticker, window_sessions=10,
                preserve_expected_sessions=True, full_history=True,
            )
            if quality.quality_status == "INCOMPLETE":
                print(
                    f"ALPACA_QUALITY_GATE_REJECTED: ticker={ticker} "
                    f"status={quality.quality_status} "
                    f"reason_codes={','.join(quality.reason_codes) or 'NONE'} "
                    f"expected_bars={quality.expected_bars} "
                    f"valid_bars={quality.valid_bars} "
                    f"excluded_bars={quality.excluded_bars} "
                    f"valid_ratio={quality.valid_ratio:.4f} "
                    f"latest_bar_valid={quality.latest_bar_valid} "
                    f"last_3_bars_valid={quality.last_3_bars_valid} "
                    f"rule_version={quality.rule_version}"
                )
                return None
            if hist.empty:
                print(
                    f"ALPACA_QUALITY_GATE_EMPTY_OUTPUT: ticker={ticker} "
                    f"status={quality.quality_status}; kein verwendbarer Kurs."
                )
                return None
            return float(hist['Close'].iloc[-1])
        else:  # Europäische Börsen (jedes Punkt-Suffix) via yfinance
            # 30 Kalendertage liefern genügend Abdeckung für das unveränderte
            # 10-Handelssitzungen-Quality-Gate (Wochenenden/Feiertage inklusive).
            yahoo_start = datetime.datetime.now() - datetime.timedelta(days=30)
            hist = yf.Ticker(ticker).history(start=yahoo_start, interval="1d")
            if hist.empty:
                return None
            from ohlcv_quality_gate import apply_ohlcv_quality_gate
            hist, quality = apply_ohlcv_quality_gate(
                hist, ticker, window_sessions=10,
                preserve_expected_sessions=True, full_history=True,
            )
            if quality.quality_status == "INCOMPLETE" or hist.empty:
                return None
            return float(hist['Close'].iloc[-1])
    except Exception as e:
        print(f"FEHLER beim Kursabruf für {ticker} ({markt}): {e}")
        return None


def sende_alert_mail(ereignis, row, aktueller_kurs, performance, stop, tp1, tp2):
    """Versendet genau eine Trigger-Mail fuer STOP/STOP VERÄNDERT/TP1/TP2.

    Die SMTP-Secrets sind identisch mit dem normalen Tagesbriefing.
    Der Betreff bleibt bewusst immer gleich: "Alert - NEUBER MACRO & MARKETS".
    """
    benoetigt = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_EMPFAENGER"]
    fehlend = [name for name in benoetigt if not os.environ.get(name)]
    if fehlend:
        raise EnvironmentError(
            "Alert-Mail nicht moeglich - fehlende SMTP-Secrets: " + ", ".join(fehlend)
        )

    ticker = str(row.get('Ticker', '')).strip()
    name = str(row.get('Name', '')).strip()
    richtung = str(row.get('Richtung', '')).strip() or 'Long'
    einstieg = sicheres_float(row.get('Einstieg'), ticker, 'Einstieg')
    waehrung = str(row.get('Waehrung', '')).strip()
    produkt_typ = str(row.get('Produkt_Typ', '')).strip()

    jetzt = datetime.datetime.now(ZoneInfo('Europe/Berlin'))
    kurs_text = f"{aktueller_kurs:.2f}"
    perf_text = f"{performance:+.2f}%"

    ziel = ''
    if ereignis == 'STOP':
        ziel = f"Stop: {stop:.2f}"
    elif ereignis == 'STOP VERÄNDERT':
        ziel = f"Neuer Stop: {stop:.2f}"
    elif ereignis == 'TP1':
        ziel = f"TP1: {tp1:.2f}" if tp1 is not None else "TP1: -"
    elif ereignis == 'TP2':
        ziel = f"TP2: {tp2:.2f}" if tp2 is not None else "TP2: -"

    ereignis_text = ereignis if ereignis == 'STOP VERÄNDERT' else f"{ereignis} erreicht"
    zeilen = [
        ereignis_text,
        "",
        f"Ticker: {ticker}",
        f"Name: {name}" if name and name.lower() != 'nan' else None,
        f"Richtung: {richtung}",
        f"Einstieg: {einstieg:.2f}" + (f" {waehrung}" if waehrung and waehrung.lower() != 'nan' else '') if einstieg is not None else "Einstieg: -",
        f"Aktueller Kurs: {kurs_text}",
        ziel,
        f"Performance seit Einstieg: {perf_text}",
        f"Produkt: {produkt_typ}" if produkt_typ and produkt_typ.lower() != 'nan' else None,
        "",
        f"Zeitpunkt: {jetzt.strftime('%d.%m.%Y %H:%M')} Uhr (Berlin)",
    ]

    # Nach TP1/TP2 kann der Tracker den Stop in demselben Lauf nachziehen.
    # Deshalb die finalen Werte direkt aus der Zeile verwenden, falls vorhanden.
    finaler_stop = sicheres_float(row.get('Stop'), ticker, 'Stop')
    if ereignis in ('TP1', 'TP2') and finaler_stop is not None:
        zeilen.insert(-2, f"Aktueller Stop: {finaler_stop:.2f}")

    body = "\n".join(z for z in zeilen if z is not None)
    msg = EmailMessage()
    msg['Subject'] = 'Alert - NEUBER MACRO & MARKETS'
    msg['From'] = os.environ['SMTP_USER']
    msg['To'] = os.environ['MAIL_EMPFAENGER']
    msg.set_content(body)

    with smtplib.SMTP(os.environ['SMTP_HOST'], int(os.environ['SMTP_PORT'])) as server:
        server.starttls()
        server.login(os.environ['SMTP_USER'], os.environ['SMTP_PASSWORD'])
        server.send_message(msg)

    print(f"ALERT-MAIL versendet: {ticker} -> {ereignis}")


def sichere_geschlossene_positionen(vorher, nachher):
    """Stellt sicher, dass bereits geschlossene Positionen im Tracker-Lauf
    erhalten bleiben.

    Lifecycle-Regel (Variante A): Eine Position mit Status ``Gestoppt`` oder
    ``Verkauft`` darf von positionen_tracker.py niemals entfernt werden. Die
    eigentliche Archivierung und das anschließende Entfernen aus der Quelle
    erfolgt ausschließlich durch offene_positionen_check.py nach erfolgreicher
    Historien-/Google-Verifikation.

    Falls eine spätere Bearbeitung im Tracker versehentlich eine geschlossene
    Zeile verlieren würde, wird der Lauf mit einer Fehlermeldung abgebrochen,
    statt die Position stillschweigend zu überschreiben oder zu löschen.
    """
    if vorher.empty:
        return nachher

    geschlossene_status = {"gestoppt", "verkauft"}
    vorher_geschlossen = vorher[
        vorher['Status'].astype(str).str.strip().str.lower().isin(geschlossene_status)
    ].copy()
    if vorher_geschlossen.empty:
        return nachher

    def schluessel(df):
        return (
            df['Ticker'].astype(str).str.strip().str.upper() + '|' +
            df['Einstiegsdatum'].astype(str).str.strip() + '|' +
            df['Einstieg'].astype(str).str.strip()
        )

    vorher_keys = schluessel(vorher_geschlossen).value_counts()
    nachher_keys = schluessel(nachher).value_counts()
    fehlende = [
        key for key, anzahl in vorher_keys.items()
        if nachher_keys.get(key, 0) < anzahl
    ]

    if fehlende:
        raise RuntimeError(
            "Sicherheitsabbruch: bereits geschlossene Position(en) würden aus "
            "der Quelle verschwinden (Variante-A-Lifecycle verletzt): "
            + ', '.join(fehlende)
        )

    return nachher



def _ist_trendfolge_position(row):
    """Neue Exit-Logik ausschließlich für Trendfolge-Positionen.

    Trendwende, Hebeltrader, Short, Langfrist, Edelmetalle und manuelle
    Positionen bleiben vollständig im bisherigen Tracker-Verhalten.
    """
    quelle = str(row.get('Ideen_Quelle', '')).strip().lower()
    return quelle == 'trendfolge'


def _ist_buy_hold_position(row):
    """Erkennt Langfrist-/Buy-&-Hold-Positionen anhand der Ideenquelle.

    Für diese Positionen sind Stop-Werte ausschließlich manuell zu ändern.
    TP1/TP2 bleiben Informations- und Warnschwellen; die Stop-Überwachung
    und Stop-Auslösung laufen unverändert weiter.
    """
    quelle = str(row.get('Ideen_Quelle', '')).strip().casefold()
    return quelle in {
        'langfrist',
        'buy & hold',
        'buy and hold',
        'buy_hold',
        'buyhold',
    }


def _parse_entry_date(value):
    """Robustes Parsing des Einstiegsdatums; None bei ungültigem Wert."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ('nan', 'nat', 'none'):
        return None
    try:
        return pd.to_datetime(text, dayfirst=True, errors='raise').normalize()
    except Exception:
        try:
            return pd.to_datetime(text, errors='raise').normalize()
        except Exception:
            return None


def _hole_tageshistorie(ticker, markt, tage=45):
    """Lädt abgeschlossene Tagesbars für das Trendfolge-Management.

    BTC/ETH: Alpaca Crypto, US-Aktien: Alpaca Stock, EU/GC=F: yfinance.
    Der letzte unvollständige Tagesbalken wird nicht verwendet.
    """
    try:
        ticker = str(ticker).strip()
        markt = str(markt).strip().upper()
        ticker_upper = ticker.upper()

        # Gold Spot wird ausschließlich über Twelve Data bezogen.
        # Kein Fallback auf GC=F: Spot und Future sind unterschiedliche Instrumente.
        if _ist_gold_spot_ticker(ticker_upper):
            return _hole_gold_spot_tageshistorie(tage=tage)

        # Krypto muss über den Alpaca-Crypto-Client abgefragt werden.
        # BTC-USD/ETH-USD sind keine Stock-Symbole; der Stock-Client
        # beantwortet diese Anfrage mit "invalid symbol".
        if ticker_upper in {"BTC-USD", "ETH-USD"}:
            start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=tage)
            crypto_ticker = ticker_upper.replace("-", "/")
            req = CryptoBarsRequest(
                symbol_or_symbols=[crypto_ticker],
                start=start,
                timeframe=TimeFrame.Day
            )
            bars = _get_crypto_client().get_crypto_bars(req).df
            if bars.empty:
                return pd.DataFrame()
            hist = bars.reset_index()
            if 'symbol' in hist.columns:
                hist = hist.drop(columns=['symbol'])
            rename = {'close':'Close', 'high':'High', 'low':'Low', 'open':'Open',
                      'volume':'Volume'}
            hist = hist.rename(columns=rename)
            if 'timestamp' in hist.columns:
                hist['Date'] = pd.to_datetime(hist['timestamp'], utc=True).dt.tz_localize(None).dt.normalize()
            elif 'Date' not in hist.columns:
                hist['Date'] = pd.to_datetime(hist.index).normalize()
        elif markt == 'US' and '.' not in ticker and ticker != GOLD_FUTURES_TICKER:
            start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=tage)
            req = StockBarsRequest(
                symbol_or_symbols=[ticker],
                start=start,
                timeframe=TimeFrame.Day,
                adjustment=Adjustment.SPLIT,
            )
            bars = _get_alpaca_client().get_stock_bars(req).df
            if bars.empty:
                return pd.DataFrame()
            hist = bars.reset_index()
            if 'symbol' in hist.columns:
                hist = hist.drop(columns=['symbol'])
            rename = {'close':'Close', 'high':'High', 'low':'Low', 'open':'Open',
                      'volume':'Volume'}
            hist = hist.rename(columns=rename)
            if 'timestamp' in hist.columns:
                hist['Date'] = pd.to_datetime(hist['timestamp'], utc=True).dt.tz_localize(None).dt.normalize()
            elif 'Date' not in hist.columns:
                hist['Date'] = pd.to_datetime(hist.index).normalize()
        else:
            hist = yf.Ticker(ticker).history(period=f"{max(20, tage)}d", interval="1d",
                                             auto_adjust=False, actions=False)
            if hist.empty:
                return pd.DataFrame()
            hist = hist.reset_index()
            date_col = 'Date' if 'Date' in hist.columns else hist.columns[0]
            hist['Date'] = pd.to_datetime(hist[date_col], errors='coerce').dt.tz_localize(None).dt.normalize()
        hist = hist.dropna(subset=['Date']).copy()
        hist = hist.sort_values('Date').drop_duplicates('Date')
        # Der zentrale Quality-Gate-Cutoff entscheidet anhand des echten
        # Boersen-/Session-Schlusses, ob die letzte Tageskerze abgeschlossen ist.
        if hist.empty:
            return pd.DataFrame()
        from ohlcv_quality_gate import apply_ohlcv_quality_gate
        indexed = hist.set_index('Date')
        gated, quality = apply_ohlcv_quality_gate(
            indexed, ticker, window_sessions=252,
            require_structure=True, preserve_expected_sessions=True,
            full_history=True,
        )
        if quality.quality_status == "INCOMPLETE":
            print(f"WARNUNG-OHLCV-QUALITY: Positionsmanagement {ticker} gesperrt: "
                  f"{quality.reason_codes}")
            return pd.DataFrame()
        out = gated.reset_index().rename(columns={gated.index.name or "index": "Date"})
        out.attrs["ohlcv_quality"] = quality.to_dict()
        return out
    except Exception as e:
        print(f"WARNUNG: Tageshistorie für Trendfolge {ticker} nicht verfügbar: {e}")
        return pd.DataFrame()


def _trendfolge_atr14(hist, ticker=None):
    """ATR14 nur aus 14 gültigen TRs mit unmittelbar gültigem Vortages-Close."""
    if hist is None or hist.empty or "Date" not in hist.columns:
        return None
    from ohlcv_quality_gate import calculate_valid_atr14
    indexed = hist.set_index(pd.to_datetime(hist["Date"], errors="coerce"))
    indexed = indexed.drop(columns=["Date"], errors="ignore")
    value, status = calculate_valid_atr14(indexed, ticker=ticker)
    return value if status == "PASS" else None


def _trendfolge_bestatigte_swing_lows(hist, order=2):
    """Bestätigte Swing-Lows, ohne die letzten 'order' Bars als Kandidat zu nutzen.

    Ein Low gilt erst dann als bestätigt, wenn rechts davon 'order' vollständig
    abgeschlossene Bars liegen. Damit entsteht kein Look-ahead.
    """
    if len(hist) < (2 * order + 1):
        return []
    lows = pd.to_numeric(hist['Low'], errors='coerce').to_numpy(dtype=float)
    idxs = argrelextrema(lows, np.less_equal, order=order)[0]
    max_confirmed = len(hist) - 1 - order
    confirmed = []
    for i in idxs:
        if i > max_confirmed:
            continue
        window = lows[i - order:i + order + 1]
        if len(window) == 2 * order + 1 and np.isfinite(window).all():
            confirmed.append(int(i))
    return confirmed


def _trendfolge_bestatigte_swing_highs(hist, order=2):
    """Bestätigte Swing-Highs; identische Look-ahead-Sperre wie bei Swing-Lows."""
    if len(hist) < (2 * order + 1):
        return []
    highs = pd.to_numeric(hist['High'], errors='coerce').to_numpy(dtype=float)
    idxs = argrelextrema(highs, np.greater_equal, order=order)[0]
    max_confirmed = len(hist) - 1 - order
    confirmed = []
    for i in idxs:
        if i > max_confirmed:
            continue
        window = highs[i - order:i + order + 1]
        if len(window) == 2 * order + 1 and np.isfinite(window).all():
            confirmed.append(int(i))
    return confirmed


def _trendfolge_entwicklungsstatus(row, hist):
    """Ermittelt die 3 Handelstage Entwicklungsphase."""
    entry_date = _parse_entry_date(row.get('Einstiegsdatum'))
    if entry_date is None or hist.empty:
        return None, None, None
    valid_ohlc = hist[["Open", "High", "Low", "Close"]].apply(
        pd.to_numeric, errors="coerce"
    ).notna().all(axis=1)
    future_bars = hist.loc[(hist['Date'] > entry_date) & valid_ohlc, 'Date']
    completed_days = int(future_bars.nunique())
    phase_done = completed_days >= 3
    # Das Datum, ab dem die Phase beendet ist: nach dem dritten abgeschlossenen
    # Balken darf ab dem nächsten Tracker-Lauf der adaptive Stop greifen.
    phase_end = future_bars.iloc[2] if len(future_bars) >= 3 else None
    return completed_days, phase_done, phase_end


def _aktualisiere_trendfolge_management(df, idx, row, hist, einstieg, aktueller_kurs,
                                        stop, tp1, ist_short, heute):
    """Wendet die neue Trendfolge-Exitlogik auf genau eine offene Position an.

    Die Funktion erzeugt KEINE Broker-Orders. TP1 und TP2 bleiben rein
    informative Kursziele; es gibt keine automatische Verkaufs- oder
    Mengenbuchung. Der aktuelle Managementzustand wird ausschließlich in
    TF_Management kompakt persistiert.
    """
    if not _ist_trendfolge_position(row) or einstieg is None:
        return stop, tp1, sicheres_float(row.get('TP2'), row.get('Ticker', '?'), 'TP2')

    # Fehlende Historie darf die Entwicklungsphase niemals implizit als
    # abgeschlossen behandeln. Der normale Stop-Ausgang bleibt gesperrt,
    # bis drei gültige abgeschlossene Handelstage nachgewiesen sind.
    if hist is None:
        hist = pd.DataFrame()
    ticker = row.get('Ticker', '?')
    if hist.empty:
        df.at[idx, 'TP2'] = np.nan
        df.at[idx, 'TF_Management'] = (
            "Entwicklung nicht verifizierbar | Historie fehlt | "
            "normaler Stop-Ausgang ausgesetzt"
        )
        return stop, tp1, None

    completed_days, phase_done, phase_end = _trendfolge_entwicklungsstatus(row, hist)
    if completed_days is None or phase_done is None:
        df.at[idx, 'TP2'] = np.nan
        df.at[idx, 'TF_Management'] = (
            "Entwicklung nicht verifizierbar | Einstiegsdatum fehlt/ungültig | "
            "normaler Stop-Ausgang ausgesetzt"
        )
        return stop, tp1, None
    # TF_Management wird am Ende des Durchlaufs als kompakter aktueller
    # Zustand geschrieben; Zwischenwerte bleiben ausschließlich lokal.

    atr14 = _trendfolge_atr14(hist, ticker=ticker)
    # TP1-Erkennung bleibt EOD-basiert wie der bestehende Tracker.
    tp1_erreicht = tp1 is not None and (
        aktueller_kurs <= tp1 if ist_short else aktueller_kurs >= tp1
    )

    hinweis = str(df.at[idx, 'TP_Hinweis']).strip()
    if hinweis.lower() in ('', 'nan'):
        hinweis = ''
    tp1_bereits = 'TP1 erreicht' in hinweis

    # TP1 bleibt rein informativ. Es gibt keine automatische Verkaufs- oder
    # Mengenbuchung und keine künstliche Restposition.
    if tp1_erreicht and not tp1_bereits:
        df.at[idx, 'TP_Hinweis'] = f"{hinweis} | TP1 erreicht am {heute}".strip(" |")
        hinweis = str(df.at[idx, 'TP_Hinweis'])

    # Entwicklungsphase: kein normaler Stop-Ausgang und noch kein adaptiver
    # Stop-Zwang. TP1 darf als Hinweis erkannt werden.
    if not phase_done:
        # TP2 wird bewusst nicht am Entry erzwungen. Auch ein eventuell noch
        # vorhandenes statisches TP2 aus einem Altbestand wird entfernt.
        df.at[idx, 'TP2'] = np.nan
        bis_text = phase_end.strftime('%d.%m.%Y') if phase_end is not None else '?'
        tage_text = completed_days if completed_days is not None else 0
        df.at[idx, 'TF_Management'] = (
            f"Entwicklung aktiv ({tage_text}/3) | bis {bis_text}"
        )
        return stop, tp1, None

    # Nach der Entwicklungsphase: adaptiver Stop aus den letzten 3
    # abgeschlossenen Bars minus 0.5*ATR14. Für Long wird der Stop angehoben,
    # aber niemals abgesenkt. Nach TP1 gilt mindestens Break-even.
    atr14_verfuegbar = atr14 is not None
    if atr14_verfuegbar and len(hist) >= 3:
        if ist_short:
            adaptive = float(hist['High'].iloc[-3:].max() + 0.5 * atr14)
            if stop is None or adaptive < stop:
                new_stop = adaptive
            else:
                new_stop = stop
        else:
            adaptive = float(hist['Low'].iloc[-3:].min() - 0.5 * atr14)
            if stop is None or adaptive > stop:
                new_stop = adaptive
            else:
                new_stop = stop

        if tp1_erreicht or tp1_bereits:
            if ist_short:
                new_stop = min(new_stop, einstieg)
            else:
                new_stop = max(new_stop, einstieg)

        new_stop = round(new_stop, 2)
        stop = new_stop

    # Nach TP1 nur bestätigte Swing-Lows als Trailing-Referenz verwenden.
    # Der Pivot muss durch zwei vollständig abgeschlossene Folgebars bestätigt
    # sein. Das ist absichtlich konservativ und verhindert Look-ahead.
    if (tp1_erreicht or tp1_bereits) and atr14_verfuegbar:
        if ist_short:
            swing_idxs = _trendfolge_bestatigte_swing_highs(hist, order=2)
            if swing_idxs:
                ref = float(hist['High'].iloc[swing_idxs[-1]] + (0.5 * atr14 if atr14 else 0))
                trailing = round(ref, 2)
                if stop is None or trailing < stop:
                    stop = trailing
        else:
            swing_idxs = _trendfolge_bestatigte_swing_lows(hist, order=2)
            if swing_idxs:
                ref = float(hist['Low'].iloc[swing_idxs[-1]] - (0.5 * atr14 if atr14 else 0))
                trailing = round(ref, 2)
                if stop is None or trailing > stop:
                    stop = trailing

    # Normalize legacy/CSV TP2 values before assigning a dynamic numeric
    # target. Invalid text becomes NaN; valid prices remain numeric floats.
    if 'TP2' in df.columns:
        df['TP2'] = pd.to_numeric(df['TP2'], errors='coerce')

    # Dynamisches TP2: erst nachträglich aus einem bestätigten Swing-High
    # oberhalb von TP1/Entry ableiten. Kein TP2/CRV2-Zwang am Entry.
    management_alt = str(row.get('TF_Management', '')).strip()
    stored_dynamic_tp2 = None
    match_tp2 = re.search(r'TP2:\s*([-+]?\d+(?:[.,]\d+)?)', management_alt)
    if match_tp2:
        try:
            stored_dynamic_tp2 = float(match_tp2.group(1).replace(',', '.'))
        except (TypeError, ValueError):
            stored_dynamic_tp2 = None
    if ist_short:
        highs = _trendfolge_bestatigte_swing_lows(hist, order=2)
        candidates = [float(hist['Low'].iloc[i]) for i in highs
                      if float(hist['Low'].iloc[i]) < einstieg]
        dyn_tp2 = max(candidates) if candidates else None
    else:
        highs = _trendfolge_bestatigte_swing_highs(hist, order=2)
        baseline = tp1 if tp1 and tp1 > einstieg else einstieg
        candidates = [float(hist['High'].iloc[i]) for i in highs
                      if float(hist['High'].iloc[i]) > baseline]
        dyn_tp2 = min(candidates) if candidates else None

    # Bereits bestätigtes dynamisches TP2 bleibt erhalten, wenn heute kein
    # neues Ziel entstanden ist. Ein altes statisches TP2 aus dem Vor-System
    # wird dagegen NICHT übernommen.
    if dyn_tp2 is not None:
        dyn_tp2 = round(dyn_tp2, 2)
        df.at[idx, 'TP2'] = dyn_tp2
        tp2 = dyn_tp2
    elif stored_dynamic_tp2 is not None:
        df.at[idx, 'TP2'] = stored_dynamic_tp2
        tp2 = stored_dynamic_tp2
    else:
        df.at[idx, 'TP2'] = np.nan
        tp2 = None

    # Kompakter, aktueller Trendfolge-Managementzustand.
    tp1_erreicht_aktuell = tp1_erreicht or tp1_bereits
    tp2_erreicht_aktuell = (
        tp2 is not None and (
            aktueller_kurs <= tp2 if ist_short else aktueller_kurs >= tp2
        )
    ) or ('TP2 erreicht' in hinweis)
    if not atr14_verfuegbar:
        if tp2_erreicht_aktuell:
            status_text = "ATR14 nicht verfügbar | TP2 erreicht | Position weiterhin offen"
        elif tp1_erreicht_aktuell:
            status_text = "ATR14 nicht verfügbar | TP1 erreicht"
        else:
            status_text = "ATR14 nicht verfügbar"
    elif tp2_erreicht_aktuell:
        status_text = "TP2 erreicht | Position weiterhin offen"
    elif tp1_erreicht_aktuell:
        status_text = "TP1 erreicht"
    else:
        status_text = "Adaptiver Stop"
    stop_text = f"{stop:.2f}" if stop is not None else "-"
    tp1_text = f"{tp1:.2f}" if tp1 is not None else "-"
    tp2_text = f"{tp2:.2f}" if tp2 is not None else "-"
    df.at[idx, 'TF_Management'] = (
        f"{status_text} | Stop: {stop_text} | TP1: {tp1_text} | TP2: {tp2_text}"
    )
    return stop, tp1, tp2


def aktualisiere_positionen(df):
    """Prüft jede offene Position gegen den aktuellen Kurs, den Stop und die
    Kursziele TP1/TP2. Wird der Stop erreicht oder unterschritten, wechselt
    der Status auf 'Gestoppt' und Ausstiegsdatum/-kurs werden gesetzt.
    Werden TP1/TP2 erreicht, wird das NUR als informativer Hinweis in
    TP_Hinweis vermerkt - die Position bleibt offen. Kursziele lösen weder
    eine automatische Order noch eine Mengen-/Verkaufsbuchung aus. Der Hinweis
    wird nur beim ERSTEN
    Erreichen gesetzt (kein taeglicher Neu-Vermerk, falls schon vorhanden).
    Für alle offenen Positionen wird zusätzlich der aktuelle Kurs und die
    Performance seit Einstieg als Info-Spalte ergänzt (für die Briefing-
    Anzeige).

    RICHTUNG (NEU, 21.07.2026): Spalte 'Richtung' (Long/Short) steuert, ob
    Performance/Stop/TP-Logik normal oder gespiegelt gilt. Bei Long (oder
    leer/fehlend - Standardannahme, damit bestehende Zeilen ohne Richtung
    weiterhin wie bisher funktionieren) gilt die klassische Logik: Kurs
    steigt = Gewinn, Stop liegt UNTER dem Einstieg, TP-Erreichen bei
    Kurs >= TP. Bei Short ist ALLES gespiegelt: Kurs faellt = Gewinn, Stop
    liegt UEBER dem Einstieg (ausgeloest bei Kurs >= Stop), TP-Erreichen bei
    Kurs <= TP."""
    # Lokal initialisieren: direkter Funktionstest bleibt unabhängig vom Hauptprogramm.
    alert_events = []

    heute = datetime.datetime.now().strftime("%d.%m.%Y")

    # These columns contain a mixture of empty/text source cells and numeric
    # values written by the tracker. Pandas 3 may infer StringDtype for an
    # all-text column and then reject later float assignments via .at.
    for numeric_target in (
        "Ausstiegskurs", "Aktueller_Kurs", "Stop", "TP1", "TP2",
        "Performance_Seit_Einstieg%",
    ):
        if (
            numeric_target in df.columns
            and pd.api.types.is_string_dtype(df[numeric_target].dtype)
        ):
            df[numeric_target] = df[numeric_target].astype(object)

    for idx, row in df.iterrows():
        status = str(row['Status']).strip().lower()
        ticker = row['Ticker']

        # BEREITS GESTOPPT: Ein Stop kann zwischen zwei Läufen bereits als
        # Status eingetragen worden sein, während Ausstiegsdatum/Ausstiegskurs
        # noch fehlen (z.B. durch manuelle Wiederherstellung eines Testfalls).
        # In diesem Fall die fehlenden Exit-Fakten noch vervollständigen.
        #
        # WICHTIG: Bei 'Verkauft' bleiben die vom Nutzer manuell gesetzten
        # Exit-Fakten (Ausstiegsdatum/Ausstiegskurs) unverändert. Die danach
        # notwendige Finalisierung (Performance) erfolgt jedoch genauso wie
        # bei 'Gestoppt'.
        if status in {'gestoppt', 'verkauft'}:
            ausstiegsdatum = str(row.get('Ausstiegsdatum', '')).strip()
            ausstiegskurs = sicheres_float(row.get('Ausstiegskurs'), ticker, 'Ausstiegskurs')

            if status == 'gestoppt':
                if ausstiegskurs is None:
                    # Falls der aktuelle Kurs bereits in der Position steht, diesen
                    # als den beim Stop festgehaltenen Kurs verwenden. Nur wenn er
                    # ebenfalls fehlt, wird der Kurs extern ermittelt.
                    ausstiegskurs = sicheres_float(row.get('Aktueller_Kurs'), ticker, 'Aktueller_Kurs')
                    if ausstiegskurs is not None:
                        ausstiegskurs = round(ausstiegskurs, 2)
                    else:
                        ausstiegskurs = hole_aktuellen_kurs(ticker, row.get('Markt'))
                        if ausstiegskurs is not None:
                            ausstiegskurs = round(ausstiegskurs, 2)

                if ausstiegskurs is None:
                    print(f"WARNUNG: {ticker} ist bereits GESTOPPT, aber Ausstiegskurs fehlt und konnte nicht ermittelt werden - Exit-Daten bleiben unvollständig.")
                    continue

                if not ausstiegsdatum or ausstiegsdatum.lower() == 'nan':
                    df.at[idx, 'Ausstiegsdatum'] = heute
                    ausstiegsdatum = heute

                df.at[idx, 'Ausstiegskurs'] = ausstiegskurs
            else:
                # 'Verkauft' ist ein manueller Abschluss: Ausstiegsdatum und
                # Ausstiegskurs werden ausschließlich vom Nutzer vorgegeben.
                # Fehlt einer der beiden Werte, wird die Position nicht
                # künstlich vervollständigt und bleibt für die manuelle
                # Nachpflege erhalten.
                if not ausstiegsdatum or ausstiegsdatum.lower() == 'nan' or ausstiegskurs is None:
                    print(f"WARNUNG: {ticker} ist VERKAUFT, aber Ausstiegsdatum/Ausstiegskurs sind unvollständig - keine automatische Vervollständigung.")
                    continue

            einstieg_geschlossen = sicheres_float(row.get('Einstieg'), ticker, 'Einstieg')
            stop_geschlossen = sicheres_float(row.get('Stop'), ticker, 'Stop')
            if einstieg_geschlossen is not None:
                richtung_geschlossen = ermittle_richtung(
                    row, stop_geschlossen, einstieg_geschlossen
                ) if stop_geschlossen is not None else str(row.get('Richtung', '')).strip().lower() == 'short'
            else:
                richtung_geschlossen = False
            if einstieg_geschlossen is not None and einstieg_geschlossen > 0:
                if richtung_geschlossen:
                    performance_geschlossen = round(
                        ((einstieg_geschlossen - ausstiegskurs) / einstieg_geschlossen) * 100, 2
                    )
                else:
                    performance_geschlossen = round(
                        ((ausstiegskurs - einstieg_geschlossen) / einstieg_geschlossen) * 100, 2
                    )
                df.at[idx, 'Performance_Seit_Einstieg%'] = performance_geschlossen

            if status == 'gestoppt':
                print(
                    f"DEBUG: {ticker} bereits GESTOPPT -> Exit-Fakten vervollständigt: "
                    f"Ausstiegsdatum={ausstiegsdatum}, Ausstiegskurs={ausstiegskurs}."
                )
            else:
                print(
                    f"DEBUG: {ticker} VERKAUFT -> manuelle Exit-Fakten übernommen und "
                    f"Performance finalisiert: Ausstiegsdatum={ausstiegsdatum}, "
                    f"Ausstiegskurs={ausstiegskurs}."
                )
            continue

        if status != 'offen':
            continue

        ist_buy_hold = _ist_buy_hold_position(row)
        if ist_buy_hold:
            print(
                f"BUY & HOLD – manueller Stop geschützt, "
                f"automatisches Nachziehen deaktiviert. Ticker={ticker}"
            )

        markt = row['Markt']
        stop = sicheres_float(row['Stop'], ticker, 'Stop')
        einstieg = sicheres_float(row['Einstieg'], ticker, 'Einstieg')
        ist_short = ermittle_richtung(row, stop, einstieg) if stop is not None and einstieg is not None else str(row.get('Richtung', '')).strip().lower() == 'short'
        tp1 = sicheres_float(row['TP1'], ticker, 'TP1')
        tp2 = sicheres_float(row['TP2'], ticker, 'TP2')

        # Performance immer aus den im Sheet sichtbaren Kursdaten aktualisieren.
        # Falls der Live-Abruf ausfaellt, bleibt der letzte gespeicherte Kurs
        # als Anzeige-/Performance-Basis erhalten; Stop/TP-Pruefungen laufen
        # ohne einen frischen Kurs ausdrücklich NICHT weiter.
        gespeicherter_kurs = sicheres_float(row.get('Aktueller_Kurs'), ticker, 'Aktueller_Kurs')
        if einstieg is not None and einstieg > 0 and gespeicherter_kurs is not None and gespeicherter_kurs > 0:
            if ist_short:
                df.at[idx, 'Performance_Seit_Einstieg%'] = round(
                    ((einstieg - gespeicherter_kurs) / einstieg) * 100, 2
                )
            else:
                df.at[idx, 'Performance_Seit_Einstieg%'] = round(
                    ((gespeicherter_kurs - einstieg) / einstieg) * 100, 2
                )

        if stop is None or einstieg is None:
            # Bewusst NICHT den ganzen Lauf abbrechen: eine Zeile mit
            # ungueltigem manuellem Wert (z.B. gerade beim Nachziehen des
            # Stops editiert) wird nur fuer diesen Durchlauf uebersprungen -
            # alle anderen Positionen werden trotzdem normal geprueft.
            continue

        aktueller_kurs = hole_aktuellen_kurs(ticker, markt)
        if aktueller_kurs is None:
            print(
                f"DEBUG: Kein neuer Kurs für {ticker} verfügbar - "
                "gespeicherte Kurs-/Performance-Anzeige bleibt erhalten; "
                "Stop/TP-Prüfung wird ausgelassen."
            )
            continue

        # Auf 2 Nachkommastellen runden: yfinance liefert volle Float-Präzision
        # (z.B. 175.13999938964844) - ungerundet in der CSV wird das von einem
        # deutsch lokalisierten Google Sheet als Riesenzahl fehlinterpretiert
        # (Punkte als Tausendertrennzeichen gelesen)
        aktueller_kurs = round(aktueller_kurs, 2)

        # Performance GESPIEGELT bei Short: fallender Kurs = Gewinn
        if ist_short:
            performance = round(((einstieg - aktueller_kurs) / einstieg) * 100, 2) if einstieg > 0 else 0.0
        else:
            performance = round(((aktueller_kurs - einstieg) / einstieg) * 100, 2) if einstieg > 0 else 0.0
        df.at[idx, 'Aktueller_Kurs'] = aktueller_kurs
        df.at[idx, 'Performance_Seit_Einstieg%'] = performance

        # ------------------------------------------------------------------
        # NEUE TREND FOLGE-EXITLOGIK
        # ------------------------------------------------------------------
        # Nur Trendfolge. Trendwende/HEBELTRADER sowie manuelle Positionen
        # außerhalb Trendfolge bleiben bei der bisherigen Stop-/TP-Logik.
        trendfolge_phase_aktiv = False
        if _ist_trendfolge_position(row):
            hist_tf = _hole_tageshistorie(ticker, markt, tage=45)
            alter_stop = stop
            stop, tp1, tp2 = _aktualisiere_trendfolge_management(
                df, idx, row, hist_tf, einstieg, aktueller_kurs,
                stop, tp1, ist_short, heute
            )
            df.at[idx, 'Stop'] = stop

            # STOP VERÄNDERT nur bei tatsächlicher Verbesserung des Schutzlevels.
            if (
                stop is not None and alter_stop is not None
                and round(float(stop), 2) != round(float(alter_stop), 2)
                and (
                    (not ist_short and float(stop) > float(alter_stop))
                    or (ist_short and float(stop) < float(alter_stop))
                )
            ):
                alert_alt = str(row.get('Alert_Hinweis', '')).strip()
                marker = f"STOP VERÄNDERT {float(stop):.2f}"
                if marker.upper() not in alert_alt.upper():
                    alert_events.append({
                        'event': 'STOP VERÄNDERT', 'idx': idx, 'ticker': ticker,
                        'kurs': aktueller_kurs, 'performance': performance,
                        'stop': stop, 'tp1': tp1, 'tp2': tp2,
                    })
                basis = str(df.at[idx, 'TF_Management']).strip()
                if basis:
                    df.at[idx, 'TF_Management'] = (
                        f"Stop nachgezogen: {float(alter_stop):.2f} → "
                        f"{float(stop):.2f} | " + basis.split(" | ", 1)[1]
                        if " | " in basis else
                        f"Stop nachgezogen: {float(alter_stop):.2f} → {float(stop):.2f}"
                    )
            if tp1 is not None:
                df.at[idx, 'TP1'] = tp1
            if tp2 is None:
                df.at[idx, 'TP2'] = np.nan
            else:
                df.at[idx, 'TP2'] = tp2
            management_status = str(df.at[idx, 'TF_Management']).strip()
            trendfolge_phase_aktiv = management_status.lower().startswith('entwicklung')
            if trendfolge_phase_aktiv:
                print(
                    f"DEBUG: {ticker} (Trendfolge) -> Entwicklungsphase nicht abgeschlossen "
                    f"oder nicht verifizierbar ({management_status}), kein normaler Stop-Ausgang."
                )

        # Stop-Check GESPIEGELT bei Short: Stop liegt oberhalb, ausgeloest
        # bei Kurs >= Stop (nicht <=)
        stop_erreicht = (aktueller_kurs >= stop) if ist_short else (aktueller_kurs <= stop)
        if stop_erreicht and not trendfolge_phase_aktiv:
            richtung_label = "Short" if ist_short else "Long"
            print(f"DEBUG: {ticker} ({richtung_label}) -> Stop erreicht (Kurs={aktueller_kurs}, Stop={stop}). Status -> Gestoppt.")
            df.at[idx, 'Status'] = 'Gestoppt'
            df.at[idx, 'Ausstiegsdatum'] = heute
            df.at[idx, 'Ausstiegskurs'] = aktueller_kurs
            alert_hinweis = str(row.get('Alert_Hinweis', '')).strip()
            if not any(teil.strip().upper().startswith('STOP GEMELDET AM') for teil in alert_hinweis.split('|')):
                alert_events.append({
                    'event': 'STOP', 'idx': idx, 'ticker': ticker,
                    'kurs': aktueller_kurs, 'performance': performance,
                    'stop': stop, 'tp1': tp1, 'tp2': tp2,
                })
            continue

        # TP-Hinweis: nur NEU setzen, wenn noch keiner vorhanden ist -
        # verhindert taegliches Ueberschreiben/erneutes "Aufploppen" im
        # Briefing. GESPIEGELT bei Short: TP liegt unterhalb, erreicht bei
        # Kurs <= TP (nicht >=). GEAENDERT (28.07.2026, Stufenregel):
        # Erreicht der Kurs spaeter auch TP2, wird der bestehende Hinweis
        # um "| TP2 erreicht" ERGAENZT (nicht ueberschrieben) - vorher wurde
        # TP2 nie mehr vermerkt, sobald der TP1-Hinweis stand; die Stufen-
        # regel unten (Stop auf TP1 nach TP2) braucht diesen Vermerk aber.
        bestehender_hinweis = str(df.at[idx, 'TP_Hinweis']).strip()
        hinweis_schon_gesetzt = bestehender_hinweis not in ('', 'nan')
        if ist_short:
            tp2_erreicht = tp2 is not None and aktueller_kurs <= tp2
            tp1_erreicht = tp1 is not None and aktueller_kurs <= tp1
        else:
            tp2_erreicht = tp2 is not None and aktueller_kurs >= tp2
            tp1_erreicht = tp1 is not None and aktueller_kurs >= tp1

        alert_hinweis = str(row.get('Alert_Hinweis', '')).strip()
        alert_hinweis_upper = alert_hinweis.upper()
        # Bei einem 2-Stunden-Intervall kann der Kurs zwischen zwei Checks
        # direkt von unter TP1 auf ueber TP2 springen. Dann werden beide
        # noch nicht bestaetigten Stufen als Ereignis gemeldet.
        if tp1_erreicht and 'TP1' not in alert_hinweis_upper:
            alert_events.append({
                'event': 'TP1', 'idx': idx, 'ticker': ticker,
                'kurs': aktueller_kurs, 'performance': performance,
                'stop': stop, 'tp1': tp1, 'tp2': tp2,
            })
        if tp2_erreicht and 'TP2' not in alert_hinweis_upper:
            alert_events.append({
                'event': 'TP2', 'idx': idx, 'ticker': ticker,
                'kurs': aktueller_kurs, 'performance': performance,
                'stop': stop, 'tp1': tp1, 'tp2': tp2,
            })

        if not hinweis_schon_gesetzt:
            if tp2_erreicht:
                print(f"DEBUG: {ticker} -> TP2 erreicht (Kurs={aktueller_kurs}, TP2={tp2}).")
                df.at[idx, 'TP_Hinweis'] = f"TP2 erreicht am {heute}"
            elif tp1_erreicht:
                print(f"DEBUG: {ticker} -> TP1 erreicht (Kurs={aktueller_kurs}, TP1={tp1}).")
                df.at[idx, 'TP_Hinweis'] = f"TP1 erreicht am {heute}"
        elif tp2_erreicht and 'TP2 erreicht' not in bestehender_hinweis:
            print(f"DEBUG: {ticker} -> TP2 erreicht (Upgrade, Kurs={aktueller_kurs}, TP2={tp2}).")
            df.at[idx, 'TP_Hinweis'] = f"{bestehender_hinweis} | TP2 erreicht am {heute}"

        # --- STUFENREGEL STOP-NACHZIEHEN (28.07.2026, Nutzerwunsch, zweistufig) ---
        # Fuer Trendfolge ist diese historische Stufenregel deaktiviert:
        # dort gilt ausschliesslich die neue adaptive Stop-/Swing-Trailing-Logik.
        # Fuer Buy & Hold bleibt der Stop ausschliesslich manuell steuerbar.
        if not _ist_trendfolge_position(row) and not ist_buy_hold:
                # Stufe 1: TP1 (oder TP2) erreicht -> Stop EINMALIG auf Breakeven
            #          (= Einstiegskurs): der Trade kann nicht mehr in die
            #          Verlustzone zurueckfallen (Anlass: Ross Stores +10,9% nach
            #          TP1, Stop stand weiter 10% unterm Kurs).
            # Stufe 2 (NEU, gleicher Tag): TP2 erreicht -> Stop EINMALIG auf TP1:
            #          nach dem zweiten Ziel ist mindestens der TP1-Gewinn
            #          gesichert - wird die Position danach ausgestoppt, ist das
            #          Gewinnmitnahme oberhalb des ersten Ziels, kein Verlust.
            # Bewusste Grenzen (gelten fuer BEIDE Stufen):
            # - NUR EINMALIG je Stufe: die Vermerke "Stop auf Breakeven" bzw.
            #   "Stop auf TP1" im TP_Hinweis verhindern Wiederholung. Senkt der
            #   Nutzer den Stop danach manuell ab, wird das respektiert.
            # - NUR bei existierendem automatischem Stop (Stop > 0): die Stop=0-
            #   Konvention ("kein automatischer Stop", Altbestaende) bleibt
            #   unangetastet.
            # - NUR VERBESSERN, nie verschlechtern (Long: nur anheben, Short:
            #   nur absenken).
            # - Greift auch rueckwirkend ueber den Hinweis-Text, unabhaengig vom
            #   Tag des TP-Erreichens.
            # Erreicht ein Kurs TP2 direkt (ohne TP1-Zwischenschritt), greift
            # sofort Stufe 2 - der hoehere Schutz gewinnt.
            aktueller_hinweis = str(df.at[idx, 'TP_Hinweis']).strip()
            if aktueller_hinweis in ('', 'nan'):
                aktueller_hinweis = ''
            tp1_wurde_erreicht = 'erreicht' in aktueller_hinweis
            tp2_wurde_erreicht = 'TP2 erreicht' in aktueller_hinweis

            ziel_stop, ziel_label = None, None
            if tp2_wurde_erreicht and tp1 is not None and tp1 > 0 and 'Stop auf TP1' not in aktueller_hinweis:
                ziel_stop, ziel_label = round(tp1, 2), "TP1"
            elif tp1_wurde_erreicht and 'Breakeven' not in aktueller_hinweis:
                ziel_stop, ziel_label = round(einstieg, 2), "Breakeven"

            if ziel_stop is not None and stop > 0:
                nachziehen = (stop > ziel_stop) if ist_short else (stop < ziel_stop)
                if nachziehen:
                    df.at[idx, 'Stop'] = ziel_stop
                    df.at[idx, 'TP_Hinweis'] = (
                        f"{aktueller_hinweis} | Stop auf {ziel_label} ({ziel_stop}) nachgezogen am {heute}"
                    )
                    print(f"DEBUG: {ticker} -> Kursziel erreicht, Stop auf {ziel_label} ({ziel_stop}) "
                          f"nachgezogen (vorher {stop}).")
    return df, alert_events


def aktualisiere_os_kurse(df):
    """Produktive OS-Kursaktualisierung; zentrale Logik liegt in os_kurse.py."""
    return aktualisiere_optionsscheine(df)

def _finde_upload_mit_token(service, folder_id, upload_token):
    """Findet einen bereits von Drive angenommenen Upload nach eindeutigem Token.

    Wichtig bei Read-Timeouts: Der Server kann die Datei bereits angelegt haben,
    obwohl die Antwort den Runner nicht erreicht hat. Vor einem neuen create()
    wird deshalb nach derselben Upload-Operation gesucht.
    """
    query = (
        f"'{folder_id}' in parents and trashed=false and "
        f"appProperties has {{ key='tracker_upload_token' and value='{upload_token}' }}"
    )
    result = service.files().list(
        q=query,
        fields="files(id,name,mimeType,appProperties)"
    ).execute(num_retries=3)
    for item in result.get("files", []):
        props = item.get("appProperties") or {}
        if props.get("tracker_upload_token") == upload_token:
            return item
    return None


def _hole_drive_quellrevision(service, file_id):
    if not file_id:
        return None
    metadata = service.files().get(
        fileId=file_id,
        fields='id,name,mimeType,version,modifiedTime,md5Checksum,trashed',
    ).execute()
    if metadata.get('trashed') or not metadata.get('version') or not metadata.get('modifiedTime'):
        raise RuntimeError('Drive-Quellrevision konnte vor dem Tracker-Download nicht sicher erfasst werden.')
    return {
        'file_id': str(metadata['id']),
        'version': str(metadata['version']),
        'modified_time': str(metadata['modifiedTime']),
        'mime_type': str(metadata.get('mimeType') or ''),
        'md5_checksum': str(metadata.get('md5Checksum') or ''),
    }


def _pruefe_drive_quellrevision(service, expected_revision):
    if not isinstance(expected_revision, dict):
        raise RuntimeError('Drive-Konflikt: Offene_Positionen wurde seit dem Tracker-Download extern geändert oder die Revision fehlt; die bisherige Datei wird nicht gelöscht.')
    actual = _hole_drive_quellrevision(service, expected_revision.get('file_id'))
    if not actual or any(actual.get(key) != expected_revision.get(key) for key in (
        'file_id', 'version', 'modified_time', 'mime_type', 'md5_checksum'
    )):
        raise RuntimeError(
            'Drive-Konflikt: Offene_Positionen wurde seit dem Tracker-Download extern geändert. '
            'Die bisherige Drive-Datei wird nicht gelöscht.'
        )
    return actual


def _sicher_loesche_tracker_upload(service, file_id, folder_id, upload_token):
    """Delete only the exact new master created by this tracker transaction.

    A fresh metadata read must prove the upload token, expected name, MIME type,
    parent folder, and non-trashed state. If any proof is unavailable, preserve
    the file and fail closed rather than risk deleting another writer's data.
    """
    if not file_id or not upload_token:
        raise RuntimeError("Tracker-Upload kann ohne Datei-ID und Upload-Token nicht sicher bereinigt werden.")

    metadata = service.files().get(
        fileId=file_id,
        fields="id,name,mimeType,parents,appProperties,trashed",
    ).execute()
    properties = metadata.get("appProperties") or {}
    if (
        str(metadata.get("id") or "") != str(file_id)
        or metadata.get("name") != DRIVE_NAME
        or metadata.get("mimeType") != SHEET_MIME
        or str(folder_id) not in {str(parent) for parent in metadata.get("parents", [])}
        or metadata.get("trashed")
        or properties.get("tracker_upload_token") != upload_token
    ):
        raise RuntimeError(
            "Tracker-Konflikt-Upload wurde nicht eindeutig als eigene temporäre "
            "Datei bestätigt und bleibt zur manuellen Prüfung erhalten."
        )

    service.files().delete(fileId=file_id).execute(num_retries=3)
    print(
        "Nicht aktivierter Tracker-Konflikt-Upload sicher entfernt "
        f"(Datei-ID={file_id}, Upload-Token bestätigt)."
    )


def hochladen(service, lokale_datei, folder_id, alte_file_id, expected_old_revision=None, creds=None):
    """Lädt den Positionsstand fehlertolerant als natives Google Sheet hoch.

    Sicherheitsregeln:
    1. Der neue Stand wird zuerst hochgeladen; die alte Datei bleibt erhalten.
    2. Bei Timeout/Verbindungsfehlern wird mit demselben eindeutigen Token
       geprüft, ob Drive den Upload bereits angenommen hat.
    3. Nur wenn kein bereits angelegter Upload gefunden wird, erfolgt ein
       begrenzter Retry mit exponentiellem Backoff.
    4. Erst nach bestätigter Datei-ID wird die alte Datei als 14-Tage-Backup
       archiviert; abgelaufene, ausschließlich app-markierte Backups werden
       anschließend best-effort bereinigt.

    Die Positions- und Managementlogik bleibt davon unberührt.
    """
    upload_token = uuid.uuid4().hex
    file_metadata = {
        'name': DRIVE_NAME,
        'parents': [folder_id],
        'mimeType': SHEET_MIME,
        'appProperties': {'tracker_upload_token': upload_token}
    }

    max_versuche = 4
    letzte_fehler = None
    neue_datei = None

    # Nur temporäre Netzwerkfehler und Google-5xx/429 sind retry-fähig.
    def ist_temporaerer_fehler(exc):
        status = getattr(getattr(exc, 'resp', None), 'status', None)
        if status == 429 or (status is not None and 500 <= status < 600):
            return True
        return isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, OSError))

    for versuch in range(1, max_versuche + 1):
        try:
            # Ein vorheriger create()-Aufruf kann trotz Timeout serverseitig
            # erfolgreich gewesen sein. Niemals blind einen zweiten Upload
            # anlegen, bevor wir den Marker geprüft haben.
            try:
                bereits_vorhanden = _finde_upload_mit_token(
                    service, folder_id, upload_token
                )
            except Exception as lookup_error:
                # Bei einem Lookup-Fehler nicht riskieren, sofort einen
                # potenziellen Duplikat-Upload zu erzeugen.
                if versuch < max_versuche and ist_temporaerer_fehler(lookup_error):
                    wartezeit = min(2 ** (versuch - 1), 8)
                    print(
                        f"Drive-Statusprüfung vor Upload fehlgeschlagen "
                        f"({lookup_error}); erneuter Versuch in {wartezeit}s "
                        f"({versuch + 1}/{max_versuche})."
                    )
                    time.sleep(wartezeit)
                    continue
                raise

            if bereits_vorhanden:
                neue_datei = bereits_vorhanden
                print(
                    "Vorheriger Upload wurde trotz fehlender Antwort in Drive "
                    f"gefunden (ID: {neue_datei.get('id')}); verwende diese Datei."
                )
            else:
                # Typisiertes XLSX verhindert locale-abhaengige CSV-Fehlinterpretation.
                # Datumsfelder werden als echte Excel-Datumszellen serialisiert.
                upload_stream = erstelle_sheet_upload_stream(
                    lokale_datei, NUMERISCHE_SPALTEN,
                    erforderliche_spalten=("Ticker", "Einstiegsdatum", "Status"),
                )
                media = MediaIoBaseUpload(
                    upload_stream,
                    mimetype=XLSX_MIME,
                    resumable=True,
                    chunksize=5 * 1024 * 1024
                )
                neue_datei = service.files().create(
                    body=file_metadata,
                    media_body=media,
                    fields='id,name,mimeType,appProperties'
                ).execute(num_retries=3)

            neue_file_id = neue_datei.get('id') if neue_datei else None
            if not neue_file_id:
                raise RuntimeError(
                    "Google Drive meldete keine Datei-ID nach dem Upload."
                )

            print(
                f"Datei '{DRIVE_NAME}' als Google Sheet in Drive bestätigt "
                f"(ID: {neue_file_id}, Versuch {versuch}/{max_versuche})."
            )

            # Alte Datei erst archivieren, nachdem die neue Datei-ID bestätigt ist
            # UND die beim Download erfasste Remote-Revision unverändert blieb.
            if alte_file_id and alte_file_id != neue_file_id:
                try:
                    _pruefe_drive_quellrevision(service, expected_old_revision)
                except Exception as revision_error:
                    raise RuntimeError(
                        "Drive-Konflikt: Offene_Positionen wurde seit dem "
                        "Tracker-Download extern geändert oder ist nicht mehr verfügbar. "
                        "Die bisherige Drive-Datei wird nicht gelöscht."
                    ) from revision_error
                # Die bisherige Masterdatei wird niemals direkt gelöscht.
                # Das Archivieren markiert sie eindeutig und startet die
                # 14-Tage-Aufbewahrungsfrist.
                try:
                    archived = archive_drive_backup(
                        service, alte_file_id, folder_id,
                        expected_revision=expected_old_revision,
                    )
                except DriveBackupArchiveMutationError as archive_error:
                    # The rename request may already have reached Drive. Keep
                    # both IDs untouched; deleting either file could destroy
                    # the only current master. finde_datei() will reject any
                    # resulting duplicate active masters on the next run.
                    raise RuntimeError(
                        "Drive-Backup-Umbenennung wurde angefordert, ihr "
                        "Endzustand ist aber nicht sicher bestätigbar. Neue "
                        "Datei und bisherige Datei bleiben unverändert erhalten; "
                        "vor dem nächsten Lauf muss der Drive-Zustand manuell "
                        "eindeutig geprüft werden."
                    ) from archive_error
                except Exception as archive_error:
                    # The archive helper guarantees that ordinary exceptions
                    # occur before its rename request. Remove only our own
                    # upload, after re-verifying its transaction token.
                    try:
                        _sicher_loesche_tracker_upload(
                            service, neue_file_id, folder_id, upload_token
                        )
                    except Exception as cleanup_error:
                        raise RuntimeError(
                            "Drive-Backup wurde sicher vor einer Mutation "
                            "abgebrochen, aber der neue Tracker-Upload konnte "
                            "nicht eindeutig bereinigt werden. Beide Dateien "
                            "bleiben erhalten; der nächste Lauf wird bei "
                            "mehreren aktiven Mastern fail-closed abbrechen."
                        ) from cleanup_error
                    raise RuntimeError(
                        "Drive-Backup wurde vor jeder Umbenennungs-Mutation "
                        "abgebrochen. Der neue Tracker-Upload wurde entfernt; "
                        "der bisherige Drive-Master blieb unverändert."
                    ) from archive_error
                print(
                    f"Bisherige Drive-Datei als 14-Tage-Backup archiviert "
                    f"(ID: {archived.get('id')}, Name: {archived.get('name')})."
                )

            friere_erste_zwei_zeilen_ein(creds, neue_file_id)
            # Capture the post-upload/post-formatting revision before returning
            # control to the workflow; the next writer consumes this exact state.
            speichere_drive_quell_baseline(service, neue_file_id, lokale_datei, creds=creds)
            try:
                cleanup = cleanup_expired_drive_backups(service, folder_id)
                if cleanup["trashed_ids"]:
                    print(
                        "DRIVE-BACKUP-RETENTION: Abgelaufene Backups in den Papierkorb verschoben | "
                        f"Anzahl={len(cleanup['trashed_ids'])}"
                    )
            except Exception as cleanup_error:
                # Retention cleanup is ancillary. Never undo a verified
                # master replacement because an old-backup deletion failed.
                print(
                    "WARNUNG: 14-Tage-Backup-Bereinigung fehlgeschlagen; "
                    f"Backups bleiben sicherheitshalber erhalten: {cleanup_error}"
                )
            return neue_file_id

        except Exception as exc:
            letzte_fehler = exc
            if "seit dem Tracker-Download extern geändert" in str(exc) and neue_datei:
                konflikt_upload_id = neue_datei.get('id')
                if konflikt_upload_id:
                    try:
                        _sicher_loesche_tracker_upload(
                            service, konflikt_upload_id, folder_id, upload_token
                        )
                    except Exception as cleanup_exc:
                        raise RuntimeError(
                            "Drive-Revision-Konflikt erkannt; der neue Upload "
                            "konnte nicht sicher entfernt werden und bleibt "
                            f"zur manuellen Prüfung erhalten (ID={konflikt_upload_id})."
                        ) from cleanup_exc
                raise
            if not ist_temporaerer_fehler(exc) or versuch >= max_versuche:
                raise

            wartezeit = min(2 ** (versuch - 1), 8)
            status = getattr(getattr(exc, 'resp', None), 'status', None)
            fehler_typ = f"HTTP {status}" if status is not None else type(exc).__name__
            print(
                f"Temporärer Drive-Uploadfehler ({fehler_typ}): {exc}. "
                f"Prüfe Upload-Status und versuche es in {wartezeit}s erneut "
                f"({versuch + 1}/{max_versuche})."
            )
            time.sleep(wartezeit)

    raise letzte_fehler


def _sha256_local_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def speichere_drive_quell_baseline(service, file_id, lokale_datei=LOKALE_DATEI, creds=None):
    """Persistiert Drive-Metadaten UND Zellinhalt nach Upload/Formatierung.

    Die Drive-Version bleibt als Diagnose-/Race-Marker erhalten. Die fachliche
    Konfliktentscheidung basiert zusätzlich auf dem Fingerprint aller Zellwerte,
    damit eine harmlose Google-Sheets-Metadatenrevision nicht mit einer Änderung
    der Positionsdaten verwechselt wird.
    """
    metadata = service.files().get(
        fileId=file_id,
        fields='id,name,mimeType,parents,version,modifiedTime,md5Checksum,trashed',
    ).execute()
    if metadata.get('trashed') or not metadata.get('version') or not metadata.get('modifiedTime'):
        raise RuntimeError(
            'Drive-Quellrevision konnte nach dem Tracker-Upload nicht belastbar erfasst werden.'
        )
    if creds is None:
        raise RuntimeError('Drive-Quellrevision kann ohne Google-Credentials nicht inhaltlich verifiziert werden.')
    # Rebuild the exact typed XLSX matrix from the local CSV and compare it
    # with the uploaded Sheet before accepting the baseline. This closes the
    # small window between Drive upload and baseline capture: an edit that
    # occurs before the first baseline read must not become the new baseline.
    upload_stream = erstelle_sheet_upload_stream(
        lokale_datei, NUMERISCHE_SPALTEN,
        erforderliche_spalten=("Ticker", "Einstiegsdatum", "Status"),
    )
    from openpyxl import load_workbook
    workbook = load_workbook(upload_stream, data_only=False, read_only=True)
    try:
        worksheet = workbook["Offene_Positionen"]
        local_values = [list(row) for row in worksheet.iter_rows(values_only=True)]
        expected_content_sha256 = sheet_values_sha256([
            {"title": worksheet.title, "values": local_values}
        ])
    finally:
        workbook.close()

    sheets_service = build('sheets', 'v4', credentials=creds)
    remote_content_sha256 = google_sheet_content_sha256(sheets_service, file_id)
    if remote_content_sha256 != expected_content_sha256:
        raise RuntimeError(
            'Drive-Quellinhalt stimmt nach dem Tracker-Upload nicht mit der '
            'lokalen Positionsdatei überein. Baseline wird nicht freigegeben.'
        )
    payload = {
        'schema_version': 2,
        'file_id': str(metadata['id']),
        'name': str(metadata.get('name') or ''),
        'mime_type': str(metadata.get('mimeType') or ''),
        'version': str(metadata['version']),
        'modified_time': str(metadata['modifiedTime']),
        'md5_checksum': str(metadata.get('md5Checksum') or ''),
        'local_source_sha256': _sha256_local_file(lokale_datei),
        'remote_content_sha256': remote_content_sha256,
    }
    directory = os.path.dirname(os.path.abspath(DRIVE_BASELINE_FILE)) or '.'
    fd, temp_path = tempfile.mkstemp(prefix='.drive_baseline_', suffix='.tmp', dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, DRIVE_BASELINE_FILE)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
    print(
        'DRIVE-QUELLREVISION GESICHERT: '
        f"Datei-ID={payload['file_id']} | Version={payload['version']} | Zellinhalt-SHA256={payload['remote_content_sha256']}"
    )
    return payload


def lade_drive_quell_baseline():
    with open(DRIVE_BASELINE_FILE, 'r', encoding='utf-8') as handle:
        payload = json.load(handle)
    if (
        not isinstance(payload, dict)
        or payload.get('schema_version') != 2
        or not re.fullmatch(r'[0-9a-f]{64}', str(payload.get('remote_content_sha256') or ''))
    ):
        raise RuntimeError(
            'Drive-Quellrevision-Baseline fehlt oder hat kein gültiges Schema 2 '
            'mit Zellinhalt-Fingerprint.'
        )
    return payload


if __name__ == '__main__':
    print("Positions-Tracker gestartet...")
    service, creds = get_drive_service()

    file_id, mime_type = finde_datei(service, FOLDER_ID)
    source_revision_before_download = _hole_drive_quellrevision(service, file_id)
    df = lade_positionen_herunter(service, file_id, mime_type)
    df = normalisiere_zahlen(df)
    df = normalisiere_daten(df)
    df = stelle_anleitung_sicher(df)

    # Variante A: Geschlossene Positionen (Gestoppt/Verkauft) werden vom Tracker
    # nur durchgereicht. Sie dürfen erst nach erfolgreicher Archivierung durch
    # offene_positionen_check.py aus der Quelle entfernt werden.
    geschlossene_vorher = df.copy(deep=True)

    df = ergaenze_neue_zeilen(df)
    df = vervollstaendige_stammdaten(df)
    df = sichere_geschlossene_positionen(geschlossene_vorher, df)

    status_norm = df['Status'].astype(str).str.strip().str.lower() if not df.empty else pd.Series(dtype=str)
    anzahl_offen = int((status_norm == 'offen').sum())
    anzahl_gestoppt_unvollstaendig = 0
    anzahl_verkauft = 0
    if not df.empty:
        gestoppt = status_norm == 'gestoppt'
        verkauft = status_norm == 'verkauft'
        ausstiegsdatum_leer = df['Ausstiegsdatum'].astype(str).str.strip().isin(('', 'nan'))
        ausstiegskurs_leer = df['Ausstiegskurs'].astype(str).str.strip().isin(('', 'nan'))
        anzahl_gestoppt_unvollstaendig = int((gestoppt & (ausstiegsdatum_leer | ausstiegskurs_leer)).sum())
        anzahl_verkauft = int(verkauft.sum())

    print(f"DEBUG: {anzahl_offen} offene Position(en) zur Prüfung gefunden.")
    if anzahl_gestoppt_unvollstaendig:
        print(f"DEBUG: {anzahl_gestoppt_unvollstaendig} bereits GESTOPPTe Position(en) mit unvollständigen Exit-Daten zur Vervollständigung gefunden.")
    if anzahl_verkauft:
        print(f"DEBUG: {anzahl_verkauft} manuell VERKAUFTE Position(en) zur Finalisierung gefunden.")

    alert_events = []
    if anzahl_offen > 0 or anzahl_gestoppt_unvollstaendig > 0 or anzahl_verkauft > 0:
        df, alert_events = aktualisiere_positionen(df)
        df = aktualisiere_os_kurse(df)

    # Immer lokal speichern (auch bei 0 offenen Positionen), damit
    # analyse.py die Datei für den Briefing-Abschnitt einlesen kann.
    # decimal=',': Zahlen mit KOMMA als Dezimaltrennzeichen schreiben, damit
    # das deutsch lokalisierte Google Sheet sie beim Import korrekt liest
    # (bei Punkt-Dezimalen interpretiert es die Punkte als Tausendertrenner
    # und macht aus 175.14 eine Riesenzahl). Beim nächsten Einlesen wandelt
    # normalisiere_zahlen die Kommas wieder zurück in Punkte fuer Python.
    df.to_csv(LOKALE_DATEI, index=False, sep=';', encoding='utf-8-sig', decimal=',')
    neue_file_id = hochladen(
        service, LOKALE_DATEI, FOLDER_ID, file_id,
        expected_old_revision=source_revision_before_download, creds=creds,
    )
    drive_baseline = lade_drive_quell_baseline()

    # Trigger-Mails erst nach dem erfolgreichen ersten Sheet-Upload senden.
    # So bleibt der Positionsstand auch bei einem SMTP-Problem gespeichert.
    # Der Alert-Hinweis wird erst NACH erfolgreichem Versand gesetzt; dadurch
    # wird ein fehlgeschlagener Versand beim naechsten Lauf erneut versucht.
    if alert_events:
        heute = datetime.datetime.now().strftime("%d.%m.%Y")
        print(f"DEBUG: {len(alert_events)} neue Alert-Ereignis(se) gefunden.")
        erfolgreich_gesendet = []
        for event in alert_events:
            idx = event['idx']
            try:
                sende_alert_mail(
                    event['event'], df.loc[idx], event['kurs'], event['performance'],
                    event['stop'], event['tp1'], event['tp2']
                )
                erfolgreich_gesendet.append(event)
            except Exception as e:
                print(f"FEHLER beim Alert-Mailversand {event['ticker']} / {event['event']}: {e}")

        # Erfolgreich gemeldete Ereignisse dauerhaft markieren.
        for event in erfolgreich_gesendet:
            idx = event['idx']
            bisher = str(df.at[idx, 'Alert_Hinweis']).strip()
            if bisher in ('', 'nan'):
                bisher = ''
            if event['event'] == 'STOP VERÄNDERT':
                marker = f"STOP VERÄNDERT {float(event['stop']):.2f}"
            else:
                marker = event['event']
            df.at[idx, 'Alert_Hinweis'] = f"{bisher} | {marker} gemeldet am {heute}".strip(' |')

        # Zweiter Upload nur wenn mindestens eine Mail erfolgreich war.
        # Damit bleibt ein nicht versendeter Alert bewusst wiederholbar.
        if erfolgreich_gesendet:
            df.to_csv(LOKALE_DATEI, index=False, sep=';', encoding='utf-8-sig', decimal=',')
            file_id2, mime_type2 = finde_datei(service, FOLDER_ID)
            if not drive_baseline or str(file_id2) != str(drive_baseline.get('file_id')):
                raise RuntimeError(
                    'Drive-Konflikt vor Alert-Nachtrag: Positionsquelle wurde seit dem ersten Tracker-Upload ersetzt.'
                )
            neue_file_id2 = hochladen(
                service, LOKALE_DATEI, FOLDER_ID, file_id2,
                expected_old_revision=drive_baseline, creds=creds,
            )
            drive_baseline = lade_drive_quell_baseline()

    print("Positions-Tracker abgeschlossen.")
