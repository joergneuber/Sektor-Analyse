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
    r"(?i)(?P<label>(?:Realzins(?:en)?\s*(?:\(\s*)?10Y\s*TIPS(?:\s*\))?|"
    r"10Y\s*TIPS(?:\s*(?:Realzins|Realrendite|real\s+yield))?|"
    r"TIPS[- ]Realrendite\s*10Y|Realzins))"
    r"(?:\s*\(\s*FRED\s*:\s*DFII10\s*\))?"
    r"(?P<connector>\s*(?:bei|von|:|=)\s*)"
    r"(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%"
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
                return match.group("label") + match.group("connector") + new_s + " %"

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
            rf"[^\r\n]*?:\s*letzter Schluss[^\r\n]*$"
        )
        text = _re.sub(snapshot_pattern, f"- Index {label} ({ticker}): {status}", text)

        # Executive index summary: replace only the ticker's semicolon-delimited claim.
        name_alternatives = {
            "^IXIC": r"Nasdaq\s+Composite(?:\s+Index)?",
            "^RUT": r"Russell\s+2000(?:\s+Index)?",
            "^GSPC": r"S&P\s*500(?:\s+Index)?",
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
            rf"[^\r\n]*\b1M\s+[+-]?\d+(?:[.,]\d+)?%[^\r\n]*(?:\r?\n|$)"
        )
        text = _re.sub(matrix_pattern, "", text)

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
