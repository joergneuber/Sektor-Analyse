#!/usr/bin/env python3
"""
EPS revisions pilot for Sektor-Analyse.

Read-only pilot: queries Yahoo Finance through yfinance and writes only local
CSV/JSON/Markdown reports. It does not import project modules, touch project
data, access GitHub, or upload anything to Google Drive.

Run:
    python -m pip install --upgrade yfinance pandas
    python eps_yahoo_pilot.py
Optional:
    python eps_yahoo_pilot.py --output-dir eps_pilot_results --sleep 1.0
    python eps_yahoo_pilot.py --trend-subset AAPL,MSFT,SAP.DE
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

# Deliberately small, mixed pilot set. GOOGL/GOOG test share-class identity
# behavior; the European set spans Germany, Netherlands, France and Switzerland.
TICKERS = [
    "AAPL", "MSFT", "JPM", "NVDA", "GOOG", "GOOGL",
    "SAP.DE", "ASML.AS", "OR.PA", "NESN.SW", "NOVN.SW",
    "ROG.SW", "MC.PA", "SIE.DE", "ALV.DE", "AIR.PA",
]
TREND_DEFAULT = ["AAPL", "MSFT", "SAP.DE", "ASML.AS"]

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

def valid_nonnegative_number(value: Any) -> bool:
    try:
        n = float(value)
        return math.isfinite(n) and n >= 0
    except (TypeError, ValueError, OverflowError):
        return False

def extract_plus_one_year(df: Any) -> dict[str, Any]:
    """Extract +1y row defensively; preserve raw row and never coerce '--' to 0."""
    result = {
        "row_found": False,
        "upLast30days": None,
        "downLast30days": None,
        "currency": None,
        "methodology": None,
        "valid_counts": False,
        "reason": "no_data",
    }
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return result

    # yfinance versions have returned a Period column or an index named Period.
    frame = df.copy()
    if "Period" in frame.columns:
        match = frame[frame["Period"].astype(str).str.strip() == "+1y"]
    else:
        match = frame.loc[[str(i).strip() == "+1y" for i in frame.index]]

    if match.empty:
        result["reason"] = "plus_1y_row_missing"
        return result

    row = match.iloc[0]
    result["row_found"] = True
    for field in ("upLast30days", "downLast30days", "currency", "methodology"):
        if field in row.index:
            value = row[field]
            if pd.isna(value):
                value = None
            result[field] = json_safe(value)

    up_ok = valid_nonnegative_number(result["upLast30days"])
    down_ok = valid_nonnegative_number(result["downLast30days"])
    methodology_ok = (
        isinstance(result["methodology"], str)
        and result["methodology"].strip().lower() in {"gaap", "normalized"}
    )
    result["valid_counts"] = bool(up_ok and down_ok)
    if not up_ok or not down_ok:
        result["reason"] = "invalid_or_missing_revision_counts"
    elif not methodology_ok:
        result["reason"] = "methodology_missing_or_unrecognized"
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

def run_ticker(ticker: str, include_trend: bool, sleep_s: float) -> dict[str, Any]:
    base = {
        "ticker": ticker,
        "queried_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "ERROR",
        "error_type": None,
        "error": None,
        "yfinance_version": importlib.metadata.version("yfinance"),
    }
    try:
        stock = yf.Ticker(ticker)
        # Request both cohorts explicitly. If a library version does not expose
        # the methodology parameter, record the error rather than silently
        # merging or guessing cohorts.
        for methodology in ("gaap", "normalized"):
            key = methodology
            try:
                df = stock.get_eps_revisions(
                    as_dict=False,
                    methodology=methodology,
                )
                extracted = extract_plus_one_year(df)
                base[f"{key}_raw_columns"] = (
                    [str(c) for c in df.columns] if isinstance(df, pd.DataFrame) else []
                )
                base[f"{key}_raw_index"] = (
                    [str(i) for i in df.index] if isinstance(df, pd.DataFrame) else []
                )
                base[key] = extracted
                base[f"{key}_signal"] = signal(
                    extracted["upLast30days"],
                    extracted["downLast30days"],
                    extracted["valid_counts"],
                )
            except Exception as exc:
                base[key] = {
                    "row_found": False, "upLast30days": None,
                    "downLast30days": None, "currency": None,
                    "methodology": methodology, "valid_counts": False,
                    "reason": f"request_error:{type(exc).__name__}",
                }
                base[f"{key}_signal"] = "MISSING"
                base[f"{key}_error"] = f"{type(exc).__name__}: {exc}"

            time.sleep(sleep_s)

        if include_trend:
            try:
                trend = stock.get_eps_trend(as_dict=False)
                if isinstance(trend, pd.DataFrame):
                    base["eps_trend_columns"] = [str(c) for c in trend.columns]
                    base["eps_trend_index"] = [str(i) for i in trend.index]
                    base["eps_trend_rows"] = [
                        {str(k): json_safe(v) for k, v in row.items()}
                        for row in trend.reset_index().to_dict(orient="records")
                    ]
                else:
                    base["eps_trend_repr"] = repr(trend)
            except Exception as exc:
                base["eps_trend_error"] = f"{type(exc).__name__}: {exc}"

        valid_any = any(
            base.get(k, {}).get("valid_counts", False)
            for k in ("gaap", "normalized")
        )
        base["status"] = "DATA_RETURNED" if valid_any else "NO_VALID_COHORT"
    except Exception as exc:
        base["error_type"] = type(exc).__name__
        base["error"] = str(exc)
    return base

def write_outputs(rows: list[dict[str, Any]], output_dir: Path, run_label: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"eps_yahoo_pilot_{run_label}.json"
    csv_path = output_dir / f"eps_yahoo_pilot_{run_label}.csv"
    md_path = output_dir / f"eps_yahoo_pilot_{run_label}.md"

    payload = {
        "pilot": "Yahoo Finance EPS revisions",
        "run_label": run_label,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "yfinance_version": importlib.metadata.version("yfinance"),
        "ticker_count": len(rows),
        "rows": rows,
    }
    raw = json.dumps(payload, ensure_ascii=False, indent=2, default=json_safe)
    json_path.write_text(raw + "\n", encoding="utf-8")
    pd.json_normalize(rows, sep=".").to_csv(csv_path, index=False, encoding="utf-8-sig")

    def cohort_counts(cohort: str) -> dict[str, int]:
        return {
            "valid": sum(bool(r.get(cohort, {}).get("valid_counts")) and
                         r.get(cohort, {}).get("reason") == "valid" for r in rows),
            "row_present": sum(bool(r.get(cohort, {}).get("row_found")) for r in rows),
            "positive": sum(r.get(f"{cohort}_signal") == "POSITIVE" for r in rows),
            "negative": sum(r.get(f"{cohort}_signal") == "NEGATIVE" for r in rows),
            "neutral": sum(r.get(f"{cohort}_signal") == "NEUTRAL" for r in rows),
            "missing": sum(r.get(f"{cohort}_signal") == "MISSING" for r in rows),
        }

    lines = [
        "# Yahoo EPS-Revisions-Pilot",
        "",
        f"- Lauf: `{run_label}`",
        f"- UTC-Zeit: `{payload['generated_at_utc']}`",
        f"- yfinance: `{payload['yfinance_version']}`",
        f"- Ticker: **{len(rows)}**",
        "",
        "## Ergebnis nach Methodik",
        "",
        "| Kohorte | Gültig | +1y-Zeile vorhanden | Positiv | Negativ | Neutral | Fehlend |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for cohort, label in (("gaap", "GAAP"), ("normalized", "Normalized")):
        c = cohort_counts(cohort)
        lines.append(
            f"| {label} | {c['valid']} | {c['row_present']} | {c['positive']} | "
            f"{c['negative']} | {c['neutral']} | {c['missing']} |"
        )
    lines += [
        "",
        "## Einzelergebnisse",
        "",
        "| Ticker | GAAP | GAAP up/down | Normalized | Normalized up/down | Status |",
        "|---|---|---:|---|---:|---|",
    ]
    for r in rows:
        g, n = r.get("gaap", {}), r.get("normalized", {})
        gp = f"{g.get('upLast30days')}/{g.get('downLast30days')}"
        npair = f"{n.get('upLast30days')}/{n.get('downLast30days')}"
        lines.append(
            f"| {r['ticker']} | {r.get('gaap_signal','MISSING')} | {gp} | "
            f"{r.get('normalized_signal','MISSING')} | {npair} | {r.get('status')} |"
        )
    lines += [
        "",
        "## Interpretationshinweise",
        "",
        "- `MISSING` ist kein Nullwert und kein neutrales Signal.",
        "- `+1y` wird als Yahoo-Zeilenlabel dokumentiert, nicht als festes Kalenderjahr interpretiert.",
        "- Gültige Counts erfordern endliche, nichtnegative Zahlen für Up und Down.",
        "- Für eine gültige Kohorte muss zusätzlich `methodology` als `gaap` oder `normalized` erkennbar sein.",
        "- Kein Ticker- oder Unternehmens-CIK-Deduping wird in diesem Pilotskript vorgenommen.",
        "- Dies ist eine technische Datenabfrage, keine Anlageempfehlung und kein Produktionslauf.",
        "",
        "## Fehler",
        "",
    ]
    errors = [r for r in rows if r.get("error") or r.get("gaap_error") or r.get("normalized_error")]
    if errors:
        for r in errors:
            lines.append(f"- **{r['ticker']}**: {r.get('error') or r.get('gaap_error') or r.get('normalized_error')}")
    else:
        lines.append("- Keine Request-Fehler auf oberster Ebene.")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    hashes = {}
    for p in (json_path, csv_path, md_path):
        hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    manifest = {
        "run_label": run_label,
        "files": hashes,
        "note": "Local pilot output; no project files or remote services modified.",
    }
    (output_dir / f"eps_yahoo_pilot_{run_label}_SHA256.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Ergebnisse gespeichert unter: {output_dir.resolve()}")
    print(f"JSON: {json_path.name}")
    print(f"CSV:  {csv_path.name}")
    print(f"MD:   {md_path.name}")

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="eps_pilot_results")
    parser.add_argument("--sleep", type=float, default=0.75)
    parser.add_argument("--trend-subset", default=",".join(TREND_DEFAULT))
    parser.add_argument("--tickers", default=",".join(TICKERS))
    args = parser.parse_args()
    if args.sleep < 0:
        parser.error("--sleep darf nicht negativ sein")

    tickers = list(dict.fromkeys(t.strip().upper() for t in args.tickers.split(",") if t.strip()))
    trend_subset = {t.strip().upper() for t in args.trend_subset.split(",") if t.strip()}
    if not tickers:
        parser.error("Keine Ticker angegeben")

    label = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    print(f"Starte Yahoo-EPS-Pilot: {len(tickers)} Ticker; yfinance={importlib.metadata.version('yfinance')}")
    rows = []
    for i, ticker in enumerate(tickers, 1):
        print(f"[{i}/{len(tickers)}] {ticker} ...", flush=True)
        rows.append(run_ticker(ticker, ticker in trend_subset, args.sleep))
    write_outputs(rows, Path(args.output_dir), label)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
