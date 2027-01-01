"""Live-Benchmark gegen den MSCI World / EUNL.DE.

Stichtag: 07.08.2026.

Bewusst KEIN Backtest: Die Funktion liest echte Trades aus dem Google-Drive-
Master „Offene Positionen+Check“. Offene Positionen stammen aus Tab 1
(„Offene Positionen+Check“), abgeschlossene Positionen aus Tab 2
(„Geschlossene Positionen“). Positionen, die am Stichtag bereits offen waren,
beginnen für den Benchmark am 07.08.2026; später eröffnete Positionen beginnen
am tatsächlichen Einstiegsdatum.

Zwei Kennzahlen:
1) Aktueller offener Korb: arithmetisches Mittel der Performance aller
   aktuell offenen Positionen, EUNL.DE selbst wird als Benchmark ausgeschlossen.
2) Live-System seit Stichtag: gleichgewichtete Trade-Performance aller
   Positionen, die am/seit Stichtag aktiv waren, jeweils gegen die
   EUNL.DE-Performance im exakt gleichen Zeitraum.

Die gleichgewichtete Darstellung ist bewusst als Trade-/Signalvergleich
gekennzeichnet und nicht als kapitalgewichtete Depotperformance.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import hashlib
import os
import time
from pathlib import Path

import pandas as pd
import yfinance as yf


BENCHMARK_TICKER = "EUNL.DE"
BENCHMARK_NAME = "iShares Core MSCI World UCITS ETF USD (Acc)"
STICHTAG = dt.date(2026, 8, 7)
DRIVE_NAME = "Offene Positionen+Check"
FOLDER_ID = "1BaKFsiqVVOP3uOrYDYXV4PPnFnWZBnjL"
GOOGLE_SHEETS_MIME_TYPE = "application/vnd.google-apps.spreadsheet"
OPEN_TAB = "Offene Positionen+Check"
CLOSED_TAB = "Geschlossene Positionen"
OUTPUT_FILE = Path("Benchmark_Live.txt")
# Filled once per calculation by the process-wide shared Yahoo max-history cache.
# A missing key falls back to the existing independently quality-gated fetch.
_BENCHMARK_SHARED_HISTORY_PREFETCH: dict[str, pd.DataFrame] = {}
_BENCHMARK_SQLITE_LOAD_TIMINGS: dict[str, dict[str, float | str]] = {}

OPEN_REQUIRED_COLUMNS = {
    "Ticker", "Name", "Status", "Einstiegsdatum", "Einstieg",
    "Aktueller_Kurs", "Performance_Seit_Einstieg%", "Richtung",
}
CLOSED_REQUIRED_COLUMNS = {
    "Ticker", "Name", "Status", "Einstiegsdatum", "Einstieg",
    "Ausstiegsdatum", "Ausstiegskurs", "Richtung",
}


def _norm_num(value):
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        text = str(value).strip().replace("%", "")
        if not text or text.lower() == "nan":
            return None
        if "," in text and "." in text:
            text = text.replace(".", "").replace(",", ".")
        elif "," in text:
            text = text.replace(",", ".")
        number = float(text)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_date(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    for dayfirst in (True, False):
        try:
            return pd.to_datetime(text, dayfirst=dayfirst, errors="raise").date()
        except Exception:
            pass
    return None


def _unavailable_close_series(ticker: str, reason_code: str) -> pd.Series:
    series = pd.Series(dtype=float)
    series.attrs["ohlcv_quality"] = {
        "ticker": str(ticker).strip().upper(),
        "quality_status": "UNAVAILABLE",
        "reason_codes": [str(reason_code).strip().upper()],
    }
    return series


def _load_sqlite_close(ticker: str, start: dt.date, end: dt.date) -> pd.Series | None:
    """Return a validated SQLite close series, or None when no usable cache exists."""
    global _BENCHMARK_SQLITE_LOAD_TIMINGS
    db_path = Path(os.environ.get("NMM_HISTORICAL_OHLCV_DB", "historical_ohlcv.sqlite"))
    if not db_path.is_file():
        _BENCHMARK_SQLITE_LOAD_TIMINGS[str(ticker).strip().upper()] = {
            "sql_seconds": 0.0, "quality_gate_seconds": 0.0, "quality_status": "NO_DB"
        }
        return None
    try:
        from historical_ohlcv import load_recent_history
        from ohlcv_quality_gate import apply_ohlcv_quality_gate, historical_frame_as_of

        # The benchmark only uses the current 252-session quality window.
        # Reading and validating the entire multi-year history for every one
        # of ~50 positions was the dominant 22m58s bottleneck in run #1496.
        # Reuse the repository's existing raw recent-history loader, then run
        # the same strict central gate once over the unchanged 252-session
        # policy. No data is filled, estimated, or exempted.
        sql_started = time.perf_counter()
        recent = load_recent_history(ticker, db_path=db_path, window_sessions=252)
        sql_seconds = time.perf_counter() - sql_started
        if recent.empty:
            _BENCHMARK_SQLITE_LOAD_TIMINGS[str(ticker).strip().upper()] = {
                "sql_seconds": sql_seconds, "quality_gate_seconds": 0.0, "quality_status": "NO_DATA"
            }
            print(
                "BENCHMARK-SQLITE-LOAD | "
                f"ticker={str(ticker).strip().upper()} | rows=0 | "
                f"sql_seconds={sql_seconds:.3f} | quality_gate_seconds=0.000 | quality_status=NO_DATA"
            )
            return None
        quality_started = time.perf_counter()
        cached, quality = apply_ohlcv_quality_gate(
            recent, ticker, window_sessions=252,
            require_structure=False, preserve_expected_sessions=True,
            full_history=False, as_of=historical_frame_as_of(recent, ticker),
        )
        quality_seconds = time.perf_counter() - quality_started
        _BENCHMARK_SQLITE_LOAD_TIMINGS[str(ticker).strip().upper()] = {
            "sql_seconds": sql_seconds, "quality_gate_seconds": quality_seconds,
            "quality_status": str(quality.quality_status),
        }
        cached.attrs["ohlcv_quality"] = quality.to_dict()
        print(
            "BENCHMARK-SQLITE-LOAD | "
            f"ticker={str(ticker).strip().upper()} | rows={len(recent)} | "
            f"sql_seconds={sql_seconds:.3f} | "
            f"quality_gate_seconds={quality_seconds:.3f} | "
            f"quality_status={quality.quality_status}"
        )
        cached.attrs["history_sources"] = recent.attrs.get("history_sources", {})
        cached.attrs["benchmark_sql_seconds"] = sql_seconds
        cached.attrs["benchmark_quality_gate_seconds"] = quality_seconds
        cached_quality = cached.attrs.get("ohlcv_quality", {}) if hasattr(cached, "attrs") else {}
        cached_status = str(cached_quality.get("quality_status", "UNVERIFIABLE")).upper()
        if cached.empty or cached_status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
            return None
        cached.index = pd.to_datetime(cached.index, errors="coerce")
        cached = cached.loc[~cached.index.isna()].sort_index()
        cached = cached.loc[
            (cached.index.date >= start) & (cached.index.date <= end)
        ]
        if "Close" not in cached.columns or cached.empty:
            return None
        series = pd.to_numeric(cached["Close"], errors="coerce").dropna().copy()
        if series.empty:
            return None
        series.attrs["ohlcv_quality"] = cached_quality
        series.attrs["benchmark_history_source"] = f"SQLite:{db_path.name}"
        series.attrs["history_sources"] = cached.attrs.get("history_sources", {})
        series.attrs["benchmark_sql_seconds"] = float(cached.attrs.get("benchmark_sql_seconds", 0.0))
        series.attrs["benchmark_quality_gate_seconds"] = float(cached.attrs.get("benchmark_quality_gate_seconds", 0.0))
        return series
    except Exception as exc:
        _BENCHMARK_SQLITE_LOAD_TIMINGS[str(ticker).strip().upper()] = {
            "sql_seconds": float(locals().get("sql_seconds", 0.0)),
            "quality_gate_seconds": float(locals().get("quality_seconds", 0.0)),
            "quality_status": f"ERROR:{type(exc).__name__}",
        }
        print(
            f"BENCHMARK-SQLITE-CACHE={ticker} | UNAVAILABLE | "
            f"{type(exc).__name__}: {exc}"
        )
        return None


def _download_close(ticker: str, start: dt.date, end: dt.date) -> pd.Series:
    """Lädt Schlusskurse robust für einen Zeitraum.

    Ein vorhandener, quality-gated SQLite-Verlauf ist die primäre Datenbasis.
    Danach wird der einmalige Shared-Market-Cache-Batch genutzt; nur für dort
    fehlende Ticker bleibt der direkte Yahoo-Einzelabruf als Fallback. Alle
    Pfade bleiben am unveränderten OHLCV-Quality-Gate gebunden.
    """
    cached_series = _load_sqlite_close(ticker, start, end)
    if cached_series is not None:
        return cached_series

    end_exclusive = end + dt.timedelta(days=3)
    shared_history = _BENCHMARK_SHARED_HISTORY_PREFETCH.get(ticker)
    if shared_history is not None:
        data = shared_history.copy()
        history_source = "Yahoo Finance shared market_cache"
        if data.empty:
            quality = getattr(data, "attrs", {}).get("ohlcv_quality", {})
            reasons = quality.get("reason_codes", []) if isinstance(quality, dict) else []
            reason = str(reasons[0]) if reasons else "SHARED_MARKET_CACHE_UNAVAILABLE"
            blocked = _unavailable_close_series(ticker, reason)
            if isinstance(quality, dict):
                blocked.attrs["ohlcv_quality"] = quality
            blocked.attrs["benchmark_history_source"] = history_source
            return blocked
    else:
        # Only tickers absent from the shared batch reach this single-ticker
        # fallback. It remains quality-gated below and is explicitly logged.
        print(f"BENCHMARK-SHARED-CACHE-MISS={ticker} | direct Yahoo fallback")
        data = yf.download(
            ticker,
            start=start.isoformat(),
            end=end_exclusive.isoformat(),
            progress=False,
            auto_adjust=False,
            actions=False,
            threads=False,
        )
        history_source = "Yahoo Finance (yfinance direct fallback)"
    if data is None or data.empty:
        return _unavailable_close_series(ticker, "MARKET_DATA_EMPTY")

    if isinstance(data.columns, pd.MultiIndex):
        if ticker in data.columns.get_level_values(0):
            frame = data.xs(ticker, axis=1, level=0, drop_level=True).copy()
        elif ticker in data.columns.get_level_values(1):
            frame = data.xs(ticker, axis=1, level=1, drop_level=True).copy()
        else:
            return _unavailable_close_series(ticker, "TICKER_NOT_PRESENT_IN_DOWNLOAD")
    else:
        frame = data.copy()

    # Benchmark-Performance darf keine Rohdaten-Luecke unbemerkt ueberspringen.
    # Das Ende des angeforderten historischen Fensters ist ein eigener
    # reproduzierbarer Stichtag und darf nicht gegen den heutigen Cutoff
    # geprueft werden.
    from ohlcv_quality_gate import (
        apply_ohlcv_quality_gate, _calendar_sessions, _last_completed_session_date,
    )
    frame.index = pd.to_datetime(frame.index, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    frame = frame.loc[(frame.index.date >= start) & (frame.index.date <= end)].copy()
    now_utc = dt.datetime.now(dt.timezone.utc)
    if end >= now_utc.date():
        # A pre-close workflow run must use the last session actually completed
        # at retrieval time, not the current calendar date's unfinished bar.
        as_of = pd.Timestamp(now_utc)
    else:
        # Historical windows are evaluated after their requested end date.
        as_of = pd.Timestamp(end) + pd.Timedelta(days=1, hours=12)
        as_of = as_of.tz_localize("UTC")
    completed_end = _last_completed_session_date(ticker, as_of=as_of)
    expected = (
        _calendar_sessions(ticker, start.isoformat(), completed_end)
        if completed_end and completed_end >= start.isoformat() else None
    )
    if not expected:
        blocked = pd.Series(dtype=float)
        blocked.attrs["ohlcv_quality"] = {
            "ticker": ticker, "quality_status": "INCOMPLETE",
            "reason_codes": ["HISTORICAL_BENCHMARK_CALENDAR_UNAVAILABLE"],
            "rule_version": "1.4",
        }
        blocked.attrs["benchmark_history_source"] = history_source
        return blocked
    window_sessions = min(252, len(expected))
    gated, quality = apply_ohlcv_quality_gate(
        frame, ticker, window_sessions=window_sessions,
        preserve_expected_sessions=True, full_history=True,
        require_structure=False, as_of=as_of,
    )
    if quality.quality_status == "INCOMPLETE" or "Close" not in gated.columns:
        blocked = pd.Series(dtype=float)
        blocked.attrs["ohlcv_quality"] = quality.to_dict()
        blocked.attrs["benchmark_history_source"] = history_source
        return blocked

    series = pd.to_numeric(gated["Close"], errors="coerce")
    series.index = pd.to_datetime(series.index).tz_localize(None)
    series.attrs["ohlcv_quality"] = quality.to_dict()
    series.attrs["benchmark_history_source"] = history_source
    return series


def _valid_price(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def _price_on_or_after(series: pd.Series, date: dt.date):
    if series.empty:
        return None, None
    candidates = series.loc[series.index.date >= date]
    if candidates.empty or not _valid_price(candidates.iloc[0]):
        return None, None
    idx = candidates.index[0]
    return float(candidates.iloc[0]), idx.date()


def _price_on_or_before(series: pd.Series, date: dt.date):
    if series.empty:
        return None, None
    candidates = series.loc[series.index.date <= date]
    if candidates.empty or not _valid_price(candidates.iloc[-1]):
        return None, None
    idx = candidates.index[-1]
    return float(candidates.iloc[-1]), idx.date()


def _standalone_benchmark_return(series: pd.Series, start_date: dt.date, end_date: dt.date):
    """Return the benchmark's own period return, independent of system-position histories.

    This value is not a paired system-vs-benchmark comparison. It is publishable
    only when the benchmark series itself passes the central OHLCV quality gate
    and both period endpoints can be resolved from that series.
    """
    quality_status, _ = _ohlcv_quality_info(series)
    if quality_status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
        return None, None, None, quality_status
    start_price, actual_start = _price_on_or_after(series, start_date)
    end_price, actual_end = _price_on_or_before(series, end_date)
    if (not _valid_price(start_price) or not _valid_price(end_price)
            or actual_start is None or actual_end is None or actual_start > actual_end):
        return None, actual_start, actual_end, "ENDPOINTS_UNAVAILABLE"
    value = _system_return(start_price, end_price)
    return value, actual_start, actual_end, "AVAILABLE" if value is not None else "INVALID_RETURN"


def _system_return(start_price, end_price, short=False):
    if not _valid_price(start_price) or not _valid_price(end_price):
        return None
    value = ((float(start_price) / float(end_price) - 1.0) if short
             else (float(end_price) / float(start_price) - 1.0)) * 100.0
    return value if math.isfinite(value) else None


def _ohlcv_quality_info(series):
    quality = series.attrs.get("ohlcv_quality") if hasattr(series, "attrs") else None
    if not isinstance(quality, dict):
        status = "UNAVAILABLE" if getattr(series, "empty", True) else "UNVERIFIABLE"
        return status, ["QUALITY_METADATA_UNAVAILABLE"]
    status = str(quality.get("quality_status", "UNVERIFIABLE")).strip().upper()
    reasons = quality.get("reason_codes", [])
    if not isinstance(reasons, (list, tuple)):
        reasons = [str(reasons)]
    return status, [str(reason).strip().upper() for reason in reasons if str(reason).strip()]


def _is_options_position(row):
    def _cell_text(value):
        if value is None:
            return ""
        try:
            if bool(pd.isna(value)):
                return ""
        except (TypeError, ValueError):
            pass
        return str(value).strip()

    product_type = _cell_text(row.get("Produkt_Typ", "")).casefold()
    option_wkn = _cell_text(row.get("OS_WKN", ""))

    # A populated OS_WKN is the strongest instrument-specific indicator.
    # Do not let a conflicting/NaN Produkt_Typ override it: otherwise the
    # underlying ticker could be mistaken for an independently priced asset.
    if option_wkn:
        return True
    return any(token in product_type for token in ("optionsschein", "option", "warrant", "hebelprodukt"))


def _position_identity(ticker, entry_date, entry_price, direction, status, exit_date):
    raw = "|".join((ticker, entry_date.isoformat() if entry_date else "",
                    f"{entry_price:.12g}" if _valid_price(entry_price) else "",
                    direction, status, exit_date.isoformat() if exit_date else ""))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _fmt(value):
    if value is None:
        return "n/a"
    return f"{value:+.2f}%".replace(".", ",")


def _sheet_values_to_frame(values, tab_name, required_columns):
    """Wandelt den Google-Sheet-Aufbau (Titelzeile, Header, Daten) sicher in ein DataFrame um."""
    if not values or len(values) < 2:
        raise RuntimeError(f"Google-Sheet-Tab '{tab_name}' enthält keine Titel-/Headerstruktur.")
    headers = [str(value).strip() for value in values[1]]
    if not headers or any(not value for value in headers):
        raise RuntimeError(f"Google-Sheet-Tab '{tab_name}' besitzt leere Headerfelder.")
    if len(headers) != len(set(headers)):
        raise RuntimeError(f"Google-Sheet-Tab '{tab_name}' besitzt doppelte Spaltennamen.")
    missing = sorted(required_columns - set(headers))
    if missing:
        raise RuntimeError(
            f"Google-Sheet-Tab '{tab_name}' hat nicht das erwartete Schema; "
            f"fehlende Spalten: {', '.join(missing)}."
        )
    records = []
    for row_number, raw in enumerate(values[2:], start=3):
        if not any(str(value).strip() for value in raw if value is not None):
            continue
        padded = list(raw[:len(headers)]) + [""] * max(0, len(headers) - len(raw))
        records.append(dict(zip(headers, padded)))
    return pd.DataFrame(records, columns=headers)


def _combine_position_tabs(open_values, closed_values):
    """Kombiniert ausschließlich offene Tab-1-Daten mit der archivierten Tab-2-Historie."""
    open_df = _sheet_values_to_frame(open_values, OPEN_TAB, OPEN_REQUIRED_COLUMNS)
    closed_df = _sheet_values_to_frame(closed_values, CLOSED_TAB, CLOSED_REQUIRED_COLUMNS)

    if not open_df.empty:
        statuses = open_df["Status"].astype(str).str.strip().str.lower()
        if not statuses.eq("offen").all():
            bad = sorted(set(open_df.loc[~statuses.eq("offen"), "Status"].astype(str)))
            raise RuntimeError(
                f"Google-Sheet-Tab '{OPEN_TAB}' enthält nicht-offene Statuswerte: {bad[:5]}."
            )
        directions = open_df["Richtung"].astype(str).str.strip().str.lower()
        if not directions.isin({"long", "short"}).all():
            bad_tickers = open_df.loc[~directions.isin({"long", "short"}), "Ticker"].astype(str).tolist()
            raise RuntimeError(
                "Google-Sheet-Tab 1 enthält fehlende/ungültige Richtung Long/Short "
                f"für: {bad_tickers[:10]}. Benchmark wird sicherheitshalber abgebrochen."
            )

    if not closed_df.empty:
        statuses = closed_df["Status"].astype(str).str.strip().str.lower()
        if not statuses.isin({"gestoppt", "verkauft"}).all():
            bad = sorted(set(closed_df.loc[~statuses.isin({"gestoppt", "verkauft"}), "Status"].astype(str)))
            raise RuntimeError(
                f"Google-Sheet-Tab '{CLOSED_TAB}' enthält unerwartete Statuswerte: {bad[:5]}."
            )
        directions = closed_df["Richtung"].astype(str).str.strip().str.lower()
        if not directions.isin({"long", "short"}).all():
            bad_tickers = closed_df.loc[~directions.isin({"long", "short"}), "Ticker"].astype(str).tolist()
            raise RuntimeError(
                "Google-Sheet-Tab 2 enthält fehlende/ungültige Richtung Long/Short "
                f"für: {bad_tickers[:10]}."
            )

    # Das offene Ausgabe-Tab enthält Steuerungsart, aber keine Ideen_Quelle.
    # Keine fachlich andere Spalte als Ideen_Quelle ausgeben oder umdeuten.
    if "Ideen_Quelle" not in open_df.columns:
        open_df["Ideen_Quelle"] = ""
    for column in ("Ausstiegsdatum", "Ausstiegskurs"):
        if column not in open_df.columns:
            open_df[column] = ""

    # Archivdaten besitzen Ideen_Quelle bereits. Tab-1-/Tab-2-Schema wird vereinheitlicht,
    # ohne bestehende Archivwerte zu überschreiben.
    combined = pd.concat([open_df, closed_df], ignore_index=True, sort=False)
    if combined.empty:
        return pd.DataFrame()
    return combined


def _load_positions():
    """Lädt den Benchmark-Datenbestand ausschließlich aus dem produktiven Google-Drive-Master."""
    token = os.getenv("GDRIVE_TOKEN")
    if not token:
        raise RuntimeError("GDRIVE_TOKEN fehlt; lokaler CSV-Fallback ist bewusst deaktiviert.")

    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build
    except Exception as exc:
        raise RuntimeError(f"Google-API-Bibliotheken sind nicht verfügbar: {exc}") from exc

    try:
        info = json.loads(token)
        credentials = Credentials.from_authorized_user_info(info)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        if not credentials.valid:
            raise RuntimeError("GDRIVE_TOKEN ist nach Laden/Refresh nicht gültig.")
    except Exception as exc:
        raise RuntimeError(f"GDRIVE_TOKEN konnte nicht verwendet werden: {exc}") from exc

    drive = build("drive", "v3", credentials=credentials, cache_discovery=False)
    sheets = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    query = (
        f"name='{DRIVE_NAME}' and '{FOLDER_ID}' in parents and trashed=false "
        f"and mimeType='{GOOGLE_SHEETS_MIME_TYPE}'"
    )
    matches = drive.files().list(
        q=query, fields="files(id,name,mimeType)"
    ).execute().get("files", [])
    matches = [
        item for item in matches
        if item.get("name") == DRIVE_NAME
        and item.get("mimeType") == GOOGLE_SHEETS_MIME_TYPE
    ]
    if len(matches) != 1:
        raise RuntimeError(
            "Google-Drive-Master nicht eindeutig: erwartet genau eine Datei "
            f"'{DRIVE_NAME}' im konfigurierten Projektordner, gefunden: {len(matches)}."
        )
    spreadsheet_id = matches[0]["id"]

    open_values = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Offene Positionen+Check'!A:AZ",
    ).execute().get("values", [])
    closed_values = sheets.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range="'Geschlossene Positionen'!A:AA",
    ).execute().get("values", [])
    positions = _combine_position_tabs(open_values, closed_values)
    print(
        "BENCHMARK-DATENQUELLE: Google Drive | "
        f"offen={sum(positions.get('Status', pd.Series(dtype=str)).astype(str).str.strip().str.lower() == 'offen')}, "
        f"historisch={sum(positions.get('Status', pd.Series(dtype=str)).astype(str).str.strip().str.lower().isin({'gestoppt','verkauft'}))}"
    )
    return positions


def calculate_benchmark():
    benchmark_started = time.perf_counter()
    df = _load_positions()
    report_date = dt.datetime.now().date()
    # Der Berichtstag ist der dynamische Bewertungsstichtag, sobald der
    # fest definierte Systemstart erreicht ist. Vor dem Systemstart bleibt
    # der Bewertungsstichtag auf dem Startdatum begrenzt.
    valuation_date = max(report_date, STICHTAG)
    empty_history = pd.Series(dtype=float)
    expected = []
    benchmark_rows = []
    seen = set()

    for source_index, row in df.iterrows():
        ticker = str(row.get("Ticker", "") or "").strip().upper()
        if ticker == BENCHMARK_TICKER:
            benchmark_rows.append({
                "ticker": ticker, "source_index": str(source_index),
                "reason": "benchmark_reference_not_system_trade",
            })
            continue
        status = str(row.get("Status", "") or "").strip().casefold()
        direction = str(row.get("Richtung", "") or "").strip().casefold()
        entry_date = _parse_date(row.get("Einstiegsdatum"))
        exit_date = _parse_date(row.get("Ausstiegsdatum"))
        entry_raw = row.get("Einstieg")
        entry = _norm_num(entry_raw)
        identity_seed = _position_identity(ticker, entry_date, entry, direction, status, exit_date)
        identity = hashlib.sha256(f"{identity_seed}|{source_index}".encode("utf-8")).hexdigest()[:16]
        item = {
            "source_index": str(source_index), "ticker": ticker,
            "name": str(row.get("Name", ticker or "[ohne Ticker]")).strip(),
            "entry_date": entry_date, "exit_date": exit_date, "entry": entry,
            "status": status, "direction": direction, "identity": identity,
            "quelle": str(row.get("Ideen_Quelle", "") or "").strip() or str(row.get("Steuerungsart", "") or "").strip() or "Nicht angegeben",
            "row": row, "reasons": [], "out_of_scope": False,
        }
        reasons = item["reasons"]
        if not ticker or ticker == "NAN": reasons.append("missing_or_invalid_ticker")
        if entry_date is None: reasons.append("missing_or_invalid_entry_date")
        if entry_raw is not None and str(entry_raw).strip() and not _valid_price(entry):
            reasons.append("invalid_entry_price")
        if status not in {"offen", "gestoppt", "verkauft"}: reasons.append("missing_or_invalid_position_status")
        if direction not in {"long", "short"}: reasons.append("missing_or_invalid_direction")
        exit_raw = row.get("Ausstiegskurs")
        if status in {"gestoppt", "verkauft"} and exit_date is None: reasons.append("missing_or_invalid_exit_date")
        if status in {"gestoppt", "verkauft"} and exit_raw is not None and str(exit_raw).strip() and not _valid_price(_norm_num(exit_raw)):
            reasons.append("invalid_exit_price")
        if entry_date and entry_date > valuation_date:
            reasons.append("entry_date_after_valuation_date")
            item["out_of_scope"] = True
        if exit_date and exit_date > valuation_date: reasons.append("exit_date_after_valuation_date")
        if exit_date and exit_date < STICHTAG:
            reasons.append("position_closed_before_benchmark_start")
            if status in {"gestoppt", "verkauft"}:
                item["out_of_scope"] = True
        if _is_options_position(row):
            reasons.append("optionsschein_without_time_compatible_own_close_series")
        key = (ticker, entry_date, entry, direction, status, exit_date)
        if key in seen: reasons.append("duplicate_position_identity")
        else: seen.add(key)
        # A trade closed before the benchmark start is out of scope, not an
        # invalidly ordered trade. Only exit-before-entry is a chronology error.
        if entry_date and exit_date and exit_date < entry_date:
            reasons.append("invalid_position_date_order")
        if not reasons:
            active_from = max(entry_date, STICHTAG)
            active_to = exit_date if status in {"gestoppt", "verkauft"} else valuation_date
            if active_to < active_from:
                reasons.append("position_outside_benchmark_period")
            else:
                item["active_from"], item["active_to"] = active_from, active_to
                item["short"] = direction == "short"
        expected.append(item)

    eligible_tickers = sorted({x["ticker"] for x in expected if not x["reasons"] and x["ticker"]})
    histories = {}
    requested_history_tickers = sorted(set(eligible_tickers) | {BENCHMARK_TICKER})
    history_start = STICHTAG - dt.timedelta(days=5)
    global _BENCHMARK_SHARED_HISTORY_PREFETCH, _BENCHMARK_SQLITE_LOAD_TIMINGS
    _BENCHMARK_SHARED_HISTORY_PREFETCH = {}
    _BENCHMARK_SQLITE_LOAD_TIMINGS = {}

    # SQLite is the preferred local source. Inspect it before invoking the
    # shared Yahoo batch: the previous order fetched period=max for every
    # position even when a validated SQLite series already covered the window.
    sqlite_started = time.perf_counter()
    sqlite_histories = {}
    unresolved_tickers = []
    sqlite_query_seconds = 0.0
    sqlite_quality_seconds = 0.0
    for ticker in requested_history_tickers:
        cached_series = _load_sqlite_close(ticker, history_start, valuation_date)
        timing = _BENCHMARK_SQLITE_LOAD_TIMINGS.get(ticker, {})
        sqlite_query_seconds += float(timing.get("sql_seconds", 0.0))
        sqlite_quality_seconds += float(timing.get("quality_gate_seconds", 0.0))
        if cached_series is not None:
            sqlite_histories[ticker] = cached_series
        else:
            unresolved_tickers.append(ticker)
    sqlite_seconds = time.perf_counter() - sqlite_started
    print(
        "BENCHMARK-SQLITE-PREFLIGHT | "
        f"requested={len(requested_history_tickers)} | hits={len(sqlite_histories)} | "
        f"unresolved={len(unresolved_tickers)} | seconds={sqlite_seconds:.3f} | "
        f"sql_seconds={sqlite_query_seconds:.3f} | "
        f"quality_gate_seconds={sqlite_quality_seconds:.3f}"
    )

    # Only symbols without a validated SQLite history reach the shared Yahoo
    # cache. The existing per-symbol quality gate and direct fallback remain
    # unchanged; no missing price is estimated or filled.
    if unresolved_tickers:
        batch_started = time.perf_counter()
        try:
            from market_cache import get_yf_histories
            shared_prefetch = get_yf_histories(unresolved_tickers)
            if isinstance(shared_prefetch, dict):
                _BENCHMARK_SHARED_HISTORY_PREFETCH = shared_prefetch
            print(
                "BENCHMARK-SHARED-CACHE-BATCH | "
                f"requested={len(unresolved_tickers)} | "
                f"available={len(_BENCHMARK_SHARED_HISTORY_PREFETCH)} | "
                f"missing={len(set(unresolved_tickers) - set(_BENCHMARK_SHARED_HISTORY_PREFETCH))} | "
                f"seconds={time.perf_counter() - batch_started:.3f}"
            )
        except Exception as cache_exc:
            print(
                "BENCHMARK-SHARED-CACHE-BATCH=UNAVAILABLE | "
                f"{type(cache_exc).__name__}: {cache_exc} | "
                f"seconds={time.perf_counter() - batch_started:.3f}"
            )
            _BENCHMARK_SHARED_HISTORY_PREFETCH = {}
    else:
        print("BENCHMARK-SHARED-CACHE-BATCH | skipped=all histories supplied by validated SQLite")

    # EUNL.DE is always included above so the actual latest benchmark close is
    # available even when no system position qualifies for the trade comparison.
    for ticker in requested_history_tickers:
        try:
            histories[ticker] = (
                sqlite_histories[ticker]
                if ticker in sqlite_histories
                else _download_close(ticker, history_start, valuation_date)
            )
        except Exception as exc:
            print(f"WARNUNG: Benchmark-Kursdaten für {ticker} nicht ladbar: {exc}")
            histories[ticker] = empty_history.copy()
    benchmark_hist = histories.get(BENCHMARK_TICKER, empty_history)
    _, benchmark_last_close_date = _price_on_or_before(
        benchmark_hist, valuation_date
    )
    # The standalone EUNL.DE period return is independent of every system
    # instrument's OHLCV history. A missing PPFD.SG (or any other constituent)
    # can invalidate the paired basket comparison, but cannot erase a valid
    # benchmark-only result.
    standalone_benchmark_pct, standalone_benchmark_start_date, standalone_benchmark_end_date, standalone_benchmark_status = (
        _standalone_benchmark_return(benchmark_hist, STICHTAG, valuation_date)
    )

    missing_start, missing_end, missing_bench_start, missing_bench_end = [], [], [], []
    trade_results = []
    for item in expected:
        if item["reasons"]:
            continue
        row, ticker = item["row"], item["ticker"]
        hist = histories.get(ticker, empty_history)
        entry_date, exit_date = item["entry_date"], item["exit_date"]
        system_quality_status, system_quality_reasons = _ohlcv_quality_info(hist)
        benchmark_quality_status, benchmark_quality_reasons = _ohlcv_quality_info(benchmark_hist)
        item["system_quality_status"] = system_quality_status
        item["system_quality_reasons"] = system_quality_reasons
        item["benchmark_quality_status"] = benchmark_quality_status
        item["benchmark_quality_reasons"] = benchmark_quality_reasons
        if system_quality_status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
            item["reasons"].append(f"system_quality_{system_quality_status.lower()}")
            item["reasons"].extend(
                f"system_quality_{code.lower()}" for code in system_quality_reasons
            )
        if benchmark_quality_status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
            item["reasons"].append(f"benchmark_quality_{benchmark_quality_status.lower()}")
            item["reasons"].extend(
                f"benchmark_quality_{code.lower()}" for code in benchmark_quality_reasons
            )

        if entry_date < STICHTAG:
            start_price, start_date = _price_on_or_after(hist, STICHTAG)
        else:
            start_price = item["entry"]
            start_date = entry_date if _valid_price(start_price) else None
            if not _valid_price(start_price):
                start_price, start_date = _price_on_or_after(hist, entry_date)

        if item["status"] in {"gestoppt", "verkauft"}:
            end_price = _norm_num(row.get("Ausstiegskurs"))
            end_date = exit_date if _valid_price(end_price) else None
            if not _valid_price(end_price):
                end_price, end_date = _price_on_or_before(hist, exit_date)
        else:
            # Uses the last close returned by the instrument's completed-session calendar.
            end_price, end_date = _price_on_or_before(hist, valuation_date)

        if not _valid_price(start_price) or start_date is None:
            missing_start.append(item["identity"])
            item["reasons"].append("missing_system_start_price")
        if not _valid_price(end_price) or end_date is None:
            missing_end.append(item["identity"])
            item["reasons"].append("missing_system_end_price")

        # Check benchmark endpoints independently, even when the instrument
        # endpoint is missing. This keeps system and benchmark data gaps separate.
        benchmark_start_target = start_date or item["active_from"]
        benchmark_end_target = end_date or item["active_to"]
        bench_start, bench_start_date = _price_on_or_after(benchmark_hist, benchmark_start_target)
        if not _valid_price(bench_start) or bench_start_date is None:
            missing_bench_start.append(item["identity"])
            item["reasons"].append("missing_benchmark_start_price")
        bench_end, bench_end_date = _price_on_or_before(benchmark_hist, benchmark_end_target)
        if not _valid_price(bench_end) or bench_end_date is None:
            missing_bench_end.append(item["identity"])
            item["reasons"].append("missing_benchmark_end_price")
        if bench_start_date and bench_end_date and bench_start_date > bench_end_date:
            item["reasons"].append("benchmark_dates_not_chronological")
        if item["reasons"]:
            continue

        system_return = _system_return(start_price, end_price, short=item["short"])
        benchmark_return = _system_return(bench_start, bench_end)
        if system_return is None: item["reasons"].append("invalid_system_return")
        if benchmark_return is None: item["reasons"].append("invalid_benchmark_return")
        if item["reasons"]:
            continue
        item.update({
            "system_start": float(start_price), "system_end": float(end_price),
            "system_start_date": start_date, "system_end_date": end_date,
            "benchmark_start": float(bench_start), "benchmark_end": float(bench_end),
            "benchmark_start_date": bench_start_date, "benchmark_end_date": bench_end_date,
            "system": system_return, "benchmark": benchmark_return,
            "delta": system_return - benchmark_return,
        })
        trade_results.append(item)

    out_of_scope_positions = [x for x in expected if x["out_of_scope"]]
    out_of_scope_count = len(out_of_scope_positions)
    expected_count = len(expected) - out_of_scope_count
    calculated_count = len(trade_results)
    excluded = [x for x in expected if not x["out_of_scope"] and x["reasons"]]
    excluded_count = len(excluded)
    if expected_count > 0 and calculated_count == expected_count and excluded_count == 0:
        status = "fully"
    elif calculated_count > 0:
        status = "partial"
    else:
        status = "failed"
    ok = status == "fully"

    # Separate open basket; OS values may only come from OS-specific fields.
    offene = []
    for _, row in df.iterrows():
        ticker = str(row.get("Ticker", "") or "").strip().upper()
        if ticker in {"", "NAN", BENCHMARK_TICKER} or str(row.get("Status", "") or "").strip().casefold() != "offen":
            continue
        if _is_options_position(row):
            perf = _norm_num(row.get("OS_Performance%"))
            if perf is None:
                os_entry, os_mark = _norm_num(row.get("OS_Einstiegskurs")), _norm_num(row.get("OS_Aktueller_Kurs"))
                if _valid_price(os_entry) and _valid_price(os_mark):
                    perf = _system_return(os_entry, os_mark)
        else:
            perf = _norm_num(row.get("Performance_Seit_Einstieg%"))
            if perf is None:
                entry = _norm_num(row.get("Einstieg"))
                current, _ = _price_on_or_before(histories.get(ticker, empty_history), valuation_date)
                if _valid_price(entry) and _valid_price(current):
                    perf = _system_return(entry, current, short=str(row.get("Richtung", "")).strip().lower() == "short")
        if perf is not None and math.isfinite(perf):
            offene.append((ticker, str(row.get("Name", ticker)).strip(), perf))
    open_avg = sum(x[2] for x in offene) / len(offene) if offene else None

    if status == "fully" and trade_results:
        system_avg = sum(x["system"] for x in trade_results) / calculated_count
        benchmark_avg = sum(x["benchmark"] for x in trade_results) / calculated_count
        delta_avg = system_avg - benchmark_avg
        beat = sum(x["delta"] > 0 for x in trade_results)
        tied = sum(abs(x["delta"]) < 1e-9 for x in trade_results)
        loss = calculated_count - beat - tied
    else:
        # A partial subset is not a representative system-vs-MSCI result.
        # Keep the per-position exclusion evidence, but publish no aggregate
        # returns or better/worse counts from an incomplete population.
        system_avg = benchmark_avg = delta_avg = None
        beat = tied = loss = None

    benchmark_history_source = str(
        benchmark_hist.attrs.get("benchmark_history_source", "UNAVAILABLE")
        if hasattr(benchmark_hist, "attrs") else "UNAVAILABLE"
    )
    lines = [
        "LIVE-BENCHMARK vs. MSCI WORLD", "=" * 60,
        f"Berichtstag: {report_date.isoformat()}",
        f"Bewertungsstichtag: {valuation_date.isoformat()}",
        f"Letzter verfügbarer Börsenschluss (EUNL.DE): "
        f"{benchmark_last_close_date.isoformat() if benchmark_last_close_date else 'NICHT VERFÜGBAR'}",
        f"Start der Systemrechnung / Trading-Engine: {STICHTAG.strftime('%d.%m.%Y')}",
        f"Benchmark-Start: {STICHTAG.isoformat()}",
        f"Benchmark-Ende: {valuation_date.isoformat()}",
        f"Benchmark-Zeitraum: {STICHTAG.isoformat()} bis {valuation_date.isoformat()}",
        f"Benchmark: {BENCHMARK_NAME} | Ticker: {BENCHMARK_TICKER}",
        f"Benchmark-Datenbasis: {benchmark_history_source}",
        (f"Benchmark-Performance (EUNL.DE, eigenständiger Zeitraum): {_fmt(standalone_benchmark_pct)}"
         if standalone_benchmark_pct is not None
         else "Benchmark-Performance (EUNL.DE, eigenständiger Zeitraum): NICHT VERFÜGBAR"),
        f"Benchmark-Eigenstatus: {standalone_benchmark_status}; Zeitraum={standalone_benchmark_start_date.isoformat() if standalone_benchmark_start_date else 'n/a'} bis {standalone_benchmark_end_date.isoformat() if standalone_benchmark_end_date else 'n/a'}",
        "Methode: gleichgewichteter Trade-/Signalvergleich; arithmetischer Mittelwert der Einzelrenditen; kein Backtest.",
        "EUNL.DE selbst ist aus dem Systemkorb ausgeschlossen, damit der Benchmark nicht mit sich selbst verglichen wird.",
        f"Benchmark-Vollständigkeit: status={status}; expected={expected_count}; calculated={calculated_count}; excluded={excluded_count}; out_of_scope={out_of_scope_count}",
        f"Benchmark-Status: {status}",
        f"Benchmark-ok: {'true' if ok else 'false'}",
        *([] if status == "fully" else [
            "Benchmark-Hinweis: Benchmark-Berechnung wegen fehlender aktueller, "
            "zeitlich kompatibler Kursdaten nicht möglich.",
        ]),
        f"Benchmark-Bewertungsstichtag: {valuation_date.isoformat()}",
        f"Benchmark-Positionen: expected={expected_count}; calculated={calculated_count}; excluded={excluded_count}; out_of_scope={out_of_scope_count}",
        f"Benchmark-Außerhalb-Bewertungszeitraum: {out_of_scope_count}",
        f"Benchmark-Referenzpositionen ausgeschlossen: {len(benchmark_rows)} (EUNL.DE bleibt ausschließlich Benchmark)",
        "", "AKTUELLER OFFENER KORB", "-" * 60,
        f"Ø Performance aktuell offener Positionen (ohne EUNL.DE): {_fmt(open_avg)}",
        f"Anzahl berücksichtigter offener Positionen: {len(offene)}",
        "", f"LIVE-SYSTEM SEIT {STICHTAG.strftime('%d.%m.%Y')} BIS {valuation_date.strftime('%d.%m.%Y')}", "-" * 60,
        (f"Ø System-Performance: {_fmt(system_avg)}" if status == "fully"
         else "Ø System-Performance: NICHT VERFÜGBAR"),
        (f"Ø MSCI-World-Performance im jeweils gleichen Zeitraum: {_fmt(benchmark_avg)}" if status == "fully"
         else "Ø MSCI-World-Performance im jeweils gleichen Zeitraum: NICHT VERFÜGBAR"),
        (f"Out-/Underperformance: {_fmt(delta_avg)}" if status == "fully"
         else "Out-/Underperformance: NICHT VERFÜGBAR"),
        (f"Positionen besser als MSCI World: {beat}/{calculated_count}" if status == "fully"
         else "Positionen besser als MSCI World: NICHT VERFÜGBAR (Benchmark unvollständig)"),
        (f"Positionen schlechter als MSCI World: {loss}/{calculated_count}" if status == "fully"
         else "Positionen schlechter als MSCI World: NICHT VERFÜGBAR (Benchmark unvollständig)"),
        (f"Positionen gleichauf: {tied}/{calculated_count}" if status == "fully"
         else "Positionen gleichauf: NICHT VERFÜGBAR (Benchmark unvollständig)"),
        "", "FEHLENDE PREISNACHWEISE", "-" * 60,
        "Benchmark-Fehlende-Startpreise: " + (",".join(missing_start) if missing_start else "KEINE"),
        "Benchmark-Fehlende-Endpreise: " + (",".join(missing_end) if missing_end else "KEINE"),
        "Benchmark-Fehlende-Benchmark-Startpreise: " + (",".join(missing_bench_start) if missing_bench_start else "KEINE"),
        "Benchmark-Fehlende-Benchmark-Endpreise: " + (",".join(missing_bench_end) if missing_bench_end else "KEINE"),
        "", "POSITIONSNACHWEIS", "-" * 60,
    ]
    for item in expected:
        row_status = (
            "out_of_scope" if item["out_of_scope"]
            else "calculated" if not item["reasons"] else "excluded"
        )
        reason = ",".join(item["reasons"]) if item["reasons"] else "none"
        date_fields = [
            ("system_start_date", "system_start_date"),
            ("system_end_date", "system_end_date"),
            ("benchmark_start_date", "benchmark_start_date"),
            ("benchmark_end_date", "benchmark_end_date"),
        ]
        date_text = "".join(
            f"; {label}={item[field].isoformat() if item.get(field) else 'n/a'}"
            for label, field in date_fields
        )
        quality_text = ""
        if item.get("system_quality_status"):
            quality_text = (
                f"; system_quality_status={item['system_quality_status']}"
                f"; system_quality_reasons={','.join(item['system_quality_reasons']) if item['system_quality_reasons'] else 'none'}"
                f"; benchmark_quality_status={item['benchmark_quality_status']}"
                f"; benchmark_quality_reasons={','.join(item['benchmark_quality_reasons']) if item['benchmark_quality_reasons'] else 'none'}"
            )
        direction_text = (
            f"; direction={'SHORT' if item['short'] else 'LONG'}"
            if row_status == "calculated" else ""
        )
        price_text = ""
        if row_status == "calculated" and status == "fully":
            price_text = (
                f"; system_start_price={item['system_start']:.10f}"
                f"; system_end_price={item['system_end']:.10f}"
                f"; benchmark_start_price={item['benchmark_start']:.10f}"
                f"; benchmark_end_price={item['benchmark_end']:.10f}"
                f"; system_return={item['system']:.10f}"
                f"; benchmark_return={item['benchmark']:.10f}"
                f"; delta={item['delta']:.10f}"
            )
        lines.append(
            f"Benchmark-Position: ticker={item['ticker'] or '[ohne Ticker]'}; "
            f"entry={item['entry_date'].isoformat() if item['entry_date'] else 'n/a'}; "
            f"exit={item['exit_date'].isoformat() if item['exit_date'] else 'n/a'}; "
            f"position_status={item['status']}; source_row={item['source_index']}; identity={item['identity']}; "
            f"status={row_status}; reason={reason}{date_text}{quality_text}{direction_text}{price_text}"
        )
    for item in benchmark_rows:
        lines.append(
            f"Benchmark-Referenzposition: ticker={item['ticker']}; "
            f"source_row={item['source_index']}; status=excluded; reason={item['reason']}"
        )
    if trade_results and status == "fully":
        lines += ["", "TRADE-DETAILS", "-" * 60]
        for item in trade_results:
            lines.append(
                f"{item['ticker']} | {item['direction'].title()} | {item['quelle']} | "
                f"{item['system_start_date'].strftime('%d.%m.%Y')}–{item['system_end_date'].strftime('%d.%m.%Y')} | "
                f"System {_fmt(item['system'])} | MSCI {_fmt(item['benchmark'])} | Delta {_fmt(item['delta'])}"
            )

    output_text = "\n".join(lines) + "\n"
    if OUTPUT_FILE:
        OUTPUT_FILE.write_text(output_text, encoding="utf-8")
    print(
        "BENCHMARK-CALCULATION-TOTAL | "
        f"status={status} | positions={len(df)} | "
        f"seconds={time.perf_counter() - benchmark_started:.3f}"
    )
    return {
        "text": output_text, "ok": ok, "status": status,
        "expected_count": expected_count, "calculated_count": calculated_count,
        "excluded_count": excluded_count,
        "out_of_scope_count": out_of_scope_count,
        "out_of_scope_positions": [
            {"ticker": x["ticker"], "entry_date": x["entry_date"].isoformat() if x["entry_date"] else None,
             "identity": x["identity"], "reasons": list(x["reasons"])} for x in out_of_scope_positions
        ],
        "excluded_positions": [
            {"ticker": x["ticker"], "entry_date": x["entry_date"].isoformat() if x["entry_date"] else None,
             "identity": x["identity"], "reasons": list(x["reasons"])} for x in excluded
        ],
        "benchmark_excluded_count": len(benchmark_rows),
        "missing_system_start_prices": list(missing_start),
        "missing_system_end_prices": list(missing_end),
        "missing_benchmark_start_prices": list(missing_bench_start),
        "missing_benchmark_end_prices": list(missing_bench_end),
        "report_date": report_date.isoformat(),
        "valuation_date": valuation_date.isoformat(),
        "benchmark_last_close_date": (
            benchmark_last_close_date.isoformat() if benchmark_last_close_date else None
        ),
        "open_count": len(offene), "trade_count": calculated_count,
        "open_avg": open_avg, "system_avg": system_avg,
        "benchmark_avg": benchmark_avg, "delta": delta_avg,
        "records": [
            {"ticker": x["ticker"], "identity": x["identity"],
             "system_start_date": x["system_start_date"].isoformat(),
             "system_end_date": x["system_end_date"].isoformat(),
             "benchmark_start_date": x["benchmark_start_date"].isoformat(),
             "benchmark_end_date": x["benchmark_end_date"].isoformat(),
             "system": x["system"], "benchmark": x["benchmark"]}
            for x in trade_results
        ],
    }


if __name__ == "__main__":
    result = calculate_benchmark()
    print(result["text"])
