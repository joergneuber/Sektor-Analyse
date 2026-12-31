"""
Persistente historische OHLCV-Datenbank fuer Neuber Macro & Markets.

Die Datenbank ist bewusst von market_cache.py getrennt:
- market_cache.py = kurzlebiger Workflow-Cache
- historical_ohlcv.sqlite = dauerhafter Research-/Backtest-Bestand

Standardquelle: yfinance/Yahoo Finance mit auto_adjust=False. Provider-Fallbacks
werden nach bestandenem Quality-Gate ebenfalls persistent gespeichert; die
tatsaechliche Quelle bleibt je Bar in bars.source nachvollziehbar. Der Loader ist inkrementell:
beim Erstaufbau werden fehlende Ticker mit period='max' geladen; danach werden
nur Ticker mit fehlendem/zu altem letzten Handelstag aktualisiert. Zusaetzlich
werden erkannte fehlende Handelstage im konfigurierten Lookback-Fenster
automatisch nachgeladen. Die Datenqualitaetspruefung vergleicht gespeicherte
Tage mit dem jeweiligen Handelskalender.

Die Tickerliste wird sicher per AST aus analyse.py gelesen. analyse.py wird dabei
NICHT importiert und daher auch nicht ausgefuehrt.
"""
from __future__ import annotations

import argparse
import csv
from contextlib import contextmanager
import ast
import datetime as dt
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Iterable, Iterator
from functools import lru_cache

import pandas as pd
from ohlcv_ticker import normalize_market_ticker as _normalize_market_ticker

DEFAULT_DB = Path(os.environ.get("NMM_HISTORICAL_OHLCV_DB", "historical_ohlcv.sqlite"))
DEFAULT_SOURCE_FILE = Path(os.environ.get("NMM_HISTORICAL_OHLCV_SOURCE", "analyse.py"))
DEFAULT_DYNAMIC_UNIVERSE = Path(os.environ.get("NMM_HISTORICAL_OHLCV_DYNAMIC_UNIVERSE", "historical_ohlcv_universe.json"))
DEFAULT_OPEN_POSITIONS_FILE = Path(os.environ.get("NMM_OPEN_POSITIONS_FILE", "Offene_Positionen.csv"))
ETF_ETC_FRESHNESS_GRACE_HOURS = 48
SCHEMA_VERSION = 1
BATCH_SIZE = int(os.environ.get("NMM_HISTORICAL_OHLCV_BATCH_SIZE", "40"))
REQUEST_PAUSE_SECONDS = float(os.environ.get("NMM_HISTORICAL_OHLCV_PAUSE", "1.0"))
STALE_AFTER_DAYS = int(os.environ.get("NMM_HISTORICAL_OHLCV_STALE_DAYS", "3"))
DEFAULT_GAP_LOOKBACK_DAYS = int(os.environ.get("NMM_HISTORICAL_OHLCV_GAP_LOOKBACK_DAYS", "365"))

# Explizite zusaetzliche Benchmarks/Marktserien, die in analyse.py direkt per
# get_index_benchmark_yf() abgefragt werden. Sie werden unabhaengig von der
# AST-Erkennung aufgenommen, damit eine Aenderung an der Funktionsstruktur
# nicht versehentlich die Research-Datenbank verkleinert.
EXPLICIT_BENCHMARKS = {
    "^GSPC", "^IXIC", "^DJI", "^GDAXI", "^STOXX50E", "^STOXX", "^RUT",
    "^N225", "^HSI", "LIT", "^VIX", "CL=F", "BZ=F", "GC=F", "SI=F",
    "PL=F", "PA=F", "HG=F", "BTC-USD", "EURUSD=X", "SPY", "QQQ",
}

REQUIRED_COLUMNS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]

# Erstnotierungen mit begrenzter Historie: Der Provider darf fuer diese
# Symbole nicht mit period="max" abgefragt werden. Das Startdatum ist durch
# die offizielle Börsenmitteilung belegt; es werden ausschliesslich echte
# seit dem Listing vorhandene Tagesbars importiert.
IPO_LISTING_DATES = {"ANT": "2026-11-19"}

# XAU/USD wird im Positionscheck ausschliesslich ueber TwelveData geladen.
NON_YFINANCE_POSITION_TICKERS = frozenset({"XAU/USD", "XAUUSD"})

# Explizit ausgeschlossene obsolete oder nicht mehr relevante Instrumentenkennungen.
# Diese Kennungen bleiben aus dem aktiven OHLCV-Universum ausgeschlossen.
EXCLUDED_TICKERS = frozenset({
    "10O.DE", "1TRA.DE", "ABB", "ACT.DE", "ANSS", "ARND.DE", "ASTA.DE",
    "AUM.DE", "AVB", "CMA", "DFS", "EA", "EQR", "FLIR", "FRAG.DE", "HES",
    "JNPR", "KCOG.DE", "KVUE", "MAXN", "MRO", "NAFG.DE", "PNE.DE", "PSAG.DE",
    "PSKY", "QRVO", "RTL.DE", "SHA.DE", "SHELL.SO", "SNV", "STM1.DE", "WBS",
    "WBD", "WRK", "X",
})

# Handelskalender-Zuordnung fuer das aktuelle Research-Universum. Suffixlose
# Aktien/ETFs sind gemaess Projektkonvention US-Werte; XNYS dient als
# US-Aktienkalender-Proxy. Bekannte Nasdaq-/Indexserien sind separat markiert.
# ^STOXX50E/^STOXX sind pan-europaeische Indizes; XETR ist dafuer der
# explizite Referenzmarkt-Proxy, kein behaupteter Einzelhandelsplatz.
# Yahoo-Finance-Suffix .SG bezeichnet hier die Stuttgarter Notierung (STU).
# exchange_calendars bietet keinen nativen XSTU-Kalender; XFRA wird deshalb
# ausdrücklich nur als deutscher Börsenkalender-Proxy fuer Handelstage/Feiertage
# verwendet. Es wird damit kein identischer Handelsplatz oder Intraday-Zeitplan
# behauptet. Die Zuordnung ist auf PPFD.SG begrenzt, nicht pauschal fuer .SG.
EXPLICIT_CALENDAR_BY_TICKER = {
    "PPFD.SG": "XFRA",
    "^GSPC": "XNYS", "^IXIC": "XNAS", "^DJI": "XNYS", "^GDAXI": "XETR",
    "^STOXX50E": "XETR", "^STOXX": "XETR", "^RUT": "XNYS", "^N225": "XTKS",
    "^HSI": "XHKG", "^VIX": "XNYS",
    "CL=F": "NYMEX", "BZ=F": "IFEU", "GC=F": "COMEX", "SI=F": "COMEX",
    "PL=F": "NYMEX", "PA=F": "NYMEX", "HG=F": "COMEX",
    "EURUSD=X": "24/5", "XAU/USD": "24/5", "XAUUSD": "24/5",
    "BTC-USD": "24/7", "ETH-USD": "24/7",
    "SPY": "XNYS", "QQQ": "XNAS", "LIT": "XNYS",
}
SUFFIX_CALENDAR_MAP = {
    "DE": "XETR", "F": "XFRA", "PA": "XPAR", "AS": "XAMS",
    "MI": "XMIL", "L": "XLON", "T": "XTKS", "HK": "XHKG",
    "TO": "XTSE", "SW": "XSWX", "KS": "XKRX", "CO": "XCSE", "MC": "XMAD",
    "SS": "XSHG", "ST": "XSTO",
}
# Historische Abdeckung beginnt erst mit der tatsaechlichen/unterstuetzten
# Handelsplatz-Historie: Nasdaq 1971, Xetra/Tokio 1997. Aeltere gespeicherte
# Kurse bleiben sichtbar, werden aber nicht mit einem juengeren Kalender
# rueckwirkend als vollstaendig verifiziert.
CALENDAR_EARLIEST_DATES = {
    "XNAS": "1971-02-08", "XETR": "1997-01-01", "XTKS": "1997-01-01",
    # Fuer IFEU liegt hier nur der durch offizielle ICE-Unterlagen
    # verifizierte Kalenderzeitraum vor; aeltere/juengere Daten bleiben sichtbar,
    # werden aber nicht mit einem unbestaetigten Kalender als vollstaendig bewertet.
    "IFEU": "2025-01-01",
}
IFEU_CALENDAR_VERIFIED_END = "2027-12-31"
IFEU_CLOSED_SESSIONS = frozenset({
    # ICE Futures Europe: New Year's Day, Good Friday and Christmas Day.
    # Die Jahresplaene 2026/2027 bestaetigen zudem, dass US-Feiertage sowie
    # UK-Bankfeiertage (z.B. Easter Monday, May/Spring Bank Holiday,
    # Summer Bank Holiday und Boxing Day observed) fuer Brent keine
    # vollstaendigen Schliessungen sind; fruehe Schliessungen bleiben Sessions.
    "2025-01-01", "2025-04-18", "2025-12-25",
    "2026-01-01", "2026-04-03", "2026-12-25",
    "2027-01-01", "2027-03-26",
})

# CME veroeffentlicht an bestimmten US-Feiertagen keine taeglichen
# Settlementpreise fuer COMEX/NYMEX. exchange_calendars fuehrt diese Tage
# teilweise trotzdem als verkürzte Globex-Sessions. Ohne Settlementpreis
# entsteht bei Yahoo kein regulaerer Tagesbalken; diese Tage sind daher keine
# reparierbaren OHLCV-Luecken. Die unten aufgefuehrten Daten sind durch CME-
# Settlement-Mitteilungen fuer 2025/2026 belegt.
NON_PUBLISHED_DAILY_BAR_SESSIONS = {
    "COMEX": frozenset({
        "2025-11-27",  # Thanksgiving: keine Settlementpreise fuer NYMEX/COMEX
        "2026-01-19",  # Martin Luther King Day
        "2026-02-16",  # Presidents' Day
        "2026-05-25",  # Memorial Day
        "2026-06-19",  # Juneteenth
        "2026-07-03",  # Independence Day (observed)
        "2026-09-07",  # Labor Day
    }),
    "NYMEX": frozenset({
        "2025-11-27",
        "2026-01-19",
        "2026-02-16",
        "2026-05-25",
        "2026-06-19",
        "2026-07-03",
        "2026-09-07",
    }),
}

# Zusätzliche vollständige Marktschließungen, die in den generischen
# exchange_calendars-Kalendern bzw. im 24/5-Wochentagskalender nicht enthalten
# sind. Nur konkret bestätigte Sondertage eintragen.
NON_TRADING_SESSIONS_BY_CALENDAR = {
    "XKRX": frozenset({
        "2026-06-03",  # Korea: landesweiter Wahltag
        "2026-07-17",  # Korea: Constitution Day wieder gesetzlicher Feiertag
    }),
    "24/5": frozenset({
        "2025-12-25",  # Weihnachten
        "2026-01-01",  # Neujahr
    }),
}


def _expected_daily_bar_dates(calendar_name: str, session_dates: Iterable[str]) -> set[str]:
    """Return sessions on which a daily Yahoo OHLCV bar is actually expected.

    This deliberately distinguishes a full exchange closure from a shortened
    session on which the exchange does not publish a daily settlement price.
    """
    expected = set(session_dates)
    expected.difference_update(NON_TRADING_SESSIONS_BY_CALENDAR.get(calendar_name, ()))
    expected.difference_update(NON_PUBLISHED_DAILY_BAR_SESSIONS.get(calendar_name, ()))
    return expected


def _calendar_session_dates(
    calendar_name: str, start_date: str, end_date: str
) -> list[str]:
    """Return verified session labels for an exchange calendar.

    IFEU is deliberately handled from the ICE-published Brent trading schedule
    rather than an unrelated London/US proxy calendar. Its verified date range
    is bounded; callers must surface data outside that range as incomplete.
    """
    start = max(str(start_date), CALENDAR_EARLIEST_DATES.get(calendar_name, "1980-01-01"))
    end = str(end_date)
    if calendar_name == "IFEU":
        end = min(end, IFEU_CALENDAR_VERIFIED_END)
        if start > end:
            return []
        weekdays = pd.bdate_range(start=start, end=end)
        return [
            day.date().isoformat()
            for day in weekdays
            if day.date().isoformat() not in IFEU_CLOSED_SESSIONS
        ]

    import exchange_calendars as exchange_cal
    calendar = exchange_cal.get_calendar(calendar_name, start=start, end=end)
    return [session.date().isoformat() for session in calendar.sessions]


def _calendar_name_for_ticker(ticker: str) -> str | None:
    """Resolve a Yahoo ticker to its exchange/session calendar without guessing unknown suffixes."""
    symbol = str(ticker or "").strip().upper()
    if symbol in EXPLICIT_CALENDAR_BY_TICKER:
        return EXPLICIT_CALENDAR_BY_TICKER[symbol]
    # Yahoo crypto pairs quoted in USD trade continuously, including weekends.
    if symbol.endswith("-USD"):
        return "24/7"
    if symbol.startswith("^") or "=" in symbol:
        return None
    if "." in symbol:
        suffix = symbol.rsplit(".", 1)[-1]
        return SUFFIX_CALENDAR_MAP.get(suffix)
    # Project convention: symbols without an exchange suffix are US listings.
    return "XNYS"


@lru_cache(maxsize=256)
def _previous_completed_session_date(calendar_name: str, as_of_date: str) -> str | None:
    """Return the last calendar session strictly before the supplied local date."""
    today = pd.Timestamp(as_of_date).normalize()
    start = today - pd.Timedelta(days=20)
    earliest = pd.Timestamp(CALENDAR_EARLIEST_DATES.get(calendar_name, "1980-01-01"))
    start = max(start, earliest)
    if start >= today:
        return None
    if (
        calendar_name == "IFEU"
        and (today - pd.Timedelta(days=1)).date().isoformat() > IFEU_CALENDAR_VERIFIED_END
    ):
        return None
    sessions = _calendar_session_dates(
        calendar_name, start.date().isoformat(),
        min((today - pd.Timedelta(days=1)).date().isoformat(), IFEU_CALENDAR_VERIFIED_END)
        if calendar_name == "IFEU" else (today - pd.Timedelta(days=1)).date().isoformat(),
    )
    return sessions[-1] if sessions else None


def _analyse_trading_day_gaps(
    observed_dates_by_ticker: dict[str, set[str]],
    *,
    as_of_date: str | None = None,
    recent_days: int = 90,
) -> dict:
    """Compare stored daily bars with each instrument's own exchange sessions.

    Only sessions strictly between the first and last stored bars can be
    classified as interior gaps. Missing trailing sessions remain the separate
    stale-data concern.
    """
    today = pd.Timestamp(as_of_date or dt.date.today().isoformat()).normalize()
    recent_cutoff = (today - pd.Timedelta(days=max(0, int(recent_days)))).date().isoformat()
    groups: dict[str, list[str]] = {}
    unverified: set[str] = set()
    coverage_incomplete: set[str] = set()
    reasons: dict[str, str] = {}
    calendars_by_ticker: dict[str, str] = {}
    normalized_dates: dict[str, set[str]] = {}
    calendar_session_count = 0
    expected_session_count = 0
    observed_expected_session_count = 0
    missing_session_count = 0
    legitimate_excluded_session_count = 0

    for ticker, raw_dates in observed_dates_by_ticker.items():
        dates = {pd.Timestamp(value).date().isoformat() for value in raw_dates if value}
        if not dates:
            continue
        normalized_dates[ticker] = dates
        calendar_name = _calendar_name_for_ticker(ticker)
        if not calendar_name:
            unverified.add(ticker)
            reasons[ticker] = "Kein eindeutig zugeordneter Handelskalender"
            continue
        calendars_by_ticker[ticker] = calendar_name
        groups.setdefault(calendar_name, []).append(ticker)

    gap_tickers: set[str] = set()
    recent_gap_tickers: set[str] = set()
    historical_gap_tickers: set[str] = set()
    details: dict[str, dict] = {}

    for calendar_name, tickers in groups.items():
        first_dates = {ticker: min(normalized_dates[ticker]) for ticker in tickers}
        last_dates = {ticker: max(normalized_dates[ticker]) for ticker in tickers}
        earliest_supported = CALENDAR_EARLIEST_DATES.get(calendar_name, "1980-01-01")
        requested_start = min(first_dates.values())
        calendar_start = max(requested_start, earliest_supported)
        calendar_end = max(last_dates.values())
        latest_supported = (
            IFEU_CALENDAR_VERIFIED_END if calendar_name == "IFEU" else None
        )
        if requested_start < earliest_supported:
            for ticker in tickers:
                if first_dates[ticker] < earliest_supported:
                    coverage_incomplete.add(ticker)
                    reasons[ticker] = (
                        f"Kalender {calendar_name} deckt die Historie erst ab {earliest_supported} ab"
                    )
        if latest_supported and calendar_end > latest_supported:
            for ticker in tickers:
                if last_dates[ticker] > latest_supported:
                    coverage_incomplete.add(ticker)
                    reasons[ticker] = (
                        f"Kalender {calendar_name} ist nur bis {latest_supported} verifiziert"
                    )
        if calendar_end < calendar_start:
            for ticker in tickers:
                unverified.add(ticker)
                reasons.setdefault(ticker, f"Keine Kalenderabdeckung fuer {calendar_name}")
            continue
        try:
            group_session_dates = _calendar_session_dates(
                calendar_name, calendar_start, calendar_end
            )
        except Exception as exc:
            for ticker in tickers:
                unverified.add(ticker)
                reasons[ticker] = f"Kalender {calendar_name} nicht ladbar: {type(exc).__name__}"
            continue

        for ticker in tickers:
            first_date = max(first_dates[ticker], earliest_supported)
            last_date = last_dates[ticker]
            if latest_supported:
                last_date = min(last_date, latest_supported)
            if last_date < first_date:
                continue
            session_dates = [
                value for value in group_session_dates
                if first_date <= value <= last_date
            ]
            expected_dates = _expected_daily_bar_dates(calendar_name, session_dates)
            observed_expected_dates = expected_dates & normalized_dates[ticker]
            missing_dates = sorted(expected_dates - normalized_dates[ticker])
            calendar_session_count += len(session_dates)
            expected_session_count += len(expected_dates)
            observed_expected_session_count += len(observed_expected_dates)
            missing_session_count += len(missing_dates)
            legitimate_excluded_session_count += len(set(session_dates) - expected_dates)
            recent_missing = [value for value in missing_dates if value >= recent_cutoff]
            historical_missing = [value for value in missing_dates if value < recent_cutoff]
            if missing_dates:
                gap_tickers.add(ticker)
            if recent_missing:
                recent_gap_tickers.add(ticker)
            if historical_missing:
                historical_gap_tickers.add(ticker)
            if missing_dates:
                details[ticker] = {
                    "calendar": calendar_name,
                    "first_date": first_dates[ticker],
                    "last_date": last_dates[ticker],
                    "calendar_sessions": len(session_dates),
                    "expected_sessions": len(expected_dates),
                    "observed_expected_sessions": len(observed_expected_dates),
                    "legitimate_excluded_sessions": len(set(session_dates) - expected_dates),
                    "missing_sessions": len(missing_dates),
                    "recent_missing_sessions": len(recent_missing),
                    "historical_missing_sessions": len(historical_missing),
                    # Persist the complete date ledger. Samples remain for compact
                    # human-readable summaries, but must never be the only evidence
                    # for a reconciliation involving more than 20 missing sessions.
                    "missing_dates": missing_dates,
                    "recent_missing_dates": recent_missing,
                    "historical_missing_dates": historical_missing,
                    "missing_dates_sample": missing_dates[:20],
                    "recent_missing_dates_sample": recent_missing[:20],
                    "historical_missing_dates_sample": historical_missing[:20],
                    "dates_truncated": len(missing_dates) > 20,
                }

    return {
        "gap_tickers": sorted(gap_tickers),
        "recent_gap_tickers": sorted(recent_gap_tickers),
        "historical_gap_tickers": sorted(historical_gap_tickers),
        "historical_only_gap_tickers": sorted(gap_tickers - recent_gap_tickers),
        "calendar_unverified_tickers": sorted(unverified),
        "calendar_coverage_incomplete_tickers": sorted(coverage_incomplete),
        "calendar_unverified_reasons": reasons,
        "calendar_by_ticker": calendars_by_ticker,
        "trading_day_gap_details": details,
        "calendar_session_count": calendar_session_count,
        "expected_session_count": expected_session_count,
        "observed_expected_session_count": observed_expected_session_count,
        "missing_session_count": missing_session_count,
        "legitimate_excluded_session_count": legitimate_excluded_session_count,
        "trading_day_gap_policy_days": int(recent_days),
    }


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _string_values(node: ast.AST) -> set[str]:
    values: set[str] = set()
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        values.add(node.value.strip())
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for item in node.elts:
            values.update(_string_values(item))
    elif isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            values.update(_string_values(key))
            values.update(_string_values(value))
    return values


def _load_dynamic_universe(path: Path = DEFAULT_DYNAMIC_UNIVERSE) -> set[str]:
    """Liest das persistente Zusatzuniversum; defekte Dateien sperren Schreibzugriffe."""
    if not path.exists():
        # Eine fehlende Datei ist nur beim erstmaligen Aufbau ein leerer Stand.
        return set()
    import json
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError(
            f"Dynamisches OHLCV-Universum ist nicht lesbar; Schreibzugriff gesperrt: {path}: {exc}"
        ) from exc
    if isinstance(payload, dict):
        if payload.get("version") not in (None, 1):
            raise RuntimeError(
                f"Dynamisches OHLCV-Universum hat ein unbekanntes Schema/Version: {path}"
            )
        values = payload.get("tickers")
    else:
        # Rueckwaertskompatibilitaet fuer das fruehere reine JSON-Listenformat.
        values = payload
    if not isinstance(values, list):
        raise RuntimeError(
            f"Dynamisches OHLCV-Universum enthaelt keine gueltige Tickerliste: {path}"
        )
    normalized: set[str] = set()
    for raw in values:
        ticker = _normalize_market_ticker(raw)
        if not ticker:
            raise RuntimeError(
                f"Dynamisches OHLCV-Universum enthaelt einen ungueltigen Ticker: {raw!r}"
            )
        normalized.add(ticker)
    return normalized


def register_ticker(ticker: str, path: Path = DEFAULT_DYNAMIC_UNIVERSE) -> bool:
    """Registriert einen validierten Ticker dauerhaft im dynamischen OHLCV-Universum."""
    ticker = _normalize_market_ticker(ticker)
    if not ticker:
        return False
    if ticker in EXCLUDED_TICKERS:
        print(f"HIST-OHLCV-UNIVERSUM: {ticker} bleibt gemaess Ausschlussliste ausgeschlossen")
        return False
    if not ticker or len(ticker) > 30 or any(ch in ticker for ch in " \t\n"):
        return False
    values = _load_dynamic_universe(path)
    if ticker in values:
        return False
    values.add(ticker)
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = {"version": 1, "tickers": sorted(values)}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    print(f"HIST-OHLCV-UNIVERSUM: {ticker} dauerhaft registriert ({path})")
    return True


def discover_universe(
    source_file: Path = DEFAULT_SOURCE_FILE,
    dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE,
) -> list[str]:
    """Ermittelt Ticker aus analyse.py plus dauerhaft registrierte Zusatzquellen."""
    source = source_file.read_text(encoding="utf-8-sig")
    tree = ast.parse(source, filename=str(source_file))
    wanted = {"sektoren_map", "sektoren_aktien", "eu_sektoren_etf", "dax_aktien", "eu_benchmark_ticker"}
    tickers: set[str] = set(EXPLICIT_BENCHMARKS)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        names = {target.id for target in node.targets if isinstance(target, ast.Name)}
        hit = names & wanted
        if not hit or not isinstance(node.value, ast.Dict):
            if "eu_benchmark_ticker" in hit:
                tickers.update(_string_values(node.value))
            continue

        # Sektor-Mappings/ETF-Mappings: Schluessel sind echte Ticker; Werte
        # sind teilweise nur menschenlesbare Sektornamen und duerfen deshalb
        # nicht als Instrumente in die DB gelangen.
        if hit & {"sektoren_map", "eu_sektoren_etf"}:
            for key in node.value.keys:
                tickers.update(_string_values(key))

        # US-Sektoruniversum: Dict-Schluessel sind ebenfalls ETFs; die Listen
        # in den Werten enthalten die eigentlichen US-Aktien.
        if "sektoren_aktien" in hit:
            for key, value in zip(node.value.keys, node.value.values):
                tickers.update(_string_values(key))
                tickers.update(_string_values(value))

        # EU-Aktien: Dict-Schluessel sind Sektorlabels, die Listenwerte sind
        # die eigentlichen Ticker.
        if "dax_aktien" in hit:
            for value in node.value.values:
                tickers.update(_string_values(value))

    # Direkte Benchmark-Aufrufe im Hauptcode, z.B. ^GSPC oder GC=F.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "get_index_benchmark_yf" and node.args:
            tickers.update(_string_values(node.args[0]))

    tickers.update(_load_dynamic_universe(dynamic_universe))
    # Canonical identity is always the exchange ticker, never a company-name
    # fragment or report prose. Normalize before de-duplication and exclusion.
    normalized = {
        ticker for raw in tickers
        if (ticker := _normalize_market_ticker(raw)) is not None
    }
    # Ausschluss gilt nach Zusammenfuehrung aller Quellen, damit dynamische
    # Registrierungen die Liste nicht versehentlich wieder aufnehmen.
    return sorted(t for t in normalized if t not in EXCLUDED_TICKERS)


def load_open_position_tickers(positions_file: Path = DEFAULT_OPEN_POSITIONS_FILE) -> list[str]:
    """Liest ausschliesslich Status=Offen aus der aktuellen Positions-CSV."""
    positions_file = Path(positions_file)
    if not positions_file.exists():
        raise FileNotFoundError(f"Offene-Positionen-Datei fehlt: {positions_file}")
    frame = pd.read_csv(
        positions_file, sep=";", dtype=str, encoding="utf-8-sig",
        keep_default_na=False,
    )
    frame.columns = [str(column).strip() for column in frame.columns]
    if not {"Status", "Ticker"}.issubset(frame.columns):
        raise ValueError("Offene_Positionen.csv benoetigt die Spalten 'Status' und 'Ticker'.")
    open_rows = frame[frame["Status"].astype(str).str.strip().str.lower() == "offen"]
    tickers: set[str] = set()
    for row_index, raw_ticker in open_rows["Ticker"].items():
        row_number = int(row_index) + 2
        ticker_text = str(raw_ticker or "").strip()
        if ticker_text.upper() == "ANLEITUNG":
            continue
        ticker = _normalize_market_ticker(ticker_text)
        if not ticker:
            raise ValueError(
                f"Offene Position ohne gueltigen Ticker in {positions_file} "
                f"(ungefaehre CSV-Zeile {row_number})."
            )
        if ticker in EXCLUDED_TICKERS:
            raise ValueError(
                f"Offener Positionsticker {ticker} steht auf EXCLUDED_TICKERS. "
                "Bitte Ausschlussgrund explizit klaeren; keine stille Auslassung."
            )
        tickers.add(ticker)
    return sorted(tickers)


def _load_open_position_metadata(
    positions_file: Path = DEFAULT_OPEN_POSITIONS_FILE,
) -> dict[str, tuple[str, str]]:
    """Liefert Produkt_Typ und Name fuer offene Positionen, ohne Ticker zu erraten."""
    positions_file = Path(positions_file)
    if not positions_file.exists():
        raise FileNotFoundError(f"Offene-Positionen-Datei fehlt: {positions_file}")
    frame = pd.read_csv(
        positions_file, sep=";", dtype=str, encoding="utf-8-sig",
        keep_default_na=False,
    )
    frame.columns = [str(column).strip() for column in frame.columns]
    if not {"Status", "Ticker"}.issubset(frame.columns):
        raise ValueError("Offene_Positionen.csv benoetigt die Spalten 'Status' und 'Ticker'.")
    open_rows = frame[frame["Status"].astype(str).str.strip().str.lower() == "offen"]
    metadata: dict[str, tuple[str, str]] = {}
    for _, row in open_rows.iterrows():
        ticker = _normalize_market_ticker(row.get("Ticker", ""))
        if not ticker or ticker == "ANLEITUNG":
            continue
        metadata[ticker] = (
            str(row.get("Produkt_Typ", "") or "").strip(),
            str(row.get("Name", "") or "").strip(),
        )
    return metadata


def _is_etf_or_etc(instrument_type=None, instrument_name=None) -> bool:
    """Klassifiziert ETFs/ETCs anhand expliziter Positionsmetadaten."""
    explicit = re.sub(r"[^A-Z]", "", str(instrument_type or "").upper())
    if explicit in {"NA", "NAN", "NONE", "NICHTVERFUEGBAR", "NICHTVERFUGBAR"}:
        explicit = ""
    if explicit:
        return (
            explicit in {
                "ETF", "ETC", "EXCHANGETRADEDFUND", "EXCHANGETRADEDCOMMODITY",
            }
            or explicit.startswith(("ETF", "ETC"))
        )
    return bool(re.search(
        r"(?i)\b(?:ETF|ETC)\b|exchange[- ]traded\s+(?:fund|commodity)",
        str(instrument_name or ""),
    ))


def _etf_etc_freshness_grace_is_active(
    ticker: str,
    actual_latest,
    expected_latest,
    *,
    as_of=None,
) -> bool:
    """Erlaubt genau die unmittelbar vorherige Börsensitzung bis 48h nach Schluss.

    Die Funktion lockert weder Kerzenvalidierung noch interne Lücken. Unbekannte
    Kalender, 24/5-/24/7-Sonderkalender und nicht auflösbare Schlusszeiten
    bleiben fail-closed.
    """
    try:
        symbol = str(ticker or "").strip().upper()
        calendar_name = _calendar_name_for_ticker(symbol)
        if not calendar_name or calendar_name in {"24/5", "24/7", "IFEU"}:
            return False

        expected_date = pd.Timestamp(expected_latest).date().isoformat()
        actual_date = pd.Timestamp(actual_latest).date().isoformat()
        start_date = (
            pd.Timestamp(expected_date) - pd.Timedelta(days=20)
        ).date().isoformat()
        sessions = _calendar_session_dates(calendar_name, start_date, expected_date)
        if not sessions or sessions[-1] != expected_date or len(sessions) < 2:
            return False
        if actual_date != sessions[-2]:
            return False

        import exchange_calendars as exchange_cal
        calendar = exchange_cal.get_calendar(calendar_name)
        close = pd.Timestamp(calendar.session_close(pd.Timestamp(expected_date)))
        if close.tzinfo is None:
            close = close.tz_localize("UTC")
        else:
            close = close.tz_convert("UTC")

        now = pd.Timestamp.now(tz="UTC") if as_of is None else pd.Timestamp(as_of)
        if now.tzinfo is None:
            now = now.tz_localize("UTC")
        else:
            now = now.tz_convert("UTC")
        return now <= close + pd.Timedelta(hours=ETF_ETC_FRESHNESS_GRACE_HOURS)
    except Exception:
        return False


def _ensure_instrument_placeholders(
    db_path: Path, tickers: Iterable[str], *, source: str = "pending-provider"
) -> int:
    """Legt Instrument-Stammsaetze ohne Kurs-Fakes fuer offene Ticker an."""
    symbols = sorted({
        symbol for raw in tickers
        if (symbol := _normalize_market_ticker(raw)) is not None
    })
    if not symbols:
        return 0
    init_db(db_path)
    with _connect(db_path) as conn:
        before = conn.total_changes
        conn.executemany(
            """INSERT OR IGNORE INTO instruments
               (ticker, first_date, last_date, row_count, last_update_utc, source)
               VALUES (?, NULL, NULL, 0, NULL, ?)""",
            [(symbol, source) for symbol in symbols],
        )
        return conn.total_changes - before


def sync_open_positions(
    db_path: Path = DEFAULT_DB,
    source_file: Path = DEFAULT_SOURCE_FILE,
    dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE,
    positions_file: Path = DEFAULT_OPEN_POSITIONS_FILE,
    *,
    repair_gaps: bool = True,
    gap_lookback_days: int = DEFAULT_GAP_LOOKBACK_DAYS,
    refresh_current_session_gaps: bool = False,
) -> dict:
    """Registriert offene Positionsticker und baut/aktualisiert deren Historie."""
    open_tickers = load_open_position_tickers(positions_file)
    if not open_tickers:
        print("HIST-OHLCV-OPEN: keine offenen Positionsticker gefunden.")
        return {"open_position_tickers": 0, "registered": 0, "updated": 0, "rows": 0}
    registered = sum(
        1 for ticker in open_tickers if register_ticker(ticker, dynamic_universe)
    )
    placeholders_created = _ensure_instrument_placeholders(db_path, open_tickers)
    stats = update_database(
        db_path, source_file, dynamic_universe,
        repair_gaps=repair_gaps,
        gap_lookback_days=gap_lookback_days,
        only_tickers=open_tickers,
        refresh_current_session_gaps=refresh_current_session_gaps,
    )
    stats["open_position_tickers"] = len(open_tickers)
    stats["registered"] = registered
    stats["instrument_placeholders_created"] = placeholders_created
    stats["open_ticker_list"] = open_tickers
    deferred = [ticker for ticker in open_tickers if ticker in NON_YFINANCE_POSITION_TICKERS]
    stats["open_tickers_deferred"] = deferred
    with _connect(db_path) as conn:
        latest = _db_latest(conn)
    unresolved = [
        ticker for ticker in open_tickers
        if ticker not in NON_YFINANCE_POSITION_TICKERS and ticker not in latest
    ]
    stats["open_tickers_without_bars"] = unresolved
    print(
        f"HIST-OHLCV-OPEN: offen={len(open_tickers)} neu_registriert={registered} "
        f"Yahoo-verwaltet={stats.get('provider_tickers', 0)} "
        f"Spezialprovider={stats.get('deferred_provider_tickers', 0)}"
    )
    if deferred:
        print(
            "HIST-OHLCV-OPEN: Spezialprovider wird im technischen Positionscheck "
            "geladen und nach bestandenem Quality-Gate gespeichert: "
            + ", ".join(deferred)
        )
    if unresolved:
        print(
            "WARNUNG-HIST-OHLCV-OPEN: noch ohne gespeicherte Historie; "
            "technischer Check versucht den qualitätsgeprüften Provider-Fallback: "
            + ", ".join(unresolved),
            file=sys.stderr,
        )
    return stats


@contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open one database connection and always close it after the context.

    sqlite3.Connection.__exit__ commits/rolls back but does not close the
    connection. The explicit outer close prevents descriptor leaks and keeps
    stale handles from retaining SQLite locks across workflow stages.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=60000")
        # Preserve sqlite3's transaction semantics while adding deterministic
        # connection closure on both normal and exceptional exits.
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: Path = DEFAULT_DB) -> None:
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS instruments (
                ticker TEXT PRIMARY KEY,
                first_date TEXT,
                last_date TEXT,
                row_count INTEGER NOT NULL DEFAULT 0,
                last_update_utc TEXT,
                source TEXT NOT NULL DEFAULT 'yfinance'
            );
            CREATE TABLE IF NOT EXISTS bars (
                ticker TEXT NOT NULL,
                date TEXT NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                adj_close REAL,
                volume REAL,
                source TEXT NOT NULL DEFAULT 'yfinance',
                PRIMARY KEY (ticker, date)
            );
            CREATE INDEX IF NOT EXISTS idx_bars_date ON bars(date);
            CREATE INDEX IF NOT EXISTS idx_bars_ticker_date ON bars(ticker, date);
            """
        )
        conn.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
        conn.execute(
            "INSERT OR REPLACE INTO metadata(key,value) VALUES('source_convention',?)",
            ("daily_ohlcv;provider_per_bar=bars.source;yfinance:auto_adjust=False;TwelveData:XAU/USD",),
        )


def _normalise_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=REQUIRED_COLUMNS)
    df = frame.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # A single ticker can still arrive with a MultiIndex. Reduce one level
        # only when the remaining labels uniquely identify OHLCV fields.
        if len(df.columns.levels) >= 2:
            candidates = []
            for level in range(df.columns.nlevels):
                vals = list(df.columns.get_level_values(level))
                if any(v in REQUIRED_COLUMNS for v in vals):
                    candidates.append(level)
            if candidates:
                df.columns = df.columns.get_level_values(candidates[-1])
    rename = {c: str(c).title().replace("Adj Close", "Adj Close") for c in df.columns}
    df = df.rename(columns=rename)
    for col in REQUIRED_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    idx = pd.to_datetime(df.index, errors="coerce")
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    df.index = idx
    df = df[~df.index.isna()].copy()
    for col in REQUIRED_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[REQUIRED_COLUMNS]


def _extract_ticker_frame(hist: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if hist is None or hist.empty:
        return pd.DataFrame()
    if not isinstance(hist.columns, pd.MultiIndex):
        return _normalise_frame(hist)
    for level in range(hist.columns.nlevels):
        vals = list(hist.columns.get_level_values(level))
        if ticker in vals:
            try:
                return _normalise_frame(hist.xs(ticker, axis=1, level=level, drop_level=True))
            except (KeyError, ValueError):
                pass
    # Fallback fuer die seltene Struktur (field, ticker) / (ticker, field).
    wanted = {}
    for col in hist.columns:
        parts = [str(x) for x in col]
        if ticker in parts:
            other = next((x for x in parts if x in REQUIRED_COLUMNS), None)
            if other:
                wanted[other] = col
    if wanted:
        return _normalise_frame(hist[[wanted[c] for c in wanted]])
    return pd.DataFrame()


def _download_batch(
    tickers: list[str],
    *,
    start: str | None = None,
    end: str | None = None,
    repair: bool = False,
) -> dict[str, pd.DataFrame]:
    """Download daily bars from Yahoo; optionally repair known price-data defects."""
    if not tickers:
        return {}
    import yfinance as yf

    ppfd_tickers = [ticker for ticker in tickers if str(ticker).upper() == "PPFD.SG"]
    other_tickers = [ticker for ticker in tickers if str(ticker).upper() != "PPFD.SG"]
    if ppfd_tickers and other_tickers:
        # PPFD is fetched separately with repair disabled; other symbols retain
        # the caller's requested repair policy without allowing it to affect PPFD.
        other_frames = _download_batch(other_tickers, start=start, end=end, repair=repair)
        ppfd_frames = _download_batch(ppfd_tickers, start=start, end=end, repair=False)
        return {**other_frames, **ppfd_frames}
    kwargs = dict(
        tickers=tickers if len(tickers) > 1 else tickers[0],
        interval="1d",
        auto_adjust=False,
        repair=bool(repair) if not ppfd_tickers else False,
        progress=False,
        threads=True,
    )
    if start is None:
        kwargs["period"] = "max"
    else:
        kwargs["start"] = start
        kwargs["end"] = end or (dt.date.today() + dt.timedelta(days=1)).isoformat()
    hist = yf.download(**kwargs)
    frames = {ticker: _extract_ticker_frame(hist, ticker) for ticker in tickers}

    # One request is the complete provider contract for this update. Do not
    # retry the same symbol through separate chart-range endpoints (5d/1mo)
    # and do not merge a second Yahoo response into the incremental frame.
    # A stale/missing session remains missing and is handled by the existing
    # OHLCV quality and persistence gates.
    return frames


def _db_latest(conn: sqlite3.Connection) -> dict[str, str]:
    return {row[0]: row[1] for row in conn.execute("SELECT ticker, MAX(date) FROM bars GROUP BY ticker")}


def _ohlcv_validation_reasons(
    row: pd.Series, *, allowed_negative_codes: set[str] | None = None,
    ticker: str | None = None, date_key: str | None = None,
) -> list[str]:
    """Return OHLCV violations; negatives need exact field/value approval."""
    values = {}
    allowed_negative_codes = {str(code).strip().upper() for code in (allowed_negative_codes or set())}
    negative_value_check = None
    if allowed_negative_codes and ticker and date_key:
        try:
            from ohlcv_quality_gate import _negative_value_is_evidenced
            negative_value_check = _negative_value_is_evidenced
        except Exception:
            negative_value_check = None
    for column in ("Open", "High", "Low", "Close"):
        try:
            value = float(row[column])
        except (TypeError, ValueError, OverflowError):
            return [f"{column.lower()}_not_numeric"]
        if not math.isfinite(value):
            return [f"{column.lower()}_not_finite"]
        reason_code = f"{column.upper()}_NON_POSITIVE"
        if value <= 0:
            if not (
                value < 0 and reason_code in allowed_negative_codes
                and negative_value_check is not None
                and negative_value_check(
                    str(ticker).upper(), str(date_key), column, value,
                    allowed_negative_codes,
                )
            ):
                return [f"{column.lower()}_non_positive"]
        values[column] = value

    reasons = []
    if values["High"] < values["Low"]:
        reasons.append("high_below_low")
    if values["High"] < values["Open"]:
        reasons.append("high_below_open")
    if values["High"] < values["Close"]:
        reasons.append("high_below_close")
    if values["Low"] > values["Open"]:
        reasons.append("low_above_open")
    if values["Low"] > values["Close"]:
        reasons.append("low_above_close")

    # Direct OHLC-only callers remain supported; normalised provider frames
    # always contain Volume, with missing values represented as NaN.
    if "Volume" in row.index:
        if pd.isna(row["Volume"]):
            reasons.append("volume_missing")
        else:
            try:
                volume = float(row["Volume"])
            except (TypeError, ValueError, OverflowError):
                reasons.append("volume_not_numeric")
            else:
                if not math.isfinite(volume):
                    reasons.append("volume_not_finite")
                elif volume < 0:
                    reasons.append("volume_negative")
    return reasons


def _validated_frames(
    frames: dict[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    """Normalise downloaded frames and exclude structurally invalid OHLC bars.

    Invalid rows are never sent to INSERT OR REPLACE/INSERT OR IGNORE. This
    protects existing database rows from being overwritten by malformed
    provider data while allowing valid rows in the same ticker batch through.
    OHLC prices must be finite and positive except for an exact, versioned,
    instrument/date/field special-case approval from the Quality Gate registry.
    Volume must be finite and non-negative. Registry errors fail closed.
    """
    try:
        # Local import avoids a module-level cycle: the Quality Gate consults
        # historical_ohlcv for exchange calendars at runtime.
        from ohlcv_quality_gate import (
            DEFAULT_REGISTRY, _approved_negative_reason_codes,
            _negative_value_is_evidenced, _load_registry,
        )
        quality_registry = _load_registry(DEFAULT_REGISTRY)
    except Exception:
        quality_registry = {}
        _approved_negative_reason_codes = None
        _negative_value_is_evidenced = None

    accepted: dict[str, pd.DataFrame] = {}
    for ticker, frame in frames.items():
        normalised = _normalise_frame(frame)
        valid_indices = []
        invalid_samples = []
        invalid_count = 0
        for idx, row in normalised.iterrows():
            allowed_negative_codes = set()
            if _approved_negative_reason_codes is not None:
                date_key = pd.Timestamp(idx).date().isoformat()
                record = quality_registry.get((str(ticker).strip().upper(), date_key))
                allowed_negative_codes = _approved_negative_reason_codes(
                    str(ticker).strip().upper(), date_key, record
                )
            reasons = _ohlcv_validation_reasons(
                row, allowed_negative_codes=allowed_negative_codes,
                ticker=str(ticker).strip().upper(),
                date_key=pd.Timestamp(idx).date().isoformat(),
            )
            if reasons:
                invalid_count += 1
                if len(invalid_samples) < 5:
                    day = pd.Timestamp(idx).strftime("%Y-%m-%d")
                    invalid_samples.append(f"{day}: {','.join(reasons)}")
            else:
                valid_indices.append(idx)
        accepted[ticker] = normalised.loc[valid_indices].copy()
        if invalid_count:
            sample_text = "; ".join(invalid_samples)
            print(
                f"WARNUNG-HIST-OHLCV: {ticker}: {invalid_count} strukturell "
                f"ungueltige Kerze(n) (OHLCV) vor Speicherung verworfen"
                + (f"; Beispiele: {sample_text}" if sample_text else ""),
                file=sys.stderr,
            )
    return accepted


def _upsert_frames(
    conn: sqlite3.Connection,
    frames: dict[str, pd.DataFrame],
    *,
    updated_tickers: set[str] | None = None,
    source: str = "yfinance",
) -> int:
    rows = []
    valid_frames = _validated_frames(frames)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    tickers_with_valid_rows = set()
    for ticker, df in valid_frames.items():
        for idx, row in df.iterrows():
            date = pd.Timestamp(idx).strftime("%Y-%m-%d")
            rows.append((ticker, date, *[None if pd.isna(row[c]) else float(row[c]) for c in REQUIRED_COLUMNS], str(source)))
            tickers_with_valid_rows.add(ticker)
    if not rows:
        return 0
    conn.executemany(
        """INSERT OR REPLACE INTO bars
           (ticker,date,open,high,low,close,adj_close,volume,source)
           VALUES (?,?,?,?,?,?,?,?,?)""", rows
    )
    if updated_tickers is not None:
        updated_tickers.update(tickers_with_valid_rows)
    for ticker in tickers_with_valid_rows:
        conn.execute(
            """INSERT INTO instruments(ticker,first_date,last_date,row_count,last_update_utc,source)
               SELECT ?, MIN(date), MAX(date), COUNT(*), ?, ? FROM bars WHERE ticker=?
               ON CONFLICT(ticker) DO UPDATE SET first_date=excluded.first_date,last_date=excluded.last_date,
               row_count=excluded.row_count,last_update_utc=excluded.last_update_utc,source=excluded.source""",
            (ticker, now, str(source), ticker),
        )
    return len(rows)


def persist_quality_accepted_history(
    ticker: str,
    frame: pd.DataFrame,
    *,
    source: str,
    db_path: Path = DEFAULT_DB,
    dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE,
) -> int:
    """Persistiert nur bereits vom produktiven Quality-Gate freigegebene Historie."""
    normalized_ticker = _normalize_market_ticker(ticker)
    if not normalized_ticker:
        raise ValueError(f"Ungueltiger Persistenz-Ticker: {ticker!r}")
    if normalized_ticker in EXCLUDED_TICKERS:
        raise ValueError(f"Ausgeschlossener Ticker darf nicht persistiert werden: {normalized_ticker}")
    if frame is None or frame.empty:
        raise ValueError(f"Keine Historie zum Persistieren fuer {normalized_ticker}")
    if len(frame) < 60:
        raise ValueError(
            f"Zu wenig zusammenhaengende Historie fuer {normalized_ticker}: "
            f"{len(frame)} Bars; mindestens 60 erforderlich"
        )
    quality = (getattr(frame, "attrs", {}) or {}).get("ohlcv_quality", {})
    if not isinstance(quality, dict):
        raise ValueError(f"Quality-Gate-Metadaten fehlen fuer {normalized_ticker}")
    if str(quality.get("quality_status") or "").upper() not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
        raise ValueError(
            f"Quality-Gate hat {normalized_ticker} nicht freigegeben: "
            f"{quality.get('quality_status') or 'UNBEKANNT'}"
        )
    if quality.get("latest_bar_valid") is not True or quality.get("last_3_bars_valid") is not True:
        raise ValueError(f"Letzte/letzte drei Bars fuer {normalized_ticker} sind nicht freigegeben")
    register_ticker(normalized_ticker, dynamic_universe)
    init_db(db_path)
    with _connect(db_path) as conn:
        stored_rows = _upsert_frames(conn, {normalized_ticker: frame}, source=source)
    if stored_rows <= 0:
        raise RuntimeError(f"Keine strukturell gueltigen Bars fuer {normalized_ticker} gespeichert")
    print(
        f"HIST-OHLCV-PERSIST: {normalized_ticker} | source={source} "
        f"rows={stored_rows} | Quality-Gate={quality.get('quality_status')}"
    )
    return stored_rows


def _bootstrap_download_groups(tickers: Iterable[str]) -> list[tuple[list[str], str | None]]:
    """Separate IPO symbols so they use their first valid listing date, not period=max."""
    tickers = list(tickers)
    ipo = [ticker for ticker in tickers if ticker in IPO_LISTING_DATES]
    regular = [ticker for ticker in tickers if ticker not in IPO_LISTING_DATES]
    groups = [(regular, None)] if regular else []
    groups.extend(([ticker], IPO_LISTING_DATES[ticker]) for ticker in ipo)
    return groups


def update_database(
    db_path: Path = DEFAULT_DB,
    source_file: Path = DEFAULT_SOURCE_FILE,
    dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE,
    *,
    force_bootstrap: bool = False,
    repair_gaps: bool = True,
    gap_lookback_days: int = DEFAULT_GAP_LOOKBACK_DAYS,
    only_tickers: Iterable[str] | None = None,
    refresh_current_session_gaps: bool = False,
) -> dict:
    """Update current bars and automatically repair recent missing sessions."""
    if gap_lookback_days < 1:
        raise ValueError("gap_lookback_days muss mindestens 1 sein")
    if refresh_current_session_gaps and only_tickers is None:
        raise ValueError(
            "refresh_current_session_gaps ist nur fuer eine explizit begrenzte Tickerliste erlaubt"
        )
    init_db(db_path)
    discovered = discover_universe(source_file, dynamic_universe)
    if only_tickers is None:
        tickers = discovered
    else:
        requested = set()
        for raw_ticker in only_tickers:
            normalized = _normalize_market_ticker(raw_ticker)
            if not normalized:
                raise ValueError(f"Ungueltiger Ticker in only_tickers: {raw_ticker!r}")
            requested.add(normalized)
        undiscovered = sorted(requested - set(discovered))
        if undiscovered:
            raise ValueError(
                "Gezielte OHLCV-Aktualisierung enthaelt nicht registrierte Ticker: "
                + ", ".join(undiscovered)
            )
        tickers = sorted(requested)
    provider_tickers = [t for t in tickers if t not in NON_YFINANCE_POSITION_TICKERS]
    deferred_provider_tickers = [t for t in tickers if t in NON_YFINANCE_POSITION_TICKERS]
    stats = {
        "tickers": len(tickers), "provider_tickers": len(provider_tickers),
        "deferred_provider_tickers": len(deferred_provider_tickers),
        "missing": 0, "updated": 0, "rows": 0,
        "errors": 0, "gap_repair_enabled": bool(repair_gaps),
        "gap_lookback_days": int(gap_lookback_days),
        "gap_tickers_found": 0, "gap_sessions_found": 0,
        "gap_tickers_attempted": 0, "gap_rows_added": 0,
        "gap_repair_errors": 0, "gap_sessions_remaining": 0,
        "gap_tickers_remaining": 0, "gap_calendar_unverified": 0,
        "gap_registry_reconciliation_before": None,
        "gap_registry_reconciliation_after": None,
    }
    with _connect(db_path) as conn:
        latest = _db_latest(conn)
        missing = provider_tickers if force_bootstrap else [t for t in provider_tickers if t not in latest]
        stats["missing"] = len(missing)

        # Erstaufbau: period=max in kontrollierten Batches. Neu gelistete
        # Symbole werden separat ab ihrem belegten Listingdatum geladen; ein
        # einzelner IPO darf dadurch nicht den regulären Batch-Import blockieren.
        for batch in _chunks(missing, BATCH_SIZE):
            download_groups = _bootstrap_download_groups(batch)
            for group_tickers, listing_start in download_groups:
                if not group_tickers:
                    continue
                try:
                    frames = _download_batch(group_tickers, start=listing_start)
                    updated_tickers = set()
                    with conn:
                        stats["rows"] += _upsert_frames(
                            conn, frames, updated_tickers=updated_tickers
                        )
                    stats["updated"] += len(updated_tickers)
                except Exception as exc:
                    stats["errors"] += 1
                    print(
                        f"WARNUNG-HIST-OHLCV: Bootstrap-Batch fehlgeschlagen "
                        f"({','.join(group_tickers)}): {exc}",
                        file=sys.stderr,
                    )
                if REQUEST_PAUSE_SECONDS:
                    time.sleep(REQUEST_PAUSE_SECONDS)

        # Inkrementell: je Symbol den letzten abgeschlossenen Handelstag des
        # zugeordneten Marktes verwenden. Unbekannte Symbole behalten als
        # Fallback die bisherige BDay-Heuristik; audit_snapshot weist sie separat
        # als nicht verifizierten Handelskalender aus.
        as_of_date = dt.date.today().isoformat()
        legacy_expected = pd.Timestamp.today().normalize() - pd.offsets.BDay(1)
        current_latest = _db_latest(conn)
        stale = []
        session_gap_tickers = []
        missing_history_tickers = []
        for ticker in provider_tickers:
            if ticker not in current_latest:
                if refresh_current_session_gaps:
                    # Ein fehlgeschlagener Erstaufbau hinterlaesst noch keinen
                    # last_date-Wert. Diese offenen Positionen muessen trotzdem
                    # den gezielten Retry-Pfad ausloesen; eine Session-Abfrage
                    # ist ohne gespeicherte Historie nicht erforderlich.
                    stale.append(ticker)
                    session_gap_tickers.append(ticker)
                    missing_history_tickers.append(ticker)
                continue
            if refresh_current_session_gaps:
                # Der normale Stale-Download wartet bewusst mehrere Tage.
                # Bei offenen Positionen muss die finale Pruefung jedoch auch
                # die gerade abgeschlossene Boersensitzung nachladen koennen.
                # Ausschliesslich die explizit uebergebene Positionsliste wird
                # hier geprueft; das globale Universum wird nicht neu geladen.
                from ohlcv_quality_gate import _last_completed_session_date
                expected_session = _last_completed_session_date(ticker)
                if expected_session is None:
                    continue
                if pd.Timestamp(current_latest[ticker]).date() < pd.Timestamp(expected_session).date():
                    stale.append(ticker)
                    session_gap_tickers.append(ticker)
                continue
            calendar_name = _calendar_name_for_ticker(ticker)
            expected_text = None
            if calendar_name:
                try:
                    expected_text = _previous_completed_session_date(calendar_name, as_of_date)
                except Exception:
                    expected_text = None
            # IFEU ist nur bis zum letzten offiziell verifizierten Kalenderjahr
            # abgedeckt. In diesem Fall nicht still auf einen generischen BDay
            # zurueckfallen und damit unbestaetigte Brent-Sessions behaupten.
            if calendar_name == "IFEU" and not expected_text:
                print(
                    "WARNUNG-HIST-OHLCV: IFEU-Stale-Pruefung uebersprungen; "
                    "kein verifizierter Brent-Kalendertag verfuegbar.",
                    file=sys.stderr,
                )
                continue
            expected = pd.Timestamp(expected_text) if expected_text else legacy_expected
            cutoff = expected - pd.Timedelta(days=max(0, STALE_AFTER_DAYS - 1))
            if pd.Timestamp(current_latest[ticker]) < cutoff:
                stale.append(ticker)
        if refresh_current_session_gaps:
            print(
                "HIST-OHLCV-SESSION-REFRESH: "
                f"requested={len(provider_tickers)} stale={len(session_gap_tickers)} "
                f"tickers={','.join(session_gap_tickers) if session_gap_tickers else 'NONE'}"
            )
        for batch in _chunks(stale, BATCH_SIZE):
            # Ticker mit vorhandener Historie koennen inkrementell ab dem
            # letzten gespeicherten Kurs aktualisiert werden. Ticker ohne
            # Historie benoetigen dagegen denselben kontrollierten Bootstrap
            # wie beim Erstaufbau (inklusive Sonderbehandlung bekannter IPOs).
            missing_batch = [ticker for ticker in batch if ticker in missing_history_tickers]
            existing_batch = [ticker for ticker in batch if ticker not in missing_history_tickers]
            download_groups = []
            if existing_batch:
                min_date = min(
                    pd.Timestamp(current_latest[ticker]) for ticker in existing_batch
                ) - pd.Timedelta(days=5)
                download_groups.append((existing_batch, min_date.strftime("%Y-%m-%d")))
            if missing_batch:
                download_groups.extend(_bootstrap_download_groups(missing_batch))
            for download_tickers, download_start in download_groups:
                try:
                    frames = _download_batch(download_tickers, start=download_start)
                    updated_tickers = set()
                    with conn:
                        # Bestehendes inkrementelles Update-Verhalten bleibt erhalten:
                        # Yahoo darf aktuelle Werte im normalen Stale-Update korrigieren.
                        stats["rows"] += _upsert_frames(
                            conn, frames, updated_tickers=updated_tickers
                        )
                    stats["updated"] += len(updated_tickers)
                except Exception as exc:
                    stats["errors"] += 1
                    print(
                        f"WARNUNG-HIST-OHLCV: Update-Batch fehlgeschlagen "
                        f"({','.join(download_tickers)}): {exc}",
                        file=sys.stderr,
                    )
                if REQUEST_PAUSE_SECONDS:
                    time.sleep(REQUEST_PAUSE_SECONDS)

        # Selbstheilung: alle erwarteten, aber fehlenden Sessions im begrenzten
        # Lookback-Fenster ermitteln. Nur diese Symbole werden erneut geladen;
        # die Reparatur schreibt ausschliesslich noch nicht vorhandene Tage.
        if repair_gaps:
            gap_scan = _detect_recent_trading_day_gaps(
                db_path,
                provider_tickers,
                lookback_days=gap_lookback_days,
                as_of_date=as_of_date,
            )
            initial_gap_dates = gap_scan["gap_dates_by_ticker"]
            # Keep the complete per-ticker/date evidence in the run result;
            # counts alone cannot support a forensic 76-gap reconciliation.
            stats["gap_dates_by_ticker_before"] = initial_gap_dates
            stats["gap_tickers_found"] = gap_scan["gap_ticker_count"]
            stats["gap_sessions_found"] = gap_scan["gap_session_count"]
            stats["gap_calendar_unverified"] = len(gap_scan["calendar_unverified_tickers"])
            stats["gap_registry_reconciliation_before"] = _reconcile_dynamic_gaps_with_registry(
                initial_gap_dates, lookback_start=gap_scan.get("lookback_start"),
                lookback_end=gap_scan.get("lookback_end"), tickers=provider_tickers,
                window_by_ticker=gap_scan.get("lookback_bounds_by_ticker"),
            )

            gap_tickers = sorted(initial_gap_dates)
            for batch in _chunks(gap_tickers, BATCH_SIZE):
                batch_dates = [
                    date_value
                    for ticker in batch
                    for date_value in initial_gap_dates[ticker]
                ]
                if not batch_dates:
                    continue
                download_start = min(batch_dates)
                download_end = (
                    pd.Timestamp(max(batch_dates)) + pd.Timedelta(days=1)
                ).date().isoformat()
                try:
                    # Yahoo liefert bei einzelnen internationalen Titeln
                    # fehlerhafte/fehlende Tagesbars (z. B. Close ausserhalb
                    # High/Low nach fehlerhafter Adjustierung). Nur im gezielten
                    # Gap-Reparaturpfad den offiziellen yfinance-Price-Repair
                    # aktivieren. Die anschliessende Projekt-Validierung bleibt
                    # unverändert fail-closed; ungeprüfte Bars werden nie gespeichert.
                    frames = _download_batch(
                        batch, start=download_start, end=download_end, repair=True
                    )
                    updated_tickers = set()
                    with conn:
                        inserted = _insert_missing_frames(
                            conn, frames, updated_tickers=updated_tickers
                        )
                    stats["gap_rows_added"] += inserted
                    stats["gap_tickers_attempted"] += len(batch)
                    stats["updated"] += len(updated_tickers)
                except sqlite3.Error as exc:
                    # SQLite-Schreib-/Commitfehler sind technische Persistenzfehler,
                    # keine blossen Provider- oder Datenqualitaetsbefunde.
                    stats["errors"] += 1
                    stats["gap_tickers_attempted"] += len(batch)
                    print(
                        f"FEHLER-HIST-OHLCV: SQLite-Persistenz der Kursluecken-Reparatur "
                        f"fehlgeschlagen ({len(batch)} Ticker, {download_start} bis {download_end}): {exc}",
                        file=sys.stderr,
                    )
                except Exception as exc:
                    # Provider-/Validierungsfehler im gezielten Reparaturpfad
                    # bleiben Qualitaetsbefunde; Kandidaten und Positionen werden
                    # anschliessend separat fail-closed geprueft.
                    stats["errors"] += 1
                    stats["gap_repair_errors"] += 1
                    stats["gap_tickers_attempted"] += len(batch)
                    print(
                        f"WARNUNG-HIST-OHLCV: Kursluecken-Reparatur fehlgeschlagen "
                        f"({len(batch)} Ticker, {download_start} bis {download_end}): {exc}",
                        file=sys.stderr,
                    )
                if REQUEST_PAUSE_SECONDS:
                    time.sleep(REQUEST_PAUSE_SECONDS)

            # Nachpruefung: nicht lieferbare Kurse bleiben sichtbar und werden
            # beim naechsten Lauf erneut versucht, statt als repariert zu gelten.
            remaining = _detect_recent_trading_day_gaps(
                db_path,
                provider_tickers,
                lookback_days=gap_lookback_days,
                as_of_date=as_of_date,
            )
            stats["gap_sessions_remaining"] = remaining["gap_session_count"]
            stats["gap_tickers_remaining"] = remaining["gap_ticker_count"]
            stats["gap_dates_by_ticker_after"] = remaining["gap_dates_by_ticker"]
            stats["gap_registry_reconciliation_after"] = _reconcile_dynamic_gaps_with_registry(
                remaining["gap_dates_by_ticker"], lookback_start=remaining.get("lookback_start"),
                lookback_end=remaining.get("lookback_end"), tickers=provider_tickers,
                window_by_ticker=remaining.get("lookback_bounds_by_ticker"),
            )
        else:
            stats["gap_repair_skipped"] = True

    with _connect(db_path) as check_conn:
        current_latest = _db_latest(check_conn)
    stats["ok"] = sum(1 for ticker in provider_tickers if ticker in current_latest)
    stats["missing_after"] = len(provider_tickers) - stats["ok"]
    print(
        "HIST-OHLCV: tickers={tickers} missing_initial={missing} updated={updated} "
        "rows={rows} errors={errors} coverage_ok={ok} coverage_missing={missing_after} "
        "gap_found={gap_sessions_found} gap_added={gap_rows_added} "
        "gap_remaining={gap_sessions_remaining} gap_unverified={gap_calendar_unverified} db={db}".format(
            **stats, db=db_path
        )
    )
    # Keep every unresolved date auditable. Aggregate counts alone are not
    # enough to distinguish a genuine provider omission from a calendar/
    # non-publication mismatch; no gap is silently dismissed or synthesized.
    remaining_gaps = stats.get("gap_dates_by_ticker_after") or {}
    for detail in _format_unresolved_gap_details(remaining_gaps):
        print(detail)
    for phase in ("before", "after"):
        reconciliation = stats.get(f"gap_registry_reconciliation_{phase}")
        if isinstance(reconciliation, dict):
            if reconciliation.get("status") == "COMPLETE":
                print(
                    "HIST-OHLCV-GAP-REGISTRY-RECONCILIATION: "
                    f"phase={phase} dynamic={reconciliation['dynamic_gap_sessions']} "
                    f"registered={reconciliation['registered_gap_sessions_in_window']} "
                    f"matched={reconciliation['matched_gap_sessions']} "
                    f"new={reconciliation['new_dynamic_gap_sessions']} "
                    f"registry_only_not_currently_detected={reconciliation['registry_only_not_currently_detected_sessions']} "
                    f"outside_window={reconciliation['registry_outside_window_sessions']} "
                    f"not_scanned={reconciliation['registry_not_scanned_sessions']}"
                )
            else:
                print(
                    "HIST-OHLCV-GAP-REGISTRY-RECONCILIATION: "
                    f"phase={phase} status=UNAVAILABLE reason={reconciliation.get('reason', 'unknown')}"
                )
    if stats["missing_after"]:
        print(
            f"WARNUNG-HIST-OHLCV: Datenbank unvollstaendig: "
            f"expected={len(provider_tickers)} ok={stats['ok']} missing={stats['missing_after']} errors={stats['errors']}",
            file=sys.stderr,
        )
    if stats["gap_sessions_remaining"]:
        print(
            f"WARNUNG-HIST-OHLCV: {stats['gap_sessions_remaining']} erwartete Handelstagskurse "
            f"bleiben nach Reparatur offen; betroffene Ticker={stats['gap_tickers_remaining']}.",
            file=sys.stderr,
        )
    return stats


def verify_open_positions(
    db_path: Path = DEFAULT_DB,
    positions_file: Path = DEFAULT_OPEN_POSITIONS_FILE,
    *,
    min_rows: int = 60,
    as_of=None,
) -> dict:
    """Prueft offene Positionen auf freigegebene Historie und aktuelle Kurse.

    ETFs/ETCs duerfen genau die unmittelbar vorherige erwartete Boersensitzung
    bis 48 Stunden nach dem offiziellen Schluss der letzten erwarteten Session
    verwenden. Die strukturellen Quality-Gates bleiben unveraendert streng.
    """
    tickers = load_open_position_tickers(positions_file)
    metadata = _load_open_position_metadata(positions_file)
    failures: dict[str, list[str]] = {}
    results: dict[str, dict] = {}
    if not tickers:
        print("HIST-OHLCV-VERIFY: keine offenen Positionen; Pruefung erfolgreich.")
        return {"ok": True, "checked": 0, "failures": {}, "results": {}}

    from ohlcv_quality_gate import _last_completed_session_date
    for ticker in tickers:
        reasons: list[str] = []
        freshness_grace_applied = False
        frame = load_history(ticker, db_path)
        if frame.empty:
            reasons.append("NO_STORED_BARS")
            quality = {}
        else:
            quality = (getattr(frame, "attrs", {}) or {}).get("ohlcv_quality", {})
            if not isinstance(quality, dict):
                quality = {}
            if len(frame) < int(min_rows):
                reasons.append(f"INSUFFICIENT_HISTORY:{len(frame)}<{int(min_rows)}")
            status = str(quality.get("quality_status") or "").upper()
            if status not in {"PASS", "PASS_WITH_EXCLUSIONS"}:
                reasons.append(f"QUALITY_GATE:{status or 'UNKNOWN'}")
            if quality.get("latest_bar_valid") is not True:
                reasons.append("LATEST_BAR_NOT_VALID")
            if quality.get("last_3_bars_valid") is not True:
                reasons.append("LAST_3_BARS_NOT_VALID")
            try:
                expected = (
                    _last_completed_session_date(ticker)
                    if as_of is None
                    else _last_completed_session_date(ticker, as_of=as_of)
                )
            except Exception as exc:
                expected = None
                reasons.append(f"EXPECTED_SESSION_ERROR:{type(exc).__name__}")
            if expected is None:
                if not any(reason.startswith("EXPECTED_SESSION_ERROR:") for reason in reasons):
                    reasons.append("EXPECTED_SESSION_UNAVAILABLE")
            else:
                actual_latest = pd.Timestamp(frame.index.max()).date()
                expected_date = pd.Timestamp(expected).date()
                if actual_latest < expected_date:
                    instrument_type, instrument_name = metadata.get(ticker, ("", ""))
                    if (
                        _is_etf_or_etc(instrument_type, instrument_name)
                        and _etf_etc_freshness_grace_is_active(
                            ticker, actual_latest, expected_date, as_of=as_of
                        )
                    ):
                        freshness_grace_applied = True
                        print(
                            f"INFO-HIST-OHLCV-FRESHNESS: {ticker}: ETF/ETC-Kurs "
                            "innerhalb der zusaetzlichen 48h-Gueltigkeit akzeptiert."
                        )
                    else:
                        reasons.append(
                            f"STALE_HISTORY:{actual_latest.isoformat()}"
                            f"<{expected_date.isoformat()}"
                        )
        results[ticker] = {
            "rows": int(len(frame)),
            "last_date": None if frame.empty else pd.Timestamp(frame.index.max()).date().isoformat(),
            "quality_status": str(quality.get("quality_status") or "UNKNOWN"),
            "freshness_grace_applied": freshness_grace_applied,
            "reasons": reasons,
        }
        if reasons:
            failures[ticker] = reasons

    ok = not failures
    print(
        f"HIST-OHLCV-VERIFY: checked={len(tickers)} ok={len(tickers) - len(failures)} "
        f"failed={len(failures)}"
    )
    for ticker, reasons in failures.items():
        print(f"HIST-OHLCV-VERIFY-FAIL: {ticker}: {'; '.join(reasons)}", file=sys.stderr)
    return {"ok": ok, "checked": len(tickers), "failures": failures, "results": results}


def coverage(db_path: Path = DEFAULT_DB, source_file: Path = DEFAULT_SOURCE_FILE, dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE) -> pd.DataFrame:
    tickers = discover_universe(source_file, dynamic_universe)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT ticker, first_date, last_date, row_count, last_update_utc, source FROM instruments"
        ).fetchall()
    existing = {r[0]: r[1:] for r in rows}
    out = []
    for ticker in tickers:
        r = existing.get(ticker)
        out.append({
            "Ticker": ticker,
            "First": r[0] if r else None,
            "Last": r[1] if r else None,
            "Rows": r[2] if r else 0,
            "UpdatedUTC": r[3] if r else None,
            "Source": r[4] if r else None,
            "Status": "OK" if r and r[2] else "MISSING",
        })
    return pd.DataFrame(out).sort_values(["Status", "Ticker"])


def _load_bar_dates_by_ticker(db_path: Path) -> dict[str, set[str]]:
    """Load stored date labels once for the full-history session-gap audit."""
    result: dict[str, set[str]] = {}
    with _connect(db_path) as conn:
        for ticker, date_value in conn.execute(
            "SELECT ticker, date FROM bars ORDER BY ticker, date"
        ):
            result.setdefault(str(ticker), set()).add(str(date_value))
    return result


def _format_unresolved_gap_details(gap_dates_by_ticker: dict) -> list[str]:
    """Format exact unresolved ticker/session gaps without assigning a cause."""
    details = []
    for ticker, dates in sorted((gap_dates_by_ticker or {}).items()):
        calendar_name = _calendar_name_for_ticker(ticker) or "UNKNOWN"
        for gap_date in sorted(str(value) for value in dates):
            details.append(
                "HIST-OHLCV-GAP-DETAIL: "
                f"ticker={ticker} date={gap_date} calendar={calendar_name} "
                "classification=UNRESOLVED_PROVIDER_OR_CALENDAR "
                "action=NO_SYNTHETIC_BAR"
            )
    return details


def _detect_recent_trading_day_gaps(
    db_path: Path,
    tickers: Iterable[str],
    *,
    lookback_days: int = DEFAULT_GAP_LOOKBACK_DAYS,
    as_of_date: str | None = None,
) -> dict:
    """Find missing expected sessions in a bounded recent window.

    The check includes trailing sessions up to the last completed session,
    unlike the historical audit which only classifies interior gaps. Unknown
    calendars are reported and never guessed.
    """
    symbols = sorted({str(t).strip().upper() for t in tickers if str(t).strip()})
    today = pd.Timestamp(as_of_date or dt.date.today().isoformat()).normalize()
    cutoff = (today - pd.Timedelta(days=max(1, int(lookback_days)))).date().isoformat()
    bounds: dict[str, tuple[str, str]] = {}
    observed: dict[str, set[str]] = {}
    if not symbols:
        return {
            "gap_dates_by_ticker": {},
            "gap_ticker_count": 0,
            "gap_session_count": 0,
            "calendar_unverified_tickers": [],
            "calendar_unverified_reasons": {},
            "lookback_start": cutoff,
            "lookback_end": None,
            "lookback_bounds_by_ticker": {},
        }

    with _connect(db_path) as conn:
        for ticker, first_date, last_date in conn.execute(
            "SELECT ticker, MIN(date), MAX(date) FROM bars GROUP BY ticker"
        ):
            if ticker in symbols and first_date and last_date:
                bounds[str(ticker)] = (str(first_date), str(last_date))
        for ticker, date_value in conn.execute(
            "SELECT ticker, date FROM bars WHERE date >= ? ORDER BY ticker, date",
            (cutoff,),
        ):
            if ticker in symbols:
                observed.setdefault(str(ticker), set()).add(str(date_value))

    gap_dates: dict[str, list[str]] = {}
    unverified: set[str] = set()
    reasons: dict[str, str] = {}
    completed_by_calendar: dict[str, str | None] = {}
    lookback_bounds_by_ticker: dict[str, dict[str, str]] = {}

    for ticker in symbols:
        date_bounds = bounds.get(ticker)
        if not date_bounds:
            continue
        first_date, last_date = date_bounds
        # A ticker far behind the recent window is handled by the existing
        # stale-tail downloader first; its refreshed history is checked below.
        if last_date < cutoff:
            continue
        calendar_name = _calendar_name_for_ticker(ticker)
        if not calendar_name:
            unverified.add(ticker)
            reasons[ticker] = "Kein eindeutig zugeordneter Handelskalender"
            continue
        if calendar_name not in completed_by_calendar:
            try:
                completed_by_calendar[calendar_name] = _previous_completed_session_date(
                    calendar_name, today.date().isoformat()
                )
            except Exception as exc:
                completed_by_calendar[calendar_name] = None
                reasons[f"__calendar__:{calendar_name}"] = (
                    f"Letzte abgeschlossene Session nicht ermittelbar: {type(exc).__name__}"
                )
        expected_end = completed_by_calendar[calendar_name]
        if not expected_end:
            unverified.add(ticker)
            reasons[ticker] = (
                reasons.get(f"__calendar__:{calendar_name}")
                or f"Letzte abgeschlossene Session fuer {calendar_name} nicht ermittelbar"
            )
            continue

        earliest_supported = CALENDAR_EARLIEST_DATES.get(calendar_name, "1980-01-01")
        range_start = max(cutoff, first_date, earliest_supported)
        if range_start > expected_end:
            continue
        try:
            if calendar_name == "IFEU" and expected_end > IFEU_CALENDAR_VERIFIED_END:
                unverified.add(ticker)
                reasons[ticker] = (
                    f"IFEU-Kalender nur fuer {earliest_supported} bis "
                    f"{IFEU_CALENDAR_VERIFIED_END} verifiziert"
                )
                continue
            session_dates = _calendar_session_dates(
                calendar_name, range_start, expected_end
            )
            lookback_bounds_by_ticker[ticker] = {
                "start": range_start,
                "end": expected_end,
            }
            expected_dates = {
                value for value in session_dates if range_start <= value <= expected_end
            }
        except Exception as exc:
            unverified.add(ticker)
            reasons[ticker] = f"Kalender {calendar_name} nicht auswertbar: {type(exc).__name__}"
            continue

        expected_dates = _expected_daily_bar_dates(calendar_name, expected_dates)
        missing_dates = sorted(expected_dates - observed.get(ticker, set()))
        if missing_dates:
            gap_dates[ticker] = missing_dates

    return {
        "gap_dates_by_ticker": gap_dates,
        "gap_ticker_count": len(gap_dates),
        "gap_session_count": sum(len(values) for values in gap_dates.values()),
        "calendar_unverified_tickers": sorted(unverified),
        "calendar_unverified_reasons": {
            key: value for key, value in reasons.items() if not key.startswith("__calendar__:")
        },
        "lookback_start": cutoff,
        "lookback_end": max(
            (value for value in completed_by_calendar.values() if value is not None),
            default=None,
        ),
        "lookback_bounds_by_ticker": lookback_bounds_by_ticker,
    }


def _insert_missing_frames(
    conn: sqlite3.Connection,
    frames: dict[str, pd.DataFrame],
    *,
    updated_tickers: set[str] | None = None,
) -> int:
    """Insert downloaded bars only where (ticker, date) is not already stored.

    Existing OHLCV values are intentionally immutable in this repair path.
    """
    valid_frames = _validated_frames(frames)
    rows_by_ticker = {}
    for ticker, df in valid_frames.items():
        rows = []
        for idx, row in df.iterrows():
            date_value = pd.Timestamp(idx).strftime("%Y-%m-%d")
            rows.append((
                ticker,
                date_value,
                *[None if pd.isna(row[column]) else float(row[column]) for column in REQUIRED_COLUMNS],
                "yfinance",
            ))
        if rows:
            rows_by_ticker[ticker] = rows
    if not rows_by_ticker:
        return 0

    inserted = 0
    actually_updated = set()
    for ticker, rows in rows_by_ticker.items():
        before = conn.total_changes
        conn.executemany(
            """INSERT OR IGNORE INTO bars
               (ticker,date,open,high,low,close,adj_close,volume,source)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        ticker_inserted = conn.total_changes - before
        inserted += ticker_inserted
        if ticker_inserted:
            actually_updated.add(ticker)
    if updated_tickers is not None:
        updated_tickers.update(actually_updated)

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    for ticker in actually_updated:
        conn.execute(
            """INSERT INTO instruments(ticker,first_date,last_date,row_count,last_update_utc,source)
               SELECT ?, MIN(date), MAX(date), COUNT(*), ?, ? FROM bars WHERE ticker=?
               ON CONFLICT(ticker) DO UPDATE SET first_date=excluded.first_date,last_date=excluded.last_date,
               row_count=excluded.row_count,last_update_utc=excluded.last_update_utc,source=excluded.source""",
            (ticker, now, "yfinance", ticker),
        )
    return inserted


def _build_audit_dimensions(status_counts: dict, gap_audit: dict) -> dict:
    """Keep symbol validity and expected-session coverage as separate facts."""
    counts = {state: int((status_counts or {}).get(state, 0) or 0)
              for state in ("VALID", "MISSING", "STALE", "INVALID")}
    total = int((status_counts or {}).get("TOTAL", sum(counts.values())) or 0)
    counts["OTHER"] = max(0, total - sum(counts.values()))
    symbol_status = "UNAVAILABLE" if total <= 0 else ("VALID" if counts["VALID"] == total else "INCOMPLETE")
    gap_tickers = list((gap_audit or {}).get("gap_tickers", []) or [])
    recent_gap_tickers = list((gap_audit or {}).get("recent_gap_tickers", []) or [])
    historical_only = list((gap_audit or {}).get("historical_only_gap_tickers", []) or [])
    calendar_unverified = list((gap_audit or {}).get("calendar_unverified_tickers", []) or [])
    calendar_incomplete = list((gap_audit or {}).get("calendar_coverage_incomplete_tickers", []) or [])
    session_status = (
        "UNAVAILABLE" if total <= 0 else
        "GAPS" if gap_tickers else
        "UNVERIFIED" if calendar_unverified or calendar_incomplete else "COMPLETE"
    )
    return {
        "symbol_validity": {"status": symbol_status, "counts": {**counts, "TOTAL": total}},
        "session_coverage": {
            "status": session_status,
            "gap_ticker_count": len(gap_tickers),
            "recent_gap_ticker_count": len(recent_gap_tickers),
            "historical_only_gap_ticker_count": len(historical_only),
            "calendar_unverified_ticker_count": len(calendar_unverified),
            "calendar_coverage_incomplete_ticker_count": len(calendar_incomplete),
            "calendar_session_count": int((gap_audit or {}).get("calendar_session_count", 0) or 0),
            "expected_session_count": int((gap_audit or {}).get("expected_session_count", 0) or 0),
            "observed_expected_session_count": int((gap_audit or {}).get("observed_expected_session_count", 0) or 0),
            "unresolved_gap_session_count": int((gap_audit or {}).get("missing_session_count", 0) or 0),
            "legitimate_excluded_session_count": int((gap_audit or {}).get("legitimate_excluded_session_count", 0) or 0),
        },
    }


def _reconcile_dynamic_gaps_with_registry(
    gap_dates_by_ticker: dict, *, lookback_start: str | None, lookback_end: str | None,
    tickers: Iterable[str] | None = None, registry_path: Path | str | None = None,
    window_by_ticker: dict | None = None,
) -> dict:
    """Diagnostic-only comparison of fresh dynamic gaps with the static registry.

    No registry, repair queue, quality status, or gap policy is modified.
    Registry-only rows are named "not currently detected", never "resolved".
    """
    try:
        if registry_path is None:
            from ohlcv_quality_gate import DEFAULT_GAP_REGISTRY
            path = Path(DEFAULT_GAP_REGISTRY)
        else:
            path = Path(registry_path)
        if not path.is_file():
            return {"status": "UNAVAILABLE", "registry_path": str(path), "reason": "Gap-Registry fehlt oder ist keine Datei"}
        if not lookback_start or not lookback_end:
            return {"status": "UNAVAILABLE", "registry_path": str(path), "reason": "Dynamisches Gap-Fenster besitzt keinen vollständigen Start-/Endstichtag"}
        start = pd.Timestamp(lookback_start).date().isoformat()
        end = pd.Timestamp(lookback_end).date().isoformat()
        if start > end:
            return {"status": "UNAVAILABLE", "registry_path": str(path), "reason": "Dynamisches Gap-Fenster ist invertiert"}
        selected = {str(v).strip().upper() for v in (tickers or []) if str(v).strip()}
        if not selected:
            selected = {str(v).strip().upper() for v in (gap_dates_by_ticker or {}) if str(v).strip()}
        normalized_windows = {}
        for raw_ticker, bounds in (window_by_ticker or {}).items():
            ticker = str(raw_ticker).strip().upper()
            if not ticker or not isinstance(bounds, dict):
                continue
            try:
                window_start = pd.Timestamp(bounds.get("start")).date().isoformat()
                window_end = pd.Timestamp(bounds.get("end")).date().isoformat()
            except (TypeError, ValueError):
                continue
            if window_start <= window_end:
                normalized_windows[ticker] = (window_start, window_end)
        dynamic = set()
        for raw_ticker, days in (gap_dates_by_ticker or {}).items():
            ticker = str(raw_ticker).strip().upper()
            if ticker not in selected:
                continue
            ticker_window = normalized_windows.get(ticker, (start, end))
            for raw_day in (days or []):
                day = pd.Timestamp(raw_day).date().isoformat()
                if ticker_window[0] <= day <= ticker_window[1]:
                    dynamic.add((ticker, day))
        registry_window, registry_outside, registry_not_scanned, seen = set(), set(), set(), set()
        raw_rows = duplicate_rows = 0
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not {"ticker", "missing_date"}.issubset({str(v).strip() for v in reader.fieldnames}):
                return {"status": "UNAVAILABLE", "registry_path": str(path), "reason": "Gap-Registry besitzt nicht die Pflichtspalten ticker/missing_date"}
            for row in reader:
                raw_rows += 1
                timeframe = str(row.get("timeframe") or "1d").strip().casefold()
                if timeframe not in {"1d", "1day", "daily", "1 day"}:
                    continue
                ticker = str(row.get("ticker") or "").strip().upper()
                day = str(row.get("missing_date") or "").strip()[:10]
                if not ticker or ticker not in selected or not day:
                    continue
                try:
                    day = pd.Timestamp(day).date().isoformat()
                except (TypeError, ValueError):
                    continue
                key = (ticker, day)
                if key in seen:
                    duplicate_rows += 1
                seen.add(key)
                ticker_window = normalized_windows.get(ticker)
                if window_by_ticker is not None and ticker_window is None:
                    registry_not_scanned.add(key)
                elif ticker_window is not None and ticker_window[0] <= day <= ticker_window[1]:
                    registry_window.add(key)
                elif ticker_window is not None:
                    registry_outside.add(key)
                elif start <= day <= end:
                    registry_window.add(key)
                else:
                    registry_outside.add(key)
        matched = dynamic & registry_window
        new_dynamic = dynamic - registry_window
        registry_only = registry_window - dynamic
        def grouped(values):
            result = {}
            for ticker, day in sorted(values):
                result.setdefault(ticker, []).append(day)
            return result
        return {
            "status": "COMPLETE", "registry_path": str(path), "window_start": start, "window_end": end,
            "selected_ticker_count": len(selected), "registry_rows_read": raw_rows,
            "duplicate_registry_rows": duplicate_rows, "dynamic_gap_sessions": len(dynamic),
            "registered_gap_sessions_in_window": len(registry_window), "matched_gap_sessions": len(matched),
            "new_dynamic_gap_sessions": len(new_dynamic),
            "registry_only_not_currently_detected_sessions": len(registry_only),
            "registry_outside_window_sessions": len(registry_outside),
            "registry_not_scanned_sessions": len(registry_not_scanned),
            "dynamic_gap_dates_by_ticker": grouped(dynamic),
            "matched_gap_dates_by_ticker": grouped(matched),
            "new_dynamic_gap_dates_by_ticker": grouped(new_dynamic),
            "registered_gap_dates_by_ticker": grouped(registry_window),
            "registry_only_not_currently_detected_dates_by_ticker": grouped(registry_only),
            "registry_outside_window_dates_by_ticker": grouped(registry_outside),
            "registry_not_scanned_dates_by_ticker": grouped(registry_not_scanned),
        }
    except (OSError, UnicodeError, ValueError, TypeError, OverflowError, csv.Error) as exc:
        return {"status": "UNAVAILABLE", "registry_path": str(registry_path) if registry_path is not None else None,
                "reason": f"Gap-Registry-Abgleich nicht ausführbar: {type(exc).__name__}: {exc}"}


def audit_snapshot(
    db_path: Path = DEFAULT_DB,
    source_file: Path = DEFAULT_SOURCE_FILE,
    dynamic_universe: Path = DEFAULT_DYNAMIC_UNIVERSE,
    *,
    stale_after_days: int = STALE_AFTER_DAYS,
    candidate_tickers: Iterable[str] | None = None,
    explicit_no_candidates: bool = False,
) -> dict:
    """Liefert den strukturierten OHLCV-Prüfnachweis direkt aus der Research-DB.

    Ein Symbol gilt nur dann als abgedeckt, wenn eine gespeicherte Historie
    vorhanden ist. Als veraltet gilt ein letzter Kursstand, der hinter dem
    letzten abgeschlossenen Handelstag seines Marktkalenders um mehr als den
    konfigurierten Puffer zurückliegt. Zusaetzlich werden fehlende Sitzungen
    innerhalb der vorhandenen Historie als eigene Luecken-Dimension erfasst;
    Wochenenden und marktspezifische Feiertage gelten dabei nicht als Luecke.
    Die Funktion behauptet keine Kandidatenwirkung, die sie nicht aus dem
    Datenbestand ableiten kann.
    """
    checked_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    if not db_path.exists():
        return {
            "status": "unavailable", "checked_at": checked_at,
            "universe_count": 0, "covered_count": 0,
            "missing_tickers": [], "stale_tickers": [], "affected_candidates": [],
            "gap_tickers": [], "recent_gap_tickers": [], "historical_gap_tickers": [],
            "historical_only_gap_tickers": [], "calendar_unverified_tickers": [],
            "calendar_coverage_incomplete_tickers": [],
            "trading_day_gap_details": {},
            **_build_audit_dimensions({}, {}),
            "error": f"OHLCV-Datenbank fehlt: {db_path}",
        }
    try:
        tickers = discover_universe(source_file, dynamic_universe)

        # Audit und Import muessen denselben OHLCV-Vertrag verwenden. Eine
        # reine SQL-Pruefung auf <= 0 wuerde die eng begrenzten, im Quality
        # Gate belegten WTI-Werte erneut als INVALID markieren. Die SQLite-
        # Funktion delegiert deshalb an dieselbe Registry- und Evidenzlogik.
        from ohlcv_quality_gate import (
            DEFAULT_REGISTRY, _approved_negative_reason_codes,
            _load_registry,
        )
        quality_registry = _load_registry(DEFAULT_REGISTRY)

        def _audit_row_invalid(ticker, date_key, open_value, high_value,
                               low_value, close_value, volume_value):
            ticker_key = str(ticker or "").strip().upper()
            date_text = str(date_key or "")[:10]
            record = quality_registry.get((ticker_key, date_text))
            allowed_codes = _approved_negative_reason_codes(
                ticker_key, date_text, record
            )
            row = pd.Series({
                "Open": open_value, "High": high_value, "Low": low_value,
                "Close": close_value, "Volume": volume_value,
            })
            return int(bool(_ohlcv_validation_reasons(
                row, allowed_negative_codes=allowed_codes,
                ticker=ticker_key, date_key=date_text,
            )))

        with _connect(db_path) as conn:
            conn.create_function("ohlcv_row_invalid", 7, _audit_row_invalid)
            rows = conn.execute(
                """SELECT i.ticker, i.row_count, MAX(b.date),
                          SUM(CASE WHEN b.date IS NOT NULL AND
                                       ohlcv_row_invalid(
                                           b.ticker, b.date, b.open, b.high,
                                           b.low, b.close, b.volume
                                       ) = 1
                                   THEN 1 ELSE 0 END),
                          SUM(CASE WHEN b.date >= date('now', '-90 days') AND
                                       ohlcv_row_invalid(
                                           b.ticker, b.date, b.open, b.high,
                                           b.low, b.close, b.volume
                                       ) = 1
                                   THEN 1 ELSE 0 END),
                          COUNT(b.date)
                   FROM instruments i LEFT JOIN bars b ON b.ticker=i.ticker
                   GROUP BY i.ticker, i.row_count"""
            ).fetchall()
        existing = {str(t): (int(n or 0), last, int(invalid or 0),
                             int(recent_invalid or 0), int(actual or 0))
                    for t, n, last, invalid, recent_invalid, actual in rows}
        missing = sorted(t for t in tickers if t not in existing or existing[t][0] <= 0
                         or not existing[t][1] or existing[t][4] <= 0)
        invalid_tickers = sorted(t for t in tickers if t in existing and existing[t][2] > 0)
        recent_invalid_tickers = sorted(t for t in tickers if t in existing and existing[t][3] > 0)
        historical_only_invalid_tickers = sorted(set(invalid_tickers) - set(recent_invalid_tickers))
        # Historische Befunde bleiben vollständig nachvollziehbar, bestimmen
        # aber nicht mehr den aktuellen Symbolstatus. Für aktuelle Trading-
        # Freigaben zählen INVALID-Kerzen im jüngsten 90-Tage-Fenster; ältere
        # Kerzen werden separat als historischer Bestand ausgewiesen.
        historical_only_invalid_candle_count = sum(
            max(0, existing[ticker][2] - existing[ticker][3])
            for ticker in tickers if ticker in existing
        )
        recent_invalid_candle_count = sum(
            existing[ticker][3] for ticker in tickers if ticker in existing
        )
        invalid_candle_count = sum(
            existing[ticker][2] for ticker in tickers if ticker in existing
        )
        # Die Aktualitaet wird gegen den letzten abgeschlossenen Handelstag
        # des jeweiligen Marktes geprueft, nicht gegen einen globalen BDay.
        as_of_date = dt.date.today().isoformat()
        stale_values = []
        stale_calendar_unverified = set()
        for ticker in tickers:
            if ticker not in existing or existing[ticker][0] <= 0 or not existing[ticker][1]:
                continue
            calendar_name = _calendar_name_for_ticker(ticker)
            if not calendar_name:
                stale_calendar_unverified.add(ticker)
                continue
            try:
                expected_text = _previous_completed_session_date(calendar_name, as_of_date)
            except Exception:
                expected_text = None
            if not expected_text:
                stale_calendar_unverified.add(ticker)
                continue
            cutoff = pd.Timestamp(expected_text) - pd.Timedelta(
                days=max(0, int(stale_after_days) - 1)
            )
            if pd.Timestamp(existing[ticker][1]) < cutoff:
                stale_values.append(ticker)
        stale = sorted(stale_values)
        gap_audit = _analyse_trading_day_gaps(
            observed_dates_by_ticker={
                ticker: dates
                for ticker, dates in _load_bar_dates_by_ticker(db_path).items()
                if ticker in set(tickers)
            },
            as_of_date=as_of_date,
            recent_days=90,
        )
        calendar_unverified = sorted(
            set(gap_audit["calendar_unverified_tickers"]) | stale_calendar_unverified
        )
        gap_audit["calendar_unverified_tickers"] = calendar_unverified
        covered = sum(1 for t in tickers if t in existing and existing[t][0] > 0
                      and existing[t][1] and existing[t][4] > 0)
        invalid_tickers = sorted(set(invalid_tickers))
        candidate_set = sorted({str(t).strip().upper() for t in (candidate_tickers or []) if str(t).strip()})
        mapped_candidates = bool(candidate_set)
        # Historical anomalies remain visible, but only anomalies in the last
        # 90 calendar days affect current candidate eligibility.
        problem_tickers = (
            set(missing) | set(stale) | set(recent_invalid_tickers)
            | set(gap_audit["recent_gap_tickers"])
            | set(calendar_unverified)
        )
        affected = sorted(set(candidate_set) & problem_tickers)
        unmapped_candidates = sorted(set(candidate_set) - set(tickers))
        status = (
            "complete"
            if tickers and covered == len(tickers) and not missing and not stale
            and not recent_invalid_tickers and not gap_audit["recent_gap_tickers"]
            and not calendar_unverified
            and not gap_audit["calendar_coverage_incomplete_tickers"]
            else "gaps"
        )
        candidate_mapping_complete = (mapped_candidates or explicit_no_candidates) and not unmapped_candidates
        # Exactly one mutually exclusive, trading-relevant quality state per
        # universe symbol. Missing takes precedence, then recent INVALID,
        # then stale, otherwise valid. Historical-only INVALID candles remain
        # in the dedicated historical lists/counts and do not block the symbol.
        status_by_ticker = {}
        missing_set = set(missing)
        recent_invalid_set = set(recent_invalid_tickers)
        stale_set = set(stale)
        for ticker in tickers:
            if ticker in missing_set:
                status_by_ticker[ticker] = "MISSING"
            elif ticker in recent_invalid_set:
                status_by_ticker[ticker] = "INVALID"
            elif ticker in stale_set:
                status_by_ticker[ticker] = "STALE"
            else:
                status_by_ticker[ticker] = "VALID"
        status_counts = {
            state: sum(1 for value in status_by_ticker.values() if value == state)
            for state in ("VALID", "MISSING", "STALE", "INVALID")
        }
        status_counts["TOTAL"] = sum(status_counts.values())
        audit_dimensions = _build_audit_dimensions(status_counts, gap_audit)
        candidate_impact = (
            "affected_candidates_detected" if affected
            else "none_detected_in_checked_candidates"
            if candidate_mapping_complete
            else "candidate_mapping_incomplete"
        )
        return {
            "status": status, "checked_at": checked_at,
            "universe_count": len(tickers), "covered_count": covered,
            "missing_tickers": missing, "stale_tickers": stale,
            "invalid_ohlcv_tickers": invalid_tickers,
            "recent_invalid_ohlcv_tickers": recent_invalid_tickers,
            "historical_only_invalid_ohlcv_tickers": historical_only_invalid_tickers,
            "invalid_ohlcv_policy_days": 90,
            "invalid_ohlcv_candle_count": invalid_candle_count,
            "recent_invalid_ohlcv_candle_count": recent_invalid_candle_count,
            "historical_only_invalid_ohlcv_candle_count": historical_only_invalid_candle_count,
            "historical_only_invalid_ohlcv_ticker_count": len(historical_only_invalid_tickers),
            **gap_audit,
            "affected_candidates": affected,
            "candidate_tickers_checked": candidate_set,
            "unmapped_candidate_tickers": unmapped_candidates,
            "candidate_mapping_complete": candidate_mapping_complete,
            "candidate_impact": candidate_impact,
            "quality_status_counts": status_counts,
            "quality_status_by_ticker": status_by_ticker,
            **audit_dimensions,
            "source": str(db_path),
        }
    except Exception as exc:
        return {
            "status": "unavailable", "checked_at": checked_at,
            "universe_count": 0, "covered_count": 0,
            "missing_tickers": [], "stale_tickers": [], "affected_candidates": [],
            "gap_tickers": [], "recent_gap_tickers": [], "historical_gap_tickers": [],
            "historical_only_gap_tickers": [], "calendar_unverified_tickers": [],
            "calendar_coverage_incomplete_tickers": [],
            "trading_day_gap_details": {},
            **_build_audit_dimensions({}, {}),
            "error": f"OHLCV-Prüfung fehlgeschlagen: {type(exc).__name__}: {exc}",
        }


def load_recent_history(
    ticker: str, db_path: Path = DEFAULT_DB, *, window_sessions: int = 252,
) -> pd.DataFrame:
    """Lädt den für das aktuelle Quality-Gate benötigten OHLCV-Ausschnitt roh.

    Der Ausschnitt umfasst dieselbe kalenderbasierte Obergrenze wie das
    zentrale Gate (maximal ``window_sessions * 3`` Kalendertage vor dem
    letzten gespeicherten Bar). Anders als ``load_history`` wird hier weder
    die vollständige Historie gelesen noch ein vorgelagertes Quality-Gate
    ausgeführt. ``market_cache.get_yf_history`` wendet anschließend genau
    einmal das zentrale Gate mit der vom Aufrufer angeforderten Fenster- und
    Struktur-Policy an. Die vollständige Research-/Backtest-Ladefunktion
    ``load_history`` bleibt unverändert.
    """
    if not db_path.exists():
        return pd.DataFrame()
    symbol = str(ticker or "").strip().upper()
    if not symbol:
        return pd.DataFrame()
    lookback_days = max(30, int(window_sessions) * 3)
    query = """SELECT date, open AS Open, high AS High, low AS Low, close AS Close,
                      adj_close AS "Adj Close", volume AS Volume, source
               FROM bars
               WHERE ticker=? AND date >= date(
                   (SELECT MAX(date) FROM bars WHERE ticker=?), ?
               )
               ORDER BY date"""
    with _connect(db_path) as conn:
        df = pd.read_sql_query(
            query, conn,
            params=(symbol, symbol, f"-{lookback_days} days"),
            parse_dates=["date"],
        )
    if df.empty:
        return df
    source_by_date = {
        pd.Timestamp(row.date).strftime("%Y-%m-%d"): str(row.source or "")
        for row in df[["date", "source"]].itertuples(index=False)
    }
    frame = df.drop(columns=["source"]).set_index("date")
    frame.attrs["history_sources"] = source_by_date
    frame.attrs["history_load_mode"] = "RECENT_RAW_FOR_CENTRAL_QUALITY_GATE"
    frame.attrs["history_lookback_calendar_days"] = lookback_days
    return frame


def load_history(ticker: str, db_path: Path = DEFAULT_DB) -> pd.DataFrame:
    if not db_path.exists():
        return pd.DataFrame()
    with _connect(db_path) as conn:
        df = pd.read_sql_query(
            """SELECT date, open AS Open, high AS High, low AS Low, close AS Close,
                      adj_close AS "Adj Close", volume AS Volume, source
               FROM bars WHERE ticker=? ORDER BY date""",
            conn, params=(ticker,), parse_dates=["date"]
        )
    if df.empty:
        return df
    source_by_date = {
        pd.Timestamp(row.date).strftime("%Y-%m-%d"): str(row.source or "")
        for row in df[["date", "source"]].itertuples(index=False)
    }
    frame = df.drop(columns=["source"]).set_index("date")
    frame.attrs["history_sources"] = source_by_date
    # Qualitäts-Overlay bleibt strikt read-only: die SQLite-Quelldaten werden
    # weder korrigiert noch überschrieben. Der vollständige Zeitindex bleibt
    # erhalten; die öffentliche Market-Cache-Schicht entscheidet anschließend,
    # ob ein INCOMPLETE-Fenster für Signale freigegeben werden darf.
    try:
        from ohlcv_quality_gate import apply_ohlcv_quality_gate, historical_frame_as_of
        frame, quality = apply_ohlcv_quality_gate(
            frame, ticker, window_sessions=252,
            require_structure=False, preserve_expected_sessions=True,
            full_history=True, as_of=historical_frame_as_of(frame, ticker),
        )
        frame.attrs["ohlcv_quality"] = quality.to_dict()
        frame.attrs["history_sources"] = source_by_date
    except Exception as exc:
        frame.attrs["ohlcv_quality"] = {
            "ticker": str(ticker).strip().upper(),
            "quality_status": "INCOMPLETE",
            "reason_codes": [f"QUALITY_GATE_ERROR:{type(exc).__name__}"],
            "rule_version": "1.4",
        }
    return frame


def main() -> int:
    parser = argparse.ArgumentParser(description="Persistente historische OHLCV-Datenbank")
    parser.add_argument("command", choices=["update", "sync-open-positions", "verify-open-positions", "coverage", "query"], nargs="?", default="update")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE_FILE)
    parser.add_argument("--dynamic-universe", type=Path, default=DEFAULT_DYNAMIC_UNIVERSE)
    parser.add_argument(
        "--summary", action="store_true",
        help=(
            "bei coverage nur die globale Zusammenfassung ausgeben; fehlende "
            "Symbole werden dokumentiert und fuehren weiterhin zu Exitcode 1"
        ),
    )
    parser.add_argument("--ticker")
    parser.add_argument("--positions-file", type=Path, default=DEFAULT_OPEN_POSITIONS_FILE)
    parser.add_argument(
        "--allow-position-exceptions", action="store_true",
        help=(
            "klassifiziert ausschließlich tickerbezogene OHLCV-Prüffehler als "
            "technisch gesperrte Einzelpositionen; globale DB-/Coverage-Gates bleiben separat"
        ),
    )
    parser.add_argument(
        "--exception-report", type=Path, default=Path("ohlcv_open_position_exceptions.json"),
        help="maschinenlesbarer Nachweis für technisch gesperrte Einzelpositionen",
    )
    parser.add_argument("--bootstrap", action="store_true", help="beim Update alle Ticker als fehlend behandeln")
    parser.add_argument(
        "--strict", action="store_true",
        help=(
            "bei primaeren technischen Update-/Bootstrap-Fehlern und fehlenden "
            "globalen Symbolhistorien Exitcode 1 liefern; reine Gap-Reparaturfehler, "
            "verbleibende Kursluecken und nicht verifizierte Kalender bleiben als "
            "Qualitaetsbefund sichtbar und blockieren nicht allein den Exitcode"
        ),
    )
    parser.add_argument("--no-gap-repair", action="store_true", help="automatische Reparatur erkannter Kursluecken deaktivieren")
    parser.add_argument("--gap-lookback-days", type=int, default=DEFAULT_GAP_LOOKBACK_DAYS, help="Rueckblick fuer die automatische Kursluecken-Reparatur (Kalendertage)")
    parser.add_argument(
        "--refresh-current-session-gaps", action="store_true",
        help=(
            "wiederholt bei sync-open-positions gezielt den OHLCV-Download offener "
            "Positionen mit fehlender Historie oder fehlender letzter Handelssitzung"
        ),
    )
    args = parser.parse_args()
    if args.refresh_current_session_gaps and args.command != "sync-open-positions":
        parser.error("--refresh-current-session-gaps ist nur mit sync-open-positions erlaubt")
    if args.allow_position_exceptions and args.command != "verify-open-positions":
        parser.error("--allow-position-exceptions ist nur mit verify-open-positions erlaubt")

    if args.command == "update":
        stats = update_database(
            args.db, args.source, args.dynamic_universe,
            force_bootstrap=args.bootstrap,
            repair_gaps=not args.no_gap_repair,
            gap_lookback_days=args.gap_lookback_days,
        )
        if args.strict:
            errors = int(stats.get("errors", 0) or 0)
            gap_repair_errors = int(stats.get("gap_repair_errors", 0) or 0)
            # Gap-Reparaturfehler sind ein Qualitaetsbefund fuer die betroffenen
            # Handelstage. Sie duerfen nicht als technischer Fehler des
            # primaeren Datenbankupdates gezaehlt werden; Kandidaten- und
            # Positionspruefung entscheiden, ob die nicht reparierte Luecke
            # aktuell relevant ist.
            technical_errors = (
                errors - gap_repair_errors
                if gap_repair_errors <= errors
                else errors + 1  # inkonsistente Fehlerzaehler: fail closed
            )
            missing_after = int(stats.get("missing_after", 0) or 0)
            gap_sessions_remaining = int(stats.get("gap_sessions_remaining", 0) or 0)
            calendar_unverified = int(stats.get("gap_calendar_unverified", 0) or 0)

            # Der Qualitaetsstatus bleibt bewusst streng und universe-weit:
            # offene Handelstagsluecken und nicht verifizierte Kalender werden
            # weiterhin als PARTIAL ausgewiesen. Der Prozess-Exitcode bildet
            # dagegen nur technische Aktualisierungsfehler ab. Ob globale
            # Qualitaetsbefunde den Trading-Radar betreffen, entscheidet
            # anschliessend das kandidatenbezogene OHLCV-Audit sowie die
            # separate Pruefung offener Positionen.
            strict_status = (
                "PARTIAL"
                if errors or gap_repair_errors or missing_after or gap_sessions_remaining or calendar_unverified
                else "COMPLETE"
            )
            print(
                "HIST-OHLCV-STRICT="
                f"{strict_status}|errors={errors}|technical_errors={technical_errors}|"
                f"gap_repair_errors={gap_repair_errors}|missing={missing_after}|"
                f"gap_sessions_remaining={gap_sessions_remaining}|"
                f"calendar_unverified={calendar_unverified}"
            )

            if technical_errors:
                print(
                    "HIST-OHLCV-STRICT-EXIT=1|reason=technical_update_error"
                )
                return 1

            # Fehlende Tickerhistorien bleiben ein harter Coverage-Fehler.
            # Nur Kursluecken innerhalb bereits vorhandener Historien werden
            # nachgelagert auf Kandidaten- und Positionsrelevanz geprueft.
            if missing_after:
                print(
                    "HIST-OHLCV-STRICT-EXIT=1|reason=missing_symbol_history"
                )
                return 1

            if gap_repair_errors or gap_sessions_remaining or calendar_unverified:
                print(
                    "HIST-OHLCV-STRICT-EXIT=0|"
                    "reason=quality_findings_require_relevance_check"
                )
            else:
                print("HIST-OHLCV-STRICT-EXIT=0|reason=complete")
            return 0
        return 0
    if args.command == "sync-open-positions":
        sync_open_positions(
            args.db, args.source, args.dynamic_universe, args.positions_file,
            repair_gaps=not args.no_gap_repair,
            gap_lookback_days=args.gap_lookback_days,
            refresh_current_session_gaps=args.refresh_current_session_gaps,
        )
        return 0
    if args.command == "verify-open-positions":
        report = verify_open_positions(args.db, args.positions_file)
        if not args.allow_position_exceptions:
            return 0 if report["ok"] else 1

        allowed_prefixes = (
            "NO_STORED_BARS", "INSUFFICIENT_HISTORY:", "QUALITY_GATE:",
            "LATEST_BAR_NOT_VALID", "LAST_3_BARS_NOT_VALID", "STALE_HISTORY:",
            "EXPECTED_SESSION_ERROR:", "EXPECTED_SESSION_UNAVAILABLE",
        )
        exceptions = []
        unclassified = []
        for ticker, reasons in sorted((report.get("failures") or {}).items()):
            normalized_reasons = [str(reason).strip() for reason in reasons]
            if not normalized_reasons or any(
                not any(reason == prefix or reason.startswith(prefix) for prefix in allowed_prefixes)
                for reason in normalized_reasons
            ):
                unclassified.append(ticker)
                continue
            result = (report.get("results") or {}).get(ticker, {})
            exceptions.append({
                "ticker": str(ticker),
                "rows": int(result.get("rows", 0) or 0),
                "last_date": result.get("last_date"),
                "quality_status": str(result.get("quality_status") or "UNKNOWN"),
                "reasons": normalized_reasons,
                "technical_status": "BLOCKED",
                "stop_tp_allowed": False,
            })
        positions_path = Path(args.positions_file)
        database_path = Path(args.db)
        manifest = {
            "schema_version": 1,
            "status": (
                "BLOCKED" if unclassified else
                "COMPLETE_WITH_POSITION_EXCEPTIONS" if exceptions else "COMPLETE"
            ),
            "created_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
            "positions_file": str(positions_path),
            "positions_file_sha256": hashlib.sha256(positions_path.read_bytes()).hexdigest()
                if positions_path.is_file() else None,
            "database_file": str(database_path),
            "database_file_sha256": hashlib.sha256(database_path.read_bytes()).hexdigest()
                if database_path.is_file() else None,
            "checked_count": int(report.get("checked", 0)),
            "exception_count": len(exceptions),
            "exceptions": exceptions,
            "unclassified_tickers": unclassified,
        }
        args.exception_report.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.exception_report.with_name(args.exception_report.name + ".tmp")
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, args.exception_report)
        print(
            "HIST-OHLCV-POSITION-EXCEPTIONS="
            f"{manifest['status']}|checked={manifest['checked_count']}|"
            f"blocked={manifest['exception_count']}|unclassified={len(unclassified)}"
        )
        if unclassified:
            print("HIST-OHLCV-POSITION-EXCEPTIONS-FAIL: " + ", ".join(unclassified), file=sys.stderr)
            return 1
        return 0
    if args.command == "coverage":
        if not args.db.exists():
            print(f"Datenbank fehlt: {args.db}")
            return 2
        report = coverage(args.db, args.source, args.dynamic_universe)
        if args.summary:
            expected = len(report)
            ok = int((report["Status"] == "OK").sum())
            missing = expected - ok
            print(f"HIST-OHLCV-COVERAGE: expected={expected} ok={ok} missing={missing}")
            if missing:
                print("HIST-OHLCV-COVERAGE: FEHLENDE TICKER:")
                print(" ".join(report.loc[report["Status"] == "MISSING", "Ticker"].tolist()))
        else:
            print(report.to_string(index=False))
        # --summary aendert nur die Darstellung, nicht die Fail-Closed-
        # Semantik: fehlende Symbolhistorien bleiben auch im kompakten
        # Workflow-Bericht ein harter Coverage-Fehler.
        return 0 if (report["Status"] == "OK").all() else 1
    if not args.ticker:
        parser.error("query benoetigt --ticker")
    df = load_history(args.ticker, args.db)
    if df.empty:
        print(f"Keine Daten fuer {args.ticker}")
        return 1
    print(df.tail(10).to_string())
    print(f"ROWS={len(df)} FIRST={df.index.min().date()} LAST={df.index.max().date()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
