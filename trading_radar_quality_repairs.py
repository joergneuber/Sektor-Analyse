"""Deterministic, source-bound repairs for Trading Radar report quality defects.

No market value is inferred. TIPS carry-forward correction requires a matching
prior-report FRED observation and a newer REAL DFII10 macro observation.
Index values are suppressed whenever the current macro package marks the ticker
as DATA_QUALITY_CONFLICT.
"""
from __future__ import annotations

import datetime as _dt
import hashlib as _hashlib
import json as _json
import math as _math
import re as _re

_TIPS_CLAIM_RE = _re.compile(
    r"(?i)(?P<label>(?:Realzins(?:en)?|"
    r"10Y[- ]TIPS[- ]Realzins|10Y\s*TIPS(?:\s*(?:Realzins|Realrendite|real\s+yield))?|"
    r"TIPS[- ]Realrendite\s*10Y))"
    # Provider/entity enrichment can add one nested parenthetical such as
    # "FRED (DFII10)" inside the series label. Accept that bounded structure,
    # including the historically emitted missing outer close before "bei".
    r"(?P<annotation>\s*\((?:[^()]|\([^()]*\))*(?:FRED\s*:?\s*DFII10|10Y\s*TIPS)(?:[^()]|\([^()]*\))*?\)?)?"
    r"(?P<connector>\s*(?:(?:liegt|steht|notiert|beträgt|betraegt)\s+)?(?:bei|von|:|=)\s*|"
    r"\s*verzeichn(?:et|en|ete|eten)\s+(?:einen\s+)?(?:Wert|Realzins|Realrendite)\s+(?:von|bei)\s*|\s*)"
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
    if not (
        vm and dm and sm and pm
        and sm.group(1).strip().upper() in {"REAL", "REAL_CACHED"}
    ):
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
                    match.group("label") + (match.group("annotation") or "")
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
    run_date_match = _re.search(
        r"(?im)^\s*(?:[-*•]\s*)?Datenstand\s+UTC\s*:\s*(20\d{2}-\d{2}-\d{2})",
        report_text,
    )
    try:
        report_market_date = _dt.date.fromisoformat(report_date_match.group(1)) if report_date_match else None
        report_run_date = _dt.date.fromisoformat(run_date_match.group(1)) if run_date_match else None
    except ValueError:
        report_market_date = report_run_date = None
    if report_market_date is None:
        return report_text, [
            "Index-Datenqualität: DATA_QUALITY_CONFLICT kann ohne Marktregime-Datenstichtag "
            "nicht dem veröffentlichten Snapshot zugeordnet werden."
        ]

    # Legacy report fixtures may omit Datenstand UTC; retain their strict
    # market-cutoff behavior. Production reports bound snapshots by run date.
    if report_run_date is None:
        report_run_date = report_market_date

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

    # Historical entries explicitly removed from the current delta list are
    # predecessor values, not current claims. Keep them visible for auditability,
    # but exclude them from the current-snapshot conflict scan.
    historical_delta_removed_line_indexes = set()
    report_lines_for_delta = report_text.splitlines()
    delta_start = next(
        (i for i, line in enumerate(report_lines_for_delta)
         if _re.search(r"(?i)^\s*<!--\s*TRADING_RADAR_HISTORICAL_DELTA_START\s*-->\s*$", line)),
        None,
    )
    delta_end = next(
        (i for i, line in enumerate(report_lines_for_delta)
         if _re.search(r"(?i)^\s*<!--\s*TRADING_RADAR_HISTORICAL_DELTA_END\s*-->\s*$", line)),
        None,
    )
    if delta_start is not None and delta_end is not None and delta_end > delta_start:
        removed_heading = next(
            (i for i in range(delta_start + 1, delta_end)
             if _re.search(r"(?i)^\s*ENTFALLEN AUS (?:DER )?DELTA-LISTE\s*:", report_lines_for_delta[i])),
            None,
        )
        if removed_heading is not None:
            removed_end = next(
                (i for i in range(removed_heading + 1, delta_end)
                 if _re.search(
                     r"(?i)^\s*(?:Stärkste Belege|Wichtigste Gegenbelege|"
                     r"Datenlücken und Revisionen)\s*:",
                     report_lines_for_delta[i],
                 )),
                delta_end,
            )
            historical_delta_removed_line_indexes.update(
                range(removed_heading + 1, removed_end)
            )

    def _snapshot_has_explicit_conflict_gap(ticker, reason, *, require_no_numeric_claims=True):
        """Accept only an explicit, dated, non-numeric same-run conflict gap.

        The optional structural-only check is used before the delta repair below;
        the normal check still requires that no current numeric claim survives.
        """
        if str(reason).strip().upper() != "YF_SOURCE_CLOSE_CONFLICT":
            return False
        rows = [
            line for line in snapshot_body.splitlines()
            if _re.search(
                rf"(?i)^\s*-\s*Index\s+[^\r\n]*\(\s*{_re.escape(ticker)}\s*\)",
                line,
            )
        ]
        if len(rows) != 1:
            return False
        row = rows[0]
        if not (
            _re.search(r"(?i):\s*(?:letzter Schluss\s*)?NICHT VERFÜGBAR", row)
            and _re.search(r"(?i)Status\s*:\s*SOURCE_CONFLICT\b", row)
            and _re.search(r"(?i)Grund\s*:\s*SOURCE_CONFLICT\b", row)
            and _re.search(r"(?i)YF_SOURCE_CLOSE_CONFLICT", row)
            and _re.search(
                rf"(?i)Quelle\s*:\s*Yahoo Finance\s*\(\s*{_re.escape(ticker)}\s*\)",
                row,
            )
        ):
            return False
        row_date = _re.search(r"(?i)Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})", row)
        try:
            snapshot_date = _dt.date.fromisoformat(row_date.group(1)) if row_date else None
        except ValueError:
            snapshot_date = None
        if snapshot_date is None or snapshot_date > report_run_date:
            return False
        if not require_no_numeric_claims:
            return True
        # Do not let an explicit gap coexist with a current numeric close/return
        # in another public section. Historical and predecessor claims are exempt.
        for line_index, line in enumerate(report_text.splitlines()):
            if line_index in historical_delta_removed_line_indexes:
                continue
            if ticker not in line or _re.search(
                r"(?i)\bVorher\s*:|historisch|Vorjahr|letzter Bericht|damals|zum damaligen",
                line,
            ):
                continue
            anchor = _re.search(_re.escape(ticker), line)
            claim = line[anchor.start():] if anchor else line
            next_instrument = _re.search(
                r"(?i);\s*(?:Index\s+(?:Nasdaq|Russell|DAX|EuroStoxx)|"
                r"Volatilität\s+VIX|Dollar-Proxy|\bDXY\b|DX-Y\.NYB|"
                r"US-10J-Rendite|SMA50-Sektorbreite|Marktbreite)",
                claim,
            )
            if next_instrument:
                claim = claim[:next_instrument.start()]
            if _re.search(
                r"(?i)(?:letzter Schluss\s+[0-9]|Schlusskurs(?:\s+von)?\s+[0-9]|"
                r"\bbei\s+[0-9]+(?:[.,][0-9]+)?\s*(?:Punkte|%)|"
                r"\b(?:1M|3M)(?:[- ]Performance)?\s*[:=]?\s*[+-]?[0-9]+(?:[.,][0-9]+)?\s*%)",
                claim,
            ):
                return False
        return True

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

    # If the current snapshot explicitly records a Yahoo source conflict, the
    # predecessor delta must not retain a numeric Nachher value. Preserve the
    # historical Vorher value, but replace both the current headline close and
    # Nachher with an explicit unavailable marker. This is a data-gap statement,
    # not a fallback or estimate.
    text = report_text
    for item in conflicts:
        conflict_dates = set(_re.findall(r"20\d{2}-\d{2}-\d{2}", item["dates"]))
        if conflict_dates or not _snapshot_has_explicit_conflict_gap(
            item["ticker"], item["reason"], require_no_numeric_claims=False
        ):
            continue
        delta_start = _re.search(
            r"(?im)^[ \t]*(?:\*\*|__)?Wichtigste Veränderungen seit dem letzten Bericht"
            r"(?:\*\*|__)?\s*:", text,
        )
        if not delta_start:
            continue
        delta_tail = text[delta_start.end():]
        delta_end = _re.search(
            r"(?im)^[ \t]*(?:\*\*|__)?Stärkste Belege(?:\*\*|__)?\s*:",
            delta_tail,
        )
        if not delta_end:
            continue
        block_end = delta_start.end() + delta_end.start()
        delta_block = text[delta_start.end():block_end]
        rewritten = []
        changed = False
        delta_block_start_line = report_text.count("\n", 0, delta_start.end())
        for offset, original in enumerate(delta_block.splitlines(keepends=True)):
            if delta_block_start_line + offset in historical_delta_removed_line_indexes:
                rewritten.append(original)
                continue
            content = original.rstrip("\r\n")
            ending = original[len(content):]
            if item["ticker"] in content:
                current_close, count_close = _re.subn(
                    r"(?i)(Schlusskurs(?:\s+von)?\s*)[+-]?\d+(?:[.,]\d+)?",
                    r"\1NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT)",
                    content,
                    count=1,
                )
                current_after, count_after = _re.subn(
                    r"(?i)(Nachher\s*:\s*)[+-]?\d+(?:[.,]\d+)?",
                    r"\1NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT)",
                    current_close,
                    count=1,
                )
                if count_close or count_after:
                    content = current_after
                    changed = True
            rewritten.append(content + ending)
        if changed:
            text = text[:delta_start.end()] + "".join(rewritten) + text[block_end:]
    report_text = text

    applicable_conflicts = []
    explicit_snapshot_gap_tickers = set()
    for item in conflicts:
        conflict_dates = set()
        for value in _re.findall(r"20\d{2}-\d{2}-\d{2}", item["dates"]):
            try:
                conflict_dates.add(_dt.date.fromisoformat(value))
            except ValueError:
                continue
        if not conflict_dates:
            # The conflict's source-observation dates may legitimately be
            # unknown when Yahoo returned mutually inconsistent histories. Do
            # not invent those dates. A same-run, dated SOURCE_CONFLICT snapshot
            # with no numeric claim is itself sufficient proof of the gap.
            if _snapshot_has_explicit_conflict_gap(item["ticker"], item["reason"]):
                continue
            return report_text, [
                f"{item['label']} ({item['ticker']}): DATA_QUALITY_CONFLICT ohne prüfbaren DATES-Wert und ohne bestätigte Snapshot-Gap-Repräsentation."
            ]
        latest_conflict_date = max(conflict_dates)
        if _snapshot_date_after_conflict(item["ticker"], latest_conflict_date):
            continue
        # A same-run dated conflict gap is not a newer numeric observation.
        # Keep the conflict active even when the report cutoff is later than
        # the source-conflict dates; only a dated numeric snapshot can supersede it.
        if _snapshot_has_explicit_conflict_gap(
            item["ticker"], item["reason"], require_no_numeric_claims=False
        ):
            applicable_conflicts.append(item)
            explicit_snapshot_gap_tickers.add(item["ticker"])
            continue
        claim_dates = []
        for line_index, line in enumerate(report_text.splitlines()):
            if line_index in historical_delta_removed_line_indexes:
                continue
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
        # Keep an already verified same-run SOURCE_CONFLICT gap byte-for-byte:
        # the public five-part contract requires this exact snapshot schema.
        # Only synthesize a replacement row when no such explicit gap exists.
        if ticker not in explicit_snapshot_gap_tickers:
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
            "Grund: SOURCE_CONFLICT."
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
        for line_index, original in enumerate(text.splitlines(keepends=True)):
            if line_index in historical_delta_removed_line_indexes:
                lines.append(original)
                continue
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
        for line_index, line in enumerate(text.splitlines()):
            if line_index in historical_delta_removed_line_indexes:
                continue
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
            and not _re.match(r"(?i)^\s*(?:[-*•]\s*)?(?:Belege|Gegenbelege)\s*:", content)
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


def reconcile_sector_rs_evidence_polarity(report_text: str) -> str:
    """Move positive XLE RS out of counter-evidence when the thesis says energy supports it.

    This is deliberately narrow and source-bound: the canonical matrix must
    contain one dated, sourced positive XLE 3M-RS value, the active thesis must
    explicitly describe robust energy as supporting its thesis, and the same
    XLE 3M-RS observation must currently be mislabeled as counter-evidence.
    Ambiguous or negative observations are left unchanged.
    """
    if not isinstance(report_text, str) or not report_text:
        return report_text
    matrix = _re.search(
        r"(?ims)^\s*Relative-Stärke-Matrix[^\r\n]*\r?\n(.*?)"
        r"(?=^\s*3[.)]\s*Thesen, Szenarien und Vorschau\b)",
        report_text,
    )
    if not matrix:
        return report_text
    xle_rows = [
        line for line in matrix.group(1).splitlines()
        if _re.search(r"(?i)\bXLE\b", line)
        and _re.search(r"(?i)3M(?:-RS|[- ]Relative[- ]Stärke)", line)
    ]
    if len(xle_rows) != 1:
        return report_text
    records = _canonical_sector_rs_records(report_text)
    xle = records.get("XLE")
    if not isinstance(xle, dict) or xle.get("3m") is None or float(xle["3m"]) <= 0:
        return report_text
    if not xle.get("date") or not xle.get("source"):
        return report_text

    fence = _re.search(
        r"(?is)(?P<open>```TRADING_RADAR_THESEN_JSON\s*\r?\n)"
        r"(?P<payload>.*?)"
        r"(?P<close>\r?\n```)",
        report_text,
    )
    if not fence:
        return report_text
    try:
        payload = _json.loads(fence.group("payload"))
    except (TypeError, ValueError):
        return report_text
    theses = payload.get("theses") if isinstance(payload, dict) else None
    if not isinstance(theses, list):
        return report_text

    changed_claims = []
    for thesis in theses:
        if not isinstance(thesis, dict):
            continue
        status = str(thesis.get("status") or "").strip().casefold()
        if status not in {"bestätigt", "bestaetigt", "aktiv", "active", "confirmed"}:
            continue
        if thesis.get("replaced_by"):
            continue
        thesis_text = str(thesis.get("thesis") or "").casefold()
        # Do not infer the thesis direction from the ticker alone. Require an
        # explicit energy-positive thesis statement in the model's own text.
        energy_supports_thesis = (
            "energie" in thesis_text
            and _re.search(r"stütz|stuetz|robust|infrastruktur|attraktiv", thesis_text)
        )
        if not energy_supports_thesis:
            continue
        counter = thesis.get("counter_evidence")
        evidence = thesis.get("evidence")
        if isinstance(counter, str):
            counter = [counter]
        if isinstance(evidence, str):
            evidence = [evidence]
        if not isinstance(counter, list) or not isinstance(evidence, list):
            continue
        moved = []
        retained = []
        for item in counter:
            claim = str(item) if isinstance(item, str) else ""
            if (
                _re.search(r"(?i)\bXLE\b", claim)
                and _re.search(r"(?i)3M(?:-Relative-Stärke|-RS|[- ]Relative[- ]Stärke)", claim)
            ):
                value_match = _re.search(
                    r"(?i)3M(?:-Relative-Stärke|-RS|[- ]Relative[- ]Stärke)[^+\-0-9]{0,40}"
                    r"(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%",
                    claim,
                )
                if value_match and float(value_match.group("value").replace(",", ".")) > 0:
                    clean_claim = _re.sub(
                        r"(?i);?\s*Sektor-RS-Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}",
                        "", claim,
                    ).strip(" ;")
                    moved.append(clean_claim)
                    continue
            retained.append(item)
        if moved:
            thesis["counter_evidence"] = retained
            for claim in moved:
                if claim not in evidence:
                    evidence.append(claim)
                changed_claims.append(claim)
            thesis["evidence"] = evidence

    if not changed_claims:
        return report_text

    serialized = _json.dumps(payload, ensure_ascii=False, indent=2)
    result = report_text[:fence.start("payload")] + serialized + report_text[fence.end("payload"):]

    # Keep the executive summary's top-level evidence polarity aligned with the
    # canonical thesis JSON. Remove only the exact positive XLE RS counterclaim.
    xle_exec = _re.compile(
        r"(?i)\s*(?:sowie\s+)?positive\s+3M-Relative-Stärke\s+"
        r"im\s+Energie-ETF\s*\(XLE\)\s+bei\s*"
        r"[+-]?\d+(?:[.,]\d+)?\s*%\s*\([^)]*\)"
    )
    lines = result.splitlines(keepends=True)
    evidence_claim = changed_claims[0]
    for index, original in enumerate(lines):
        ending = "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else ""
        line = original[:-len(ending)] if ending else original
        if _re.match(r"(?i)^\s*Wichtigste Gegenbelege\s*:", line):
            cleaned = xle_exec.sub("", line)
            cleaned = _re.sub(
                r"(?i);?\s*Sektor-RS-Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}",
                "", cleaned,
            )
            lines[index] = cleaned.rstrip(" ;,. ") + ("." if line.rstrip().endswith(".") else "") + ending
        elif _re.match(r"(?i)^\s*Stärkste Belege\s*:", line) and not _re.search(r"(?i)\bXLE\b", line):
            suffix = evidence_claim.rstrip(".")
            base = line.rstrip().rstrip(".")
            lines[index] = base + ("; " if base else "") + suffix + "." + ending
    return "".join(lines)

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

    def update_dfii10_provenance(line: str):
        """Collapse only the current claim's DFII10 provenance to one FRED citation."""
        claims = list(_TIPS_CLAIM_RE.finditer(line))
        if not claims:
            return line, False
        changed = False
        for claim in reversed(claims):
            annotation_text = claim.group("annotation") or ""
            canonical_label_annotation = ""
            if _re.search(r"(?i)10Y\s*TIPS", annotation_text):
                series = (
                    "10Y TIPS Realrendite"
                    if _re.search(r"(?i)Realrendite", annotation_text)
                    else "10Y TIPS"
                )
                canonical_label_annotation = f" ({series}, Serie: FRED: DFII10)"
            replacement = (
                claim.group("label") + canonical_label_annotation
                + claim.group("connector") + claim.group("open")
                + claim.group("value") + " %" + claim.group("close").strip()
            )
            suffix = line[claim.end():]
            citation_style = "Quelle: FRED DFII10"

            # Only inspect the first parenthetical group immediately after the
            # claim. A later FRED reference may belong to another metric.
            leading = len(suffix) - len(suffix.lstrip())
            rest = suffix[leading:]
            if rest.startswith("("):
                depth = 0
                group_end = None
                for cursor, char in enumerate(rest):
                    if char == "(":
                        depth += 1
                    elif char == ")":
                        depth -= 1
                        if depth == 0:
                            group_end = cursor + 1
                            break
                if group_end is not None:
                    group = rest[:group_end]
                    if (
                        _re.search(r"(?i)FRED", group)
                        and _re.search(r"(?i)DFII10", group)
                    ):
                        if (
                            _re.search(r"(?i)FRED\s*:\s*DFII10", group)
                            and not _re.search(r"(?i)Quelle\s*:", group)
                        ):
                            citation_style = "FRED: DFII10"
                        rest = rest[group_end:]
                        # Remove a duplicated unparenthesized FRED chain only
                        # when it immediately follows the just-removed citation.
                        duplicate, duplicate_end = _re.subn(
                            r"^\s*,\s*Quelle\s*:\s*FRED\b.*?(?=,\s*(?:DXY|VIX|Nasdaq|Russell|S&P\s*500|US[- ]?10Y)\b|$)",
                            "",
                            rest,
                            count=1,
                            flags=_re.IGNORECASE,
                        )
                        if duplicate_end:
                            rest = duplicate
                        suffix = suffix[:leading] + rest
                    else:
                        suffix = suffix
            else:
                # A standalone, unparenthesized citation may also immediately
                # follow the claim. Do not consume any later market indicator.
                duplicate, duplicate_end = _re.subn(
                    r"^\s*,\s*Quelle\s*:\s*FRED\b.*?(?=,\s*(?:DXY|VIX|Nasdaq|Russell|S&P\s*500|US[- ]?10Y)\b|$)",
                    "",
                    suffix,
                    count=1,
                    flags=_re.IGNORECASE,
                )
                if duplicate_end:
                    suffix = duplicate
            citation = f" ({citation_style}, Datenstand: {new_date.isoformat()})"
            new_line = line[:claim.start()] + replacement + citation + suffix
            changed = changed or new_line != line
            line = new_line
        return line, changed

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
                match.group("label") + (match.group("annotation") or "")
                + match.group("connector") + match.group("open")
                + f"{new_value:.2f} %" + match.group("close")
            )

        new_line = _TIPS_CLAIM_RE.sub(replace_claim, current_part)
        if line_changed:
            new_line, _has_fred_source = update_dfii10_provenance(new_line)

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
    """Audit only instrument-bound DXY observations in the supplied report bytes.

    Section state is changed only by the five canonical public headings. Numbered
    delta rows and numbered bullets are content, never section headings. A bare
    ``DXY`` label is not enough: the same physical line must bind it to DX-Y.NYB.
    Source/date metadata is selected by proximity to the individual observation,
    never by taking the first unrelated Yahoo annotation on the line.
    """
    raw_text = str(text or "")
    raw = raw_text.encode("utf-8")
    observations = []
    current_section = "Vorspann"
    section_heading = _re.compile(
        r"^\s*(?:#{1,6}\s*)?(?P<number>[1-5])[.)·]\s+"
        r"(?P<title>Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
        r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|"
        r"Portfolio-Auswirkung)\s*$",
        _re.IGNORECASE,
    )
    dxy_value = _re.compile(
        r"(?i)(?:US-Dollar-Index\s*)?DXY(?:\s*\(\s*DX-Y\.NYB\s*\))?"
        r"\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)"
        r"(?:\s+(?:bei|auf))?|verzeichnet(?:e)?\s+(?:einen\s+)?Schlusskurs\s+von|"
        r"bei|[:=])?\s*(?P<value>[+-]?\d+(?:[.,]\d+)?)"
    )
    source_pattern = _re.compile(
        r"(?i)Quelle\s*:\s*Yahoo Finance(?:\s*\(\s*DX-Y\.NYB\s*\))?"
    )
    date_pattern = _re.compile(
        r"(?i)(?:Datenstichtag|Datenstand)\s*:\s*(\d{4}-\d{2}-\d{2})"
    )
    for line_number, line in enumerate(raw_text.splitlines(), 1):
        heading = section_heading.match(line)
        if heading:
            current_section = f"{heading.group('number')}. {heading.group('title')}"
            continue
        # No cross-line source binding: an observation must carry its own
        # instrument identity on the same line.
        if not _re.search(r"(?i)\bDX-Y\.NYB\b", line):
            continue
        source_matches = list(source_pattern.finditer(line))
        date_matches = list(date_pattern.finditer(line))
        for match in dxy_value.finditer(line):
            def nearest(matches, anchor):
                return min(matches, key=lambda item: abs(item.start() - anchor)) if matches else None
            label_has_instrument = bool(_re.search(
                r"(?i)DXY\s*\(\s*DX-Y\.NYB\s*\)",
                line[max(0, match.start() - 24):match.end()],
            ))
            bound_sources = [
                item for item in source_matches
                if _re.search(r"(?i)DX-Y\.NYB", item.group(0))
            ]
            source_match = nearest(
                source_matches if label_has_instrument else bound_sources,
                match.end(),
            )
            source_has_instrument = bool(
                source_match and _re.search(r"(?i)DX-Y\.NYB", source_match.group(0))
            )
            # A physical line may contain unrelated dated indicators (e.g. M2)
            # before a trailing instrument-specific DXY source annotation.
            # When the source is explicitly bound to DX-Y.NYB, its adjacent
            # date is the DXY date; proximity to the numeric value is unsafe.
            date_anchor = source_match.end() if source_has_instrument else match.end()
            date_match = nearest(date_matches, date_anchor)
            if not (label_has_instrument or source_has_instrument):
                continue
            observations.append({
                "section": current_section,
                "line": line_number,
                "value": match.group("value"),
                "date": date_match.group(1) if date_match else None,
                "source": (
                    "Yahoo Finance (DX-Y.NYB)" if source_has_instrument
                    else "Yahoo Finance" if source_match else None
                ),
                "instrument": "DX-Y.NYB",
                "text": line,
            })
    audit = {
        "encoding": "utf-8",
        "byte_length": len(raw),
        "sha256": _hashlib.sha256(raw).hexdigest(),
        "dxy_observations": observations,
    }
    # Bind the report-text audit to the same run-scoped canonical market record
    # consumed by the snapshot. This is an audit cross-check, not a second fetch.
    try:
        from trading_radar_data_registry import get_registry
        registry = get_registry()
        if registry is not None:
            snapshot = registry.get("trading_radar:canonical_market_snapshot")
            market_frame = registry.get_frame("market_cache:dataframe:yf:DX-Y.NYB")
            binding = {
                "status": "UNAVAILABLE",
                "registry_record_id": snapshot.get("record_id") if snapshot else None,
                "snapshot_sha256": (
                    (snapshot.get("metadata") or {}).get("snapshot_sha256")
                    if snapshot else None
                ),
                "observation_date": None,
                "value": None,
                "source": None,
                "matched_report_observations": 0,
                "report_observation_count": len(observations),
            }
            if snapshot and market_frame is not None and "Close" in market_frame.columns:
                risk_date = (snapshot.get("metadata") or {}).get("risk_session")
                if risk_date:
                    import pandas as pd
                    index = pd.to_datetime(market_frame.index, errors="coerce")
                    if getattr(index, "tz", None) is not None:
                        index = index.tz_localize(None)
                    mask = index.date == pd.Timestamp(risk_date).date()
                    values = pd.to_numeric(market_frame.loc[mask, "Close"], errors="coerce").dropna()
                    if len(values) == 1:
                        canonical_value = float(values.iloc[0])
                        matched = 0
                        for observation in observations:
                            try:
                                report_value = float(str(observation["value"]).replace(",", "."))
                            except (TypeError, ValueError):
                                continue
                            if (
                                observation.get("date") == risk_date
                                and round(report_value, 2) == round(canonical_value, 2)
                            ):
                                matched += 1
                        binding.update({
                            "status": (
                                "PASS" if observations and matched == len(observations)
                                else "MISMATCH"
                            ),
                            "observation_date": risk_date,
                            "value": canonical_value,
                            "source": "Yahoo Finance (DX-Y.NYB)",
                            "matched_report_observations": matched,
                        })
            audit["canonical_registry_binding"] = binding
    except Exception as exc:
        audit["canonical_registry_binding"] = {
            "status": "REGISTRY_ERROR",
            "error_type": type(exc).__name__,
        }
    return audit


def _real_macro_observation(macro_text: str, label: str, *, series_id: str):
    """Parse one exact REAL FRED row; reject missing/ambiguous metadata."""
    rows = [
        line.strip() for line in str(macro_text or "").splitlines()
        if _re.match(r"(?i)^\s*" + _re.escape(label) + r"\s*:", line)
    ]
    if len(rows) != 1:
        return None
    line = rows[0]
    value_match = _re.match(
        r"(?i)^\s*" + _re.escape(label)
        + r"\s*:\s*([+-]?\d+(?:[.,]\d+)?)\s*%?\s*\|", line
    )
    date_match = _re.search(r"(?i)\bDatenstand\s*=\s*(20\d{2}-\d{2}-\d{2})\b", line)
    status_match = _re.search(r"(?i)\bSTATUS\s*=\s*([^|;]+)", line)
    source_match = _re.search(r"(?i)\bSOURCE\s*=\s*([^|;]+)", line)
    if not (value_match and date_match and status_match and source_match):
        return None
    if status_match.group(1).strip().upper() not in {"REAL", "REAL_CACHED"}:
        return None
    source = source_match.group(1).strip()
    if "stlouisfed.org/fred/series/observations" not in source.casefold():
        return None
    try:
        value = float(value_match.group(1).replace(",", "."))
        date = _dt.date.fromisoformat(date_match.group(1))
    except (ValueError, TypeError, OverflowError):
        return None
    if not _math.isfinite(value):
        return None
    # The canonical macro package identifies series in SOURCE URLs; the
    # label-to-series mapping is fixed here, not inferred from a numeric value.
    return {"value": value, "date": date, "source": f"FRED {series_id}"}


def synchronize_authoritative_macro_indicator_claims(
    report_text: str, macro_text: str
) -> tuple[str, list[str]]:
    """Bind current EFFR, M2 and NFCI claims to their exact REAL FRED rows.

    Only current public prose is changed. The predecessor delta, explicit
    historical statements, fenced JSON and the live market snapshot are kept
    byte-for-byte. Missing or non-REAL source rows are not replaced.
    """
    if not isinstance(report_text, str) or not report_text or not isinstance(macro_text, str):
        return report_text, []
    sources = {
        "EFFR": _real_macro_observation(macro_text, "Fed Funds Effective Rate", series_id="DFF"),
        "M2": _real_macro_observation(macro_text, "M2", series_id="M2SL"),
        "NFCI": _real_macro_observation(macro_text, "Chicago Fed NFCI", series_id="NFCI"),
    }
    patterns = {
        "EFFR": _re.compile(
            r"(?i)(?P<prefix>(?:Fed Funds Effective Rate|Fed Funds Rate)"
            r"\s*(?:bei\s*)?[:=]?\s*)(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%"
        ),
        "M2": _re.compile(
            r"(?i)(?P<prefix>M2(?:-Geldmenge)?\s*:\s*)"
            r"(?P<value>[+-]?\d+(?:[.,]\d+)?)"
        ),
        "NFCI": _re.compile(
            r"(?i)(?P<prefix>Chicago Fed NFCI\s*:\s*)"
            r"(?P<value>[+-]?\d+(?:[.,]\d+)?)"
        ),
    }
    findings = []
    output = []
    in_snapshot = False
    in_delta = False
    fenced = False
    for original in report_text.splitlines(keepends=True):
        line = original.rstrip("\r\n")
        ending = original[len(line):]
        if line.lstrip().startswith("```"):
            fenced = not fenced
            output.append(original)
            continue
        if _re.search(r"(?i)TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START", line):
            in_snapshot = True
        if _re.match(r"(?i)^\s*(?:\*\*|__)?Wichtigste Veränderungen seit dem letzten Bericht", line):
            in_delta = True
        if _re.match(r"(?i)^\s*(?:\*\*|__)?Stärkste Belege(?:\*\*|__)?\s*:", line):
            in_delta = False
        if _re.search(r"(?i)TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END", line):
            in_snapshot = False
        if fenced or in_snapshot or in_delta or _re.search(
            r"(?i)\bhistorisch(?:e[nrsm]?)?\b|\bVorher\s*:", line
        ):
            output.append(original)
            continue
        updated = line
        for key, pattern in patterns.items():
            source = sources[key]
            matches = list(pattern.finditer(updated))
            if not matches:
                continue
            if source is None:
                findings.append(
                    f"{key}-Synchronisierung gesperrt: keine eindeutige REAL-FRED-Quelle im Makro-Briefing."
                )
                continue
            # Process right-to-left so multiple same-line claims keep offsets.
            for match in reversed(matches):
                value_text = f"{source['value']:.4f}"
                replacement = match.group("prefix") + value_text
                if key == "EFFR":
                    replacement += " %"
                updated = updated[:match.start()] + replacement + updated[match.end():]
                suffix_start = match.start() + len(replacement)
                # Bound provenance to the current metric segment. This includes
                # units such as "Mrd. USD" before the source annotation and stops
                # at the next semicolon-delimited metric.
                suffix = updated[suffix_start:]
                segment_end = suffix.find(";")
                if segment_end < 0:
                    segment_end = len(suffix)
                next_metric = _re.search(
                    r"(?i)\b(?:Fed Funds Effective Rate|Fed Funds Rate|"
                    r"M2(?:-Geldmenge)?|Chicago Fed NFCI|Realzins(?:en)?|"
                    r"10Y\s*TIPS|US10Y|DXY|DX-Y\.NYB|VIX|"
                    r"Cboe Volatility Index|S&P\s*500|Nasdaq|Russell|Marktbreite)\b",
                    suffix[:segment_end],
                )
                if next_metric:
                    segment_end = min(segment_end, next_metric.start())
                segment = suffix[:segment_end]
                annotation_start = None
                annotation_end = None
                for open_pos, char in enumerate(segment):
                    if char != "(":
                        continue
                    depth = 0
                    for pos in range(open_pos, len(segment)):
                        if segment[pos] == "(":
                            depth += 1
                        elif segment[pos] == ")":
                            depth -= 1
                            if depth == 0:
                                candidate = segment[open_pos:pos + 1]
                                if _re.search(r"(?i)Quelle\s*:", candidate):
                                    annotation_start, annotation_end = open_pos, pos + 1
                                break
                    if annotation_start is not None:
                        break
                canonical = (
                    f"(Quelle: {source['source']}, Datenstand: {source['date'].isoformat()})"
                )
                if annotation_start is not None:
                    segment = segment[:annotation_start] + canonical + segment[annotation_end:]
                    updated = updated[:suffix_start] + segment + suffix[segment_end:]
                else:
                    # Keep a unit attached to its value, then add provenance.
                    remainder = suffix[segment_end:]
                    separator = " " if remainder and not remainder[0].isspace() else ""
                    updated = updated[:suffix_start] + segment.rstrip() + " " + canonical + separator + remainder
        # The narrative regime date is a current report field, not a historical
        # observation. Bind it to the same-run completed XNYS snapshot date.
        if _re.match(r"(?i)^\s*(?:[-*•]\s*)?Marktregime\s*:", updated):
            snapshot_dates = _re.findall(
                r"(?i)gemeinsamer abgeschlossener Datenstichtag\s+(20\d{2}-\d{2}-\d{2})",
                report_text,
            )
            if len(set(snapshot_dates)) == 1:
                updated = _re.sub(
                    r"(?i)(Datenstichtag\s*:\s*)20\d{2}-\d{2}-\d{2}",
                    lambda item: item.group(1) + snapshot_dates[0],
                    updated,
                )
            elif _re.search(r"(?i)Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}", updated):
                findings.append(
                    "Marktregime-Datenstichtag nicht synchronisiert: kein eindeutiger gemeinsamer Snapshot-Datenstichtag."
                )
        output.append(updated + ending)
    return "".join(output), findings
