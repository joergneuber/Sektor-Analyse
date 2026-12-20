#!/usr/bin/env python3
"""Audit the immutable report text with current content validators.

The main-run report artifact currently contains the TXT report, not the
separate technical-annex ZIP. This audit therefore checks the public report
contract/content and market/macro/thesis gates, but does not claim annex
integrity verification.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# Make repository-root modules importable when invoked as a script from Actions.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/audit_trading_radar_report_artifact.py REPORT.txt", file=sys.stderr)
        return 2
    report_path = Path(sys.argv[1])
    try:
        report = report_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"DYNAMIC_REPORT_AUDIT=FAIL | Bericht nicht lesbar: {exc}")
        return 1

    errors: list[str] = []
    try:
        from trading_radar_five_part import validate_five_part_structure, validate_five_part_portfolio_content
        from trading_radar_report_gate import (
            _validate_five_part_live_market_delta_consistency,
            _validate_five_part_additional_snapshot_metrics,
            _validate_five_part_macro_gate_coherence,
            validate_executive_market_metric_consistency,
            validate_thesis_version_consistency,
        )
        from trading_radar_neuauswertung import audit_market_first_content

        errors.extend(validate_five_part_structure(report))
        errors.extend(validate_five_part_portfolio_content(report, require_position_payload=True))
        errors.extend(_validate_five_part_live_market_delta_consistency(report))
        errors.extend(_validate_five_part_additional_snapshot_metrics(report))
        errors.extend(_validate_five_part_macro_gate_coherence(report, require_macro=True))
        errors.extend(validate_executive_market_metric_consistency(report))
        errors.extend(validate_thesis_version_consistency(report))
        errors.extend(audit_market_first_content(report))
    except Exception as exc:  # an unavailable validator must never become a pass
        errors.append(f"Aktuelle Report-Validatoren nicht vollständig ausführbar: {type(exc).__name__}: {exc}")

    marker = re.search(r"(?im)^TRADING_RADAR_FACHLICH_FINAL\s*=\s*(FINAL|NICHT_FINAL)\s*$", report)
    if marker is None:
        errors.append("Fachlich-Final-Marker fehlt oder ist nicht eindeutig.")
    elif marker.group(1) != "FINAL":
        errors.append(f"Bericht ist fachlich {marker.group(1)}.")

    print("DYNAMIC_REPORT_AUDIT_SCOPE=REPORT_TEXT_ONLY | technische Anlage ist nicht Bestandteil des Hauptlauf-TXT-Artefakts")
    if errors:
        for error in dict.fromkeys(errors):
            print(f"DYNAMIC_REPORT_FINDING | {error}")
        print(f"DYNAMIC_REPORT_AUDIT=FAIL | findings={len(set(errors))} | report={report_path}")
        return 1
    print(f"DYNAMIC_REPORT_AUDIT=PASS | five-section, portfolio-content, market/macro/thesis and FINAL checks passed | report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
