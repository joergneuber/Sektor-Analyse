#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Manueller Live-Probe der Optionsschein-Kursversorgung.

Ruft ausschliesslich die angegebenen WKNs ab. Es werden keine Positionen,
Google Sheets oder Drive-Dateien gelesen oder veraendert.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from os_kurse import OptionsscheinAbrufFehler, hole_optionsschein_kurs


def main() -> int:
    parser = argparse.ArgumentParser(description="Live-Kurstest Boerse Stuttgart")
    parser.add_argument(
        "--wkns",
        required=True,
        help="Eine oder mehrere sechsstellige WKNs, kommagetrennt",
    )
    parser.add_argument(
        "--output",
        default="os_kurse_live_result.json",
        help="Pfad fuer maschinenlesbares Ergebnis",
    )
    args = parser.parse_args()

    wkns = list(dict.fromkeys(
        item.strip().upper() for item in args.wkns.split(",") if item.strip()
    ))
    if not wkns:
        parser.error("Mindestens eine WKN angeben.")

    results = []
    failures = 0
    for wkn in wkns:
        try:
            quote = hole_optionsschein_kurs(wkn)
            result = {
                "wkn": quote.wkn,
                "status": "PASS",
                "source": quote.quelle,
                "url": quote.url,
                "bid": quote.geldkurs,
                "ask": quote.briefkurs,
                "last": quote.letzter_kurs,
                "selected_price": quote.aktueller_kurs,
                "selected_price_type": quote.kursart,
                "source_quote_time": quote.kurszeit,
            }
            print(
                f"PASS {wkn}: {quote.kursart}={quote.aktueller_kurs}; "
                f"Bid={quote.geldkurs}; Ask={quote.briefkurs}; "
                f"Last={quote.letzter_kurs}; Kurszeit={quote.kurszeit}; "
                f"Quelle={quote.quelle}"
            )
        except Exception as exc:
            failures += 1
            result = {
                "wkn": wkn,
                "status": "FAIL",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            print(f"FAIL {wkn}: {type(exc).__name__}: {exc}", file=sys.stderr)
        results.append(result)

    payload = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": "Boerse Stuttgart",
        "results": results,
        "passed": len(results) - failures,
        "failed": failures,
    }
    output = Path(args.output)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Ergebnisdatei: {output}")
    print(f"Zusammenfassung: {payload['passed']} PASS / {payload['failed']} FAIL")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
