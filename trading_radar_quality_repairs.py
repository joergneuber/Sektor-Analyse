"""Deterministic, source-bound repairs for Trading Radar report quality defects.

No market value is inferred. TIPS carry-forward correction requires a matching
prior-report FRED observation and a newer REAL DFII10 macro observation.
Index values are suppressed whenever the current macro package marks the ticker
as DATA_QUALITY_CONFLICT.
"""
from __future__ import annotations

import datetime as _dt
import math as _math
import re as _re

_TIPS_CLAIM_RE = _re.compile(
    r"(?i)(?P<label>(?:Realzins(?:en)?|"
    r"10Y[- ]TIPS[- ]Realzins|10Y\s*TIPS(?:\s*(?:Realzins|Realrendite|real\s+yield))?|"
    r"TIPS[- ]Realrendite\s*10Y))"
    r"(?P<annotation>(?:\s*\([^)]*(?:FRED\s*:\s*DFII10|10Y\s*TIPS)[^)]*\))*)"
    r"(?P<connector>\s*(?:(?:liegt|steht|notiert|beträgt|betraegt)\s+)?(?:bei|von|:|=)\s*|\s*)"
    r"(?P<open>\(?\s*)"
    r"(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%"
    r"(?P<close>\s*\)?)"
)


def _without_predecessor_delta(text: str) -> str:
    start = _re.search(r"(?im)^\s*Wichtigste Veränderungen seit dem letzten Bericht\s*:", text)
    if not start:
        return text
    tail = text[start.end():]
    boundaries = [
        m.start() for pattern in (
            r"(?im)^\s*(?:\*\*|__)?Stärkste Belege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:\*\*|__)?Stärkste Gegenbelege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:\*\*|__)?Wichtigste Gegenbelege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:#{1,6}\s*)?2\s*[.)·]\s*Thesen-Update\b",
        ) for m in [_re.search(pattern, tail)] if m
    ]
    if not boundaries:
        return text[:start.start()]
    end = start.end() + min(boundaries)
    return text[:start.start()] + text[end:]


def _real_dfii10(macro_text: str):
    line = next((x.strip() for x in str(macro_text or "").splitlines()
                 if _re.match(r"(?i)^Realzins\s+10Y\s+TIPS\s*:", x.strip())), None)
    if not line:
        return None
    vm = _re.match(r"(?i)^Realzins\s+10Y\s+TIPS\s*:\s*([+-]?\d+(?:[.,]\d+)?)\s*(?:%?)\s*\|", line)
    dm = _re.search(r"(?i)\bDatenstand\s*=\s*(20\d{2}-\d{2}-\d{2})\b", line)
    sm = _re.search(r"(?i)\bSTATUS\s*=\s*([^|;]+)", line)
    pm = _re.search(r"(?i)\bSOURCE\s*=\s*([^|;]+)", line)
    if not (vm and dm and sm and pm and sm.group(1).strip().upper() == "REAL"):
        return None
    if "stlouisfed.org/fred/series/observations" not in pm.group(1).casefold():
        return None
    try:
        value = float(vm.group(1).replace(",", "."))
        date = _dt.date.fromisoformat(dm.group(1))
    except (ValueError, TypeError, OverflowError):
        return None
    if not _math.isfinite(value):
        return None
    return value, date


def _prior_report_dfii10(report_text: str):
    """Require a clearly cited prior FRED DFII10 value, not a bare prose claim."""
    candidates = []
    for line in str(report_text or "").splitlines():
        if not _re.search(r"(?i)Realzins\s+10Y\s+TIPS\s*:", line):
            continue
        if not _re.search(r"(?i)Quelle\s*:\s*FRED\s+DFII10", line):
            continue
        vm = _re.search(r"(?i)Realzins\s+10Y\s+TIPS\s*:\s*([+-]?\d+(?:[.,]\d+)?)\s*%", line)
        dm = _re.search(r"(?i)Datenstand\s*:\s*(20\d{2}-\d{2}-\d{2})", line)
        if vm and dm:
            try:
                candidates.append((float(vm.group(1).replace(",", ".")), _dt.date.fromisoformat(dm.group(1))))
            except (ValueError, TypeError, OverflowError):
                return None
    unique = {(round(v, 8), d) for v, d in candidates}
    if len(unique) != 1:
        return None
    value, date = next(iter(unique))
    return float(value), date


def reconcile_stale_tips_claims(report_text: str, macro_text: str, previous_report_text: str = "") -> str:
    """Correct only a provable stale carry-forward from the prior FRED value.

    If the prior report's cited DFII10 value is 2.80 and the current macro
    package's REAL DFII10 observation is 2.81, current claims equal to 2.80
    may be advanced to 2.81. Arbitrary mismatches, missing prior provenance,
    ambiguous prior values, or non-REAL sources remain untouched for the gate.
    """
    if not isinstance(report_text, str) or not report_text or not previous_report_text:
        return report_text
    current_source = _real_dfii10(macro_text)
    previous_source = _prior_report_dfii10(previous_report_text)
    if not current_source or not previous_source:
        return report_text
    new_value, new_date = current_source
    old_value, old_date = previous_source
    previous_cutoff_match = _re.search(
        r"(?im)^\s*(?:[-*•]\s*)?(?:Datenstand UTC|Marktregime-Datenstichtag)\s*:\s*(20\d{2}-\d{2}-\d{2})",
        previous_report_text,
    )
    try:
        previous_cutoff = _dt.date.fromisoformat(previous_cutoff_match.group(1)) if previous_cutoff_match else None
    except ValueError:
        previous_cutoff = None
    cutoff_match = _re.search(
        r"(?im)^\s*(?:[-*•]\s*)?(?:Datenstand UTC|Marktregime-Datenstichtag)\s*:\s*(20\d{2}-\d{2}-\d{2})",
        report_text,
    )
    try:
        report_cutoff = _dt.date.fromisoformat(cutoff_match.group(1)) if cutoff_match else None
    except ValueError:
        report_cutoff = None
    if (
        abs(new_value - old_value) <= 0.005 or new_date <= old_date
        or previous_cutoff is None or old_date > previous_cutoff
        or (previous_cutoff - old_date).days > 7
        or report_cutoff is None or new_date > report_cutoff
        or (report_cutoff - new_date).days > 7
    ):
        return report_text

    current_values = [float(m.group("value").replace(",", "."))
                      for m in _TIPS_CLAIM_RE.finditer(_without_predecessor_delta(report_text))]
    if not current_values or not any(abs(v - old_value) <= 0.005 for v in current_values):
        return report_text
    if any(abs(v - old_value) > 0.005 and abs(v - new_value) > 0.005 for v in current_values):
        return report_text

    start = _re.search(r"(?im)^\s*Wichtigste Veränderungen seit dem letzten Bericht\s*:", report_text)
    if start:
        tail = report_text[start.end():]
        boundary = next((m.start() for pattern in (
            r"(?im)^\s*(?:\*\*|__)?Stärkste Belege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:\*\*|__)?Stärkste Gegenbelege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:\*\*|__)?Wichtigste Gegenbelege(?:\*\*|__)?\s*:",
            r"(?im)^\s*(?:#{1,6}\s*)?2\s*[.)·]\s*Thesen-Update\b",
        ) for m in [_re.search(pattern, tail)] if m), None)
        if boundary is None:
            return report_text
        delta_end = start.end() + boundary
        before, delta, after = report_text[:start.start()], report_text[start.start():delta_end], report_text[delta_end:]
    else:
        before, delta, after = report_text, "", ""

    old_s = f"{old_value:.2f}"
    new_s = f"{new_value:.2f}"
    if delta:
        delta = _re.sub(
            r"(?im)^(?P<prefix>[ \t]*(?:\d+[.)][ \t]*)?)\[UNVERÄNDERT\][ \t]*"
            r"Realzins\s+10Y\s+TIPS\s+(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%[^\r\n]*$",
            lambda m: (m.group("prefix") + "[GEÄNDERT] Realzins 10Y TIPS " + new_s
                       + " % (Vorher: " + old_s + " % → Nachher: " + new_s + " %)"
                       if abs(float(m.group("value").replace(",", ".")) - old_value) <= 0.005
                       else m.group(0)),
            delta,
        )

    def advance(fragment: str) -> str:
        """Advance stale current claims and their same-line FRED provenance together."""
        advanced_lines = []
        old_date_s = old_date.isoformat()
        new_date_s = new_date.isoformat()
        for line in fragment.splitlines(keepends=True):
            # Never rewrite explicitly historical statements. A stale current
            # carry-forward is different from a dated historical observation.
            if _re.search(
                r"(?i)\bhistorisch(?:e[nrsm]?)?\b|\b(?:am|zum|per)\s+"
                r"(?:20\d{2}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.20\d{2})",
                line,
            ):
                advanced_lines.append(line)
                continue
            changed = False

            def repl(match):
                nonlocal changed
                try:
                    value = float(match.group("value").replace(",", "."))
                except (ValueError, TypeError, OverflowError):
                    return match.group(0)
                if abs(value - old_value) > 0.005:
                    return match.group(0)
                changed = True
                return (
                    match.group("label") + match.group("annotation")
                    + match.group("connector") + new_s + " %"
                )

            updated_line = _TIPS_CLAIM_RE.sub(repl, line)
            if changed:
                # A value advanced to the current REAL observation must not retain
                # the predecessor observation date in its adjacent FRED citation.
                updated_line = _re.sub(
                    rf"(?i)(Quelle\s*:\s*FRED\s+DFII10\s*,\s*Datenstand\s*:\s*)"
                    rf"{_re.escape(old_date_s)}\b",
                    lambda m: m.group(1) + new_date_s,
                    updated_line,
                )
            advanced_lines.append(updated_line)
        return "".join(advanced_lines)

    return advance(before) + delta + advance(after)


def remove_executive_duplicate_fragments(report_text: str) -> str:
    """Drop malformed one-line copies of the entire macro block in section 1."""
    if not isinstance(report_text, str) or not report_text:
        return report_text
    pattern = (
        r"(?im)^[ \t]*(?:Indizes/Marktbreite|Dollar/Liquidität/Volatilität)\s*:\s*"
        r"Haupthese\s*:.*\bKurzbegründung\s*:.*(?:\r?\n|$)"
    )
    return _re.sub(pattern, "", report_text)


def suppress_market_index_quality_conflicts(report_text: str, macro_text: str):
    """Remove numeric index observations that the macro package explicitly blocks."""
    if not isinstance(report_text, str) or not report_text or not isinstance(macro_text, str):
        return report_text, []
    conflicts = []
    for line in macro_text.splitlines():
        if not _re.search(r"(?i)\bSTATUS\s*=\s*DATA_QUALITY_CONFLICT\b", line):
            continue
        ticker = _re.search(r"(?i)\bSOURCE\s*=\s*(\^[A-Z0-9]+)\b", line)
        label = _re.match(r"^\s*([^:]+):\s*NICHT\s+VERFÜGBAR\b", line, _re.I)
        reason = _re.search(r"(?i)\bREASON\s*=\s*([^|;]+)", line)
        dates = _re.search(r"(?i)\bDATES\s*=\s*([^|;]+)", line)
        if not (ticker and label):
            continue
        t = ticker.group(1).upper()
        if t not in {"^IXIC", "^RUT", "^GSPC", "^GDAXI", "^STOXX50E"}:
            continue
        conflicts.append({
            "ticker": t,
            "label": label.group(1).strip(),
            "reason": reason.group(1).strip() if reason else "DATA_QUALITY_CONFLICT",
            "dates": dates.group(1).strip() if dates else "NICHT VERFÜGBAR",
        })
    if not conflicts:
        return report_text, []

    report_date_match = _re.search(
        r"(?im)^\s*(?:[-*•]\s*)?Marktregime-Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        report_text,
    )
    try:
        report_market_date = _dt.date.fromisoformat(report_date_match.group(1)) if report_date_match else None
    except ValueError:
        report_market_date = None
    if report_market_date is None:
        return report_text, [
            "Index-Datenqualität: DATA_QUALITY_CONFLICT kann ohne Marktregime-Datenstichtag "
            "nicht dem veröffentlichten Snapshot zugeordnet werden."
        ]

    # A conflict on the latest source observation can invalidate an older
    # model-authored summary even when the expected report session is one day
    # later. Compare the conflict date with the date attached to each current
    # claim, not only with the report's calendar cutoff. A separately retrieved
    # same-run snapshot strictly newer than the conflict may supersede that
    # older, date-scoped conflict marker for the current report observation.
    snapshot_match = _re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->",
        report_text,
    )
    snapshot_body = snapshot_match.group(1) if snapshot_match else ""

    def _snapshot_date_after_conflict(ticker, latest_conflict_date):
        row = _re.compile(
            rf"(?im)^\s*-\s*Index\s+[^\r\n]*\(\s*{_re.escape(ticker)}\s*\)"
            rf"[^\r\n]*?letzter Schluss\s*[0-9]+(?:[.,][0-9]+)?"
            rf"[^\r\n]*?Datenstichtag\s*:\s*(20\d{{2}}-\d{{2}}-\d{{2}})"
        )
        matches = list(row.finditer(snapshot_body))
        if len(matches) != 1:
            return False
        try:
            return _dt.date.fromisoformat(matches[0].group(1)) > latest_conflict_date
        except ValueError:
            return False

    applicable_conflicts = []
    for item in conflicts:
        conflict_dates = set()
        for value in _re.findall(r"20\d{2}-\d{2}-\d{2}", item["dates"]):
            try:
                conflict_dates.add(_dt.date.fromisoformat(value))
            except ValueError:
                continue
        if not conflict_dates:
            return report_text, [
                f"{item['label']} ({item['ticker']}): DATA_QUALITY_CONFLICT ohne prüfbaren DATES-Wert."
            ]
        latest_conflict_date = max(conflict_dates)
        if _snapshot_date_after_conflict(item["ticker"], latest_conflict_date):
            continue
        claim_dates = []
        for line in report_text.splitlines():
            if item["ticker"] not in line or _re.search(
                r"(?i)\bVorher\s*:|historisch|Vorjahr|letzter Bericht|damals|zum damaligen",
                line,
            ):
                continue
            if not _re.search(
                r"(?i)(?:\bbei\s+|letzter Schluss\s+|Schlusskurs(?:\s+von)?\s+|"
                r"(?:notiert|steht|liegt)\s+bei\s+)[+-]?[0-9]+(?:[.,][0-9]+)?",
                line,
            ):
                continue
            date_match = _re.search(
                r"(?i)(?:Datenstichtag|Datenstand)\s*[:=]\s*(20\d{2}-\d{2}-\d{2})",
                line,
            )
            if date_match:
                try:
                    claim_dates.append(_dt.date.fromisoformat(date_match.group(1)))
                except ValueError:
                    pass
        # When no field-specific date is present, the report cutoff remains
        # the conservative claim date (preserving the established newer-snapshot
        # behavior for undated, date-matched report rows).
        latest_claim_date = min(claim_dates) if claim_dates else report_market_date
        if latest_claim_date <= latest_conflict_date:
            applicable_conflicts.append(item)
    if not applicable_conflicts:
        return report_text, []

    text = report_text
    findings = []
    for item in applicable_conflicts:
        ticker = item["ticker"]
        label = item["label"]
        status = (f"NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE={ticker} | "
                  f"REASON={item['reason']} | DATES={item['dates']}")
        # Live snapshot row.
        snapshot_pattern = (
            rf"(?im)^[ \t]*-[ \t]*Index\s+[^\r\n]*\(\s*{_re.escape(ticker)}\s*\)"
            rf"[^\r\n]*$"
        )
        text = _re.sub(
            snapshot_pattern,
            (
                f"- Index {label} ({ticker}): letzter Schluss NICHT VERFÜGBAR; "
                f"1M NICHT VERFÜGBAR (Grund=DATA_QUALITY_CONFLICT); "
                f"3M NICHT VERFÜGBAR (Grund=DATA_QUALITY_CONFLICT); "
                f"Datenstichtag: {report_market_date.isoformat()}; "
                f"Quelle: Yahoo Finance ({ticker}); Status: DATA_QUALITY_CONFLICT; "
                f"Grund: {item['reason']}; Konfliktdaten: {item['dates']}."
            ),
            text,
        )

        # Executive index summary: replace only the ticker's semicolon-delimited claim.
        name_alternatives = {
            "^IXIC": r"Nasdaq\s+Composite(?:\s+Index)?",
            "^RUT": r"Russell\s+2000(?:\s+Index)?",
            "^GSPC": r"S&P[-\s]*500(?:\s+Index)?",
            "^GDAXI": r"DAX(?:\s+Index)?",
            "^STOXX50E": r"EuroStoxx\s+50(?:\s+Index)?",
        }
        name_pattern = name_alternatives.get(ticker, _re.escape(label))
        # Split semicolon-delimited index summaries rather than relying on a
        # single broad regex; several blocked indices can occur on one line.
        rebuilt_lines = []
        for original in text.splitlines(keepends=True):
            content = original.rstrip("\r\n")
            ending = original[len(content):]
            parts = content.split(";")
            changed = False
            for part_index, part in enumerate(parts):
                if (
                    ticker in part
                    and _re.search(name_pattern, part, _re.I)
                    and _re.search(r"(?i)\bbei\s+[+-]?\d+(?:[.,]\d+)?", part)
                    and not _re.search(r"(?i)\bVorher\s*:", part)
                ):
                    parts[part_index] = f" {label} ({ticker}): {status}"
                    changed = True
            rebuilt_lines.append((";".join(parts) if changed else content) + ending)
        text = "".join(rebuilt_lines)

        # Numeric absolute-performance row in the relative-strength matrix.
        matrix_pattern = (
            rf"(?im)^[ \t]*-[ \t]*[^\r\n]*\(\s*{_re.escape(ticker)}\s*\)"
            rf"[^\r\n]*(?:\r?\n|$)"
        )
        matrix_heading_match = _re.search(
            r"(?im)^\s*Relative-Stärke-Matrix\b[^\r\n]*(?:\r?\n|$)",
            text,
        )
        matrix_end_match = (
            _re.search(
                r"(?im)^\s*(?:3\s*[.)·]\s*Thesen, Szenarien und Vorschau|"
                r"3\s*[.)·]\s*Thesen-Update)\b",
                text[matrix_heading_match.end():],
            )
            if matrix_heading_match else None
        )
        matrix_end = (
            matrix_heading_match.end() + matrix_end_match.start()
            if matrix_heading_match and matrix_end_match else len(text)
        )
        matrix_text = (
            text[matrix_heading_match.start():matrix_end]
            if matrix_heading_match else ""
        )
        matrix_matches = list(_re.finditer(matrix_pattern, matrix_text))
        gap_row = (
            f"- {label} ({ticker}) 1M NICHT VERFÜGBAR "
            f"(Datenlücke: {item['reason']}; Konfliktdaten: {item['dates']}); "
            f"3M NICHT VERFÜGBAR "
            f"(Datenlücke: {item['reason']}; Konfliktdaten: {item['dates']}); "
            f"Datenstichtag: {report_market_date.isoformat()}; "
            f"Quelle: Yahoo Finance ({ticker}); Status: DATA_QUALITY_CONFLICT; "
            f"Grund: {item['reason']}."
        )
        if matrix_heading_match:
            if matrix_matches:
                first = matrix_matches[0]
                matrix_text = (
                    matrix_text[:first.start()] + gap_row
                    + ("\n" if first.group(0).endswith("\n") else "")
                    + matrix_text[first.end():]
                )
                remaining = list(_re.finditer(matrix_pattern, matrix_text))
                for duplicate in reversed(remaining[1:]):
                    matrix_text = matrix_text[:duplicate.start()] + matrix_text[duplicate.end():]
            else:
                index_heading = _re.search(
                    r"(?im)^\s*Indizes\s*\(absolute Adj-Close-Performance\)\s*:?\s*(?:\r?\n|$)",
                    matrix_text,
                )
                if index_heading:
                    matrix_text = (
                        matrix_text[:index_heading.end()] + gap_row + "\n"
                        + matrix_text[index_heading.end():]
                    )
                else:
                    findings.append(
                        f"{label} ({ticker}): explizite Index-Datenlücke konnte im Matrixblock nicht verankert werden."
                    )
        if matrix_heading_match:
            text = text[:matrix_heading_match.start()] + matrix_text + text[matrix_end:]

        # Delta rows must not publish a numeric Nachher value for a blocked ticker.
        lines = []
        for original in text.splitlines(keepends=True):
            content = original.rstrip("\r\n")
            ending = original[len(content):]
            if ticker in content and _re.search(r"(?i)\bNachher\s*:", content):
                content = _re.sub(
                    r"(?i)(\bNachher\s*:\s*)[+-]?\d+(?:[.,]\d+)?",
                    rf"\1NICHT VERFÜGBAR ({item['reason']}; {item['dates']})",
                    content,
                )
            lines.append(content + ending)
        text = "".join(lines)

        # Fail closed if a known current-format numeric row survived.
        for line in text.splitlines():
            if ticker not in line or "NICHT VERFÜGBAR" in line:
                continue
            if _re.search(r"(?i)\bVorher\s*:", line) and not _re.search(r"(?i)\bNachher\s*:", line):
                continue
            if (
                _re.search(r"(?i)letzter Schluss\s+[0-9]", line)
                or _re.search(r"(?i)\bbei\s+[0-9]+(?:[.,][0-9]+)?", line)
                or _re.search(r"(?i)\b1M\s+[+-]?[0-9]+(?:[.,][0-9]+)?%", line)
            ):
                findings.append(
                    f"{label} ({ticker}) bleibt trotz DATA_QUALITY_CONFLICT numerisch im Bericht enthalten."
                )
                break
    return text, findings


_TICKER_RS_RE = _re.compile(r"(?i)\b(XLB|XLC|XLE|XLF|XLI|XLK|XLP|XLRE|XLU|XLV|XLY)\b")


def _canonical_sector_rs_records(report_text: str) -> dict[str, dict[str, object]]:
    """Read sector RS values only from the public report's canonical matrix."""
    source = str(report_text or "")
    matrix = _re.search(r"(?im)^\s*Relative-Stärke-Matrix\b", source)
    if not matrix:
        return {}
    tail = source[matrix.end():]
    next_section = _re.search(
        r"(?im)^\s*(?:3\s*[.)·]\s*Thesen, Szenarien und Vorschau|"
        r"3\s*[.)·]\s*Thesen-Update)\b",
        tail,
    )
    body = tail[:next_section.start()] if next_section else tail
    shared_date_match = _re.search(
        r"(?im)^\s*Gemeinsamer Datenstichtag\s*:\s*"
        r"(\d{4}-\d{2}-\d{2})",
        body,
    )
    shared_date = shared_date_match.group(1) if shared_date_match else None
    records: dict[str, dict[str, object]] = {}
    for line in body.splitlines():
        ticker_match = _re.search(r"\(([A-Z]{3,4})\)", line)
        if not ticker_match:
            continue
        ticker = ticker_match.group(1).upper()
        if ticker not in {"XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"}:
            continue
        m1 = _re.search(
            r"(?i)\b1M-RS\s+([+-]?\d+(?:[.,]\d+)?|NICHT VERFÜGBAR)",
            line,
        )
        m3 = _re.search(
            r"(?i)\b3M-RS\s+([+-]?\d+(?:[.,]\d+)?|NICHT VERFÜGBAR)",
            line,
        )
        if not (m1 and m3):
            continue
        date_match = _re.search(r"(?i)Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})", line)
        date_value = date_match.group(1) if date_match else shared_date
        source_match = _re.search(r"(?i)Quelle\s*:\s*([^;|)]+)", line)
        source_value = source_match.group(1).strip() if source_match else None
        def numeric(value):
            if value is None or value.upper().startswith("NICHT"):
                return None
            try:
                return float(value.replace(",", "."))
            except (TypeError, ValueError, OverflowError):
                return None
        records[ticker] = {
            "1m": numeric(m1.group(1)),
            "3m": numeric(m3.group(1)),
            "date": date_value,
            "source": source_value,
            "status": "AVAILABLE" if (numeric(m1.group(1)) is not None or numeric(m3.group(1)) is not None) and date_value and source_value else "UNAVAILABLE",
        }
    return records


def synchronize_authoritative_sector_rs_claims(report_text: str) -> str:
    """Bind current sector 1M/3M-RS prose to the canonical matrix value/source/date.

    Historical comparisons are retained. Missing or unprovenanced matrix values
    are never filled from another provider or from an older observation.
    """
    if not isinstance(report_text, str) or not report_text:
        return report_text

    # Separate mixed macro/TIPS and sector-RS evidence lines. Otherwise a
    # downstream line-oriented audit can incorrectly borrow the TIPS date for
    # XLP/XLV merely because both metrics shared one prose line.
    split_lines = []
    sector_tickers = "XLB|XLC|XLE|XLF|XLI|XLK|XLP|XLRE|XLU|XLV|XLY"
    for original in report_text.splitlines(keepends=True):
        content = original.rstrip("\r\n")
        ending = original[len(content):]
        if (
            _re.search(r"(?i)\b(?:DFII10|10Y[- ]TIPS|TIPS)\b", content)
            and _re.search(rf"(?i)\b(?:{sector_tickers})\b", content)
            and _re.search(r"(?i)\b(?:1M|3M)(?:-RS|-Relative-Stärke)\b", content)
            and not _re.search(r'(?i)"(?:evidence|counter_evidence)"\s*:', content)
            and not content.lstrip().startswith("{")
        ):
            first_sector = _re.search(rf"(?i)\b(?:{sector_tickers})\b", content)
            split_at = content.rfind(";", 0, first_sector.start()) if first_sector else -1
            if split_at >= 0:
                head = content[:split_at].rstrip()
                tail = content[split_at + 1:].strip()
                split_lines.append(head + ending)
                split_lines.append("Sektor-RS-Belege: " + tail + ending)
                continue
        split_lines.append(original)
    report_text = "".join(split_lines)

    records = _canonical_sector_rs_records(report_text)
    if not records:
        return report_text
    matrix_start = _re.search(r"(?im)^\s*Relative-Stärke-Matrix\b", report_text)
    matrix_end_match = _re.search(
        r"(?im)^\s*(?:3\s*[.)·]\s*Thesen, Szenarien und Vorschau|"
        r"3\s*[.)·]\s*Thesen-Update)\b",
        report_text[matrix_start.end():],
    ) if matrix_start else None
    matrix_end = (
        matrix_start.end() + matrix_end_match.start()
        if matrix_start and matrix_end_match else
        (len(report_text) if matrix_start else -1)
    )

    def bind_provenance(line: str, pattern, source: str, date_value: str) -> str:
        """Attach provenance to this exact ticker/horizon claim, not another metric."""
        if not source or not date_value:
            return line
        matches = list(pattern.finditer(line))
        for match in reversed(matches):
            tail_start = match.end()
            next_ticker_positions = [
                found.start()
                for ticker in records
                for found in [_re.search(rf"(?i)\b{ticker}\b", line[tail_start:])]
                if found is not None
            ]
            next_ticker = min(next_ticker_positions) + tail_start if next_ticker_positions else None
            close_position = line.find(")", tail_start)
            candidates = [len(line)]
            if next_ticker is not None:
                candidates.append(next_ticker)
            if close_position >= 0:
                candidates.append(close_position)
            tail_end = min(candidates)
            tail = line[tail_start:tail_end]

            source_match = _re.search(
                r"(?i)(Quelle\s*:\s*)([^,;|)]+)",
                tail,
            )
            if source_match:
                tail = (
                    tail[:source_match.start(2)] + source
                    + tail[source_match.end(2):]
                )
            date_match = _re.search(
                r"(?i)(Datenstichtag\s*:\s*)\d{4}-\d{2}-\d{2}",
                tail,
            )
            if date_match:
                tail = (
                    tail[:date_match.start()]
                    + date_match.group(1) + date_value
                    + tail[date_match.end():]
                )

            additions = []
            if not source_match:
                additions.append(f"Quelle: {source}")
            if not date_match:
                additions.append(f"Datenstichtag: {date_value}")
            if additions:
                suffix = ", ".join(additions)
                if tail.strip():
                    tail = tail.rstrip() + ", " + suffix
                elif close_position == tail_end:
                    tail = ", " + suffix
                else:
                    tail = " (" + suffix + ")"
            line = line[:tail_start] + tail + line[tail_end:]
        return line

    output = []
    offset = 0
    for original in report_text.splitlines(keepends=True):
        content = original.rstrip("\r\n")
        ending = original[len(content):]
        line_start = offset
        offset += len(original)
        if matrix_start and line_start >= matrix_start.start() and line_start < matrix_end:
            output.append(original)
            continue
        if _re.search(r"(?i)\bhistorisch(?:e[nrsm]?)?\b|\bVorher\s*:", content):
            output.append(original)
            continue
        changed = content
        for ticker, record in records.items():
            if not _re.search(rf"(?i)\b{ticker}\b", changed):
                continue
            date_value = record.get("date")
            if not date_value:
                continue
            # A numeric value is usable only with a source and an observation date.
            source_value = record.get("source")
            for horizon, key in (("1M", "1m"), ("3M", "3m")):
                value = record[key] if source_value else None
                value_s = f"{float(value):+.2f}" if value is not None else None
                metric = rf"{horizon}(?:-Relative-Stärke|-RS|[- ]Relative[- ]Stärke)"
                patterns = [
                    _re.compile(
                        rf"(?i)(\b{ticker}\b[^.;\r\n]{{0,100}}?"
                        rf"\b{metric}[^.;\r\n]{{0,60}}?(?:bei|:|=)?\s*)"
                        rf"([+-]?\d+(?:[.,]\d+)?)\s*%"
                    ),
                    _re.compile(
                        rf"(?i)([^.;\r\n]{{0,100}}?\b{metric}[^.;\r\n]{{0,100}}?"
                        rf"\b{ticker}\b[^.;\r\n]{{0,60}}?(?:bei|:|=)?\s*)"
                        rf"([+-]?\d+(?:[.,]\d+)?)\s*%"
                    ),
                    _re.compile(
                        rf"(?i)(\b{ticker}\b[^.;\r\n]{{0,45}}?\(\s*)"
                        rf"([+-]?\d+(?:[.,]\d+)?)\s*%(\s*{horizon}-RS\b)"
                    ),
                ]
                for pattern_index, pattern in enumerate(patterns):
                    matches = list(pattern.finditer(changed))
                    if not matches:
                        continue
                    if value_s is None:
                        unavailable = "NICHT VERFÜGBAR (kein gemeinsamer Adj-Close-Stichtag)"
                        def replace_missing(match):
                            if pattern_index == 2:
                                return match.group(1) + unavailable + match.group(3)
                            return match.group(1) + unavailable
                        changed = pattern.sub(replace_missing, changed)
                    else:
                        def replace_value(match):
                            if pattern_index == 2:
                                return match.group(1) + value_s + " %" + match.group(3)
                            return match.group(1) + value_s + " %"
                        changed = pattern.sub(replace_value, changed)
                        changed = bind_provenance(
                            changed, pattern, str(source_value), str(date_value)
                        )
        output.append(changed + ending)
    return "".join(output)


def synchronize_authoritative_tips_claims(report_text: str, macro_text: str) -> tuple[str, list[str]]:
    """Bind current TIPS/DFII10 claims and delta Nachher values to REAL FRED.

    Explicit historical observations and Vorher values remain unchanged. Current
    claims before a Vorher marker are updated independently, including shorthand
    executive prose that omits the series name but refers to the report's single
    authoritative 10Y-TIPS/DFII10 observation.
    """
    if not isinstance(report_text, str) or not report_text:
        return report_text, []
    if not _TIPS_CLAIM_RE.search(report_text):
        return report_text, []
    current = _real_dfii10(macro_text)
    if not current:
        return report_text, ["DFII10-Synchronisierung gesperrt: keine eindeutige REAL-FRED-Beobachtung."]
    new_value, new_date = current
    cutoff_match = _re.search(
        r"(?im)^\s*(?:Marktregime-Datenstichtag|Datenstand UTC)\s*:\s*"
        r"(\d{4}-\d{2}-\d{2})",
        report_text,
    )
    if not cutoff_match:
        return report_text, ["DFII10-Synchronisierung gesperrt: Berichtsdatenstichtag fehlt."]
    try:
        report_cutoff = _dt.date.fromisoformat(cutoff_match.group(1))
    except ValueError:
        return report_text, ["DFII10-Synchronisierung gesperrt: Berichtsdatenstichtag ungültig."]
    if new_date > report_cutoff or (report_cutoff - new_date).days > 7:
        return report_text, ["DFII10-Synchronisierung gesperrt: Beobachtung passt nicht zum Berichtszeitraum."]

    updated = []
    for line in report_text.splitlines(keepends=True):
        if _re.search(r"(?i)\bhistorisch(?:e[nrsm]?)?\b", line):
            updated.append(line)
            continue

        # A delta line has two values with different semantics. Only the
        # current claim and Nachher value move; the predecessor Vorher stays.
        predecessor = _re.search(r"(?i)\bVorher\s*:", line)
        current_part = line[:predecessor.start()] if predecessor else line
        delta_part = line[predecessor.start():] if predecessor else ""
        # The marked ^TNX snapshot is a separate nominal-yield observation.
        # TIPS synchronization must not rewrite its data date merely because
        # the same physical report line also contains a DFII10 claim.
        snapshot_marker = _re.search(
            r"(?i)\s*\|\s*Live-Snapshot\s+\(\^TNX\)\s*:",
            current_part,
        )
        snapshot_suffix = ""
        if snapshot_marker:
            snapshot_suffix = current_part[snapshot_marker.start():]
            current_part = current_part[:snapshot_marker.start()]
        if not _TIPS_CLAIM_RE.search(current_part):
            updated.append(line)
            continue
        if (
            not _re.search(r"(?i)\b(?:TIPS|DFII10)\b", current_part)
            and _re.search(r"(?i)\b(?:2Y|5Y|7Y|20Y|30Y)\b", current_part)
        ):
            updated.append(line)
            continue

        line_changed = False

        def replace_claim(match):
            nonlocal line_changed
            line_changed = True
            return (
                match.group("label") + match.group("annotation")
                + match.group("connector") + match.group("open")
                + f"{new_value:.2f} %" + match.group("close")
            )

        new_line = _TIPS_CLAIM_RE.sub(replace_claim, current_part)
        if line_changed:
            # Update explicit observation metadata, never a sector-RS date.
            new_line = _re.sub(
                r"(?i)(Datenstand\s*[:=]\s*)\d{4}-\d{2}-\d{2}",
                lambda m: m.group(1) + new_date.isoformat(),
                new_line,
            )
            if _re.search(r"(?i)\bDFII10\b", new_line):
                new_line = _re.sub(
                    r"(?i)(Datenstichtag\s*:\s*)\d{4}-\d{2}-\d{2}",
                    lambda m: m.group(1) + new_date.isoformat(),
                    new_line,
                )
                has_tips_date = bool(_re.search(
                    r"(?i)\bDatenstand\s*[:=]\s*" + _re.escape(new_date.isoformat()),
                    new_line,
                ))
                if not has_tips_date:
                    new_line = _re.sub(
                        r"(?i)((?:Quelle\s*:\s*)?FRED\s*:?\s*DFII10)"
                        r"(?:\s*,\s*(?:Datenstand\s*:\s*)?20\d{2}-\d{2}-\d{2})?",
                        lambda m: m.group(1) + ", Datenstand: " + new_date.isoformat(),
                        new_line,
                        count=1,
                    )

            has_fred_source = bool(_re.search(
                r"(?i)(?:Quelle\s*:\s*)?FRED\s*:?\s*DFII10\b",
                new_line,
            ))
            if not has_fred_source:
                provenance = f" (Quelle: FRED DFII10, Datenstand: {new_date.isoformat()})"
                claim_match = _TIPS_CLAIM_RE.search(new_line)
                if claim_match and claim_match.group("close").strip():
                    insert_at = claim_match.end()
                    new_line = new_line[:insert_at] + provenance + new_line[insert_at:]
                else:
                    new_line = _re.sub(
                        rf"({new_value:.2f}\s*%)",
                        rf"\1{provenance}",
                        new_line,
                        count=1,
                    )

            if predecessor:
                delta_part = _re.sub(
                    r"(?i)(Nachher\s*:\s*)[+-]?\d+(?:[.,]\d+)?\s*%",
                    lambda m: m.group(1) + f"{new_value:.2f} %",
                    delta_part,
                    count=1,
                )
        updated.append(new_line + snapshot_suffix + delta_part)
    return "".join(updated), []


def deduplicate_finality_findings(findings) -> list[str]:
    """Group repeated root causes while preserving every original finding string."""
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for raw in findings or []:
        original = str(raw).strip()
        if not original:
            continue
        normalized = _re.sub(
            r"(?i)^(?:finales?\s+report-gate|finales?\s+fünfteil-gate|"
            r"finaler?\s+fünf[- ]abschnitt[- ]vertrag|"
            r"letzte\s+gespeicherte\s+vertragsprüfung|"
            r"finale\s+tips-provenienz|market-first|berichtskonsistenz|"
            r"finale\s+berichtskonsistenz|live[- ]markt[- ]konsistenz|read-back[^:]*|vorbericht-gate)\s*:\s*",
            "",
            original,
        )
        if _re.search(r"(?i)DFII10|TIPS", normalized):
            code = "TIPS_DFII10"
        elif _re.search(r"(?i)DXY|DX-Y\.NYB|DX=F", normalized):
            code = "DXY_CONFLICT"
        elif _re.search(r"(?i)M-04", normalized):
            code = "M04_INDEX_MATRIX"
        elif _re.search(r"(?i)M-11-SEKTOR-RS|Sektor-RS|Relative-Stärke", normalized):
            code = "SECTOR_RS"
        elif _re.search(r"(?i)S&P[-\s]*500|\^GSPC", normalized):
            code = "SP500_SNAPSHOT"
        elif _re.search(r"(?i)Marktbreite|SMA50", normalized):
            code = "MARKET_BREADTH"
        else:
            code_match = _re.search(r"(?i)\b(M-\d{2}(?:-[A-Z]+)?|[A-Z][A-Z0-9_]+(?:_[A-Z0-9]+)*)\b", normalized)
            code = code_match.group(1).upper() if code_match else _re.sub(r"[^a-z0-9]+", "_", normalized.casefold()).strip("_")[:48]
        entity_match = _re.search(
            r"(?i)(\^GSPC|\^IXIC|\^RUT|DX-Y\.NYB|DFII10|XLB|XLC|XLE|XLF|XLI|XLK|XLP|XLRE|XLU|XLV|XLY|S&P[-\s]*500|DXY|MARKTBREITE)",
            normalized,
        )
        entity = _re.sub(r"\s+", "", entity_match.group(1).upper()) if entity_match else "GLOBAL"
        if entity.startswith("S&P"):
            entity = "S&P500"
        date_match = _re.search(
            r"\b(?P<iso>20\d{2}-\d{2}-\d{2})\b|"
            r"\b(?P<local>\d{2}\.\d{2}\.20\d{2})\b",
            normalized,
        )
        if date_match and date_match.group("iso"):
            date_key = date_match.group("iso")
        elif date_match and date_match.group("local"):
            try:
                date_key = _dt.datetime.strptime(date_match.group("local"), "%d.%m.%Y").date().isoformat()
            except ValueError:
                date_key = date_match.group("local")
        else:
            date_key = "UNDATED"
        key = (code, entity, date_key)
        grouped.setdefault(key, [])
        # Keep duplicate strings too: each validator path is a distinct
        # occurrence even when the rendered message is byte-identical.
        grouped[key].append(original)
    result = []
    for (code, entity, date_key), occurrences in sorted(grouped.items()):
        root = occurrences[0]
        if len(occurrences) > 1:
            root += (
                f" | ROOT={code}/{entity}/{date_key} | "
                f"Fundstellen ({len(occurrences)}): "
                + " || ".join(occurrences)
            )
        result.append(root)
    return result


def normalize_market_breadth_stichtag_claims(report_text: str) -> str:
    """Repair only malformed XNYS current/reference date labels."""
    if not isinstance(report_text, str) or not report_text:
        return report_text
    report_text = _re.sub(
        r"(?i)\b00\s*\(XNYS\)-Stichtag\s*=?\s*",
        "XNYS-Stichtag ",
        report_text,
    )
    report_text = _re.sub(
        r"(?i)\b00\s*\(XNYS\)-Referenzstichtag\s*=?\s*",
        "XNYS-Referenzstichtag ",
        report_text,
    )
    return report_text


def build_dxy_validator_input_audit(text: str) -> dict[str, object]:
    """Return a reproducible audit of the exact string passed to the report gate."""
    raw = str(text or "").encode("utf-8")
    observations = []
    current_section = "Vorspann"
    for line_number, line in enumerate(str(text or "").splitlines(), 1):
        heading = _re.match(
            r"^\s*(?:#{1,6}\s*)?(?P<number>[1-5])[.)·]\s+(?P<title>.+?)\s*$",
            line,
        )
        if heading:
            current_section = f"{heading.group('number')}. {heading.group('title')}"
        for match in _re.finditer(
            r"(?i)(?:US-Dollar-Index\s+)?DXY(?:\s*\((?:DX-Y\.NYB|DX=F)\))?"
            r"\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)"
            r"(?:\s+(?:bei|auf))?|verzeichnet(?:e)?\s+(?:einen\s+)?Schlusskurs\s+von|"
            r"[:=]|\bbei\b)\s*([+-]?\d+(?:[.,]\d+)?)",
            line,
        ):
            date_match = _re.search(
                r"(?i)(?:Datenstichtag|Datenstand)\s*:\s*(\d{4}-\d{2}-\d{2})",
                line,
            )
            source_match = _re.search(r"(?i)\bQuelle\s*:\s*([^;|)]+)", line)
            ticker_match = _re.search(r"(?i)\b(DX-Y\.NYB|DX=F)\b", line)
            observations.append({
                "section": current_section,
                "line": line_number,
                "value": match.group(1),
                "date": date_match.group(1) if date_match else None,
                "source": source_match.group(1).strip() if source_match else None,
                "instrument": ticker_match.group(1).upper() if ticker_match else None,
                "text": line,
            })
    return {
        "encoding": "utf-8",
        "byte_length": len(raw),
        "sha256": __import__("hashlib").sha256(raw).hexdigest(),
        "dxy_observations": observations,
    }
