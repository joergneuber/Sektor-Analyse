#!/usr/bin/env python3
"""Audit the immutable report text with current content validators.

The main-run report artifact currently contains the TXT report, not the
separate technical-annex ZIP. This audit therefore checks the public report
contract/content and market/macro/thesis gates, but does not claim annex
integrity verification.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# Make repository-root modules importable when invoked as a script from Actions.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def evaluate_audit_result(
    report_status: str,
    findings: list[str],
    technical_errors: list[str],
) -> tuple[int, str]:
    """Separate report findings from failures of the audit machinery.

    NICHT_FINAL is the expected subject of a diagnostic regression: the audit
    must complete successfully while preserving and printing its findings.
    Missing/ambiguous status markers or unavailable validators remain hard
    technical failures. A FINAL report with any finding also fails.
    """
    if technical_errors or report_status not in {"FINAL", "NICHT_FINAL"}:
        return 1, "FAIL"
    if findings:
        return 0, "COMPLETED_WITH_FINDINGS"
    if report_status == "NICHT_FINAL":
        return 0, "COMPLETED_NON_FINAL"
    return 0, "PASS"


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

    findings: list[str] = []
    technical_errors: list[str] = []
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

        findings.extend(validate_five_part_structure(report))
        findings.extend(validate_five_part_portfolio_content(report, require_position_payload=True))
        findings.extend(_validate_five_part_live_market_delta_consistency(report))
        findings.extend(_validate_five_part_additional_snapshot_metrics(report))
        findings.extend(_validate_five_part_macro_gate_coherence(report, require_macro=True))
        findings.extend(validate_executive_market_metric_consistency(report))
        findings.extend(validate_thesis_version_consistency(report))
        findings.extend(audit_market_first_content(report))
    except Exception as exc:  # an unavailable validator must never become a pass
        technical_errors.append(
            f"Aktuelle Report-Validatoren nicht vollständig ausführbar: {type(exc).__name__}: {exc}"
        )

    marker = re.search(r"(?im)^TRADING_RADAR_FACHLICH_FINAL\s*=\s*(FINAL|NICHT_FINAL)\s*$", report)
    report_status = marker.group(1) if marker else "UNKNOWN"
    if marker is None:
        technical_errors.append("Fachlich-Final-Marker fehlt oder ist nicht eindeutig.")

    findings = list(dict.fromkeys(findings))
    technical_errors = list(dict.fromkeys(technical_errors))
    print("DYNAMIC_REPORT_AUDIT_SCOPE=REPORT_TEXT_ONLY | technische Anlage ist nicht Bestandteil des Hauptlauf-TXT-Artefakts")
    for finding in findings:
        print(f"DYNAMIC_REPORT_FINDING | {finding}")
    for error in technical_errors:
        print(f"DYNAMIC_REPORT_ERROR | {error}")

    exit_code, outcome = evaluate_audit_result(report_status, findings, technical_errors)
    output_path = Path(os.environ["GITHUB_OUTPUT"]) if os.environ.get("GITHUB_OUTPUT") else None
    if output_path is not None:
        with output_path.open("a", encoding="utf-8") as handle:
            handle.write(f"report_status={report_status}\n")
            handle.write(f"finding_count={len(findings)}\n")
            handle.write(f"technical_error_count={len(technical_errors)}\n")
            handle.write(f"audit_outcome={outcome}\n")
    if outcome in {"COMPLETED_WITH_FINDINGS", "COMPLETED_NON_FINAL"}:
        print(
            f"DYNAMIC_REPORT_AUDIT={outcome} | findings={len(findings)} | "
            f"report_status={report_status} | report={report_path}"
        )
    elif outcome == "PASS":
        print(f"DYNAMIC_REPORT_AUDIT=PASS | no findings | report_status=FINAL | report={report_path}")
    else:
        print(
            f"DYNAMIC_REPORT_AUDIT=FAIL | findings={len(findings)} | "
            f"technical_errors={len(technical_errors)} | report_status={report_status} | report={report_path}"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
