#!/usr/bin/env python3
"""Read-only, evidence-preserving OHLCV diagnosis for LSUG.MI.

The script never writes to the SQLite source database. Provider responses are
stored as raw response bodies where available, alongside parsed/normalized
views, request metadata, timestamps and SHA-256 digests.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import io
import json
import os
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit, parse_qsl, urlencode

import requests

TICKER = "LSUG.MI"
ISIN = "JE00B2NFTW01"
STOOQ_CANDIDATE = "lsug.it"
TARGET_DATES = ("2026-12-02", "2026-12-03", "2026-12-04")
DATE_START = "2026-12-01"
DATE_END_EXCLUSIVE = "2026-12-06"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/LSUG.MI"
STOOQ_CSV_URL = "https://stooq.com/q/d/l/"
STOOQ_QUOTE_URL = "https://stooq.com/q/?s=lsug.it"
BORSA_OFFICIAL_URL = (
    "https://www.borsaitaliana.it/borsa/etc-etn/listino-ufficiale.html"
    f"?isin={ISIN}&lang=it"
)
WISDOMTREE_LISTING_URL = (
    "https://www.wisdomtree.com/it/products/commodities/"
    "wisdomtree-sugar-2x-daily-leveraged"
)
PRICE_FIELDS = ("open", "high", "low", "close")
OHLCV_FIELDS = PRICE_FIELDS + ("volume",)
RAW_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LSUG-OHLCV-read-only-diagnostic/1.0)",
    "Accept": "application/json,text/csv,text/html,*/*",
}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_default(value: Any) -> Any:
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=json_default) + "\n",
        encoding="utf-8",
    )


def capture_response(
    session: requests.Session, url: str, *, params: dict[str, Any] | None = None,
    timeout: int = 25, raw_path: Path,
) -> dict[str, Any]:
    captured_at = utc_now()
    try:
        response = session.get(url, params=params, timeout=timeout)
        body = response.content
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(body)
        return {
            "status": "http_response",
            "captured_at_utc": captured_at,
            "request_url": response.url,
            "http_status": response.status_code,
            "response_headers": {
                key: response.headers.get(key)
                for key in ("Date", "Content-Type", "Content-Length", "ETag", "Last-Modified")
                if response.headers.get(key) is not None
            },
            "body_path": str(raw_path),
            "body_kind": "http_response_body",
            "body_is_provider_response": True,
            "body_size_bytes": len(body),
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "body_saved": True,
            "http_ok": response.ok,
            "error": None if response.ok else f"HTTP {response.status_code}",
        }
    except Exception as exc:
        error_bytes = f"{type(exc).__name__}: {exc}".encode("utf-8", errors="replace")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(error_bytes)
        return {
            "status": "request_error",
            "captured_at_utc": captured_at,
            "request_url": url,
            "http_status": None,
            "response_headers": {},
            "body_path": str(raw_path),
            "body_kind": "transport_error_text",
            "body_is_provider_response": False,
            "body_size_bytes": len(error_bytes),
            "body_sha256": hashlib.sha256(error_bytes).hexdigest(),
            "body_saved": True,
            "http_ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def read_database_read_only(db_path: Path) -> dict[str, Any]:
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite-Datenbank fehlt: {db_path}")
    before = {
        "path": str(db_path),
        "size_bytes": db_path.stat().st_size,
        "mtime_ns": db_path.stat().st_mtime_ns,
        "sha256_before": sha256_file(db_path),
    }
    uri = f"file:{quote(str(db_path.resolve()))}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
        tables = {
            row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if not {"bars", "instruments"}.issubset(tables):
            raise RuntimeError("SQLite-Schema enthält nicht bars und instruments")
        instrument = conn.execute(
            "SELECT * FROM instruments WHERE ticker=?", (TICKER,)
        ).fetchone()
        bars = conn.execute(
            """
            SELECT ticker,date,open,high,low,close,adj_close,volume,source
            FROM bars
            WHERE ticker=? AND date BETWEEN ? AND ?
            ORDER BY date
            """,
            (TICKER, TARGET_DATES[0], TARGET_DATES[-1]),
        ).fetchall()
        latest = conn.execute(
            """
            SELECT ticker,date,open,high,low,close,adj_close,volume,source
            FROM bars WHERE ticker=? ORDER BY date DESC LIMIT 5
            """,
            (TICKER,),
        ).fetchall()
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
        if instrument is None:
            raise RuntimeError(
                f"SQLite enthält keinen Instrumentenstammsatz für {TICKER}"
            )
        instrument_data = dict(instrument)
        if "isin" in instrument.keys():
            database_isin = str(instrument_data.get("isin") or "").strip().upper()
            if database_isin and database_isin != ISIN:
                raise RuntimeError(
                    f"SQLite-Instrumentenidentitaet stimmt nicht: "
                    f"{TICKER} hat ISIN {database_isin}, erwartet {ISIN}"
                )
            identity_status = "MATCH" if database_isin == ISIN else "ISIN_FIELD_EMPTY"
        else:
            database_isin = None
            identity_status = "NOT_STORED_IN_SCHEMA"
        instrument_identity = {
            "ticker": TICKER,
            "expected_isin": ISIN,
            "database_isin": database_isin,
            "status": identity_status,
            "limitation": (
                "Die instruments-Tabelle speichert kein ISIN-Feld; "
                "die DB-Identitaet kann daher nur ueber den Ticker zugeordnet werden."
                if identity_status == "NOT_STORED_IN_SCHEMA" else None
            ),
        }
        bar_data = [dict(row) for row in bars]
        latest_data = [dict(row) for row in latest]
    finally:
        conn.close()
    after = {
        "size_bytes": db_path.stat().st_size,
        "mtime_ns": db_path.stat().st_mtime_ns,
        "sha256_after": sha256_file(db_path),
    }
    unchanged = (
        before["size_bytes"] == after["size_bytes"]
        and before["mtime_ns"] == after["mtime_ns"]
        and before["sha256_before"] == after["sha256_after"]
    )
    return {
        "access_mode": "sqlite mode=ro; immutable=1; PRAGMA query_only=ON",
        "integrity_check": integrity,
        "instrument": instrument_data,
        "instrument_identity": instrument_identity,
        "target_date_bars": bar_data,
        "latest_five_bars_desc": latest_data,
        "file_before": before,
        "file_after": after,
        "source_unchanged": unchanged,
    }


def frame_snapshot(frame: Any) -> dict[str, Any]:
    if frame is None:
        return {"empty": True, "reason": "history returned None", "rows": []}
    columns = [str(column) for column in getattr(frame, "columns", [])]
    rows: list[dict[str, Any]] = []
    for index, row in frame.iterrows():
        index_text = str(index)
        try:
            epoch = int(index.timestamp())
        except Exception:
            epoch = None
        values = {}
        for column in frame.columns:
            value = row[column]
            if hasattr(value, "item"):
                try:
                    value = value.item()
                except Exception:
                    pass
            if value is not None:
                try:
                    if value != value:  # NaN
                        value = None
                except Exception:
                    pass
            values[str(column)] = value
        rows.append({
            "index_as_returned": index_text,
            "epoch_seconds": epoch,
            "values": values,
        })
    return {
        "empty": bool(getattr(frame, "empty", True)),
        "columns_as_returned": columns,
        "dtypes_as_returned": {str(k): str(v) for k, v in getattr(frame, "dtypes", {}).items()},
        "index_timezone": str(getattr(getattr(frame.index, "tz", None), "zone", None)
                              or getattr(frame.index, "tz", None)),
        "rows": rows,
        "attrs": dict(getattr(frame, "attrs", {}) or {}),
    }




def redact_url(url: str) -> str:
    parts = urlsplit(str(url))
    sensitive = {"crumb", "token", "apikey", "api_key", "authorization", "cookie"}
    query = [
        (key, "[REDACTED]" if key.lower() in sensitive else value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def fetch_yfinance_histories(raw_dir: Path) -> dict[str, Any]:
    import yfinance as yf
    from yfinance.data import YfData

    results: dict[str, Any] = {
        "library": "yfinance",
        "library_version": getattr(yf, "__version__", "unknown"),
        "ticker": TICKER,
        "request": {
            "start": DATE_START, "end_exclusive": DATE_END_EXCLUSIVE,
            "interval": "1d", "auto_adjust": False, "actions": True,
            "prepost": False,
        },
        "captured_at_utc": utc_now(),
        "repair_false": None,
        "repair_true": None,
    }
    ticker = yf.Ticker(TICKER)
    original_get = YfData.get
    for repair in (False, True):
        key = "repair_true" if repair else "repair_false"
        started = utc_now()
        response_records: list[dict[str, Any]] = []
        response_dir = raw_dir / f"yfinance_{key}"
        response_dir.mkdir(parents=True, exist_ok=True)

        def recording_get(instance, url, *args, **kwargs):
            response = original_get(instance, url, *args, **kwargs)
            try:
                body = bytes(response.content)
                number = len(response_records) + 1
                body_path = response_dir / f"response_{number:03d}.bin"
                body_path.write_bytes(body)
                headers = getattr(response, "headers", {}) or {}
                response_records.append({
                    "captured_at_utc": utc_now(),
                    "request_url_redacted": redact_url(url),
                    "http_status": getattr(response, "status_code", None),
                    "response_headers": {
                        name: headers.get(name)
                        for name in ("Date", "Content-Type", "Content-Length", "ETag", "Last-Modified")
                        if headers.get(name) is not None
                    },
                    "body_path": str(body_path),
                    "body_size_bytes": len(body),
                    "body_sha256": hashlib.sha256(body).hexdigest(),
                })
            except Exception as capture_exc:
                response_records.append({
                    "captured_at_utc": utc_now(),
                    "request_url_redacted": redact_url(url),
                    "capture_error": f"{type(capture_exc).__name__}: {capture_exc}",
                })
            return response

        try:
            YfData.get = recording_get
            frame = ticker.history(
                start=DATE_START,
                end=DATE_END_EXCLUSIVE,
                interval="1d",
                auto_adjust=False,
                actions=True,
                prepost=False,
                repair=repair,
            )
            results[key] = {
                "status": "returned",
                "started_at_utc": started,
                "completed_at_utc": utc_now(),
                "repair": repair,
                "frame": frame_snapshot(frame),
                "raw_http_responses": response_records,
            }
        except Exception as exc:
            results[key] = {
                "status": "request_error",
                "started_at_utc": started,
                "completed_at_utc": utc_now(),
                "repair": repair,
                "raw_http_responses": response_records,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            YfData.get = original_get
    return results


def validate_ohlc(bar: dict[str, Any] | None) -> tuple[bool, list[str]]:
    if not bar:
        return False, ["bar_missing"]
    values: dict[str, float] = {}
    reasons: list[str] = []
    for field in PRICE_FIELDS:
        try:
            value = float(bar[field])
        except (KeyError, TypeError, ValueError):
            reasons.append(f"{field}_missing_or_non_numeric")
            continue
        if not (value > 0 and value < float("inf")):
            reasons.append(f"{field}_not_positive_finite")
        values[field] = value
    if len(values) == 4:
        if values["high"] < max(values["open"], values["close"], values["low"]):
            reasons.append("high_below_open_close_or_low")
        if values["low"] > min(values["open"], values["close"], values["high"]):
            reasons.append("low_above_open_close_or_high")
    return not reasons, reasons


def validate_ohlcv(bar: dict[str, Any] | None) -> tuple[bool, list[str]]:
    """Validate a complete OHLCV bar, including finite non-negative volume."""
    valid, reasons = validate_ohlc(bar)
    if not bar:
        return False, reasons
    try:
        volume = float(bar["volume"])
    except (KeyError, TypeError, ValueError):
        reasons.append("volume_missing_or_non_numeric")
    else:
        if not (volume >= 0 and volume < float("inf")):
            reasons.append("volume_not_non_negative_finite")
    return not reasons, reasons


STOOQ_CSV_REQUIRED_COLUMNS = ("Date", "Open", "High", "Low", "Close", "Volume")
STOOQ_CSV_CONTENT_TYPES = {
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
}


def inspect_stooq_csv_body(body: bytes) -> dict[str, Any]:
    """Fail-closed structural check; never treats an HTML challenge as CSV."""
    if not body or not body.strip():
        return {"valid": False, "reason": "empty_body", "header": None, "row_count": 0}
    text = body.decode("utf-8-sig", errors="replace")
    stripped = text.lstrip()
    lowered = stripped[:512].lower()
    if (
        lowered.startswith("<!doctype html")
        or lowered.startswith("<html")
        or "<html" in lowered
        or "<script" in lowered
        or "/__verify" in lowered
        or "browser verification" in lowered
        or "checking your browser" in lowered
        or "enable javascript" in lowered
        or "verify you are human" in lowered
        or "cloudflare" in lowered
        or ("javascript" in lowered and ("verify" in lowered or "challenge" in lowered))
    ):
        return {"valid": False, "reason": "html_or_browser_challenge", "header": None, "row_count": 0}
    if stripped.lower().startswith("no data"):
        return {"valid": False, "reason": "provider_no_data", "header": None, "row_count": 0}
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader, None)
        if header is None:
            return {"valid": False, "reason": "missing_csv_header", "header": None, "row_count": 0}
        normalized = [cell.strip() for cell in header]
        if not set(STOOQ_CSV_REQUIRED_COLUMNS).issubset(normalized):
            return {
                "valid": False, "reason": "invalid_csv_header",
                "header": normalized, "row_count": 0,
            }
        expected_width = len(normalized)
        row_count = 0
        for row in reader:
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != expected_width:
                return {
                    "valid": False, "reason": "malformed_csv_row",
                    "header": normalized, "row_count": row_count,
                }
            row_count += 1
        return {
            "valid": True, "reason": "valid_csv_structure",
            "header": normalized, "row_count": row_count,
        }
    except (csv.Error, StopIteration, UnicodeError):
        return {"valid": False, "reason": "csv_parse_error", "header": None, "row_count": 0}


def classify_stooq_csv_response(response: dict[str, Any], body: bytes) -> dict[str, Any]:
    """A successful HTTP code alone is never sufficient to accept a Stooq CSV."""
    status = response.get("http_status")
    headers = response.get("response_headers") or {}
    content_type_value = next(
        (value for key, value in headers.items() if str(key).lower() == "content-type"),
        "",
    )
    content_type = str(content_type_value).split(";", 1)[0].strip().lower()
    body_check = inspect_stooq_csv_body(body)
    if not response.get("http_ok", False) or not isinstance(status, int) or not 200 <= status < 300:
        reason = "http_not_successful"
        accepted = False
    elif not body_check["valid"]:
        reason = body_check["reason"]
        accepted = False
    elif content_type not in STOOQ_CSV_CONTENT_TYPES:
        reason = "content_type_not_csv"
        accepted = False
    else:
        reason = "accepted_csv"
        accepted = True
    return {
        "accepted": accepted,
        "reason": reason,
        "http_status": status,
        "content_type": content_type or None,
        "body_format": body_check,
    }


def parse_stooq_csv(body: bytes) -> dict[str, dict[str, Any]]:
    """Parse only structurally valid Stooq CSV; invalid bodies produce no bars."""
    check = inspect_stooq_csv_body(body)
    if not check["valid"]:
        return {}
    output: dict[str, dict[str, Any]] = {}
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig", errors="strict")))
    for row in reader:
        day = str(row.get("Date", ""))[:10]
        try:
            dt.date.fromisoformat(day)
        except (TypeError, ValueError):
            return {}
        output[day] = {
            "open": row.get("Open"), "high": row.get("High"),
            "low": row.get("Low"), "close": row.get("Close"),
            "volume": row.get("Volume"),
        }
    return output


def assess_provider_coverage(
    comparisons: list[dict[str, Any]],
    stooq_identity_verified: bool,
) -> dict[str, Any]:
    """Measure all mandatory provider checks; HTTP success alone never counts."""
    check_dates: dict[str, list[str]] = {
        "yahoo_repair_false": [],
        "yahoo_repair_true": [],
        "stooq": [],
    }
    for item in comparisons:
        day = item["date"]
        for key in ("yahoo_repair_false", "yahoo_repair_true"):
            if bool((item.get(key) or {}).get("valid")):
                check_dates[key].append(day)
        if stooq_identity_verified and item.get("stooq_candidate_valid"):
            check_dates["stooq"].append(day)

    check_status = {}
    for name, dates in check_dates.items():
        missing = [day for day in TARGET_DATES if day not in dates]
        status = "COMPLETE" if not missing else ("PARTIAL" if dates else "UNAVAILABLE")
        check_status[name] = {
            "status": status,
            "usable_target_dates": dates,
            "missing_target_dates": missing,
            "usable_date_count": len(dates),
        }

    all_complete = all(item["status"] == "COMPLETE" for item in check_status.values())
    any_usable = any(item["usable_date_count"] for item in check_status.values())
    overall = "COMPLETE" if all_complete else ("PARTIAL" if any_usable else "INCOMPLETE")
    return {
        "required_provider_checks": [
            "yahoo_repair_false", "yahoo_repair_true", "stooq"
        ],
        "provider_status": check_status,
        "provider_coverage_status": overall,
        "diagnostic_completeness": overall,
        "coverage_rule": (
            "COMPLETE requires complete valid OHLCV coverage for all target dates "
            "from Yahoo repair=False, Yahoo repair=True and the identity-verified "
            "Stooq candidate; PARTIAL requires at least one usable provider-check/"
            "date observation; otherwise INCOMPLETE."
        ),
    }


def identity_verified_from_stooq_page(body: bytes) -> bool:
    page = html.unescape(body.decode("utf-8", errors="replace")).lower()
    has_isin = ISIN.lower() in page
    # "Italy" or a bare "Milan" can describe issuer domicile or other page
    # content; accept only explicit exchange/venue naming.
    has_venue = any(
        token in page
        for token in (
            "borsa italiana",
            "milan stock exchange",
            "milano stock exchange",
            "borsa di milano",
        )
    )
    return has_isin and has_venue


def classify_evidence(
    database_bars: list[dict[str, Any]],
    yahoo: dict[str, Any],
    stooq_bars: dict[str, dict[str, Any]],
    stooq_identity_verified: bool,
) -> list[dict[str, Any]]:
    db_by_date = {row["date"]: row for row in database_bars}
    results = []
    for day in TARGET_DATES:
        db_bar = db_by_date.get(day)
        db_valid, db_reasons = validate_ohlcv(db_bar) if db_bar else (False, ["db_bar_missing"])
        row: dict[str, Any] = {
            "date": day,
            "database_bar": db_bar,
            "database_valid": db_valid,
            "database_reasons": db_reasons,
            "yahoo_repair_false": None,
            "yahoo_repair_true": None,
            "stooq_candidate": stooq_bars.get(day),
            "stooq_identity_verified": stooq_identity_verified,
            "source_comparison": {},
            "classification": "UNGEKLAERT",
        }
        for key in ("repair_false", "repair_true"):
            record = yahoo.get(key) or {}
            frame = record.get("frame") or {}
            match = next(
                (item for item in frame.get("rows", [])
                 if str(item.get("index_as_returned", ""))[:10] == day),
                None,
            )
            if match:
                vals = match.get("values", {})
                bar = {
                    "open": vals.get("Open"), "high": vals.get("High"),
                    "low": vals.get("Low"), "close": vals.get("Close"),
                    "volume": vals.get("Volume"),
                }
                valid, reasons = validate_ohlcv(bar)
                comparison = {}
                if db_bar:
                    for field in OHLCV_FIELDS:
                        try:
                            stored = float(db_bar[field])
                            supplied = float(bar[field])
                            tolerance = 0.0 if field == "volume" else 1e-8
                            comparison[field] = {
                                "database": stored,
                                "provider": supplied,
                                "absolute_difference": supplied - stored,
                                "matches_within_tolerance": abs(supplied - stored) <= tolerance,
                                "tolerance": tolerance,
                            }
                        except (TypeError, ValueError):
                            comparison[field] = {
                                "database": db_bar.get(field), "provider": bar.get(field),
                                "matches_within_tolerance": False,
                                "tolerance": 0.0 if field == "volume" else 1e-8,
                            }
                row["source_comparison"][f"yahoo_{key}"] = comparison
                row[f"yahoo_{key}"] = {
                    "bar": bar, "valid": valid, "reasons": reasons,
                    "index_as_returned": match.get("index_as_returned"),
                    "epoch_seconds": match.get("epoch_seconds"),
                }
            else:
                row[f"yahoo_{key}"] = {
                    "bar": None, "valid": False, "reasons": ["bar_missing"]
                }
        stooq = stooq_bars.get(day)
        if stooq:
            converted = {}
            for field in OHLCV_FIELDS:
                try:
                    converted[field] = float(stooq.get(field))
                except (TypeError, ValueError):
                    converted[field] = None
            stooq_valid, stooq_reasons = validate_ohlcv(converted)
            row["stooq_candidate_valid"] = stooq_valid
            row["stooq_candidate_reasons"] = stooq_reasons
            if db_bar:
                comparison = {}
                for field in OHLCV_FIELDS:
                    try:
                        stored = float(db_bar[field])
                        supplied = float(converted[field])
                        tolerance = 0.0 if field == "volume" else 1e-8
                        comparison[field] = {
                            "database": stored,
                            "provider": supplied,
                            "absolute_difference": supplied - stored,
                            "matches_within_tolerance": abs(supplied - stored) <= tolerance,
                            "tolerance": tolerance,
                        }
                    except (TypeError, ValueError):
                        comparison[field] = {
                            "database": db_bar.get(field), "provider": converted.get(field),
                            "matches_within_tolerance": False,
                            "tolerance": 0.0 if field == "volume" else 1e-8,
                        }
                row["source_comparison"]["stooq_candidate"] = comparison
        else:
            row["stooq_candidate_valid"] = False
            row["stooq_candidate_reasons"] = ["bar_missing"]
        if db_valid:
            row["classification"] = "DB_BESTAND_STRUKTURELL_GUELTIG"
        elif row["stooq_candidate_valid"] and stooq_identity_verified:
            row["classification"] = "STOOQ_UNABHAENGIG_PRUEFBAR"
        elif row["yahoo_repair_true"]["valid"]:
            row["classification"] = "YAHOO_REPAIR_KANDIDAT_NICHT_UNABHAENGIG"
        elif row["yahoo_repair_false"]["valid"]:
            row["classification"] = "YAHOO_UNREPAIRED_KANDIDAT"
        results.append(row)
    return results


def run(output_dir: Path, db_path: Path, timeout: int = 25) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = output_dir / "raw"
    database = read_database_read_only(db_path)

    session = requests.Session()
    session.headers.update(RAW_HEADERS)
    period1 = int(dt.datetime.fromisoformat(DATE_START).replace(tzinfo=dt.timezone.utc).timestamp())
    period2 = int(dt.datetime.fromisoformat(DATE_END_EXCLUSIVE).replace(tzinfo=dt.timezone.utc).timestamp())
    yahoo_raw = capture_response(
        session, YAHOO_CHART_URL,
        params={
            "period1": period1, "period2": period2, "interval": "1d",
            "events": "div,splits", "includeAdjustedClose": "true",
        },
        timeout=timeout, raw_path=raw_dir / "yahoo_chart_raw_response.bin",
    )
    yahoo_raw["request_parameters"] = {
        "period1": period1, "period2": period2, "interval": "1d",
        "events": "div,splits", "includeAdjustedClose": "true",
    }
    yahoo = fetch_yfinance_histories(raw_dir)
    write_json(raw_dir / "yahoo_chart_http_metadata.json", yahoo_raw)
    write_json(raw_dir / "yfinance_history_repair_comparison.json", yahoo)

    stooq_quote = capture_response(
        session, STOOQ_QUOTE_URL, timeout=timeout,
        raw_path=raw_dir / "stooq_quote_candidate_page.html",
    )
    stooq_csv = capture_response(
        session, STOOQ_CSV_URL,
        params={
            "s": STOOQ_CANDIDATE, "d1": "20261202",
            "d2": "20261204", "i": "d",
        },
        timeout=timeout, raw_path=raw_dir / "stooq_candidate_daily.csv",
    )
    quote_body = (raw_dir / "stooq_quote_candidate_page.html").read_bytes()
    stooq_identity_verified = (
        stooq_quote.get("http_ok", False)
        and identity_verified_from_stooq_page(quote_body)
    )
    stooq_body = (raw_dir / "stooq_candidate_daily.csv").read_bytes()
    stooq_csv_classification = classify_stooq_csv_response(stooq_csv, stooq_body)
    stooq_bars = (
        parse_stooq_csv(stooq_body)
        if stooq_csv_classification["accepted"] else {}
    )
    write_json(raw_dir / "stooq_metadata.json", {
        "candidate_symbol": STOOQ_CANDIDATE,
        "quote_page": stooq_quote,
        "daily_csv": stooq_csv,
        "daily_csv_classification": stooq_csv_classification,
        "identity_verification": (
            "VERIFIED_BY_ISIN_AND_VENUE_IN_STOOQ_PAGE"
            if stooq_identity_verified else
            "NOT_VERIFIED: Stooq page did not independently expose both ISIN and Milan venue"
        ),
        "bars": stooq_bars,
    })

    borsa = capture_response(
        session, BORSA_OFFICIAL_URL, timeout=timeout,
        raw_path=raw_dir / "borsa_italiana_official_listino.html",
    )
    write_json(raw_dir / "borsa_italiana_metadata.json", {
        "url": BORSA_OFFICIAL_URL,
        "instrument_identity": {
            "isin": ISIN, "ticker": "LSUG", "venue": "Borsa Italiana / Milan",
            "identity_source": "URL keyed by ISIN; page response archived",
        },
        "response": borsa,
        "limitation": (
            "The official listino page is a contemporaneous official market-field "
            "snapshot; it is not assumed to be a complete historical OHLC feed "
            "for all three target dates."
        ),
    })
    wisdomtree = capture_response(
        session, WISDOMTREE_LISTING_URL, timeout=timeout,
        raw_path=raw_dir / "wisdomtree_instrument_listing.html",
    )
    write_json(raw_dir / "wisdomtree_listing_metadata.json", {
        "url": WISDOMTREE_LISTING_URL,
        "expected_identity": {
            "isin": ISIN, "yahoo_ric": "LSUG.MI",
            "venue": "Borsa Italiana", "currency": "EUR",
        },
        "response": wisdomtree,
    })

    comparisons = classify_evidence(
        database["target_date_bars"], yahoo, stooq_bars, stooq_identity_verified
    )
    provider_coverage = assess_provider_coverage(comparisons, stooq_identity_verified)
    result = {
        "diagnostic": "LSUG.MI_read_only_provider_forensics",
        "created_at_utc": utc_now(),
        "technical_execution_status": "RUNNING",
        "provider_coverage_status": provider_coverage["provider_coverage_status"],
        "diagnostic_completeness": provider_coverage["diagnostic_completeness"],
        "provider_coverage": provider_coverage,
        "scope": {
            "ticker": TICKER, "isin": ISIN, "target_dates": list(TARGET_DATES),
            "no_other_tickers_examined": True,
        },
        "database": database,
        "providers": {
            "yahoo_raw_http": yahoo_raw,
            "yfinance": yahoo,
            "stooq_candidate": {
                "symbol": STOOQ_CANDIDATE,
                "identity_verified": stooq_identity_verified,
                "quote_page": stooq_quote,
                "daily_csv": stooq_csv,
                "daily_csv_accepted_for_parsing": stooq_csv_classification["accepted"],
                "daily_csv_classification": stooq_csv_classification,
            },
            "borsa_italiana_official": borsa,
            "wisdomtree_instrument_listing": wisdomtree,
        },
        "comparisons": comparisons,
        "conclusion": (
            "No correction is authorized by this diagnostic alone. A source may "
            "be used only after identity, complete OHLC structure and independent "
            "market-session evidence are established."
        ),
    }
    write_json(output_dir / "lsug_ohlcv_diagnostic.json", result)

    with (output_dir / "lsug_ohlcv_comparison.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        fields = [
            "date", "classification", "database_valid", "database_reasons",
            "yahoo_repair_false", "yahoo_repair_true",
            "stooq_candidate_valid", "stooq_identity_verified",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in comparisons:
            writer.writerow({
                "date": item["date"],
                "classification": item["classification"],
                "database_valid": item["database_valid"],
                "database_reasons": "|".join(item["database_reasons"]),
                "yahoo_repair_false": json.dumps(item["yahoo_repair_false"], ensure_ascii=False),
                "yahoo_repair_true": json.dumps(item["yahoo_repair_true"], ensure_ascii=False),
                "stooq_candidate_valid": item["stooq_candidate_valid"],
                "stooq_identity_verified": item["stooq_identity_verified"],
            })

    lines = [
        "# LSUG.MI – read-only OHLCV-Forensik", "",
        f"- Erzeugt (UTC): {result['created_at_utc']}",
        f"- ISIN: {ISIN}",
        f"- Datenbankintegrität: {database['integrity_check']}",
        f"- Datenbank unverändert: {database['source_unchanged']}",
        f"- Datenbank-Instrumentenidentität: {database['instrument_identity']['status']}",
        f"- Datenbank-SHA-256: {database['file_before']['sha256_before']}",
        f"- Technische Ausführung: {result['technical_execution_status']}",
        f"- Providerabdeckung: {result['provider_coverage_status']}",
        f"- Diagnostische Vollständigkeit: {result['diagnostic_completeness']}",
        "", "## Pflichtprovider-Abdeckung", "",
        "| Provider | Status | Verwertbare Zieltage | Fehlende Zieltage |",
        "|---|---|---|---|",
        *[
            f"| {name} | {entry['status']} | "
            f"{', '.join(entry['usable_target_dates']) or '—'} | "
            f"{', '.join(entry['missing_target_dates']) or '—'} |"
            for name, entry in provider_coverage["provider_status"].items()
        ],
        f"- Stooq-CSV-Klassifikation: {stooq_csv_classification['reason']}",
        f"- Stooq-Content-Type: {stooq_csv_classification['content_type'] or 'nicht angegeben'}",
        f"- Stooq-CSV zum Parsing freigegeben: {stooq_csv_classification['accepted']}",
        f"- Stooq-Symbolidentität `lsug.it`: {'VERIFIZIERT' if stooq_identity_verified else 'NICHT VERIFIZIERT'}",
        "", "## Gespeicherte Datenbank-Bars", "",
        "| Datum | Open | High | Low | Close | Volume | Source |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for day in TARGET_DATES:
        bar = next((x for x in database["target_date_bars"] if x["date"] == day), None)
        if bar:
            lines.append(
                f"| {day} | {bar['open']} | {bar['high']} | {bar['low']} | "
                f"{bar['close']} | {bar['volume']} | {bar['source']} |"
            )
        else:
            lines.append(f"| {day} | — | — | — | — | — | nicht gespeichert |")
    lines += [
        "", "## Quellenvergleich", "",
        "| Datum | DB gültig | Yahoo repair=False | Yahoo repair=True | "
        "Stooq-Kandidat gültig | Ergebnis |",
        "|---|---|---|---|---|---|",
    ]
    for item in comparisons:
        y0 = item["yahoo_repair_false"]["bar"]
        y1 = item["yahoo_repair_true"]["bar"]
        lines.append(
            f"| {item['date']} | {item['database_valid']} | "
            f"{'ja' if item['yahoo_repair_false']['valid'] else 'nein'} {y0 or ''} | "
            f"{'ja' if item['yahoo_repair_true']['valid'] else 'nein'} {y1 or ''} | "
            f"{item['stooq_candidate_valid']} | {item['classification']} |"
        )
    lines += [
        "", "## Bewertung und Grenzen", "",
        "- Yahoo-Rohantwort, soweit direkt abrufbar, ist bytegenau unter `raw/` gespeichert.",
        "- yfinance `repair=False` und `repair=True` sind getrennt mit Zeitstempeln, Index, Epoch-Sekunden, Spalten, Werten, Bibliotheksversion und – soweit die yfinance-interne HTTP-Schicht es bereitstellt – unveränderten Response-Bodies archiviert.",
        "- Stooq `lsug.it` bleibt ein Kandidat, solange Stooq selbst nicht ISIN und Handelsplatz ausweist.",
        "- Offizielle Borsa-Italiana-Antwort und WisdomTree-Instrumentenreferenz sind unverändert unter `raw/` archiviert.",
        "- Ein offizieller Referenz-/Preiswert ist keine vollständige OHLC-Kerze.",
        "- Die SQLite-Quelle wurde mit `mode=ro`, `immutable=1` und `query_only=ON` geöffnet; Vorher-/Nachher-SHA-256 müssen übereinstimmen.",
        "- Keine Reparatur, keine Datenbankänderung und keine Abschwächung von Quality-Gates.",
        "", result["conclusion"], "",
    ]
    (output_dir / "lsug_ohlcv_diagnostic.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    manifest = {}
    for file in sorted(output_dir.rglob("*")):
        if file.is_file() and file.name != "sha256_manifest.json":
            manifest[str(file.relative_to(output_dir))] = {
                "size_bytes": file.stat().st_size,
                "sha256": sha256_file(file),
            }
    write_json(output_dir / "sha256_manifest.json", {
        "created_at_utc": utc_now(),
        "files": manifest,
    })
    if not database["source_unchanged"]:
        raise RuntimeError("SQLite-Quelldatei wurde waehrend der Diagnose veraendert")
    if database["integrity_check"] != "ok":
        raise RuntimeError(f"SQLite quick_check fehlgeschlagen: {database['integrity_check']}")

    # Publish SUCCESS only after every evidence artifact exists and DB checks pass.
    result["technical_execution_status"] = "SUCCESS"
    write_json(output_dir / "lsug_ohlcv_diagnostic.json", result)
    report_path = output_dir / "lsug_ohlcv_diagnostic.md"
    report_text = report_path.read_text(encoding="utf-8")
    report_path.write_text(
        report_text.replace("- Technische Ausführung: RUNNING",
                            "- Technische Ausführung: SUCCESS"),
        encoding="utf-8",
    )
    final_manifest = {}
    for file in sorted(output_dir.rglob("*")):
        if file.is_file() and file.name != "sha256_manifest.json":
            final_manifest[str(file.relative_to(output_dir))] = {
                "size_bytes": file.stat().st_size,
                "sha256": sha256_file(file),
            }
    write_json(output_dir / "sha256_manifest.json", {
        "created_at_utc": utc_now(),
        "files": final_manifest,
    })
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path,
        default=Path(os.environ.get("NMM_HISTORICAL_OHLCV_DB", "historical_ohlcv.sqlite")),
    )
    parser.add_argument("--output-dir", type=Path, default=Path("lsug_diagnostic"))
    parser.add_argument("--timeout", type=int, default=25)
    args = parser.parse_args()
    result = run(args.output_dir, args.db, timeout=args.timeout)
    print(
        "LSUG_DIAGNOSTIC=TECHNICAL_SUCCESS "
        f"| provider_coverage={result['provider_coverage_status']} "
        f"| database_unchanged={result['database']['source_unchanged']} "
        f"| stooq_csv_accepted={result['providers']['stooq_candidate']['daily_csv_accepted_for_parsing']} "
        f"| dates={len(result['comparisons'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
