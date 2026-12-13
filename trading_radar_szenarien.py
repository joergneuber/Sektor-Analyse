"""Legacy-only deterministic three-scenario generator.

Retained for historical fixture and regression compatibility. This module is
not imported or called by the active Trading Radar production path; current
reports use the exclusive Five-Phase contract.
"""
from __future__ import annotations

import datetime
import math
import re

from trading_radar_report_gate import _evaluate_scenario_entry


def trading_radar_szenarien_ergänzen(text: str) -> str:
    """Build all three scenarios from measurable inputs and derive their status.

    A missing narrative horizon is not a missing market indicator. It is stated
    transparently without inventing a duration, while the measurable entry
    conditions are still evaluated. Missing metrics used by a condition remain
    NICHT ABLEITBAR and are named explicitly.
    """
    if not isinstance(text, str) or not text:
        return text
    section = re.search(
        r"(?im)^[ \t]*(?:#{1,6}\s*)?1\s*[.·]\s*Trading-Radar[^\r\n]*$", text,
    )
    if not section:
        return text
    tail = text[section.end():]
    next_section = re.search(
        r"(?im)^[ \t]*(?:#{1,6}\s*)?2\s*[.·]\s*Thesen-Update[^\r\n]*$", tail,
    )
    if not next_section:
        return text
    end = section.end() + next_section.start()
    body = text[section.end():end]
    rotation = re.search(
        r"(?im)^[ \t]*(?:#{1,6}\s*)?4\s*[.·]\s*Assetklassenvergleich[^\r\n]*$", text,
    )
    rotation_body = ""
    if rotation:
        rotation_tail = text[rotation.end():]
        next_rotation = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?5\s*[.·]\s*Technische Kandidaten[^\r\n]*$",
            rotation_tail,
        )
        rotation_body = rotation_tail[:next_rotation.start()] if next_rotation else rotation_tail
    cutoff_match = re.search(
        r"(?im)^[ \t]*(?:Gemeinsamer\s+)?Datenstichtag\s*[:=]\s*"
        r"(\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?\s*$",
        rotation_body,
    )
    common_cutoff = cutoff_match.group(1) if cutoff_match else None
    if common_cutoff is not None:
        try:
            datetime.date.fromisoformat(common_cutoff)
        except ValueError:
            common_cutoff = None

    # Gemini may emit a legacy multi-line "Szenarien-Definition" block
    # before the deterministic scenarios. It is not a canonical scenario
    # record and can retain stale current indicators (e.g. 7/11) alongside
    # the live snapshot. Remove the entire bounded block, preserving the
    # following market-regime narrative and the fixed 7/11 strategy threshold
    # that is regenerated below.
    legacy_definition = re.search(
        r"(?im)^[ \t]*(?:[-*•]\s*)?(?:\*\*)?Szenarien[- ]Definition(?:\*\*)?\s*:\s*$",
        body,
    )
    if legacy_definition:
        legacy_end = re.search(
            r"(?im)^[ \t]*(?:GESAMTMARKT\s*/\s*MARKTREGIME\b|Basisszenario\s*:)",
            body[legacy_definition.end():],
        )
        if legacy_end:
            # Preserve the market-regime narrative when an explicit boundary
            # exists, but remove the legacy definition itself.
            body = (
                body[:legacy_definition.start()]
                + body[legacy_definition.end() + legacy_end.start():]
            )
        else:
            # No known scenario heading follows the legacy block. Remove only
            # its contiguous list block; preserve any later executive fields
            # (for example Marktregime or VIX) that may follow it.
            tail = body[legacy_definition.end():]
            offset = 0
            boundary = None
            for line in tail.splitlines(keepends=True):
                if not line.strip():
                    offset += len(line)
                    continue
                bullet = re.match(r"^[ \t]*[-*•]\s+(?P<item>.+?)\s*$", line)
                if bullet and re.match(
                    r"(?i)^(?:Eintrittsbedingung|Bestätigungstrigger|Invalidierungstrigger|"
                    r"Zeithorizont|Aktuelle Indikatoren|Indikatoren|Konsequenz|Status|"
                    r"Basisszenario|Positives Alternativszenario|Negatives Alternativszenario)\s*:",
                    bullet.group("item"),
                ):
                    offset += len(line)
                    continue
                boundary = offset
                break
            if boundary is None:
                body = body[:legacy_definition.start()]
            else:
                body = body[:legacy_definition.start()] + tail[boundary:]

    body = re.sub(
        r"(?im)^\s*(?:Positives Alternativszenario|Negatives Alternativszenario):[^\r\n]*(?:\r?\n(?!\s*\d+\s*[.·])[^\r\n]*)*",
        "", body,
    )

    def number(pattern: str, source_text: str) -> float | None:
        match = re.search(pattern, source_text, re.I | re.M)
        if not match:
            return None
        try:
            value = float(match.group(1).replace(",", "."))
            return value if math.isfinite(value) else None
        except (TypeError, ValueError):
            return None

    # The embedded live snapshot is the authoritative current SMA50 source.
    # Older model prose may contain a stale generic 7/11 value before the
    # snapshot; never let first-match order override the dated live observation.
    live_snapshot_match = re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->",
        body,
    )
    snapshot_present = bool(live_snapshot_match)
    live_snapshot = live_snapshot_match.group(1) if live_snapshot_match else ""
    breadth_match = re.search(
        r"(?i)\bSMA50:\s*(\d+)\s*/\s*(\d+)\s+von\s+(\d+)\s+ETFs",
        live_snapshot,
    )
    breadth_from_live_snapshot = False
    if breadth_match:
        numerator, denominator, universe_count = map(int, breadth_match.groups())
        # This strategy is defined on the fixed 11-sector-ETF universe. A
        # malformed or differently sized snapshot must not fall back to stale
        # model prose or silently change the strategy threshold.
        if (
            denominator == universe_count == 11
            and 0 <= numerator <= denominator
        ):
            breadth_from_live_snapshot = True
        else:
            breadth_match = None
    elif not snapshot_present:
        # Legacy report fixtures without an embedded live snapshot may use the
        # explicitly labelled current executive value, but only on the same
        # fixed 11-ETF denominator.
        breadth_match = re.search(
            r"(?i)(?:Marktbreite(?:-Proxy)?[^:\r\n]*:\s*|Quantitative Marktbreite:\s*)(\d+)\s*/\s*(\d+)",
            body,
        )
    else:
        # Snapshot present but no parseable SMA50 field: fail closed; do not
        # accept an older generic value elsewhere in the report.
        breadth_match = None

    breadth = None
    if breadth_match:
        numerator, denominator = map(int, breadth_match.groups()[:2])
        if denominator == 11 and 0 <= numerator <= denominator:
            breadth = (numerator, denominator)

    # Reconcile the executive market-breadth summary with the dated SMA50
    # snapshot. Remove stale/duplicate generic values instead of displaying
    # two different counts for the same measure.
    if breadth is not None and breadth_from_live_snapshot:
        breadth_label = f"{breadth[0]}/{breadth[1]}"
        summary_line = re.compile(r"(?im)^([ \t]*Indizes/Marktbreite:.*)$")
        def _canonical_breadth_summary(match):
            line = re.sub(
                r"(?i);?\s*Quantitative Marktbreite(?:\s*\(SMA50[^)]*\))?\s*:\s*\d+\s*/\s*\d+[^;]*",
                "",
                match.group(1),
            )
            line = re.sub(r":\s*;", ";", line)
            line = re.sub(r";\s*;", ";", line).rstrip(" ;:")
            metric = (
                f"Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener "
                f"Datenstichtag {common_cutoff}): {breadth_label} "
                "Sektor-ETFs über ihrem 50-Tage-Durchschnitt"
                if common_cutoff else
                f"Quantitative Marktbreite (SMA50): {breadth_label} "
                "Sektor-ETFs über ihrem 50-Tage-Durchschnitt"
            )
            marker = re.search(r"(?i);?\s*ergänzend\s+SMA20/SMA100", line)
            if marker:
                line = line[:marker.start()].rstrip(" ;") + "; " + metric + line[marker.start():]
            else:
                line += "; " + metric
            return line
        body = summary_line.sub(_canonical_breadth_summary, body)

        # Also reconcile standalone quantitative breadth claims in the opening
        # executive bullets. The canonical field alone is not sufficient when
        # the model repeats a stale 7/11 value elsewhere in section 1.
        canonical_metric = (
            f"Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener "
            f"Datenstichtag {common_cutoff}): {breadth_label} "
            "Sektor-ETFs über ihrem 50-Tage-Durchschnitt"
            if common_cutoff else
            f"Quantitative Marktbreite (SMA50): {breadth_label} "
            "Sektor-ETFs über ihrem 50-Tage-Durchschnitt"
        )
        # Only rewrite a standalone *current* executive metric line. A broad
        # unanchored substitution also rewrites historical "Vorher:" evidence
        # and prose describing the fixed 7/11 strategy threshold. Those values
        # are not stale current readings and must remain untouched.
        executive_breadth_bullet = re.compile(
            r"(?im)^(?P<bullet>[ \t]*(?:[-*•][ \t]*)?)"
            r"(?:\*\*)?Quantitative Marktbreite(?:\*\*)?"
            r"(?:[ \t]*\(SMA50[^)\r\n]*\))?(?:\*\*)?"
            r"[ \t]*:?[ \t]*\d+[ \t]*/[ \t]*\d+"
            r"(?:[ \t]+Sektor-ETFs über ihrem 50-Tage-Durchschnitt)?[ \t]*$"
        )
        def _rewrite_current_executive_breadth(source: str) -> str:
            return executive_breadth_bullet.sub(
                lambda match: match.group("bullet") + canonical_metric,
                source,
            )

        # The predecessor delta archive is historical evidence. It may contain
        # a legitimately different previous-run value (e.g. 7/11) and must not
        # be rewritten to today's live snapshot. Restrict standalone metric
        # normalization to the current prose after that archived block.
        delta_archive = re.search(
            r"(?im)^[ \t]*ENTFALLEN AUS DER DELTA-LISTE\s*:\s*$",
            body,
        )
        if delta_archive:
            delta_end = re.search(
                r"(?im)^[ \t]*(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top|"
                r"Belegte Verlierer|Nächste beobachtbare)\b",
                body[delta_archive.end():],
            )
            if delta_end:
                current_start = delta_archive.end() + delta_end.start()
                body = (
                    body[:current_start]
                    + _rewrite_current_executive_breadth(body[current_start:])
                )
            # If the historical archive has no explicit end marker, do not
            # guess where current prose begins. The canonical summary line
            # above is still reconciled from the live snapshot.
        else:
            body = _rewrite_current_executive_breadth(body)

    xlv = number(
        r"(?i)(?:Gesundheit-ETF|XLV)\s*\(XLV\)\s*1M\s*[+-]?[0-9]+(?:[.,][0-9]+)?%?\s*;\s*3M\s*([+-]?[0-9]+(?:[.,][0-9]+)?)%",
        rotation_body,
    )
    xle = number(
        r"(?i)(?:Energie-ETF|XLE)\s*\(XLE\)\s*1M\s*[+-]?[0-9]+(?:[.,][0-9]+)?%?\s*;\s*3M\s*([+-]?[0-9]+(?:[.,][0-9]+)?)%",
        rotation_body,
    )
    # The dated relative-strength matrix in section 4 is authoritative for
    # the executive summary too. Repair stale model prose such as XLE -1.03%
    # when the same 3M measure is -2.19% at the common cutoff.
    def _replace_section1_sector_3m(source: str, ticker: str, label: str, value):
        if value is None:
            return source
        patterns = (
            rf"(?i)({label}\s*\(\s*{ticker}\s*\)\s*3M"
            rf"(?:[- ]Relative[- ]Stärke)?\s*(?:bei|:)?\s*)"
            rf"[+-]?\d+(?:[.,]\d+)?\s*%",
            rf"(?i)({ticker}\s*3M(?:[- ]Relative[- ]Stärke)?\s*(?:bei|:)?\s*)"
            rf"[+-]?\d+(?:[.,]\d+)?\s*%",
        )
        result = source
        for pattern in patterns:
            result = re.sub(pattern, lambda m: m.group(1) + f"{value:+.2f} %", result)
        return result

    body = _replace_section1_sector_3m(body, "XLV", "Gesundheit-ETF", xlv)
    body = _replace_section1_sector_3m(body, "XLE", "Energie-ETF", xle)
    vix = number(r"(?im)^\s*[-*•]?\s*Volatilität VIX:\s*([0-9]+(?:[.,][0-9]+)?)", body)
    horizon_match = re.search(r"(?im)^\s*(?:[-*•]\s*)?Zeithorizont:\s*([^\r\n]+)", body)
    horizon = (
        horizon_match.group(1).strip() if horizon_match
        else "nicht festgelegt (kein belastbarer Zeitraum aus den Quellen ableitbar)"
    )

    baseline = re.search(
        r"(?im)^([ \t]*(?:[-*•]\s*)?(?:\*\*)?Basisszenario(?:\*\*)?\s*:[^\r\n]*)$",
        body,
    )
    breadth_label = f"{breadth[0]}/{breadth[1]}" if breadth is not None else None
    breadth_indicator = breadth_label if breadth_label is not None else "nicht gemessen"
    xlv_label = f"{xlv:+.2f}%" if xlv is not None else "nicht gemessen"
    xle_label = f"{xle:+.2f}%" if xle is not None else "nicht gemessen"
    vix_label = f"{vix:.2f}" if vix is not None else "nicht gemessen"
    cutoff_label = common_cutoff if common_cutoff is not None else "nicht vorhanden"
    indicators = (
        f"Marktbreite {breadth_indicator}; Gesundheit-ETF (XLV) 3M {xlv_label}; "
        f"Energie-ETF (XLE) 3M {xle_label}; Gemeinsamer Datenstichtag: {cutoff_label}."
    )

    # 7/11 is the fixed strategy threshold. The live reading (e.g. 9/11)
    # is evidence in the indicators field, never a moving goalpost.
    scenario_breadth_label = "7/11" if breadth_label is not None else None
    breadth_condition = (
        f"Marktbreite mindestens {scenario_breadth_label}"
        if scenario_breadth_label is not None
        else "Marktbreite muss messbar vorliegen"
    )
    baseline_entry = (
        f"{breadth_condition} und "
        "Gesundheit-ETF (XLV) sowie Energie-ETF (XLE) weisen positive 3M-Relative-Stärke auf"
    )
    positive_entry = baseline_entry
    negative_entry = (
        (
            f"Marktbreite unter {scenario_breadth_label} oder "
            if breadth_label is not None else ""
        )
        + "Gesundheit-ETF (XLV) bzw. Energie-ETF (XLE) weist "
        "eine nicht-positive 3M-Relative-Stärke auf"
    )

    missing_names = {
        "MARKTBREITE": "Marktbreite",
        "XLV": "XLV 3M-Relative-Stärke",
        "XLE": "XLE 3M-Relative-Stärke",
    }

    def scenario_status(display: str, expression: str) -> tuple[str, str]:
        evaluation = _evaluate_scenario_entry(expression, indicators)
        missing_texts = [
            missing_names.get(item, item) for item in evaluation.missing_metrics
        ]
        if breadth is None:
            missing_texts.append("Marktbreite")
        if xlv is None:
            missing_texts.append("XLV 3M-Relative-Stärke")
        if xle is None:
            missing_texts.append("XLE 3M-Relative-Stärke")
        if common_cutoff is None:
            missing_texts.append("gemeinsamer Datenstichtag")
        if evaluation.value is None or common_cutoff is None:
            status = "NICHT ABLEITBAR"
        elif display == "Negatives Alternativszenario" and evaluation.value:
            status, gap = "TRIGGER AUSGELÖST", ""
        else:
            status = "ERFÜLLT" if evaluation.value else "NICHT ERFÜLLT"
        gap = (
            " Datenlücke: " + ", ".join(dict.fromkeys(missing_texts)) + " fehlt."
            if missing_texts else ""
        )
        return status, gap

    all_primary_metrics_missing = breadth is None and xlv is None and xle is None
    unavailable_summary = (
        "NICHT ABLEITBAR – Datenlücke: Marktbreite, XLV 3M-Relative-Stärke, "
        "XLE 3M-Relative-Stärke"
        if all_primary_metrics_missing else None
    )
    baseline_text = baseline.group(1).split(":", 1)[1].strip() if baseline else ""
    # The model often emits a complete scenario on one line. Keep only the
    # narrative before the first structured field; otherwise its old
    # entry-condition/status/triggers survive inside the deterministic block.
    baseline_text = re.split(
        r"(?i)\bEintrittsbedingung\s*:", baseline_text, maxsplit=1
    )[0].strip()
    # Some model drafts place an obsolete Status field before the structured
    # Eintrittsbedingung. It is structured metadata, not narrative; retain
    # exactly one status in the deterministic scenario block below.
    baseline_text = re.sub(
        r"(?i)\s*(?:\*\*)?\bStatus\b(?:\*\*)?[ \t]*:"
        r"(?:\*\*)?[ \t]*"
        r"(?:\*\*)?(?:ERFÜLLT|NICHT\s+ERFÜLLT|TRIGGER\s+AUSGELÖST|NICHT\s+ABLEITBAR)(?:\*\*)?"
        r"[ \t]*[.]?(?:\*\*)?",
        "",
        baseline_text,
    ).strip()
    if not baseline_text or re.match(r"(?i)^NICHT ABLEITBAR\b", baseline_text):
        regime_match = re.search(r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*)?Marktregime(?:\*\*)?\s*:\s*([^\r\n]+)", body)
        baseline_text = regime_match.group(1).strip() if regime_match else "Fortsetzung der gemessenen Marktbreite- und Sektorstruktur"
    baseline_text = baseline_text.rstrip(". ")
    baseline_text = re.sub(r"(?i)\bXLV\b(?!\s*\()", "Gesundheit-ETF (XLV)", baseline_text)
    baseline_text = re.sub(r"(?i)\bXLE\b(?!\s*\()", "Energie-ETF (XLE)", baseline_text)
    if unavailable_summary:
        baseline_text = unavailable_summary

    base_status, base_gap = scenario_status("Basisszenario", baseline_entry)
    positive_status, positive_gap = scenario_status("Positives Alternativszenario", positive_entry)
    negative_status, negative_gap = scenario_status("Negatives Alternativszenario", negative_entry)

    breadth_invalidation = (
        f"Marktbreite fällt unter {scenario_breadth_label}"
        if breadth_label is not None else "Marktbreite ist nicht messbar"
    )
    breadth_recovery = (
        f"Marktbreite erreicht wieder mindestens {scenario_breadth_label}"
        if breadth_label is not None else "Marktbreite wird wieder messbar"
    )
    common_fields = (
        f"Zeithorizont: {horizon}. "
        f"Indikatoren: {indicators} VIX {vix_label}. "
    )
    # Zero is the sign boundary for measured relative returns. Do not print it
    # as a concrete trigger while either sector measurement is unavailable:
    # that would make an unsupported numeric threshold look evidence-based.
    sector_thresholds_measured = (
        xlv is not None and xle is not None and common_cutoff is not None
    )
    sector_positive_trigger = (
        "Gesundheit-ETF (XLV) und Energie-ETF (XLE) bleiben über 0,00%."
        if sector_thresholds_measured else
        "Gesundheit-ETF (XLV) und Energie-ETF (XLE) weisen positive 3M-Relative-Stärke auf."
    )
    sector_nonpositive_trigger = (
        "Gesundheit-ETF (XLV) bzw. Energie-ETF (XLE) fällt auf 0,00% oder darunter."
        if sector_thresholds_measured else
        "Gesundheit-ETF (XLV) bzw. Energie-ETF (XLE) weist keine positive 3M-Relative-Stärke auf."
    )
    baseline_block = (
        f"Basisszenario: {baseline_text}. Eintrittsbedingung: {baseline_entry}. "
        f"Status: {base_status}. Bestätigungstrigger: {breadth_condition}; "
        + sector_positive_trigger + " "
        f"Invalidierungstrigger: {breadth_invalidation} oder "
        + sector_nonpositive_trigger + " "
        + common_fields + base_gap + " Konsequenz: Marktregime weiter beobachten; technische Einzelfreigaben "
        "bleiben den Scanner- und CRV-Regeln vorbehalten."
    )
    positive = (
        "Positives Alternativszenario: "
        + (unavailable_summary + ". " if unavailable_summary else
           "Fortsetzung der beobachteten relativen Stärke von Gesundheit-ETF (XLV) und Energie-ETF (XLE). ")
        + f"Eintrittsbedingung: {positive_entry}. Status: {positive_status}. "
        "Bestätigungstrigger: Die drei Bedingungen bleiben zum nächsten gemeinsamen "
        f"Tagesdatenstichtag erfüllt. Invalidierungstrigger: {breadth_invalidation} oder "
        + sector_nonpositive_trigger + " "
        + common_fields + positive_gap + " Konsequenz: keine technische Handelsfreigabe; Kandidaten bleiben den separaten "
        "Scanner- und CRV-Regeln unterworfen."
    )
    negative = (
        "Negatives Alternativszenario: "
        + (unavailable_summary + ". " if unavailable_summary else
           "Abschwächung der aktuellen Sektorrotation. ")
        + f"Eintrittsbedingung: {negative_entry}. Status: {negative_status}. "
        "Bestätigungstrigger: mindestens eine dieser gemessenen Bedingungen wird am "
        "nächsten gemeinsamen Tagesdatenstichtag bestätigt. "
        f"Invalidierungstrigger: {breadth_recovery} "
        "und Gesundheit-ETF (XLV) sowie Energie-ETF (XLE) weisen erneut positive 3M-Relative-Stärke auf. "
        + common_fields + negative_gap + " Konsequenz: keine neuen technischen Freigaben aus dem Szenario ableiten; "
        "bestehende Positionen nach den jeweiligen Stop-Regeln führen."
    )
    addition = baseline_block + "\n\n" + positive + "\n\n" + negative + "\n\n"
    body = re.sub(
        r"(?im)^[ \t]*(?:[-*•]\s*)?(?:\*\*)?Basisszenario(?:\*\*)?\s*:[^\r\n]*$", "", body
    )
    body = body.rstrip() + "\n\n" + addition
    result = text[:section.end()] + body + text[end:]

    # The thesis prose and compact register are also current-report surfaces.
    # Reconcile their XLE/XLV 3M figures to the same section-4 matrix so the
    # report cannot retain a stale counter-evidence value after the scenarios
    # have already been corrected.
    thesis_section = re.search(
        r"(?ms)^(?P<header>[ \t]*(?:#{1,6}\s*)?2[.]\s*Thesen-Update\b)"
        r"(?P<body>.*?)(?=^[ \t]*(?:#{1,6}\s*)?3[.]\s*Ereignisradar\b|\Z)",
        result,
    )
    if thesis_section:
        thesis_body = thesis_section.group("body")
        thesis_body = _replace_section1_sector_3m(
            thesis_body, "XLV", "Gesundheit-ETF", xlv
        )
        thesis_body = _replace_section1_sector_3m(
            thesis_body, "XLE", "Energie-ETF", xle
        )
        result = (
            result[:thesis_section.start()]
            + thesis_section.group("header")
            + thesis_body
            + result[thesis_section.end():]
        )
    return result
