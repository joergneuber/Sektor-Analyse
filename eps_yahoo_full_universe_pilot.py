#!/usr/bin/env python3
"""Read-only Yahoo EPS revisions pilot for the complete Sektor-Analyse universe.

The project files are parsed with ast.literal_eval; project modules are never imported.
No GitHub, Drive, trading, portfolio, or project data is modified.
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import datetime as dt
import hashlib
import importlib.metadata
import json
import math
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SOURCE_NOTE = (
    "SEC company_tickers.json is an official ticker/CIK association file. "
    "The SEC states that it periodically updates the file but does not guarantee its accuracy or scope. "
    "An absent mapping is therefore unresolved, not proof that an issuer has no CIK."
)
# EPS-only alias. The source project still carries ROG.SW in LANGFRIST_UNIVERSUM;
# the validated Yahoo pilot used RO.SW. Do not edit the project-wide scanner universe.
EPS_TICKER_OVERRIDES = {"ROG.SW": "RO.SW"}


def json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "item"):
        try:
            return json_safe(value.item())
        except Exception:
            pass
    if isinstance(value, (dt.datetime, dt.date, pd.Timestamp)):
        return value.isoformat()
    return str(value)


def is_missing(value: Any) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return value is None


def valid_nonnegative_number(value: Any) -> bool:
    try:
        number = float(value)
        return math.isfinite(number) and number >= 0
    except (TypeError, ValueError, OverflowError):
        return False


def read_literal_assignment(path: Path, variable: str) -> Any:
    """Read one top-level literal assignment without importing/executing project code."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == variable
            for target in node.targets
        ):
            value = node.value
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id in {"frozenset", "set"}
                and len(value.args) == 1
            ):
                return set(ast.literal_eval(value.args[0]))
            return ast.literal_eval(value)
    raise ValueError(f"Literal assignment {variable!r} not found in {path}")


def build_universe(repo_root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    analyse = repo_root / "analyse.py"
    langfrist = repo_root / "langfrist_scanner.py"
    historical = repo_root / "historical_ohlcv.py"

    us_groups = read_literal_assignment(analyse, "sektoren_aktien")
    eu_groups = read_literal_assignment(analyse, "dax_aktien")
    longterm = read_literal_assignment(langfrist, "LANGFRIST_UNIVERSUM")
    excluded = read_literal_assignment(historical, "EXCLUDED_TICKERS")

    # Key by region + Yahoo ticker. Keep every origin for traceability.
    universe: dict[tuple[str, str], dict[str, Any]] = {}

    def add(
        ticker: str,
        region: str,
        source: str,
        company_name: str | None = None,
        original_ticker: str | None = None,
    ) -> None:
        original = original_ticker or ticker
        yahoo_ticker = EPS_TICKER_OVERRIDES.get(ticker, ticker).strip().upper()
        key = (region, yahoo_ticker)
        row = universe.setdefault(
            key,
            {
                "region": region,
                "ticker": yahoo_ticker,
                "source_tickers": set(),
                "sources": set(),
                "source_company_names": set(),
                "ticker_override_from": set(),
            },
        )
        row["source_tickers"].add(original)
        row["sources"].add(source)
        if company_name:
            row["source_company_names"].add(company_name)
        if original != yahoo_ticker:
            row["ticker_override_from"].add(original)

    for group, tickers in us_groups.items():
        for ticker in tickers:
            add(str(ticker), "US", f"SEKTOR_ETF:{group}")

    for sector, tickers in eu_groups.items():
        for ticker in tickers:
            add(str(ticker), "EU", f"EU_SEKTOR:{sector}")

    for ticker, metadata in longterm.items():
        company_name, region, sector = metadata
        add(
            str(ticker),
            str(region).upper(),
            f"LANGFRIST:{sector}",
            company_name=str(company_name),
        )

    rows = []
    for (region, ticker), item in sorted(universe.items()):
        rows.append(
            {
                "region": region,
                "ticker": ticker,
                "source_tickers": sorted(item["source_tickers"]),
                "sources": sorted(item["sources"]),
                "source_company_names": sorted(item["source_company_names"]),
                "ticker_override_from": sorted(item["ticker_override_from"]),
                "in_project_historical_exclusions": ticker in excluded
                    or bool(item["source_tickers"] & excluded),
            }
        )

    stats = {
        "us_sector_group_count": len(us_groups),
        "eu_sector_group_count": len(eu_groups),
        "us_sector_ticker_entries": sum(len(v) for v in us_groups.values()),
        "eu_sector_ticker_entries": sum(len(v) for v in eu_groups.values()),
        "us_sector_unique_tickers": len({t for values in us_groups.values() for t in values}),
        "eu_sector_unique_tickers": len({t for values in eu_groups.values() for t in values}),
        "longterm_entries": len(longterm),
        "longterm_us": sum(1 for v in longterm.values() if str(v[1]).upper() == "US"),
        "longterm_eu": sum(1 for v in longterm.values() if str(v[1]).upper() == "EU"),
        "historical_exclusion_count": len(excluded),
        "historical_excluded_universe_tickers": sorted(
            {r["ticker"] for r in rows if r["in_project_historical_exclusions"]}
        ),
        "eps_aliases": EPS_TICKER_OVERRIDES,
        "universe_ticker_count": len(rows),
        "us_ticker_count": sum(r["region"] == "US" for r in rows),
        "eu_ticker_count": sum(r["region"] == "EU" for r in rows),
        "exclusions_applied": False,
    }
    return rows, stats


def sec_symbol_candidates(ticker: str) -> list[str]:
    value = ticker.strip().upper()
    candidates = [value]
    # SEC generally uses dash for US share-class notation (e.g. BRK-B);
    # yfinance may use dot. This fallback is applied only to the US universe.
    if "." in value:
        candidates.append(value.replace(".", "-"))
    return list(dict.fromkeys(candidates))


def fetch_sec_ticker_map(user_agent: str, timeout: int = 45) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    if not user_agent or not user_agent.strip() or "@" not in user_agent:
        raise RuntimeError(
            "SEC_USER_AGENT fehlt oder enthält keine Kontakt-E-Mail. "
            "Bitte in GitHub Actions als Secret SEC_USER_AGENT hinterlegen "
            "(Wert: Projekt-/Ansprechpartnername und gültige Kontakt-E-Mail)."
        )
    request = urllib.request.Request(
        SEC_TICKERS_URL,
        headers={
            "User-Agent": user_agent.strip(),
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        last_modified = response.headers.get("Last-Modified")
        etag = response.headers.get("ETag")
        status = getattr(response, "status", 200)
    payload = json.loads(raw.decode("utf-8"))
    by_ticker: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for entry in payload.values():
        ticker = str(entry.get("ticker", "")).strip().upper()
        cik = entry.get("cik_str")
        if ticker and cik is not None:
            by_ticker[ticker].append(
                {
                    "cik": str(int(cik)).zfill(10),
                    "company_name": entry.get("title"),
                }
            )
    metadata = {
        "url": SEC_TICKERS_URL,
        "http_status": status,
        "last_modified": last_modified,
        "etag": etag,
        "retrieved_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "record_count": len(payload),
        "source_note": SEC_SOURCE_NOTE,
    }
    return dict(by_ticker), metadata


def attach_identities(
    universe: list[dict[str, Any]],
    sec_map: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    output = []
    for original in universe:
        row = dict(original)
        ticker = row["ticker"]
        if row["region"] == "US":
            matches: list[dict[str, Any]] = []
            for candidate in sec_symbol_candidates(ticker):
                matches.extend(sec_map.get(candidate, []))
            unique = {
                (m["cik"], m.get("company_name")): m for m in matches
            }
            matches = list(unique.values())
            cik_values = sorted({m["cik"] for m in matches})
            if len(cik_values) == 1:
                row["sec_cik"] = cik_values[0]
                row["sec_company_name"] = next(
                    (m.get("company_name") for m in matches if m["cik"] == cik_values[0]),
                    None,
                )
                row["identity_key"] = f"CIK:{cik_values[0]}"
                row["identity_basis"] = "SEC_CIK"
                row["identity_status"] = "MAPPED"
            elif len(cik_values) > 1:
                row["sec_cik"] = None
                row["sec_company_name"] = None
                row["identity_key"] = f"UNRESOLVED_AMBIGUOUS_TICKER:{ticker}"
                row["identity_basis"] = "UNRESOLVED_TICKER_PROXY"
                row["identity_status"] = "AMBIGUOUS_CIK"
            else:
                row["sec_cik"] = None
                row["sec_company_name"] = None
                row["identity_key"] = f"UNRESOLVED_TICKER:{ticker}"
                row["identity_basis"] = "UNRESOLVED_TICKER_PROXY"
                row["identity_status"] = "UNMAPPED_CIK"
        else:
            # No unverified company-name or exchange-suffix matching for Europe.
            row["sec_cik"] = None
            row["sec_company_name"] = None
            row["identity_key"] = f"EU_TICKER:{ticker}"
            row["identity_basis"] = "EU_TICKER_PROXY"
            row["identity_status"] = "NOT_CIK_MAPPED"
        output.append(row)
    return output


def extract_plus_one_year(df: Any, requested_methodology: str) -> dict[str, Any]:
    result = {
        "row_found": False,
        "upLast30days": None,
        "downLast30days": None,
        "currency": None,
        "methodology": None,
        "valid_cohort": False,
        "reason": "no_data",
    }
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return result

    frame = df.copy()
    if "Period" in frame.columns:
        match = frame[frame["Period"].astype(str).str.strip() == "+1y"]
    else:
        match = frame.loc[[str(index).strip() == "+1y" for index in frame.index]]
    if match.empty:
        result["reason"] = "plus_1y_row_missing"
        return result

    row = match.iloc[0]
    result["row_found"] = True
    for field in ("upLast30days", "downLast30days", "currency", "methodology"):
        if field in row.index:
            value = row[field]
            result[field] = None if is_missing(value) else json_safe(value)

    counts_ok = (
        valid_nonnegative_number(result["upLast30days"])
        and valid_nonnegative_number(result["downLast30days"])
    )
    method = result["methodology"]
    method_ok = (
        isinstance(method, str)
        and method.strip().lower() == requested_methodology.lower()
    )
    result["valid_cohort"] = bool(counts_ok and method_ok)
    if not counts_ok:
        result["reason"] = "invalid_or_missing_revision_counts"
    elif not method_ok:
        result["reason"] = "methodology_missing_or_mismatch"
    else:
        result["reason"] = "valid"
    return result


def signal(up: Any, down: Any, valid: bool) -> str:
    if not valid:
        return "MISSING"
    u, d = float(up), float(down)
    if u > d:
        return "POSITIVE"
    if d > u:
        return "NEGATIVE"
    return "NEUTRAL"


def is_transient_error(exc: Exception) -> bool:
    message = f"{type(exc).__name__}: {exc}".lower()
    return any(token in message for token in (
        "429", "rate", "timeout", "timed out", "connection",
        "temporarily", "502", "503", "504", "curl",
    ))


def fetch_cohort(stock: Any, ticker: str, methodology: str, sleep_s: float, retries: int) -> tuple[dict[str, Any], str | None]:
    last_error = None
    for attempt in range(retries + 1):
        try:
            frame = stock.get_eps_revisions(
                as_dict=False,
                methodology=methodology,
            )
            extracted = extract_plus_one_year(frame, methodology)
            if isinstance(frame, pd.DataFrame):
                extracted["raw_columns"] = [str(c) for c in frame.columns]
                extracted["raw_index"] = [str(i) for i in frame.index]
            return extracted, None
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt >= retries or not is_transient_error(exc):
                break
            time.sleep(min(30.0, 5.0 * (2 ** attempt)))
        finally:
            time.sleep(sleep_s)
    return {
        "row_found": False,
        "upLast30days": None,
        "downLast30days": None,
        "currency": None,
        "methodology": methodology,
        "valid_cohort": False,
        "reason": f"request_error:{type(last_error).__name__ if last_error else 'Unknown'}",
    }, last_error


def run_ticker(row: dict[str, Any], sleep_s: float, retries: int) -> dict[str, Any]:
    result = dict(row)
    result["queried_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    result["yfinance_version"] = importlib.metadata.version("yfinance")
    try:
        stock = yf.Ticker(row["ticker"])
    except Exception as exc:
        result["status"] = "TICKER_INIT_ERROR"
        result["error"] = f"{type(exc).__name__}: {exc}"
        for method in ("gaap", "normalized"):
            result[method] = {"valid_cohort": False, "reason": "ticker_init_error"}
            result[f"{method}_signal"] = "MISSING"
        return result

    errors = []
    for method in ("gaap", "normalized"):
        extracted, error = fetch_cohort(stock, row["ticker"], method, sleep_s, retries)
        result[method] = extracted
        result[f"{method}_signal"] = signal(
            extracted.get("upLast30days"),
            extracted.get("downLast30days"),
            bool(extracted.get("valid_cohort")),
        )
        if error:
            result[f"{method}_error"] = error
            errors.append(error)

    if any(result[m].get("valid_cohort") for m in ("gaap", "normalized")):
        result["status"] = "DATA_RETURNED"
    elif errors:
        result["status"] = "NO_VALID_COHORT_WITH_ERRORS"
    else:
        result["status"] = "NO_VALID_COHORT"
    return result


def aggregate_identities(rows: list[dict[str, Any]], methodology: str) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        grouped[(row["region"], row["identity_key"])].append(row)

    output = []
    for (region, identity_key), members in sorted(grouped.items()):
        valid = [r for r in members if r.get(methodology, {}).get("valid_cohort")]
        signals = sorted({r.get(f"{methodology}_signal", "MISSING") for r in valid})
        if not valid:
            status = "MISSING"
            company_signal = "MISSING"
        elif len(signals) == 1:
            status = "CONSENSUS"
            company_signal = signals[0]
        else:
            status = "SHARE_CLASS_SIGNAL_CONFLICT"
            company_signal = "CONFLICT"

        output.append({
            "region": region,
            "identity_key": identity_key,
            "identity_basis": members[0]["identity_basis"],
            "identity_status": members[0]["identity_status"],
            "ticker_count": len(members),
            "tickers": sorted(r["ticker"] for r in members),
            "valid_tickers": sorted(r["ticker"] for r in valid),
            "valid_ticker_count": len(valid),
            "signals_seen": signals,
            "company_signal": company_signal,
            "aggregation_status": status,
            "revision_counts_summed": False,
        })
    return output


def cohort_summary(company_rows: list[dict[str, Any]], region: str) -> dict[str, Any]:
    scoped = [r for r in company_rows if r["region"] == region]
    denominator = len(scoped)
    covered = sum(r["aggregation_status"] != "MISSING" for r in scoped)
    usable = sum(r["aggregation_status"] == "CONSENSUS" for r in scoped)
    return {
        "identity_units": denominator,
        "covered_identity_units": covered,
        "coverage_pct": round(100 * covered / denominator, 2) if denominator else None,
        "consensus_signal_units": usable,
        "usable_signal_coverage_pct": round(100 * usable / denominator, 2) if denominator else None,
        "positive": sum(r["company_signal"] == "POSITIVE" for r in scoped),
        "negative": sum(r["company_signal"] == "NEGATIVE" for r in scoped),
        "neutral": sum(r["company_signal"] == "NEUTRAL" for r in scoped),
        "missing": sum(r["company_signal"] == "MISSING" for r in scoped),
        "conflict": sum(r["company_signal"] == "CONFLICT" for r in scoped),
    }


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    flat = pd.json_normalize(rows, sep=".").to_dict(orient="records")
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(flat[0].keys()), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(flat)


def write_outputs(
    ticker_rows: list[dict[str, Any]],
    universe_rows: list[dict[str, Any]],
    universe_stats: dict[str, Any],
    sec_metadata: dict[str, Any],
    output_dir: Path,
    run_label: str,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    identity_rows = {
        method: aggregate_identities(ticker_rows, method)
        for method in ("gaap", "normalized")
    }
    summaries = {
        method: {
            region: cohort_summary(identity_rows[method], region)
            for region in ("US", "EU")
        }
        for method in ("gaap", "normalized")
    }

    us_rows = [r for r in ticker_rows if r["region"] == "US"]
    mapped_us_ciks = {r["sec_cik"] for r in us_rows if r.get("sec_cik")}
    unresolved_us_tickers = [r["ticker"] for r in us_rows if not r.get("sec_cik")]
    duplicate_cik_groups = collections.Counter(
        r["identity_key"] for r in us_rows if r["identity_basis"] == "SEC_CIK"
    )
    multi_ticker_ciks = {
        key: sorted(r["ticker"] for r in us_rows if r["identity_key"] == key)
        for key, count in duplicate_cik_groups.items() if count > 1
    }

    payload = {
        "pilot": "Yahoo Finance EPS revisions - full project universe",
        "run_label": run_label,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "yfinance_version": importlib.metadata.version("yfinance"),
        "universe": universe_stats,
        "sec_mapping": sec_metadata,
        "identity": {
            "us_unique_mapped_cik_count": len(mapped_us_ciks),
            "us_unresolved_ticker_count": len(unresolved_us_tickers),
            "us_unresolved_tickers": sorted(unresolved_us_tickers),
            "us_multi_ticker_cik_groups": multi_ticker_ciks,
            "eu_identity_rule": "ticker-level proxy only; no unsupported CIK/name matching",
            "cross_region_cross_listing_deduplication": "not performed",
        },
        "methodology_summaries": summaries,
        "ticker_rows": ticker_rows,
        "identity_rows": identity_rows,
    }

    json_path = output_dir / f"eps_full_universe_{run_label}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=json_safe) + "\n", encoding="utf-8")
    write_csv(output_dir / f"eps_full_universe_tickers_{run_label}.csv", ticker_rows)
    write_csv(output_dir / f"eps_full_universe_identities_{run_label}.csv", [
        {"methodology": method, **row}
        for method, records in identity_rows.items() for row in records
    ])
    write_csv(output_dir / f"eps_full_universe_sources_{run_label}.csv", universe_rows)

    lines = [
        "# EPS Yahoo Full-Universe Pilot",
        "",
        f"- Lauf: `{run_label}`",
        f"- Erzeugt (UTC): `{payload['generated_at_utc']}`",
        f"- yfinance: `{payload['yfinance_version']}`",
        f"- Im Lauf abgefragt: **{universe_stats['universe_ticker_count']}** "
        f"(USA {universe_stats['us_ticker_count']}, Europa {universe_stats['eu_ticker_count']}).",
        f"- Vollständiges Projektuniversum: **{universe_stats.get('full_universe_ticker_count', universe_stats['universe_ticker_count'])}** "
        f"(USA {universe_stats.get('full_us_ticker_count', universe_stats['us_ticker_count'])}, "
        f"Europa {universe_stats.get('full_eu_ticker_count', universe_stats['eu_ticker_count'])}).",
        f"- EPS-Ausschlüsse angewendet: **Nein**; historische Ausschlusskennzeichen werden nur markiert.",
        "",
        "## Universum",
        "",
        f"- USA: {universe_stats['us_sector_unique_tickers']} Sektor-Ticker + "
        f"{universe_stats['longterm_us']} Langfrist-Titel, nach Überschneidungen "
        f"{universe_stats['us_ticker_count']} Ticker.",
        f"- Europa: {universe_stats['eu_sector_unique_tickers']} Sektor-Ticker + "
        f"{universe_stats['longterm_eu']} Langfrist-Titel, nach Überschneidungen "
        f"{universe_stats['eu_ticker_count']} Ticker.",
        f"- Historische Ausschlussliste: {len(universe_stats['historical_excluded_universe_tickers'])} "
        "Ticker im EPS-Universum markiert, aber nicht entfernt.",
        f"- EPS-Tickerkorrektur: `ROG.SW` (Quelluniversum) wird für diesen Pilot als `RO.SW` abgefragt.",
        "",
        "## SEC / CIK-Zuordnung",
        "",
        f"- SEC-Datensatz: {sec_metadata['record_count']} Zuordnungen; "
        f"Last-Modified: `{sec_metadata.get('last_modified')}`.",
        f"- SEC-Datei SHA-256: `{sec_metadata['sha256']}`.",
        f"- USA: {len(mapped_us_ciks)} eindeutige gemappte CIKs; "
        f"{len(unresolved_us_tickers)} Ticker ohne eindeutige CIK-Zuordnung.",
        f"- CIK-Gruppen mit mehreren Yahoo-Tickern: {len(multi_ticker_ciks)}.",
        "- Mehrere Ticker derselben CIK werden als ein Unternehmen gezählt, Revisionen werden niemals addiert.",
        "- Bei widersprüchlichen Share-Class-Signalen wird `CONFLICT` ausgewiesen; keine willkürliche Auswahl.",
        "- Nicht gemappte US-Ticker bleiben einzelne, ausdrücklich vorläufige Ticker-Proxies.",
        "- Europa wird mangels belastbarer CIK-Zuordnung auf Ticker-Ebene ausgewiesen; "
        "das ist keine bestätigte Unternehmens-Deduplizierung.",
        "",
        "## Ergebnisse nach Methodik und Region",
        "",
        "| Methodik | Region | Identitätseinheiten | Datenabdeckung | Nutzbare Signale | Positiv | Negativ | Neutral | Fehlend | Konflikt |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for method, label in (("gaap", "GAAP"), ("normalized", "Normalized")):
        for region in ("US", "EU"):
            s = summaries[method][region]
            lines.append(
                f"| {label} | {region} | {s['identity_units']} | "
                f"{s['coverage_pct']}% | {s['usable_signal_coverage_pct']}% | "
                f"{s['positive']} | {s['negative']} | {s['neutral']} | "
                f"{s['missing']} | {s['conflict']} |"
            )
    lines += [
        "",
        "## Methodische Grenzen",
        "",
        "- Der Nenner enthält alle Universumseinheiten einschließlich fehlender Yahoo-Daten.",
        "- `MISSING` ist weder Null noch neutral.",
        "- Gültig ist eine Kohorte nur mit +1y-Zeile, endlichen nichtnegativen Up-/Down-Zahlen "
        "und exakt passendem Methodikfeld.",
        "- Die SEC erklärt, dass ihre Ticker/CIK-Datei Genauigkeit und Umfang nicht garantiert; "
        "fehlende Zuordnung ist daher ungeklärt, nicht widerlegt.",
        "- Für Europa wird keine nicht belegte Firmenidentität aus Namen oder Ticker-Suffixen geraten.",
        "- Keine Änderungen an Projektdateien, Trading-Systemen, GitHub-Workflows außerhalb dieses neuen Piloten oder Google Drive.",
        "- Kein Produktionslauf und keine Anlageempfehlung.",
        "",
        "## Fehlerhafte / unvollständige Abfragen",
        "",
    ]
    errors = [
        r for r in ticker_rows
        if r.get("status") != "DATA_RETURNED"
        or not r.get("gaap", {}).get("valid_cohort")
        or not r.get("normalized", {}).get("valid_cohort")
    ]
    if errors:
        for row in errors:
            lines.append(
                f"- `{row['region']}:{row['ticker']}` – Status `{row.get('status')}`, "
                f"GAAP `{row.get('gaap', {}).get('reason')}`, "
                f"Normalized `{row.get('normalized', {}).get('reason')}`."
            )
    else:
        lines.append("- Keine unvollständigen Kohorten.")
    md_path = output_dir / f"eps_full_universe_{run_label}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    manifest_files = {}
    for path in sorted(output_dir.iterdir()):
        if path.is_file() and not path.name.endswith("_SHA256.json"):
            manifest_files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {
        "run_label": run_label,
        "files": manifest_files,
        "sec_mapping_sha256": sec_metadata["sha256"],
        "note": "Read-only pilot outputs. Project sources and remote services are not modified.",
    }
    (output_dir / f"eps_full_universe_{run_label}_SHA256.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--output-dir", default="eps_full_universe_results")
    parser.add_argument("--sleep", type=float, default=1.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--max-tickers", type=int, default=0,
                        help="Diagnostic cap; 0 means the complete universe.")
    args = parser.parse_args()
    if not math.isfinite(args.sleep) or args.sleep < 0 or args.retries < 0 or args.max_tickers < 0:
        parser.error("--sleep muss endlich und nichtnegativ sein; --retries und --max-tickers dürfen nicht negativ sein")

    repo_root = Path(args.repo_root).resolve()
    universe, stats = build_universe(repo_root)
    stats["full_universe_ticker_count"] = len(universe)
    stats["full_us_ticker_count"] = sum(r["region"] == "US" for r in universe)
    stats["full_eu_ticker_count"] = sum(r["region"] == "EU" for r in universe)
    if args.max_tickers and args.max_tickers < len(universe):
        buckets = {
            region: [r for r in universe if r["region"] == region]
            for region in ("US", "EU")
        }
        sampled = []
        while len(sampled) < args.max_tickers and (buckets["US"] or buckets["EU"]):
            for region in ("US", "EU"):
                if buckets[region] and len(sampled) < args.max_tickers:
                    sampled.append(buckets[region].pop(0))
        universe = sampled
        stats["diagnostic_max_tickers"] = args.max_tickers
        stats["universe_ticker_count"] = len(universe)
        stats["us_ticker_count"] = sum(r["region"] == "US" for r in universe)
        stats["eu_ticker_count"] = sum(r["region"] == "EU" for r in universe)
        stats["historical_excluded_universe_tickers"] = sorted(
            r["ticker"] for r in universe if r["in_project_historical_exclusions"]
        )

    sec_map, sec_metadata = fetch_sec_ticker_map(os.environ.get("SEC_USER_AGENT", ""))
    universe = attach_identities(universe, sec_map)
    label = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    print(
        f"Starte Full-Universe-Pilot: {len(universe)} Ticker "
        f"(US {stats['us_ticker_count']}, EU {stats['eu_ticker_count']}); "
        f"yfinance={importlib.metadata.version('yfinance')}; "
        f"SEC records={sec_metadata['record_count']}",
        flush=True,
    )
    rows = []
    for index, row in enumerate(universe, 1):
        print(f"[{index}/{len(universe)}] {row['region']}:{row['ticker']} ...", flush=True)
        rows.append(run_ticker(row, args.sleep, args.retries))
    write_outputs(rows, universe, stats, sec_metadata, Path(args.output_dir), label)
    print(f"Fertig. Ergebnisse: {Path(args.output_dir).resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
