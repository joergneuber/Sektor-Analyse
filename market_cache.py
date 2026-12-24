"""
Neuber Macro & Markets - prozessuebergreifender Marktdaten-Cache.

Der Cache ist bewusst klein und dateibasiert. Er dient dazu, gemeinsame
Benchmark-/Marktdaten innerhalb eines GitHub-Actions-Laufs zwischen mehreren
separaten Python-Prozessen wiederzuverwenden.

- yfinance-Historien werden pro Ticker nur einmal geladen (period="max") und
  fuer kuerzere Fenster lokal geschnitten.
- Alpaca-SPY wird separat als Close-Serie gecacht.
- Standard-TTL: 20 Minuten. Damit bleiben mehrere Scanner-Schritte innerhalb
  eines Laufs konsistent, ohne stundenalte Marktdaten blind wiederzuverwenden.
- Schreibvorgaenge erfolgen atomar; ein kleiner Lock verhindert parallele
  Schreibkollisionen.

Der Cache ist kein dauerhafter Markt-Datenspeicher und wird nicht von
upload_to_drive.py hochgeladen.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from io import StringIO
from pathlib import Path
from typing import Callable

import pandas as pd

CACHE_VERSION = 1
CACHE_TTL_MINUTES = float(os.environ.get("NMM_MARKET_CACHE_TTL_MINUTES", "20"))
CACHE_FILE = Path(os.environ.get("NMM_MARKET_CACHE_FILE", "market_cache.json"))
LOCK_FILE = CACHE_FILE.with_suffix(CACHE_FILE.suffix + ".lock")
LOCK_TIMEOUT_SECONDS = 15.0
LOCK_RETRY_SECONDS = 0.1


def _load_cache() -> dict:
    if not CACHE_FILE.exists():
        return {"version": CACHE_VERSION, "entries": {}}
    try:
        with CACHE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") != CACHE_VERSION:
            return {"version": CACHE_VERSION, "entries": {}}
        if not isinstance(data.get("entries"), dict):
            return {"version": CACHE_VERSION, "entries": {}}
        return data
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Cache-Datei nicht lesbar ({type(exc).__name__}: {exc}) - starte leer.")
        return {"version": CACHE_VERSION, "entries": {}}


def _save_cache(data: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{CACHE_FILE.name}.",
        suffix=".tmp",
        dir=str(CACHE_FILE.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, CACHE_FILE)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _acquire_lock() -> bool:
    deadline = time.time() + LOCK_TIMEOUT_SECONDS
    while time.time() < deadline:
        try:
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii"))
            os.close(fd)
            return True
        except FileExistsError:
            time.sleep(LOCK_RETRY_SECONDS)
        except Exception:
            return False
    return False


def _release_lock() -> None:
    try:
        LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def _fresh(entry: dict) -> bool:
    try:
        age = time.time() - float(entry["saved_at"])
        return age <= CACHE_TTL_MINUTES * 60
    except Exception:
        return False


def _get_entry(key: str) -> dict | None:
    data = _load_cache()
    entry = data.get("entries", {}).get(key)
    if entry and _fresh(entry):
        return entry
    return None


def get_or_fetch_dataframe(
    key: str,
    fetcher: Callable[[], pd.DataFrame],
) -> pd.DataFrame:
    """Liefert ein gecachtes DataFrame oder ruft `fetcher` genau einmal auf.

    Das DataFrame wird als JSON im Cache gespeichert. Eine Kopie wird an den
    Aufrufer zurueckgegeben, damit lokale Bereinigungen den Cache nicht veraendern.
    """
    entry = _get_entry(key)
    if entry is not None:
        try:
            df = pd.read_json(StringIO(entry["payload"]), orient="split")
            df.index = pd.to_datetime(df.index)
            return df.copy()
        except Exception as exc:
            print(f"WARNUNG-MARKET-CACHE: Eintrag {key} unlesbar ({type(exc).__name__}: {exc}) - lade neu.")

    df = fetcher()
    if df is None:
        return pd.DataFrame()
    df = df.copy()

    # Bei Fehler/leerem Ergebnis nicht als erfolgreichen Marktstand cachen.
    if df.empty:
        return df

    payload = df.to_json(orient="split", date_format="iso")
    if _acquire_lock():
        try:
            data = _load_cache()
            data.setdefault("entries", {})[key] = {
                "saved_at": time.time(),
                "kind": "dataframe",
                "payload": payload,
            }
            _save_cache(data)
        except Exception as exc:
            print(f"WARNUNG-MARKET-CACHE: Schreiben von {key} fehlgeschlagen: {exc}")
        finally:
            _release_lock()
    return df.copy()


def get_or_fetch_series(
    key: str,
    fetcher: Callable[[], pd.Series | pd.DataFrame],
) -> pd.Series | None:
    """Liefert eine gecachte Close-Serie; DataFrame-Eingaben werden auf Close reduziert."""
    entry = _get_entry(key)
    if entry is not None:
        try:
            df = pd.read_json(StringIO(entry["payload"]), orient="split")
            df.index = pd.to_datetime(df.index)
            return df.iloc[:, 0].copy()
        except Exception as exc:
            print(f"WARNUNG-MARKET-CACHE: Serien-Eintrag {key} unlesbar ({type(exc).__name__}: {exc}) - lade neu.")

    obj = fetcher()
    if obj is None:
        return None
    if isinstance(obj, pd.Series):
        series = obj.copy()
    else:
        if obj.empty:
            return None
        if "Close" in obj.columns:
            series = obj["Close"].copy()
        elif obj.shape[1] == 1:
            series = obj.iloc[:, 0].copy()
        else:
            return None

    series = pd.to_numeric(series, errors="coerce")
    if series.empty or not series.notna().any():
        return None

    payload = series.to_frame("Close").to_json(orient="split", date_format="iso")
    if _acquire_lock():
        try:
            data = _load_cache()
            data.setdefault("entries", {})[key] = {
                "saved_at": time.time(),
                "kind": "series",
                "payload": payload,
            }
            _save_cache(data)
        except Exception as exc:
            print(f"WARNUNG-MARKET-CACHE: Schreiben von {key} fehlgeschlagen: {exc}")
        finally:
            _release_lock()
    return series.copy()



def _quality_checked_frame(
    ticker: str,
    frame: pd.DataFrame,
    *,
    require_structure: bool = False,
    window_sessions: int = 252,
    as_of=None,
    instrument_type=None,
    instrument_name=None,
) -> pd.DataFrame:
    market_conflicts = list(
        getattr(frame, "attrs", {}).get("market_data_conflicts", []) or []
    ) if frame is not None else []
    if market_conflicts:
        blocked = pd.DataFrame()
        blocked.attrs["market_data_conflicts"] = market_conflicts
        blocked.attrs["ohlcv_quality"] = {
            "ticker": str(ticker or "").strip().upper(),
            "quality_status": "INCOMPLETE",
            "reason_codes": ["YF_SOURCE_CLOSE_CONFLICT"],
            "rule_version": "1.4",
            "market_data_conflicts": market_conflicts,
        }
        print(
            f"WARNUNG-OHLCV-QUALITY: {ticker} gesperrt "
            "(YF_SOURCE_CLOSE_CONFLICT)."
        )
        return blocked
    if frame is None or frame.empty:
        return pd.DataFrame()
    # For LSUG, callers of this shared market-cache path require all of the
    # latest three expected exchange sessions to be valid. The general gate
    # otherwise permits older, isolated exclusions as PASS_WITH_EXCLUSIONS.
    # Keep this stricter contract ticker-scoped; direct provider consumers
    # outside market_cache are not covered by this guard.
    if str(ticker or "").strip().upper() == "LSUG.MI":
        require_structure = True
    try:
        from ohlcv_quality_gate import apply_ohlcv_quality_gate, _calendar_sessions
        idx = pd.to_datetime(frame.index, errors="coerce")
        idx = idx[~idx.isna()]
        if len(idx):
            start = pd.Timestamp(idx.min()).date().isoformat()
            end = pd.Timestamp(idx.max()).date().isoformat()
            expected = _calendar_sessions(str(ticker).strip().upper(), start, end)
            effective_window = min(int(window_sessions), len(expected)) if expected else int(window_sessions)
        else:
            effective_window = int(window_sessions)
        gated, quality = apply_ohlcv_quality_gate(
            frame, ticker, require_structure=require_structure,
            window_sessions=max(1, effective_window), preserve_expected_sessions=True,
            as_of=as_of,
            instrument_type=instrument_type,
            instrument_name=instrument_name,
        )
        if quality.quality_status == "INCOMPLETE":
            blocked = pd.DataFrame()
            blocked.attrs["ohlcv_quality"] = quality.to_dict()
            print(f"WARNUNG-OHLCV-QUALITY: {ticker} gesperrt ({','.join(quality.reason_codes)}).")
            return blocked
        return gated
    except Exception as exc:
        blocked = pd.DataFrame()
        blocked.attrs["ohlcv_quality"] = {
            "ticker": ticker, "quality_status": "INCOMPLETE",
            "reason_codes": [f"QUALITY_GATE_ERROR:{type(exc).__name__}"],
            "rule_version": "1.4",
        }
        print(f"WARNUNG-OHLCV-QUALITY: {ticker}: Gate-Fehler ({type(exc).__name__}: {exc}).")
        return blocked


def _quality_checked_histories(result: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    checked = {}
    for ticker, frame in result.items():
        gated = _quality_checked_frame(ticker, frame)
        if gated is not None and (
            not gated.empty
            or getattr(gated, "attrs", {}).get("market_data_conflicts")
        ):
            checked[ticker] = gated
    return checked


def _get_yf_histories_raw(
    tickers: list[str], *, include_persistent_ohlcv: bool = True
) -> dict[str, pd.DataFrame]:
    """Liefert gemeinsame yfinance-Historien fuer mehrere Ticker.

    Bereits im prozessuebergreifenden Cache vorhandene Reihen werden direkt
    verwendet. Nur fehlende/abgelaufene Ticker werden gemeinsam per Yahoo-
    Batch geladen und anschliessend unter denselben ``yf:<ticker>``-Schluesseln
    gespeichert, die auch ``get_yf_history()`` verwendet.

    Damit koennen analyse.py und makro_szenario.py innerhalb desselben
    GitHub-Actions-Laufs exakt denselben Markt-Datenstand verwenden, ohne
    dass die beiden Prozesse die gemeinsamen Instrumente unabhaengig abrufen.
    """
    unique = list(dict.fromkeys(str(t).strip() for t in tickers if str(t).strip()))
    if not unique:
        return {}

    result: dict[str, pd.DataFrame] = {}
    missing: list[str] = []

    # Persistenter Research-Bestand zuerst; der alte Shared-Cache bleibt die
    # zweite Ebene. So verwenden auch Batch-Aufrufer die historische DB, ohne
    # die bestehende Fallback-Kette zu verlieren.
    cache_entries = _load_cache().get("entries", {})
    for ticker in unique:
        if ticker.strip().upper() == "^GSPC":
            result[ticker] = _get_yf_history_raw(
                ticker, include_persistent_ohlcv=False
            )
            continue
        # A known source conflict outranks both the persistent history and a
        # possibly expired dataframe cache. It remains blocking until a fresh
        # max/5d comparison explicitly clears the marker.
        cache_entry = cache_entries.get(f"yf:{ticker}", {})
        cached_conflicts = (
            cache_entry.get("market_data_conflicts", [])
            if isinstance(cache_entry, dict) else []
        )
        if isinstance(cached_conflicts, list) and cached_conflicts:
            # Do not let a conflict marker become permanent merely because the
            # batch path skips the ticker. Re-run the max/5d comparison; the
            # raw loader keeps the marker blocking unless every recorded
            # conflict date is explicitly re-observed and reconciled.
            try:
                refreshed = (
                    _get_yf_history_raw(ticker, include_persistent_ohlcv=include_persistent_ohlcv)
                    if not include_persistent_ohlcv else _get_yf_history_raw(ticker)
                )
            except Exception as exc:
                refreshed = pd.DataFrame()
                refreshed.attrs["market_data_conflicts"] = cached_conflicts
                refreshed.attrs["ohlcv_quality"] = {
                    "ticker": ticker.upper(),
                    "quality_status": "INCOMPLETE",
                    "reason_codes": ["YF_SOURCE_CLOSE_CONFLICT"],
                    "rule_version": "1.4",
                    "market_data_conflicts": cached_conflicts,
                }
                print(
                    f"WARNUNG-OHLCV-QUALITY: {ticker} bleibt nach "
                    f"Quellen-Revalidierung gesperrt ({type(exc).__name__}: {exc})."
                )
            result[ticker] = refreshed
            continue
        persistent = (
            _load_persistent_historical(ticker)
            if include_persistent_ohlcv else pd.DataFrame()
        )
        if persistent is not None and not persistent.empty:
            result[ticker] = persistent.copy()
            continue
        entry = _get_entry(f"yf:{ticker}")
        if entry is None:
            missing.append(ticker)
            continue
        try:
            df = pd.read_json(StringIO(entry["payload"]), orient="split")
            df.index = pd.to_datetime(df.index)
            if not df.empty:
                result[ticker] = df.copy()
            else:
                missing.append(ticker)
        except Exception as exc:
            print(f"WARNUNG-MARKET-CACHE: Batch-Eintrag {ticker} unlesbar "
                  f"({type(exc).__name__}: {exc}) - lade neu.")
            missing.append(ticker)

    # Freshness guard: Ein frischer Cache-Eintrag kann trotzdem einen zu alten
    # letzten Schluss enthalten (z. B. Yahoo-Edge-Cache bei einzelnen EU-Tickern).
    # Wenn der letzte Close mindestens vor dem letzten normalen BDay liegt, wird
    # genau fuer diesen Ticker die bestehende max+5d-Refreshlogik verwendet.
    # Damit bleibt die zentrale Cache-Architektur erhalten, waehrend veraltete
    # Einzelreihen nicht stillschweigend als aktuell gelten.
    try:
        expected_last_completed = pd.Timestamp.today().normalize() - pd.offsets.BDay(1)
        lagging = []
        for ticker, df in result.items():
            if df is None or df.empty or "Close" not in df.columns:
                continue
            close_idx = pd.to_datetime(df.index, errors="coerce")
            if getattr(close_idx, "tz", None) is not None:
                close_idx = close_idx.tz_localize(None)
            close_idx = close_idx[~close_idx.isna()]
            if len(close_idx) and close_idx.max().normalize() < expected_last_completed:
                lagging.append(ticker)
        for ticker in lagging:
            # Market analytics must not silently route through the optional
            # OHLCV SQLite store or its quality gate. Use the same raw Yahoo
            # max/5d conflict-checked loader in that mode.
            refreshed = (
                get_yf_history(ticker)
                if include_persistent_ohlcv
                else _get_yf_history_raw(ticker, include_persistent_ohlcv=False)
            )
            if refreshed is not None and not refreshed.empty:
                result[ticker] = refreshed.copy()
                print(
                    f"INFO: YF-SHARED-FRESHNESS-REFRESH {ticker} -> "
                    f"letzter Close={pd.to_datetime(refreshed.index).max().date()}"
                )
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Freshness-Guard fehlgeschlagen ({type(exc).__name__}: {exc})")

    if not missing:
        return result

    try:
        import yfinance as yf
        print(f"INFO: YF-SHARED-BATCH Start tickers={len(missing)}")
        hist = yf.download(
            missing,
            period="max",
            interval="1d",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Shared-YF-Batch fehlgeschlagen "
              f"({type(exc).__name__}: {exc})")
        return result

    batch: dict[str, pd.DataFrame] = {}
    if isinstance(hist, pd.DataFrame) and not hist.empty:
        if isinstance(hist.columns, pd.MultiIndex):
            for ticker in missing:
                series = None
                if ("Close", ticker) in hist.columns:
                    series = hist[("Close", ticker)]
                elif (ticker, "Close") in hist.columns:
                    series = hist[(ticker, "Close")]
                if series is None:
                    continue
                close = pd.to_numeric(series, errors="coerce")
                if close.empty or not close.notna().any():
                    continue
                # Bei yfinance.download() ist das Batch-Ergebnis ein MultiIndex.
                # Pro Cache-Key darf aber ausschliesslich der angeforderte Ticker
                # landen; sonst koennte z. B. yf:GC=F noch Spalten anderer
                # Ticker enthalten. Unterstuetzt beide von yfinance verwendeten
                # Ebenenordnungen: (field, ticker) und (ticker, field).
                if isinstance(hist.columns, pd.MultiIndex):
                    if ticker in hist.columns.get_level_values(0):
                        frame = hist.xs(ticker, axis=1, level=0, drop_level=True).copy()
                    else:
                        frame = hist.xs(ticker, axis=1, level=1, drop_level=True).copy()
                else:
                    frame = hist.loc[close.index].copy()
                frame = frame.loc[close.index].copy()
                if "Close" not in frame.columns:
                    continue
                frame["Close"] = pd.to_numeric(frame["Close"], errors="coerce")
                # Der gemeinsame Cache braucht die komplette Historie,
                # nicht nur Close; technische Scanner verwenden High/Low.
                if not frame.empty:
                    batch[ticker] = frame
        elif len(missing) == 1 and "Close" in hist.columns:
            frame = hist.copy()
            frame["Close"] = pd.to_numeric(frame["Close"], errors="coerce")
            if frame["Close"].notna().any():
                batch[missing[0]] = frame

    if batch:
        if _acquire_lock():
            try:
                data = _load_cache()
                entries = data.setdefault("entries", {})
                for ticker, df in batch.items():
                    entries[f"yf:{ticker}"] = {
                        "saved_at": time.time(),
                        "kind": "dataframe",
                        "payload": df.to_json(orient="split", date_format="iso"),
                    }
                _save_cache(data)
            except Exception as exc:
                print(f"WARNUNG-MARKET-CACHE: Shared-Batch-Write fehlgeschlagen: {exc}")
            finally:
                _release_lock()
        result.update({ticker: df.copy() for ticker, df in batch.items()})

    print(f"INFO: YF-SHARED-BATCH Ende erhalten={len(batch)}/{len(missing)}")
    return result

def _write_yf_dataframe_cache(
    ticker: str,
    df: pd.DataFrame,
    *,
    market_data_conflicts: list[dict] | None = None,
) -> None:
    """Schreibt eine vollstaendige Ticker-Historie atomar in den Shared-Cache.

    Erkannte Konflikte zwischen Provider-Abrufen werden als Cache-Metadaten
    mitgefuehrt, damit nachfolgende Prozesse denselben Ticker ebenfalls sperren.
    """
    if df is None or df.empty:
        return
    try:
        frame = df.copy()
        if isinstance(frame.columns, pd.MultiIndex):
            return
        if "Close" not in frame.columns:
            return
        frame["Close"] = pd.to_numeric(frame["Close"], errors="coerce")
        if frame.empty or not frame["Close"].notna().any():
            return
        payload = frame.to_json(orient="split", date_format="iso")
        if _acquire_lock():
            try:
                data = _load_cache()
                entry = {
                    "saved_at": time.time(),
                    "kind": "dataframe",
                    "payload": payload,
                }
                if market_data_conflicts:
                    entry["market_data_conflicts"] = market_data_conflicts
                data.setdefault("entries", {})[f"yf:{ticker}"] = entry
                _save_cache(data)
            finally:
                _release_lock()
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Schreiben von yf:{ticker} fehlgeschlagen: {exc}")


def _load_persistent_historical(ticker: str) -> pd.DataFrame:
    """Optional persistent OHLCV source; failures never break the legacy cache."""
    if os.environ.get("NMM_USE_HISTORICAL_OHLCV", "0") != "1":
        return pd.DataFrame()
    try:
        from historical_ohlcv import load_history
        db_path = Path(os.environ.get("NMM_HISTORICAL_OHLCV_DB", "historical_ohlcv.sqlite"))
        return load_history(ticker, db_path)
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Persistente OHLCV-DB fuer {ticker} nicht lesbar ({type(exc).__name__}: {exc})")
        return pd.DataFrame()


def _normalise_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    """Normalisiert Tagesindizes auf timezone-naive Timestamps.

    Die persistente SQLite-Historie liefert derzeit naive Tagesstempel,
    waehrend yfinance je nach Endpoint/Version timezone-aware Indizes liefern
    kann. Fuer Tagesdaten ist die lokale Kalenderdatum-Information relevant;
    deshalb wird die Zeitzone entfernt, ohne den Zeitpunkt nach UTC zu
    verschieben. So koennen historische DB und 5d-Frischeabruf sicher
    verglichen und zusammengefuehrt werden.
    """
    if df is None or df.empty:
        return df
    frame = df.copy()
    try:
        idx = pd.to_datetime(frame.index, errors="coerce")
        if getattr(idx, "tz", None) is not None:
            idx = idx.tz_localize(None)
        frame.index = idx
        frame = frame[~frame.index.isna()]
        return frame
    except Exception as exc:
        print(
            f"WARNUNG-MARKET-CACHE: Zeitindex konnte nicht normalisiert werden "
            f"({type(exc).__name__}: {exc})"
        )
        return frame


def _cached_yf_conflicts(ticker: str) -> list[dict]:
    """Liest bekannte Quellenkonflikte unabhaengig von der Cache-TTL."""
    try:
        entry = _load_cache().get("entries", {}).get(f"yf:{ticker}", {})
        conflicts = entry.get("market_data_conflicts", []) if isinstance(entry, dict) else []
        return conflicts if isinstance(conflicts, list) else []
    except Exception:
        return []


def _clear_yf_cache_conflict(ticker: str) -> bool:
    """Entfernt einen Konfliktmarker; False bedeutet, dass er bestehen bleiben muss."""
    if not _acquire_lock():
        return False
    try:
        data = _load_cache()
        entry = data.get("entries", {}).get(f"yf:{ticker}")
        if isinstance(entry, dict) and "market_data_conflicts" in entry:
            entry.pop("market_data_conflicts", None)
            _save_cache(data)
        return True
    except Exception as exc:
        print(
            f"WARNUNG-MARKET-CACHE: Konfliktmarker fuer {ticker} konnte nicht "
            f"entfernt werden ({type(exc).__name__}: {exc})."
        )
        return False
    finally:
        _release_lock()


def _get_yf_history_raw(
    ticker: str, *, include_persistent_ohlcv: bool = True
) -> pd.DataFrame:
    """Gemeinsame yfinance-Historie pro Ticker; immer period='max'.

    FALLBACK GEGEN VERALTETE 'max'-ANTWORTEN (NEU, Anlass: Auswertung vom
    18.08.2026, in der period='max' fuer S&P 500, Nasdaq, Dow Jones, DAX,
    EuroStoxx50, STOXX 600, Russell 2000 UND VIX gleichzeitig einen 4 Tage
    alten Datenstand lieferte - also nicht nur ein Einzelfall bei einem
    exotischen Ticker, sondern ein breiteres, bekanntes yfinance-Verhalten:
    der 'max'-Endpunkt haengt manchmal an einem verzoegerten Yahoo-Edge-
    Cache. Ein zusaetzlicher, kurzer period='5d'-Request trifft haeufig
    einen anderen, frischeren Yahoo-Endpunkt. Vor dem Merge werden saemtliche
    ueberlappenden Tages-Schlusskurse verglichen. Widersprueche sperren den
    Ticker als Datenqualitaetskonflikt; nur konsistente neuere Zeilen werden
    ergaenzt. Schlaegt der Kurzabruf fehl oder liefert er nichts Neueres,
    bleibt die bisherige 'max'-Historie erhalten."""
    import yfinance as yf

    # S&P 500 has one canonical Yahoo observation path. Do not compare
    # Yahoo's max and 5d endpoints: they are two delivery paths of the same
    # provider, not independent confirmation. Also bypass the optional
    # persistent OHLCV store so stale/conflicted historical snapshots cannot
    # override the canonical Yahoo series.
    if str(ticker or "").strip().upper() == "^GSPC":
        frame = get_or_fetch_dataframe(
            "yf:^GSPC",
            lambda: yf.Ticker("^GSPC").history(
                period="max", interval="1d", auto_adjust=False, actions=False
            ),
        )
        if frame is None or frame.empty or "Close" not in frame.columns:
            return pd.DataFrame()
        frame = _normalise_datetime_index(frame)
        frame["Close"] = pd.to_numeric(frame["Close"], errors="coerce")
        frame = frame.dropna(subset=["Close"])
        if frame.empty:
            return pd.DataFrame()
        _clear_yf_cache_conflict("^GSPC")
        return frame

    persistent = (
        _load_persistent_historical(ticker)
        if include_persistent_ohlcv else pd.DataFrame()
    )
    if persistent is not None and not persistent.empty:
        # Die persistente DB ist der historische Primärstand; der bestehende
        # 5d-Freshness-Fallback bleibt unverändert und darf nur neuere Zeilen
        # ergänzen. Bei DB-Ausfall greift automatisch die bisherige Logik.
        df_max = persistent.copy()
        print(f"INFO: YF-PERSISTENT-HIT {ticker} rows={len(df_max)}")
    else:
        df_max = get_or_fetch_dataframe(
            f"yf:{ticker}",
            lambda: yf.Ticker(ticker).history(period="max"),
        )

    try:
        df_recent = get_or_fetch_dataframe(
            f"yf:{ticker}:recent5d",
            lambda: yf.Ticker(ticker).history(period="5d"),
        )
        # SQLite/persistente Historie und yfinance koennen unterschiedliche
        # Zeitzonen-Konventionen liefern. Vor jedem Datumsvergleich und vor
        # dem spaeteren concat() muessen beide Tagesindizes dieselbe Form haben.
        df_max = _normalise_datetime_index(df_max)
        df_recent = _normalise_datetime_index(df_recent)
    except Exception as exc:
        print(f"WARNUNG-MARKET-CACHE: Kurzabruf (5d) fuer {ticker} fehlgeschlagen "
              f"({type(exc).__name__}: {exc}) - bleibe bei 'max'-Historie.")
        existing_conflicts = _cached_yf_conflicts(ticker)
        if existing_conflicts:
            df_max = df_max.copy()
            df_max.attrs["market_data_conflicts"] = existing_conflicts
        return df_max

    if df_recent is None or df_recent.empty:
        print(f"DEBUG-YF-FALLBACK: {ticker} -> period='5d'-Kurzabruf lief, "
              f"lieferte aber leere Daten - bleibe bei 'max'-Historie.")
        existing_conflicts = _cached_yf_conflicts(ticker)
        if existing_conflicts:
            df_max = df_max.copy()
            df_max.attrs["market_data_conflicts"] = existing_conflicts
        return df_max
    if df_max is None or df_max.empty:
        existing_conflicts = _cached_yf_conflicts(ticker)
        if existing_conflicts:
            blocked = pd.DataFrame()
            blocked.attrs["market_data_conflicts"] = existing_conflicts
            return blocked
        return df_recent

    # Fuer den Frischevergleich zaehlt ausschliesslich der letzte gueltige
    # Close-Wert. index.max() allein kann taeuschen, wenn Yahoo fuer neuere
    # Datumszeilen zwar Index-Eintraege, aber nur NaN in Close liefert.
    def _letzter_gueltiger_close_index(df):
        if df is None or df.empty or "Close" not in df.columns:
            return None
        close = pd.to_numeric(df["Close"], errors="coerce").dropna()
        if close.empty:
            return None
        return close.index.max()

    # DIAGNOSE-ONLY: Vor jeder Return-Stelle die letzten 5 Zeilen beider
    # Abrufe zeigen. Damit sehen wir auch die Faelle, in denen der Fallback
    # wegen "nicht neuer" Daten vor dem bisherigen Diagnosepunkt zurueckkehrt.
    def _debug_letzte_zeilen(label, df):
        try:
            if df is None or df.empty:
                print(f"DEBUG-INDEX-RAW: {ticker} / {label} -> LEER")
                return
            if "Close" not in df.columns:
                print(f"DEBUG-INDEX-RAW: {ticker} / {label} -> KEINE-CLOSE-SPALTE; "
                      f"columns={list(df.columns)!r}")
                return
            _tmp = df.copy()
            _tmp["Close"] = pd.to_numeric(_tmp["Close"], errors="coerce")
            _tmp = _tmp.tail(5)
            _parts = []
            for _idx, _row in _tmp.iterrows():
                _date = pd.Timestamp(_idx).strftime("%d.%m.%Y")
                _parts.append(f"{_date} Close={_row['Close']!r}")
            print(f"DEBUG-INDEX-RAW: {ticker} / {label} -> " + " | ".join(_parts))
        except Exception as _dbg_exc:
            print(f"DEBUG-INDEX-RAW: {ticker} / {label} -> Diagnosefehler: {_dbg_exc}")

    _debug_letzte_zeilen("max", df_max)
    _debug_letzte_zeilen("5d", df_recent)

    # Vor dem Freshness-Merge muessen alle ueberlappenden Tages-Schlusskurse
    # uebereinstimmen. Ein neueres Datum im 5d-Abruf ist kein Beleg dafuer,
    # dass abweichende Werte fuer bereits vorhandene Handelstage korrekt sind.
    max_close = pd.to_numeric(df_max.get("Close"), errors="coerce")
    recent_close = pd.to_numeric(df_recent.get("Close"), errors="coerce")
    if isinstance(max_close, pd.Series) and isinstance(recent_close, pd.Series):
        max_close = max_close.dropna()
        recent_close = recent_close.dropna()
        max_close = max_close.groupby(level=0).last()
        recent_close = recent_close.groupby(level=0).last()
        overlap = pd.concat(
            [max_close.rename("max_close"), recent_close.rename("recent_close")],
            axis=1,
            join="inner",
        ).dropna()
        existing_conflicts = _cached_yf_conflicts(ticker)
        if overlap.empty:
            if existing_conflicts:
                df_max = df_max.copy()
                df_max.attrs["market_data_conflicts"] = existing_conflicts
                print(
                    f"WARNUNG-YF-CLOSE-CONFLICT: {ticker} bleibt gesperrt; "
                    "keine ueberlappenden Tage zur erneuten Verifikation."
                )
                return df_max
        else:
            delta = (overlap["max_close"] - overlap["recent_close"]).abs()
            tolerance = 1e-8 + 1e-8 * overlap["max_close"].abs()
            mismatches = overlap.loc[delta > tolerance]
            current_conflicts = [
                {
                    "date": pd.Timestamp(index).date().isoformat(),
                    "max_close": float(row["max_close"]),
                    "recent5d_close": float(row["recent_close"]),
                }
                for index, row in mismatches.iterrows()
            ]
            overlap_dates = {
                pd.Timestamp(index).date().isoformat() for index in overlap.index
            }
            # A prior conflict is resolved only when that exact date appears
            # again in both feeds and now agrees. Agreement on a different,
            # newer overlapping day is not evidence about the old conflict.
            unresolved_prior = [
                item for item in existing_conflicts
                if not isinstance(item, dict)
                or not item.get("date")
                or str(item.get("date")) not in overlap_dates
            ]
            conflicts_by_date = {
                str(item.get("date")): item
                for item in unresolved_prior if isinstance(item, dict) and item.get("date")
            }
            for item in current_conflicts:
                conflicts_by_date[item["date"]] = item
            unresolved_conflicts = list(conflicts_by_date.values())
            unresolved_conflicts.extend(
                item for item in unresolved_prior
                if not isinstance(item, dict) or not item.get("date")
            )
            if unresolved_conflicts:
                df_max = df_max.copy()
                df_max.attrs["market_data_conflicts"] = unresolved_conflicts
                _write_yf_dataframe_cache(
                    ticker, df_max, market_data_conflicts=unresolved_conflicts
                )
                print(
                    f"WARNUNG-YF-CLOSE-CONFLICT: {ticker} "
                    f"nicht vollstaendig aufgeloeste Quellenkonflikte: "
                    f"{unresolved_conflicts}"
                )
                return df_max
            if existing_conflicts and not _clear_yf_cache_conflict(ticker):
                df_max = df_max.copy()
                df_max.attrs["market_data_conflicts"] = existing_conflicts
                print(
                    f"WARNUNG-YF-CLOSE-CONFLICT: {ticker} bleibt gesperrt; "
                    "Konfliktmarker konnte nicht sicher entfernt werden."
                )
                return df_max
    else:
        existing_conflicts = _cached_yf_conflicts(ticker)
        if existing_conflicts:
            df_max = df_max.copy()
            df_max.attrs["market_data_conflicts"] = existing_conflicts
            return df_max

    max_letztes_datum = _letzter_gueltiger_close_index(df_max)
    recent_letztes_datum = _letzter_gueltiger_close_index(df_recent)

    if max_letztes_datum is None:
        if recent_letztes_datum is None:
            print(f"DEBUG-YF-FALLBACK: {ticker} -> weder 'max' noch '5d' "
                  f"enthaelt einen gueltigen Close - gebe leeres Ergebnis zurueck.")
            existing_conflicts = _cached_yf_conflicts(ticker)
            if existing_conflicts:
                blocked = pd.DataFrame()
                blocked.attrs["market_data_conflicts"] = existing_conflicts
                return blocked
            return pd.DataFrame()
        print(f"DEBUG-YF-FALLBACK: {ticker} -> 'max' hat keinen gueltigen Close; "
              f"verwende '5d' bis {recent_letztes_datum.date()}.")
        existing_conflicts = _cached_yf_conflicts(ticker)
        if existing_conflicts:
            blocked = pd.DataFrame()
            blocked.attrs["market_data_conflicts"] = existing_conflicts
            return blocked
        _write_yf_dataframe_cache(ticker, df_recent)
        return df_recent

    if recent_letztes_datum is None or recent_letztes_datum <= max_letztes_datum:
        recent_text = recent_letztes_datum.date() if recent_letztes_datum is not None else "n/a"
        print(f"DEBUG-YF-FALLBACK: {ticker} -> letzter gueltiger Close: "
              f"'max'={max_letztes_datum.date()}, '5d'={recent_text} - "
              f"keine neueren Kursdaten, bleibe bei 'max'-Historie.")
        return df_max

    print(f"DEBUG-YF-FALLBACK: {ticker} -> letzter gueltiger Close: "
          f"'max'={max_letztes_datum.date()}, '5d'={recent_letztes_datum.date()} - "
          f"fuehre nur echte neuere Kursdaten zusammen.")

    # Nur gueltige Close-Zeilen aus dem 5d-Abruf koennen die max-Historie
    # ergaenzen/ueberschreiben. Leere NaN-Zeilen duerfen niemals einen
    # vorhandenen gueltigen Kurs aus der langen Historie ersetzen.
    recent_valid = df_recent.copy()
    recent_valid["Close"] = pd.to_numeric(recent_valid["Close"], errors="coerce")
    recent_valid = recent_valid.dropna(subset=["Close"])

    if recent_valid.empty:
        return df_max

    kombiniert = pd.concat([df_max, recent_valid])
    kombiniert = kombiniert[~kombiniert.index.duplicated(keep="last")]
    kombiniert = kombiniert.sort_index()

    # Der frischere, zusammengefuehrte Stand wird wieder unter dem gemeinsamen
    # yf:<ticker>-Key gespeichert. Damit profitiert auch der nachfolgende
    # Prozess (insbesondere makro_szenario.py) vom 5d-Frische-Fallback und
    # verwendet nicht erneut den zuvor veralteten max-Stand.
    _write_yf_dataframe_cache(ticker, kombiniert)
    return kombiniert



def get_yf_history(
    ticker: str, *, instrument_type=None, instrument_name=None
) -> pd.DataFrame:
    """Gibt nur nach dem zentralen Tages-OHLCV-Quality-Gate Daten frei.

    EXSA.DE ist der gemeinsame EU-Benchmark. Wenn die Cache-/SQLite-/Yahoo-
    Primaerkette an einer aktuellen erwarteten Session scheitert, wird genau
    fuer diesen Benchmark ein direkter, cachefreier Yahoo-Abruf versucht.
    Auch dieser Abruf muss dasselbe Quality Gate bestehen; ein ungueltiger
    oder unvollstaendiger Fallback bleibt gesperrt.
    """
    ticker_key = str(ticker or "").strip().upper()
    primary_exception = None
    try:
        checked = _quality_checked_frame(
            ticker_key,
            _get_yf_history_raw(ticker_key),
            instrument_type=instrument_type,
            instrument_name=instrument_name,
        )
    except Exception as exc:
        # Nur der gemeinsame EU-Benchmark erhaelt diesen zusaetzlichen
        # Recovery-Pfad. Fuer alle anderen Ticker bleibt das bisherige
        # Exception-Verhalten unveraendert.
        if ticker_key != "EXSA.DE":
            raise
        primary_exception = f"{type(exc).__name__}: {exc}"
        checked = pd.DataFrame()
        checked.attrs["ohlcv_quality"] = {
            "ticker": ticker_key,
            "quality_status": "INCOMPLETE",
            "reason_codes": [f"PRIMARY_FETCH_ERROR:{type(exc).__name__}"],
            "rule_version": "1.4",
        }
        print(
            "INFO: EU-BENCHMARK-DIRECT-FALLBACK EXSA.DE nach "
            f"Primaerabruf-Ausnahme ({primary_exception})."
        )

    if ticker_key != "EXSA.DE" or (checked is not None and not checked.empty):
        return checked

    primary_quality = getattr(checked, "attrs", {}).get("ohlcv_quality", {})
    primary_reasons = primary_quality.get("reason_codes", [])
    if "YF_SOURCE_CLOSE_CONFLICT" in primary_reasons:
        print(
            "WARNUNG-OHLCV-QUALITY: EXSA.DE bleibt wegen widerspruechlicher "
            "Yahoo-Schlusskurse gesperrt; direkter Fallback wird nicht zugelassen."
        )
        return checked
    if primary_exception is None:
        print(
            "INFO: EU-BENCHMARK-DIRECT-FALLBACK EXSA.DE nach Primaer-Gate-Ablehnung "
            f"(Gruende={primary_reasons or ['KEIN_GUELTIGER_PRIMAERDATENSATZ']})."
        )

    # Die Funktion fragt Yahoo ohne Projekt-/SQLite-Cache ab und fuehrt
    # _quality_checked_frame erneut aus. Sie darf deshalb nur einen Datensatz
    # zurueckgeben, der das zentrale Gate tatsaechlich bestanden hat.
    fallback = get_yf_history_from_yahoo(ticker_key, period="1y")
    fallback_quality = getattr(fallback, "attrs", {}).get("ohlcv_quality", {})
    fallback_status = str(fallback_quality.get("quality_status", "")).strip().upper()
    if (
        fallback is not None
        and not fallback.empty
        and fallback_status in {"PASS", "PASS_WITH_EXCLUSIONS"}
    ):
        print(
            "INFO: EU-BENCHMARK-DIRECT-FALLBACK EXSA.DE akzeptiert "
            f"(Status={fallback_status})."
        )
        return fallback

    fallback_reasons = fallback_quality.get("reason_codes", [])
    print(
        "WARNUNG-OHLCV-QUALITY: EXSA.DE bleibt nach direktem Yahoo-Fallback "
        f"gesperrt (Gruende={fallback_reasons or ['FALLBACK_OHNE_GUELTIGE_DATEN']})."
    )
    return checked if checked is not None else pd.DataFrame()


def get_yf_history_from_yahoo(
    ticker: str, *, period: str = "1y", instrument_type=None, instrument_name=None
) -> pd.DataFrame:
    """Direkter Yahoo-Finance-Fallback ohne SQLite-/Projektcache.

    Diese Funktion ist bewusst vom persistenten historischen Bestand und vom
    gemeinsamen yfinance-Cache entkoppelt: Sie fragt Yahoo direkt ab und gibt
    Daten erst nach demselben zentralen OHLCV-Quality-Gate frei. Ein leerer,
    fehlerhafter oder vom Gate gesperrter Abruf bleibt explizit INCOMPLETE.
    """
    symbol = str(ticker or "").strip().upper()
    try:
        import yfinance as yf

        raw = yf.Ticker(symbol).history(
            period=period,
            interval="1d",
            auto_adjust=False,
            actions=False,
        )
    except Exception as exc:
        blocked = pd.DataFrame()
        blocked.attrs["ohlcv_quality"] = {
            "ticker": symbol,
            "quality_status": "INCOMPLETE",
            "reason_codes": [f"YAHOO_PROVIDER_ERROR:{type(exc).__name__}"],
            "rule_version": "1.4",
        }
        print(
            f"WARNUNG-YAHOO-FALLBACK: {symbol} direkter Abruf fehlgeschlagen "
            f"({type(exc).__name__})."
        )
        return blocked

    if raw is None or raw.empty:
        blocked = pd.DataFrame()
        blocked.attrs["ohlcv_quality"] = {
            "ticker": symbol,
            "quality_status": "INCOMPLETE",
            "reason_codes": ["YAHOO_NO_DATA"],
            "rule_version": "1.4",
        }
        print(f"WARNUNG-YAHOO-FALLBACK: {symbol} Yahoo lieferte keine Daten.")
        return blocked

    checked = _quality_checked_frame(
        symbol, raw, window_sessions=252,
        instrument_type=instrument_type, instrument_name=instrument_name,
    )
    quality = checked.attrs.get("ohlcv_quality", {})
    status = str(quality.get("quality_status", "INCOMPLETE")).upper()
    print(
        f"INFO-YAHOO-FALLBACK: {symbol} Quality-Gate={status} "
        f"Zeilen={len(checked)}."
    )
    return checked


def get_yf_market_histories(tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Return shared Yahoo market histories without the OHLCV persistence/gate path.

    This is for market-index, volatility, yield and total-return ETF analytics.
    It reuses the process-shared ``yf:<ticker>`` cache and the existing Yahoo
    max/5d overlap-conflict check, but deliberately does not read the optional
    historical OHLCV SQLite database and does not invoke ``ohlcv_quality_gate``.
    Consumers must apply their own market-session, adjusted-close and source
    provenance contracts. Conflicted symbols remain marked in ``DataFrame.attrs``
    and must not be used as observations.
    """
    result = _get_yf_histories_raw(tickers, include_persistent_ohlcv=False)
    for ticker, frame in result.items():
        if frame is None:
            continue
        frame.attrs["market_cache_key"] = f"yf:{ticker}"
        frame.attrs["market_cache_source"] = "Yahoo Finance shared market_cache"
        entry = _get_entry(f"yf:{ticker}")
        if isinstance(entry, dict):
            frame.attrs["market_cache_saved_at"] = entry.get("saved_at")
        conflicts = _cached_yf_conflicts(ticker)
        if conflicts:
            frame.attrs["market_data_conflicts"] = conflicts
    return result


def get_yf_recent_market_history(ticker: str) -> pd.DataFrame:
    """Return Yahoo's short raw daily history through the shared market cache."""
    import yfinance as yf
    symbol = str(ticker or "").strip().upper()
    return get_or_fetch_dataframe(
        f"yf:{symbol}:recent5d",
        lambda: yf.Ticker(symbol).history(
            period="5d", interval="1d", auto_adjust=False, actions=False
        ),
    )


def get_yf_adjusted_market_history(ticker: str) -> pd.DataFrame:
    """Return Yahoo's auto-adjusted daily history through a distinct shared key.

    This is a market-data representation only. It does not read the OHLCV
    SQLite store or apply the OHLCV quality gate. Callers must still validate
    the expected market session and minimum history length.
    """
    import yfinance as yf
    symbol = str(ticker or "").strip().upper()
    return get_or_fetch_dataframe(
        f"yf_adj:{symbol}",
        lambda: yf.Ticker(symbol).history(
            period="6mo", interval="1d", auto_adjust=True, actions=False
        ),
    )


def get_yf_histories(tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Batch-Pendant zu get_yf_history mit identischer Quality-Prüfung."""
    return _quality_checked_histories(_get_yf_histories_raw(tickers))

def clear_stale_cache() -> None:
    """Entfernt abgelaufene Eintraege; Fehler werden bewusst ignoriert."""
    if not CACHE_FILE.exists():
        return
    try:
        data = _load_cache()
        entries = data.get("entries", {})
        data["entries"] = {k: v for k, v in entries.items() if _fresh(v)}
        _save_cache(data)
    except Exception:
        pass
