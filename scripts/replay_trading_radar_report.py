#!/usr/bin/env python3
"""Replay a historical Trading-Radar report through current repair and report gates.

The source report is never modified. The replay writes a separate candidate
report and returns FINAL_CANDIDATE only when current deterministic repairs,
report validators, and the historical technical-annex evidence all pass.
The annex evidence is metadata-only because the historical diagnostic artifact
contains its manifest, not the annex ZIP bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

STATUS_RE = re.compile(r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(FINAL|NICHT_FINAL)\s*$")
SNAPSHOT_RE = re.compile(
    r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
    r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->"
)
VIX_ROW_RE = re.compile(
    r"(?im)^[ \t]*-[ \t]*Volatilität[ \t]+VIX[ \t]*:[ \t]*"
    r"(?P<value>[0-9]+(?:[.,][0-9]+)?)[^\r\n]*?Datenstichtag[ \t]*:[ \t]*"
    r"(?P<date>20\d{2}-\d{2}-\d{2})"
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_historical_evidence(
    manifest: dict[str, Any], *, expected_run_id: str, expected_commit_sha: str
) -> list[str]:
    errors: list[str] = []
    if str(manifest.get("run_id", "")) != str(expected_run_id):
        errors.append("Historischer Diagnosebeleg gehört nicht zum erwarteten Run-ID.")
    if str(manifest.get("commit_sha", "")) != str(expected_commit_sha):
        errors.append("Historischer Diagnosebeleg gehört nicht zum erwarteten Commit.")
    annex = manifest.get("technical_annex")
    if not isinstance(annex, dict):
        errors.append("Historischer Diagnosebeleg enthält keine technische-Anlagen-Metadaten.")
        return errors
    if annex.get("status") != "COMPLETE":
        errors.append("Historische technische Anlage war nicht als COMPLETE dokumentiert.")
    if annex.get("missing_sources") != []:
        errors.append("Historische technische Anlage weist fehlende Quellen aus.")
    digest = str(annex.get("sha256", ""))
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        errors.append("SHA-256 der historischen technischen Anlage fehlt oder ist ungültig.")
    try:
        if int(annex.get("size_bytes", 0)) <= 0:
            errors.append("Größe der historischen technischen Anlage ist ungültig.")
    except (TypeError, ValueError):
        errors.append("Größe der historischen technischen Anlage ist ungültig.")
    counts = annex.get("record_counts")
    if not isinstance(counts, dict) or not counts:
        errors.append("Datensatz-Metadaten der historischen technischen Anlage fehlen.")
    return errors


def repair_report_text(report_text: str) -> tuple[str, list[str]]:
    """Apply the same deterministic final-stage repairs used by production."""
    import Trading_Radar_Alleinauswertung as production

    status_matches = STATUS_RE.findall(report_text)
    findings: list[str] = []
    if len(status_matches) != 1:
        return report_text, [
            "Historischer Bericht muss genau einen ursprünglichen Fachstatusmarker besitzen."
        ]

    text = STATUS_RE.sub("", report_text).rstrip() + "\n"
    snapshots = list(SNAPSHOT_RE.finditer(text))
    if len(snapshots) != 1:
        findings.append(
            f"Historischer Replay benötigt genau einen Live-Markt-Snapshot; gefunden: {len(snapshots)}."
        )
    elif len(VIX_ROW_RE.findall(snapshots[0].group(1))) != 1:
        findings.append(
            "Historischer Replay benötigt genau eine datierte VIX-Beobachtung im Live-Snapshot."
        )

    try:
        text = production.normalize_market_first_report_structure(text)
        text = production._trading_radar_normalize_public_tokens(text)
        # The public normalizer removes the legacy Makro-Gate label. Keep the
        # production US-10Y narrative de-duplication in the replay path too;
        # the repair function must therefore support a gate-less macro block.
        text = production._trading_radar_makrophase_us10y_narrative_sperren(text)
        # Match production's post-render sequence: synchronize all snapshot-
        # backed index, breadth and sector-RS claims before the narrower final
        # VIX/DXY/US10Y pass. The replay previously skipped this stage, leaving
        # stale breadth percentages such as 3/11 (18.2%) beside a 3/11 snapshot.
        text = production._trading_radar_kanonische_us10y_zeile_normalisieren(text)
        text = production._trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren(text)
        text = production._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(text)
        # The production renderer binds all current 3M sector-RS claims to the
        # run-bound Adj-Close matrix. Historical replay must apply the same step;
        # otherwise stale XLE values/dates survive and the later M-11 gate blocks.
        from trading_radar_five_part import synchronize_public_sector_rs_claims
        text = synchronize_public_sector_rs_claims(text)
        text, sync_findings = production._trading_radar_five_part_live_market_summary_synchronisieren(text)
        findings.extend(sync_findings)
        text, consistency_findings = production._trading_radar_apply_report_consistency_gate(text)
        findings.extend(consistency_findings)
    except Exception as exc:  # validator/repair machinery failure is a blocker
        findings.append(
            f"Aktuelle Produktions-Reparaturlogik nicht ausführbar: {type(exc).__name__}: {exc}"
        )
    return text, list(dict.fromkeys(findings))


def validate_replayed_report(report_text: str, macro_source_text: str) -> list[str]:
    """Run the current production report-text validators on a FINAL candidate."""
    from trading_radar_five_part import validate_five_part_structure, validate_five_part_portfolio_content
    from trading_radar_report_gate import (
        _validate_five_part_live_market_delta_consistency,
        _validate_five_part_additional_snapshot_metrics,
        _validate_five_part_macro_gate_coherence,
        validate_executive_market_metric_consistency,
        validate_thesis_version_consistency,
        validate_five_part_report,
    )
    import Trading_Radar_Alleinauswertung as production

    candidate = STATUS_RE.sub("", report_text).rstrip() + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    findings: list[str] = []
    findings.extend(validate_five_part_structure(candidate))
    findings.extend(validate_five_part_portfolio_content(candidate, require_position_payload=True))
    findings.extend(_validate_five_part_live_market_delta_consistency(candidate))
    findings.extend(_validate_five_part_additional_snapshot_metrics(candidate))
    findings.extend(_validate_five_part_macro_gate_coherence(candidate, require_macro=True))
    findings.extend(validate_executive_market_metric_consistency(candidate))
    findings.extend(validate_thesis_version_consistency(candidate))
    findings.extend(production._trading_radar_validate_report_consistency(candidate))
    findings.extend(production._trading_radar_validate_tips_real_yield_against_macro_source(candidate, macro_source_text))
    findings.extend(production.audit_market_first_content(candidate))
    findings.extend(validate_five_part_report(candidate, require_macro=True, require_final_marker=True))
    return list(dict.fromkeys(findings))


def replay_report(
    report_text: str,
    diagnostics_manifest: dict[str, Any],
    *,
    expected_run_id: str,
    expected_commit_sha: str,
    expected_report_sha256: str | None = None,
    source_sha256: str | None = None,
    macro_source_text: str = "",
    expected_macro_sha256: str | None = None,
    macro_source_sha256: str | None = None,
) -> dict[str, Any]:
    source_sha = source_sha256 or _sha256(report_text.encode("utf-8"))
    findings = validate_historical_evidence(
        diagnostics_manifest,
        expected_run_id=expected_run_id,
        expected_commit_sha=expected_commit_sha,
    )
    if expected_report_sha256 and source_sha != expected_report_sha256:
        findings.append("SHA-256 des historischen Originalberichts stimmt nicht mit der Baseline überein.")
    macro_sha = macro_source_sha256 or _sha256(macro_source_text.encode("utf-8"))
    if expected_macro_sha256 and macro_sha != expected_macro_sha256:
        findings.append("SHA-256 des historischen Makro-Briefings stimmt nicht mit der Baseline überein.")

    repaired, repair_findings = repair_report_text(report_text)
    findings.extend(repair_findings)
    if not repair_findings:
        findings.extend(validate_replayed_report(repaired, macro_source_text))

    findings = list(dict.fromkeys(findings))
    status = "FINAL_CANDIDATE" if not findings else "NICHT_FINAL"
    output = STATUS_RE.sub("", repaired).rstrip()
    output += f"\nTRADING_RADAR_FACHLICH_FINAL={'FINAL' if status == 'FINAL_CANDIDATE' else 'NICHT_FINAL'}\n"
    return {
        "status": status,
        "findings": findings,
        "source_sha256": source_sha,
        "replayed_sha256": _sha256(output.encode("utf-8")),
        "macro_source_sha256": macro_sha,
        "source_status": STATUS_RE.findall(report_text)[0] if len(STATUS_RE.findall(report_text)) == 1 else "UNKNOWN",
        "replayed_report": output,
        "annex_evidence": "COMPLETE_METADATA_ONLY" if not validate_historical_evidence(
            diagnostics_manifest,
            expected_run_id=expected_run_id,
            expected_commit_sha=expected_commit_sha,
        ) else "FAIL",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--diagnostics-manifest", required=True, type=Path)
    parser.add_argument("--macro-briefing", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-run-id", required=True)
    parser.add_argument("--expected-commit-sha", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--expected-macro-sha256", required=True)
    args = parser.parse_args(argv)

    try:
        raw = args.report.read_bytes()
        report = raw.decode("utf-8-sig")
        manifest = json.loads(args.diagnostics_manifest.read_text(encoding="utf-8-sig"))
        macro_raw = args.macro_briefing.read_bytes()
        macro_text = macro_raw.decode("utf-8-sig")
        macro_raw_sha256 = _sha256(macro_raw)
        raw_sha256 = _sha256(raw)
        result = replay_report(
            report,
            manifest,
            expected_run_id=args.expected_run_id,
            expected_commit_sha=args.expected_commit_sha,
            expected_report_sha256=args.expected_sha256,
            source_sha256=raw_sha256,
            macro_source_text=macro_text,
            expected_macro_sha256=args.expected_macro_sha256,
            macro_source_sha256=macro_raw_sha256,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result["replayed_report"], encoding="utf-8")
    except Exception as exc:
        print(f"HISTORICAL_REPLAY=FAIL | {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    for finding in result["findings"]:
        print(f"HISTORICAL_REPLAY_FINDING | {finding}")
    print(
        "HISTORICAL_REPLAY="
        f"{result['status']} | source_run={args.expected_run_id} | "
        f"source_status={result['source_status']} | findings={len(result['findings'])} | "
        f"annex_evidence={result['annex_evidence']} | "
        f"macro_sha256={result['macro_source_sha256']} | "
        f"source_sha256={result['source_sha256']} | replayed_sha256={result['replayed_sha256']}"
    )
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as handle:
            handle.write(f"replay_status={result['status']}\n")
            handle.write(f"replay_finding_count={len(result['findings'])}\n")
            handle.write(f"replay_source_sha256={result['source_sha256']}\n")
            handle.write(f"replay_output_sha256={result['replayed_sha256']}\n")
            handle.write(f"replay_macro_sha256={result['macro_source_sha256']}\n")
            handle.write(f"replay_annex_evidence={result['annex_evidence']}\n")
    return 0 if result["status"] == "FINAL_CANDIDATE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
