"""Strict structural validation for the production Trading-Radar report."""
from __future__ import annotations

import re
import sys
import json
import hashlib
import math
import datetime
import zipfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from trading_radar_placeholders import is_placeholder_value
from trading_radar_neuauswertung import validate_macro_phase_block
from trading_radar_thesen import (
    CANONICAL_STATUSES,
    TERMINAL_STATUSES,
    LEGACY_ARCHIVE_STATUSES,
    canonicalize_thesis_status,
    extract_thesis_payload,
)


SECTION_NAMES = (
    "Trading-Radar",
    "Thesen-Update",
    "Ereignisradar",
    "Assetklassenvergleich",
    "Technische Kandidaten",
    "Portfolio & Risiko",
    "MSCI-Vergleich",
    "Daten-/Prüfanhang",
)

# Accept the legacy report's numbered dot and the specification's middle dot,
# but only as a numbered heading line (not an incidental body-text mention).
HEADER_RE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?P<number>[1-8])\s*[.·]\s*(?P<title>[^\r\n]+?)\s*$"
)



def _section_body(text: str, number: int, title: str) -> str:
    """Return a logical report section from either legacy or public five-part layout."""
    if number == 3 and title.strip().casefold() == "ereignisradar":
        public_event_blocks = list(re.finditer(
            r"(?is)\[\[TRADING_RADAR_EVENTS_BEGIN\]\](.*?)\[\[TRADING_RADAR_EVENTS_END\]\]",
            text,
        ))
        if len(public_event_blocks) == 1:
            return public_event_blocks[0].group(1)
    expected = {index: name.casefold() for index, name in enumerate(SECTION_NAMES, start=1)}
    all_headings = list(HEADER_RE.finditer(text))
    headings = [
        match for match in all_headings
        if expected.get(int(match.group("number"))) == match.group("title").strip().casefold()
    ]
    start = next((m for m in headings if int(m.group("number")) == number
                  and m.group("title").strip().casefold() == title.casefold()), None)

    # M-01..M-10 validators retain logical legacy section identifiers, while
    # the public report contract has five differently numbered headings.
    # Resolve only the exact, approved logical-to-public aliases; do not infer
    # a section from fuzzy title similarity or arbitrary numbered prose.
    public_aliases = {
        (1, "trading-radar"): (1, "gesamtmarkt und marktregime"),
        (2, "thesen-update"): (3, "thesen, szenarien und vorschau"),
        (4, "assetklassenvergleich"): (2, "relative stärke und kapitalrotation"),
        (5, "technische kandidaten"): (4, "technische kandidaten und trading"),
        (6, "portfolio & risiko"): (5, "portfolio-auswirkung"),
        (7, "msci-vergleich"): (5, "portfolio-auswirkung"),
    }
    if start is None:
        alias = public_aliases.get((number, title.casefold()))
        if alias:
            public_number, public_title = alias
            start = next((m for m in all_headings
                          if int(m.group("number")) == public_number
                          and m.group("title").strip().casefold() == public_title), None)
            if start is not None:
                end = next((m.start() for m in all_headings
                            if m.start() > start.start()
                            and int(m.group("number")) > public_number), len(text))
                return text[start.end():end]
    if start is None:
        return ""
    end = next((m.start() for m in headings if m.start() > start.start()
                and int(m.group("number")) > number), len(text))
    return text[start.end():end]

def _has_any(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE) for pattern in patterns)



class _ScenarioEvaluation:
    __slots__ = ("value", "missing_metrics")

    def __init__(self, value: bool | None, missing_metrics: tuple[str, ...] = ()):
        self.value = value
        self.missing_metrics = missing_metrics

class _ScenarioConditionError(ValueError):
    pass

def _scenario_number(value: str) -> float:
    return float(str(value).replace(",", "."))

def _scenario_metrics(indicators: str) -> dict[str, float | tuple[int, int]]:
    metrics: dict[str, float | tuple[int, int]] = {}
    breadth_matches = list(re.finditer(
        r"(?i)\bMarktbreite\s*[:=]?\s*(\d+)\s*/\s*(\d+)",
        indicators,
    ))
    if len(breadth_matches) > 1:
        raise _ScenarioConditionError("mehrere widersprüchliche Marktbreitenwerte im Indikatorenfeld")
    if breadth_matches:
        breadth = breadth_matches[0]
        numerator = int(breadth.group(1))
        denominator = int(breadth.group(2))
        if denominator <= 0 or numerator > denominator:
            raise _ScenarioConditionError("Marktbreitenwert liegt außerhalb des gültigen Bereichs 0..Nenner")
        metrics["MARKTBREITE"] = (numerator, denominator)
    for ticker, aliases in (
        ("XLV", r"(?:Gesundheit-ETF\s*\(\s*XLV\s*\)|\bXLV\b)"),
        ("XLE", r"(?:Energie-ETF\s*\(\s*XLE\s*\)|\bXLE\b)"),
    ):
        found = list(re.finditer(
            aliases + r"[^;\r\n]{0,120}?\b3M\s*([+-]?\d+(?:[.,]\d+)?)\s*%",
            indicators, re.IGNORECASE,
        ))
        if len(found) > 1:
            raise _ScenarioConditionError(f"mehrere widersprüchliche 3M-Werte für {ticker}")
        if found:
            metrics[ticker] = _scenario_number(found[0].group(1))
    return metrics

_BREADTH_MISSING_ATOM = re.compile(
    r"(?i)\bMarktbreite\s+muss\s+messbar\s+vorliegen\b"
)
_BREADTH_ATOM = re.compile(
    r"(?i)\bMarktbreite\s+(?:(?:liegt|fällt|faellt)\s+)?"
    r"(?P<op>mindestens|mind\.?|>=|über|oberhalb\s+von|unter|unterhalb\s+von|höchstens|hoechstens|<=|<|>)\s*"
    r"(?P<num>\d+)\s*/\s*(?P<den>\d+)"
)
_XLV = r"(?:Gesundheit-ETF\s*\(\s*XLV\s*\)|\bXLV\b)"
_XLE = r"(?:Energie-ETF\s*\(\s*XLE\s*\)|\bXLE\b)"
_JOIN = r"(?:und|sowie|oder|bzw\.?)"
_SECTOR_PAIR_PATTERNS = [
    re.compile(
        rf"(?i){_XLV}\s*(?P<join>{_JOIN})\s*{_XLE}\s*"
        r"(?:weisen(?:\s+jeweils)?|weist(?:\s+eine)?|zeigt|zeigen)?\s*"
        r"(?P<pred>nicht[- ]positive|nicht\s+positiv|positive)\s*"
        r"3M[- ]Relative[- ]Stärke(?:\s+auf)?"
    ),
    re.compile(
        rf"(?i)(?P<pred>nicht[- ]positive|nicht\s+positiv|positive)\s*"
        r"3M[- ]Relative[- ]Stärke\s*(?:von|bei)?\s*"
        rf"{_XLV}\s*(?P<join>{_JOIN})\s*{_XLE}"
    ),
    re.compile(
        rf"(?i)3M[- ]Relative[- ]Stärke\s*(?:von|bei)?\s*"
        rf"{_XLV}\s*(?P<join>{_JOIN})\s*{_XLE}\s*"
        r"(?:jeweils\s*)?(?P<op>über|oberhalb\s+von|unter|unterhalb\s+von|mindestens|höchstens|hoechstens|>=|<=|>|<)\s*"
        r"0(?:[.,]0+)?\s*%"
    ),
]
_SECTOR_SINGLE_PATTERNS = [
    re.compile(
        rf"(?i)(?P<ticker>{_XLV}|{_XLE})\s*"
        r"(?:weist(?:\s+eine)?|zeigt(?:\s+eine)?|ist)?\s*(?P<pred>nicht[- ]positive|nicht\s+positiv|positive)\s*"
        r"3M[- ]Relative[- ]Stärke(?:\s+auf)?"
    ),
    re.compile(
        rf"(?i)(?P<pred>nicht[- ]positive|nicht\s+positiv|positive)\s*"
        r"3M[- ]Relative[- ]Stärke\s*(?:von|bei)?\s*(?P<ticker>{_XLV}|{_XLE})"
    ),
    re.compile(
        rf"(?i)3M[- ]Relative[- ]Stärke\s*(?:von|bei)?\s*(?P<ticker>{_XLV}|{_XLE})\s*"
        r"(?P<op>über|oberhalb\s+von|unter|unterhalb\s+von|mindestens|höchstens|hoechstens|>=|<=|>|<)\s*"
        r"0(?:[.,]0+)?\s*%"
    ),
]

def _sector_predicate(value: float, pred: str | None, op: str | None = None) -> bool:
    if pred:
        return value <= 0.0 if re.search(r"(?i)nicht", pred) else value > 0.0
    op = (op or "").casefold()
    if op in {"über", "oberhalb von", ">"}:
        return value > 0.0
    if op in {">=", "mindestens"}:
        return value >= 0.0
    if op in {"unter", "unterhalb von", "<"}:
        return value < 0.0
    if op in {"<=", "höchstens", "hoechstens"}:
        return value <= 0.0
    raise _ScenarioConditionError("nicht unterstützter Sektorvergleich")

def _scenario_atom_matches(entry: str, metrics: dict):
    matches = []
    for m in _BREADTH_MISSING_ATOM.finditer(entry):
        current = metrics.get("MARKTBREITE")
        if isinstance(current, tuple) and current[1] > 0:
            value, missing = True, ()
        else:
            value, missing = None, ("Marktbreite",)
        matches.append((m.start(), m.end(), value, missing, "breadth"))
    for m in _BREADTH_ATOM.finditer(entry):
        op = re.sub(r"\s+", " ", m.group("op").casefold())
        num, den = int(m.group("num")), int(m.group("den"))
        if den <= 0 or num > den:
            raise _ScenarioConditionError("Marktbreiten-Schwelle liegt außerhalb des gültigen Bereichs 0..Nenner")
        current = metrics.get("MARKTBREITE")
        if not isinstance(current, tuple) or current[1] <= 0:
            value = None
            missing = ("Marktbreite",)
        else:
            lhs, rhs = current[0] / current[1], num / den
            if op in {"mindestens", "mind.", ">="}: value = lhs >= rhs
            elif op in {"über", "oberhalb von", ">"}: value = lhs > rhs
            elif op in {"unter", "unterhalb von", "<"}: value = lhs < rhs
            elif op in {"höchstens", "hoechstens", "<="}: value = lhs <= rhs
            else: raise _ScenarioConditionError(f"unbekannter Marktbreitenoperator: {op}")
            missing = ()
        matches.append((m.start(), m.end(), value, missing, "breadth"))

    for pattern in _SECTOR_PAIR_PATTERNS:
        for m in pattern.finditer(entry):
            join = m.groupdict().get("join")
            pred = m.groupdict().get("pred")
            op = m.groupdict().get("op")
            values = []
            missing = []
            for ticker in ("XLV", "XLE"):
                value = metrics.get(ticker)
                if not isinstance(value, float):
                    missing.append(ticker)
                else:
                    values.append(_sector_predicate(value, pred, op))
            if join and re.fullmatch(r"(?i)(?:oder|bzw\.?)", join.strip()):
                value = True if True in values else (False if not missing else None)
            else:
                value = False if False in values else (True if not missing else None)
            matches.append((m.start(), m.end(), value, tuple(missing), "sector-pair"))

    for pattern in _SECTOR_SINGLE_PATTERNS:
        for m in pattern.finditer(entry):
            ticker = "XLV" if re.search(r"\bXLV\b", m.group("ticker"), re.I) else "XLE"
            raw = metrics.get(ticker)
            missing = () if isinstance(raw, float) else (ticker,)
            pred, op = m.groupdict().get("pred"), m.groupdict().get("op")
            value = _sector_predicate(raw, pred, op) if not missing else None
            matches.append((m.start(), m.end(), value, missing, ticker))

    # Prefer the longest match at a given start; reject overlapping distinct atoms.
    matches.sort(key=lambda x: (x[0], -(x[1]-x[0])))
    selected = []
    for item in matches:
        if selected and item[0] < selected[-1][1]:
            if item[1] <= selected[-1][1]:
                continue
            raise _ScenarioConditionError("überlappende oder mehrdeutige Eintrittsbedingungen")
        selected.append(item)
    return selected

def _gap_tokens(gap: str):
    tokens = []
    pos = 0
    token_re = re.compile(r"(?i)\s*(\(|\)|UND\b|ODER\b|SOWIE\b|[.,;])\s*")
    while pos < len(gap):
        if gap[pos:].strip() == "":
            break
        m = token_re.match(gap, pos)
        if not m:
            fragment = gap[pos:pos+60].strip()
            raise _ScenarioConditionError(f"unbekannter Bedingungstext: {fragment!r}")
        raw = m.group(1)
        if raw in {"(", ")"}: tokens.append(raw)
        elif raw.casefold() == "oder": tokens.append("OR")
        elif raw.casefold() in {"und", "sowie"}: tokens.append("AND")
        elif raw in {".", ",", ";"}: pass
        pos = m.end()
    return tokens

def _evaluate_scenario_entry(entry: str, indicators: str) -> _ScenarioEvaluation:
    metrics = _scenario_metrics(indicators)
    atoms = _scenario_atom_matches(entry, metrics)
    if not atoms:
        raise _ScenarioConditionError("keine unterstützte quantitative Eintrittsbedingung erkannt")
    tokens = []
    cursor = 0
    for start, end, value, missing, _label in atoms:
        tokens.extend(_gap_tokens(entry[cursor:start]))
        tokens.append(("ATOM", value, missing))
        cursor = end
    tokens.extend(_gap_tokens(entry[cursor:]))
    # Recursive-descent parser: AND binds tighter than OR.
    index = 0
    missing_all = []
    def primary():
        nonlocal index
        if index >= len(tokens):
            raise _ScenarioConditionError("unvollständiger Ausdruck")
        token = tokens[index]
        if token == "(":
            index += 1
            value = parse_or()
            if index >= len(tokens) or tokens[index] != ")":
                raise _ScenarioConditionError("nicht geschlossene Klammer")
            index += 1
            return value
        if isinstance(token, tuple) and token[0] == "ATOM":
            index += 1
            missing_all.extend(token[2])
            return token[1]
        raise _ScenarioConditionError(f"unerwartetes Token {token!r}")
    def parse_and():
        nonlocal index
        value = primary()
        while index < len(tokens) and tokens[index] == "AND":
            index += 1
            right = primary()
            value = False if value is False or right is False else (True if value is True and right is True else None)
        return value
    def parse_or():
        nonlocal index
        value = parse_and()
        while index < len(tokens) and tokens[index] == "OR":
            index += 1
            right = parse_and()
            value = True if value is True or right is True else (False if value is False and right is False else None)
        return value
    result = parse_or()
    if index != len(tokens):
        if tokens[index] == ")":
            raise _ScenarioConditionError("schließende Klammer ohne öffnende Klammer")
        raise _ScenarioConditionError(f"unerwartetes Token {tokens[index]!r}")
    return _ScenarioEvaluation(result, tuple(sorted(set(missing_all))) if result is None else ())


def validate_scenario_condition_consistency(text: str) -> list[str]:
    """INACTIVE LEGACY TEST HELPER for archived three-scenario examples only.

    This function is deliberately not called by validate_report() or any active
    production path. The current report contract is enforced by
    validate_macro_phase_block(); do not reactivate this M-09 scenario logic.
    """
    executive = _section_body(text, 1, SECTION_NAMES[0])
    labels = (
        ("Basisszenario", r"Basisszenario"),
        ("Positives Alternativszenario", r"Positives\s+Alternativszenario"),
        ("Negatives Alternativszenario", r"Negatives\s+Alternativszenario"),
    )
    starts = []
    errors = []
    if re.search(
        r"(?im)^[ \t]*(?:[-*•]\s*)?(?:\*\*)?Szenarien[- ]Definition(?:\*\*)?\s*:",
        executive,
    ):
        errors.append(
            "M-09-SZENARIO: Legacy-Block 'Szenarien-Definition' ist nicht zulässig; "
            "Eintrittsbedingungen dürfen nur in den drei kanonischen Szenarioblöcken stehen."
        )
    for display, pattern in labels:
        found = list(re.finditer(r"(?im)^\s*" + pattern + r"\s*:", executive))
        if len(found) > 1:
            return [f"M-09-SZENARIO: {display} ist mehrfach definiert; eindeutiger Szenarioblock erforderlich."]
        if not found:
            errors.append(f"M-09-SZENARIO: {display} fehlt im Trading-Radar.")
        else:
            starts.append((found[0].start(), found[0].end(), display))
    starts.sort()
    for index, (start, body_start, display) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(executive)
        block = executive[body_start:end].strip()
        entry_field_count = len(re.findall(r"(?i)Eintrittsbedingung\s*:", block))
        entry_matches = list(re.finditer(
            r"(?is)Eintrittsbedingung\s*:\s*(.*?)(?=Bestätigungstrigger\s*:|Status\s*:|Invalidierungstrigger\s*:|Zeithorizont\s*:|Indikatoren\s*:|Konsequenz\s*:)",
            block,
        ))
        indicators_matches = list(re.finditer(
            r"(?is)Indikatoren\s*:\s*(.*?)(?=Konsequenz\s*:|$)",
            block,
        ))
        status_field_count = len(re.findall(r"(?i)Status\s*:", block))
        # Capture the complete status field up to the next known scenario label.
        # Only a bare token, terminal full stop, explicit dash/pipe explanation,
        # or a parenthetical explanation is permitted. Punctuation must never
        # act as a loophole for arbitrary trailing prose (e.g. "ERFÜLLT; BOGUS").
        status_matches = list(re.finditer(
            r"(?is)Status\s*:\s*"
            r"(?P<status>ERFÜLLT|NICHT\s+ERFÜLLT|TRIGGER\s+AUSGELÖST|NICHT\s+ABLEITBAR)"
            r"(?P<suffix>.*?)"
            r"(?=[ \t]*(?:Bestätigungstrigger|Invalidierungstrigger|Zeithorizont|Indikatoren|Konsequenz)\s*:|$)",
            block,
        ))
        if len(status_matches) == 1:
            suffix = status_matches[0].group("suffix").strip()
            explanation_suffix = suffix[:-1].rstrip() if suffix.endswith(".") else suffix
            allowed_suffix = (
                not suffix
                or suffix == "."
                or bool(re.fullmatch(r"[|–—]\s*[^\r\n]+", explanation_suffix))
                or bool(re.fullmatch(r"\([^\r\n()]+\)", explanation_suffix))
            )
            if not allowed_suffix:
                status_matches = []
        if entry_field_count != 1 or len(entry_matches) != 1:
            errors.append(
                f"M-09-SZENARIO: {display} benötigt genau eine explizite Eintrittsbedingung "
                "mit vollständig prüfbarer UND-/ODER-Logik."
            )
            continue
        if len(indicators_matches) != 1:
            errors.append(
                f"M-09-SZENARIO: {display} benötigt genau ein eigenes Indikatorenfeld "
                "für alle in der Eintrittsbedingung verwendeten Kennzahlen."
            )
            continue
        if status_field_count != 1 or len(status_matches) != 1:
            errors.append(
                f"M-09-SZENARIO: {display} benötigt einen expliziten Status genau einmal, "
                "der gegen die Indikatorwerte geprüft wird."
            )
            continue
        entry_match = entry_matches[0]
        indicators_match = indicators_matches[0]
        indicators_text = indicators_match.group(1)
        cutoff_required = bool(re.search(
            r"(?i)\bGemeinsamer\s+Datenstichtag\s*[:=]", indicators_text
        ))
        cutoff_match = re.search(
            r"(?i)\bGemeinsamer\s+Datenstichtag\s*[:=]\s*(\d{4}-\d{2}-\d{2})\b",
            indicators_text,
        )
        cutoff_valid = not cutoff_required
        if cutoff_match:
            try:
                datetime.date.fromisoformat(cutoff_match.group(1))
                cutoff_valid = True
            except ValueError:
                cutoff_valid = False

        try:
            evaluated = _evaluate_scenario_entry(
                entry_match.group(1), indicators_text
            )
        except _ScenarioConditionError as exc:
            errors.append(
                f"M-09-SZENARIO: {display} enthält eine unbekannte oder syntaktisch "
                f"nicht eindeutige Eintrittsbedingung (Fail-Closed): {exc}."
            )
            continue

        status = re.sub(r"\s+", " ", status_matches[0].group(1).upper())
        if evaluated.value is None or not cutoff_valid:
            required_labels = {
                "MARKTBREITE": "Marktbreite",
                "Marktbreite": "Marktbreite",
                "XLV": "XLV",
                "XLE": "XLE",
            }
            gap_match = re.search(
                r"(?i)(?:Datenlücke|Datenluecke|Quelle fehlt|Wert fehlt)\s*[:=]?\s*([^\r\n.]+)",
                block,
            )
            gap_text = gap_match.group(1) if gap_match else ""
            missing_named = [
                required_labels[item] for item in evaluated.missing_metrics
                if required_labels[item].casefold() not in gap_text.casefold()
            ]
            if not cutoff_valid and "gemeinsamer datenstichtag" not in gap_text.casefold():
                missing_named.append("gemeinsamer Datenstichtag")
            if (
                status != "NICHT ABLEITBAR"
                or not re.search(r"(?i)Datenlücke|Datenluecke|Quelle fehlt|Wert fehlt", block)
                or missing_named
            ):
                errors.append(
                    f"M-09-SZENARIO: {display}: Indikatorwerte fehlen bzw. Datenbasis unvollständig "
                    f"(fehlende Kennzahlen={list(evaluated.missing_metrics)}, "
                    f"gemeinsamer Datenstichtag gültig={cutoff_valid}); "
                    "NICHT ABLEITBAR mit konkret benannter Datenlücke ist erforderlich."
                )
        else:
            expected_status = (
                "TRIGGER AUSGELÖST"
                if display == "Negatives Alternativszenario" and evaluated.value
                else "ERFÜLLT"
                if evaluated.value
                else "NICHT ERFÜLLT"
            )
            if status != expected_status:
                errors.append(
                    f"M-09-SZENARIO: {display} widerspricht den Messwerten: "
                    f"Eintrittsbedingung {'erfüllt' if evaluated.value else 'nicht erfüllt'}, "
                    f"erwarteter Status={expected_status}, Status={status}."
                )
    return errors

def _normalize_tab2_entry_date(value: str) -> str | None:
    """Return an ISO date only for dates accepted by the Tab-2 data contract."""
    raw = str(value or "").strip()
    if not raw or _MISSING_VALUE_RE.fullmatch(raw):
        return None
    for date_format in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(raw, date_format).date().isoformat()
        except ValueError:
            continue
    return None


_MISSING_VALUE_RE = re.compile(
    r"^(?:|[-–—]|n/?a|na|tbd|todo|xxx|placeholder|platzhalter|unbekannt|"
    r"nicht\s+(?:vorhanden|verfügbar|verifizierbar|bekannt)|fehlt|unklar)$",
    re.IGNORECASE,
)


def _label_value(text: str, labels: tuple[str, ...]) -> str | None:
    """Extract a labeled value without accepting an empty/placeholder value.

    Values may be inline (separated by | or ;) or on the following line.
    The extraction is intentionally conservative: a label without a value is
    not evidence that the field is present.
    """
    label = r"(?:" + "|".join(labels) + r")"
    match = re.search(
        rf"(?im)(?:^|[|;]\s*|\n)\s*(?:[-*•]\s+|\d+[.)]\s+)?"
        rf"(?:\*\*)?{label}(?:\*\*)?\s*[:=](?:\*\*)?\s*"
        rf"(?:([^|;\r\n]+)|(?:\r?\n\s*([^|;\r\n]+)))",
        text,
    )
    if not match:
        return None
    value = (match.group(1) or match.group(2) or "").strip().strip(". ")
    if _MISSING_VALUE_RE.fullmatch(value):
        return None
    return value


def _m05_label_value(text: str, labels: tuple[str, ...]) -> str | None:
    """Read a thesis field using the shared M-05 placeholder contract only.

    The legacy _label_value parser remains untouched for the separate M-07
    identity/version/status audit. This wrapper is deliberately M-05-scoped.
    """
    value = _label_value(text, labels)
    if value is None or is_placeholder_value(value):
        return None
    return value


def _is_explicit_unavailable(text: str, labels: tuple[str, ...]) -> bool:
    """Allow an explicit unavailable state, but not a blank or vague mention."""
    label = r"(?:" + "|".join(labels) + r")"
    return bool(re.search(
        rf"(?i)(?:[-*•]\s+)?(?:\*\*)?(?:{label})(?:\*\*)?\s*(?:[:=](?:\*\*)?\s*)?"
        rf"(?:nicht\s+(?:verfügbar|verifizierbar|vorhanden)|fehlt|unklar)\b",
        text,
    ))


def _valid_numeric_value(value: str | None) -> bool:
    """Accept a complete numeric field, optionally with a known unit/currency.

    Do not search for a number inside arbitrary prose (e.g. ``bald 100``).
    Decimal comma and common thousands separators are supported.
    """
    if value is None:
        return False
    cleaned = value.strip()
    if not cleaned or _MISSING_VALUE_RE.fullmatch(cleaned):
        return False

    # Explicitly supported wrappers; the numeric core must occupy the entire
    # remaining field. Units are deliberately limited to common price/ratio
    # labels rather than accepting arbitrary trailing prose.
    cleaned = re.sub(r"^(?:EUR|USD|GBP|€|\$|£)\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*(?:EUR|USD|GBP|€|\$|£|%|x|\b(?:Punkte|pts)\b)$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip()
    if not re.fullmatch(r"[-+]?(?:\d{1,3}(?:[ .’']\d{3})+|\d+)(?:[,.]\d+)?", cleaned):
        return False

    normalized = cleaned.replace(" ", "").replace("’", "").replace("'", "")
    # A dot/comma followed by exactly three digits is treated as a grouping
    # separator when another grouping separator exists; otherwise it is the
    # decimal separator. This handles common German and English report values.
    if "," in normalized and "." in normalized:
        if normalized.rfind(",") > normalized.rfind("."):
            normalized = normalized.replace(".", "").replace(",", ".")
        else:
            normalized = normalized.replace(",", "")
    elif "," in normalized:
        normalized = normalized.replace(",", ".")
    try:
        number = float(normalized)
        return number == number and abs(number) != float("inf")
    except (TypeError, ValueError):
        return False



# Canonical recognizer shared with the production provenance enricher.
# Explicit US labels are accepted everywhere. The historical entity-resolver
# form "(10Y) Treasury" is accepted only inside the executive Zinsen/Renditen
# curve row when that same row contains the US-specific TIPS anchor.
_US10Y_EXPLICIT_LABEL_RE = re.compile(
    r"(?i)(?:"
    r"US\s*[- ]?\s*10Y(?:\s*[- ]?Treasury)?"
    r"|US\s*[- ]?\s*10J(?:\s*[- ]?Rendite)?"
    r"|10Y\s*[- ]?\s*US\s*[- ]?Treasury"
    r"|10\s*[- ]?year\s+US\s+Treasury"
    r"|10\s*[- ]?year\s+US\s+yield"
    r"|10\s*[- ]?jährig(?:er|e|en)?\s+US\s*[- ]?\s*(?:Treasury(?:\s*[- ]?\s*Zins)?|Staatsanleihen?zins|Rendite)"
    r")"
    r"(?![A-Z0-9_])"
)
_US10Y_RESOLVER_LABEL_RE = re.compile(
    r"(?i)(?:\(\s*10Y\s*\)\s*[- ]?\s*Treasury|10Y\s*\)\s*[- ]?\s*Rendite)"
)
_US10Y_VALUE_AFTER_LABEL_RE = re.compile(
    r"(?i)^\s*(?:\((?!\s*US\s*[- ]?\s*10Y\s+Treasury\b)[^)]*\)\s*)?"
    # Gemini also writes the instrument descriptor between the label and value,
    # e.g. "US 10Y Treasury Rendite bei 4.91%" or "Treasury-Zins stabilisiert sich bei 4.91%".
    r"(?:[- ]?(?:Renditen?|Zins(?:en|satz)?|Yields?))?\s*"
    # Provider ticker can follow the descriptor; nested US10Y labels are not metadata.
    r"(?:\((?!\s*US\s*[- ]?\s*10Y\s+Treasury\b)[^)]*\)\s*)?"
    r"\)?\s*"
    r"(?:(?::|=|bei\b|liegt\s+bei\b|stabilisiert\s+sich\s+bei\b|"
    r"beträgt\b|betrug\b|auf\b|von\b|at\b|is\b)\s*)?"
    r"(?P<value>[+-]?\d+(?:[,.]\d+)?)\s*(?:%|Prozent)(?!\w)"
)
_FOREIGN_10Y_LABEL_RE = re.compile(
    r"(?i)\b(?:UK|U\.K\.|United\s+Kingdom|Britain|British|Japan(?:ese)?|"
    r"Germany|German|Bund(?:es)?|France|French|Italy|Italian|Canada|Canadian|"
    r"Australia|Australian|China|Chinese|India|Indian|Spain|Spanish|"
    r"Switzerland|Swiss)\b[^\r\n]{0,35}\b(?:10Y|10J|10\s*[- ]?year|10\s*[- ]?jährig)"
)


def _is_run1270_us_curve_context(line: str) -> bool:
    """Recognize only the known normalized US curve row from Run #1270."""
    return bool(
        isinstance(line, str)
        and re.search(r"(?i)^\s*Zinsen/Renditen\s*:", line)
        and re.search(r"(?i)\bTIPS\b", line)
        and not _FOREIGN_10Y_LABEL_RE.search(line)
    )



def _is_narrative_placeholder_us10y_reference(line: str) -> bool:
    """Identify abbreviated prose mentions, not separately asserted market observations.

    Explanatory report prose may repeat an already sourced yield in the main
    thesis, rate-regime commentary or reaction channels. The caller permits
    this only when all five provenance fields on that exact mention are
    explicit placeholders and the line has a recognized narrative context.
    A Treasury/Rendite label without that explicit narrative context remains a
    separate observation and must carry its own complete provenance.
    """
    if not isinstance(line, str) or not line.strip():
        return False
    labels = list(_US10Y_EXPLICIT_LABEL_RE.finditer(line))
    if not labels:
        return False
    # The record may be a prefix ending at the next label. Only its final label
    # is the current observation; earlier prose must not exempt a later quote.
    label = labels[-1]
    previous_label_end = labels[-2].end() if len(labels) > 1 else 0
    local_context = line[previous_label_end:label.start()]
    # A separately asserted observation is a data record, not an explanatory
    # repetition. Do not let nearby narrative wording grant it an exemption.
    if re.search(
        r"(?i)\b(?:separate|eigenständige|unabhängige|zusätzliche)\s+"
        r"(?:US[- ]?10Y[- ]?)?(?:Beobachtung|Messung|Datenpunkt|Quelle|Angabe)\b|"
        r"\b(?:separate\s+Beobachtung|eigener\s+Messwert|neue\s+Beobachtung)\b",
        local_context,
    ):
        return False
    # Some report versions repeat a sourced yield in prose that explicitly
    # describes its role (main thesis or reaction channel). This is not a new
    # observation when all five provenance fields are placeholders; the formal
    # source observation for the same value remains independently required.
    narrative_context = bool(re.search(
        r"(?i)\b(?:Hauptthese|Hauptszenario|Executive\s+Entscheidung|Reaktionskanäle|Reaktionskanal|"
        r"z\s*\.?\s*b|zum\s+Beispiel|"
        r"restriktiv\w*\s+Geldpolitik|Realzinsen|Zinsen\s+verbleib\w*|"
        r"Hochzinsregime|Konzentration\w*|Risikotreiber|zinssensitiv\w*|"
        r"belast\w*|Gegenwind|Zinsniveau|Zinsumfeld|Nominalrenditen|"
        r"Realrenditen|hohe\s+Zinsen|restriktiv\w*\s+Zins\w*)\b",
        local_context,
    ))
    if re.search(r"(?i)\b(?:Treasury|Rendite|Yield|Staatsanleihen?)\b", label.group(0)):
        return narrative_context
    return narrative_context


def _is_us10y_conflict_line(line: str) -> bool:
    """Recognize paired US-10Y observations, including the temporal form."""
    return bool(
        isinstance(line, str)
        and re.search(
            r"(?i)(?:QUELLENKONFLIKT\s*:|ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN|"
            r"GETRENNT DOKUMENTIERTE US-10Y-BEOBACHTUNGEN)",
            line,
        )
        and re.search(r"(?i)Instrument\s*:\s*US\s*[- ]?10Y\s+Treasury", line)
    )


def _balanced_parenthetical(text: str, start: int) -> str:
    """Return balanced parenthetical content starting at ``start``; nested pairs are supported."""
    while start < len(text) and text[start].isspace():
        start += 1
    if start >= len(text) or text[start] != "(":
        return ""
    stack = []
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            stack.append(index)
        elif char == ")":
            if not stack:
                return ""
            stack.pop()
            if not stack:
                return text[start + 1:index]
    return ""


def _us10y_conflict_observation_records(line: str) -> list[tuple[str, Decimal, str]]:
    """Return independently attributable Makro/Live records, retaining their role."""
    if not _is_us10y_conflict_line(line):
        return []

    records = []
    field_patterns = {
        "Quelle": r"(?:Quelle|Source)",
        "Abrufzeit": r"(?:Abruf|Abrufzeit|Abrufzeitpunkt|Retrieved(?:_At)?)",
        "Datenstichtag": r"(?:Datenstand|Datenstichtag|Beobachtungsdatum|Observation_Date)",
        "Einheit": r"(?:Einheit|Unit)",
        "Verzögerung": r"(?:Verzögerung|Verzoegerung|Delay(?:_Days)?)",
    }
    role_labels = {
        "Makro": r"(?:Makro-Wert|FRED-Beobachtung)",
        "Live": r"(?:Live-Wert|Yahoo-Beobachtung)",
    }
    for role in ("Makro", "Live"):
        value_match = re.search(
            rf"(?i)\b{role_labels[role]}\s*:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
            line,
        )
        if not value_match:
            continue
        try:
            value = Decimal(value_match.group(1).replace(",", "."))
        except InvalidOperation:
            continue
        if not value.is_finite():
            continue

        provenance_text = ""
        after_value = line[value_match.end():]
        if role == "Makro":
            explicit = re.search(r"(?i)(?:Makro-Provenienz|Provenienz)\s*:\s*", after_value)
            if explicit:
                # The marker itself is inside the Makro annotation. Extract
                # the complete outer balanced group first, then remove only
                # the marker; otherwise its closing ')' is misread as a
                # malformed field value (and URL parentheses can confuse a
                # naive first-close split).
                outer = _balanced_parenthetical(after_value, 0)
                if outer:
                    provenance_text = re.sub(
                        r"(?i)^\s*(?:Makro-Provenienz|Provenienz)\s*:\s*", "", outer, count=1
                    )
                else:
                    candidate = after_value[explicit.end():]
                    candidate = re.split(
                        r"(?i)\|\s*Live-Wert\s*:", candidate, maxsplit=1
                    )[0]
                    provenance_text = candidate.strip().rstrip(")").strip()
            else:
                # Some producers place the macro annotation directly after
                # Makro-Wert. Parse it, but do not infer metadata from the Live side.
                provenance_text = _balanced_parenthetical(after_value, 0)
        else:
            provenance_text = _balanced_parenthetical(after_value, 0)

        parsed_fields, field_conflicts = _top_level_provenance_values(
            provenance_text, allow_first=True
        )
        field_names = {
            "source": "Quelle",
            "retrieved": "Abrufzeit",
            "observed": "Datenstichtag",
            "unit": "Einheit",
            "delay": "Verzögerung",
        }
        fields = [
            f"{field_names[key]}: {parsed_fields[key]}"
            for key in field_names if key in parsed_fields
        ]
        if field_conflicts:
            fields.append("Quelle: MEHRFACH WIDERSPRÜCHLICHE ANGABEN")
        synthetic = f"US 10Y Treasury {value}%"
        if fields:
            synthetic += " | " + " | ".join(fields)

        records.append((role, value.normalize(), synthetic))
    return records

def extract_us10y_observations(
    line: str, *, allow_run1270_context: bool = False
) -> list[Decimal]:
    """Extract nominal US-10Y observations with an explicit geographic basis.

    Normal US labels must say US. The one historical entity-resolver form
    "(10Y) Treasury 4,98%" is allowed only when the caller has established the
    Run #1270 US yield-curve row, whose same line contains the US-specific TIPS
    observation. Foreign-country 10Y labels are never treated as US yields.
    """
    if not isinstance(line, str) or not line.strip():
        return []
    if _is_us10y_conflict_line(line):
        # Paired observation rows contain two independent observations.
        # Extract each role explicitly; never let Yahoo metadata stand in for
        # FRED provenance, even when the dates differ.
        return [value for _, value, _ in _us10y_conflict_observation_records(line)]
    label_matches = list(_US10Y_EXPLICIT_LABEL_RE.finditer(line))
    if allow_run1270_context and _is_run1270_us_curve_context(line):
        label_matches.extend(_US10Y_RESOLVER_LABEL_RE.finditer(line))
    values: list[Decimal] = []
    for label_match in label_matches:
        tail = line[label_match.end():label_match.end() + 100]
        value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(tail)
        if not value_match:
            continue
        value_end = label_match.end() + value_match.end("value")
        if _US10Y_EXPLICIT_LABEL_RE.search(line, label_match.end(), value_end):
            continue
        try:
            value = Decimal(value_match.group("value").replace(",", "."))
        except InvalidOperation:
            continue
        if value.is_finite():
            values.append(value.normalize())
    return values


def _us10y_observation_records(
    line: str, *, allow_run1270_context: bool = False
) -> list[tuple[Decimal, str]]:
    """Return one value-scoped record for every labelled US-10Y occurrence.

    Equal numeric values remain separate records because they can represent
    different sources, retrieval times or data cutoffs. Each occurrence is
    bounded by the next US-10Y label so provenance cannot be borrowed from a
    later observation on the same line.
    """
    if not isinstance(line, str) or not line.strip():
        return []
    label_matches = list(_US10Y_EXPLICIT_LABEL_RE.finditer(line))
    if allow_run1270_context and _is_run1270_us_curve_context(line):
        label_matches.extend(_US10Y_RESOLVER_LABEL_RE.finditer(line))
    label_matches.sort(key=lambda match: match.start())

    parsed = []
    for match in label_matches:
        value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(line[match.end():match.end() + 100])
        if not value_match:
            continue
        value_end = match.end() + value_match.end("value")
        if _US10Y_EXPLICIT_LABEL_RE.search(line, match.end(), value_end):
            continue
        try:
            value = Decimal(value_match.group("value").replace(",", "."))
        except InvalidOperation:
            continue
        if value.is_finite():
            parsed.append((match, value.normalize()))

    if not parsed:
        return []

    # Keep every labelled occurrence separate, including equal numeric values.
    # A repeated value is not an observation identity: a second observation
    # can have the same yield but a different source, retrieval time or cutoff.
    # Keep the original row prefix so the legacy Run #1270 resolver context
    # remains recognizable; provenance parsing selects the final label in
    # each progressively bounded slice.
    records = []
    for match, value in parsed:
        next_label_start = next(
            (label.start() for label in label_matches if label.start() > match.start()),
            len(line),
        )
        record_text = line[:next_label_start]
        # If the next label is inside a narrative parenthesis, its opening
        # delimiter sits immediately before that label. It belongs to the next
        # observation, not to this record's already-complete provenance.
        if record_text.rstrip().endswith("("):
            record_text = record_text.rstrip()[:-1].rstrip()
        records.append((value, record_text))
    return records



_US10Y_PROVENANCE_FIELD_RE = re.compile(
    r"(?i)^\s*(Quelle|Source|Abruf|Abrufzeit|Abrufzeitpunkt|Retrieved(?:_At)?|"
    r"Datenstand|Datenstichtag|Beobachtungsdatum|Observation_Date|DATA_DATE|"
    r"Einheit|Unit|Verzögerung|Verzoegerung|Delay(?:_Days)?)\s*[:=]\s*(.*?)\s*$"
)


def _balanced_parenthetical_span(text: str, start: int):
    """Return (open, close, content) for a genuinely balanced nested group."""
    if start >= len(text) or text[start] != "(":
        return None
    stack = []
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            stack.append(index)
        elif char == ")":
            if not stack:
                return None
            stack.pop()
            if not stack:
                return start, index, text[start + 1:index]
    return None


def _is_opaque_parenthetical_segment(value: str) -> bool:
    stripped = (value or "").strip()
    span = _balanced_parenthetical_span(stripped, 0) if stripped.startswith("(") else None
    return bool(span and span[1] == len(stripped) - 1)


def _top_level_provenance_values(fragment: str, *, allow_first: bool):
    """Parse only complete fields at top-level segment starts; retain duplicates."""
    values = {}
    conflicts = set()
    stack = []
    start = 0
    delimiter = ""
    parts = []
    malformed = False
    for index, char in enumerate(fragment):
        if char == "(":
            stack.append(index)
        elif char == ")":
            if not stack:
                malformed = True
                break
            stack.pop()
        elif char in "|;" and not stack:
            parts.append((delimiter, fragment[start:index]))
            delimiter = char
            start = index + 1
    if stack:
        malformed = True
    if malformed:
        return {}, {"MALFORMED"}
    parts.append((delimiter, fragment[start:]))
    started = False
    first_segment = True
    for delim, part in parts:
        if first_segment and not allow_first:
            first_segment = False
            if part.strip().strip(".!?"):
                # Only an opaque parenthetical or malformed group is a hard
                # foreign-context boundary. Ordinary trailing prose stops
                # row-tail parsing but does not invalidate an adjacent local
                # provenance annotation.
                if _is_opaque_parenthetical_segment(part):
                    return {}, {"FOREIGN_CONTEXT"}
                stack_check = []
                malformed = False
                for char in part:
                    if char == "(":
                        stack_check.append(char)
                    elif char == ")":
                        if not stack_check:
                            malformed = True
                            break
                        stack_check.pop()
                if malformed or stack_check:
                    return {}, {"MALFORMED"}
                return {}, {"UNSCOPED_CONTEXT"}
            continue
        first_segment = False
        match = _US10Y_PROVENANCE_FIELD_RE.fullmatch(part)
        if not match:
            # Once an unrelated top-level segment appears, later fields may
            # belong to another indicator. Never resume provenance parsing.
            if _is_opaque_parenthetical_segment(part):
                # Opaque notes may describe another indicator. Invalidate
                # fields already seen as well as every field after the note.
                values.clear()
                conflicts.add("FOREIGN_CONTEXT")
                break
            if part.strip():
                break
            continue
        started = True
        raw_key = match.group(1).casefold()
        if raw_key in {"quelle", "source"}:
            key = "source"
        elif raw_key in {"abruf", "abrufzeit", "abrufzeitpunkt", "retrieved_at"}:
            key = "retrieved"
        elif raw_key in {"datenstand", "datenstichtag", "beobachtungsdatum", "observation_date", "data_date"}:
            key = "observed"
        elif raw_key in {"einheit", "unit"}:
            key = "unit"
        else:
            key = "delay"
        value = match.group(2).strip().rstrip(".")
        normalized = re.sub(r"\s+", " ", value).casefold()
        if key in values and values[key][1] != normalized:
            conflicts.add(key)
        elif key not in values:
            values[key] = (value, normalized)
    return {key: item[0] for key, item in values.items()}, conflicts


def _us10y_provenance_fields(line: str):
    """Read local US10Y annotation and top-level row-tail fields only."""
    if not isinstance(line, str):
        return {}, {"MALFORMED"}
    label_matches = list(_US10Y_EXPLICIT_LABEL_RE.finditer(line))
    if not label_matches and _is_run1270_us_curve_context(line):
        label_matches = list(_US10Y_RESOLVER_LABEL_RE.finditer(line))
    if not label_matches:
        return {}, set()
    # When the same observation is repeated narratively before one shared
    # row-end provenance block, the metadata follows the final occurrence.
    # Parsing from the first label would treat the intervening prose as an
    # unscoped foreign context and incorrectly discard that shared block.
    for label in reversed(label_matches):
        value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(line[label.end():label.end() + 100])
        if not value_match:
            continue
        value_end = label.end() + value_match.end()
        cursor = value_end
        while cursor < len(line) and line[cursor].isspace():
            cursor += 1
        combined = {}
        conflicts = set()
        annotation = _balanced_parenthetical_span(line, cursor) if cursor < len(line) and line[cursor] == "(" else None
        if annotation:
            local, local_conflicts = _top_level_provenance_values(annotation[2], allow_first=True)
            # An adjacent parenthetical comment with no US10Y provenance is
            # an attribution boundary, not a harmless wrapper around later
            # row-tail fields.
            if annotation[2].strip() and not local:
                return {}, {"FOREIGN_CONTEXT"}
            combined.update(local)
            conflicts.update(local_conflicts)
            suffix_start = annotation[1] + 1
        else:
            suffix_start = value_end
        suffix_text = line[suffix_start:]
        # A labelled observation may itself be enclosed by a narrative
        # parenthetical: "(US 10Y Treasury 4.88% (source fields))".
        # The closing delimiter belongs to the wrapper opened before the
        # label, not to malformed row-tail provenance. Skip only the matching
        # leading closing delimiters; all remaining text is parsed unchanged.
        enclosing_depth = 0
        for char in line[:label.start()]:
            if char == "(":
                enclosing_depth += 1
            elif char == ")" and enclosing_depth:
                enclosing_depth -= 1
        leading_closures = re.match(r"^(\s*)(\)+)", suffix_text)
        if leading_closures and enclosing_depth:
            removable = min(enclosing_depth, len(leading_closures.group(2)))
            suffix_text = (
                leading_closures.group(1)
                + suffix_text[leading_closures.end(1) + removable:]
            )
        suffix, suffix_conflicts = _top_level_provenance_values(suffix_text, allow_first=False)
        # Ordinary prose after a complete local annotation terminates row-tail
        # parsing, but is not itself a provenance conflict. The parser returns
        # no suffix fields at that boundary, so later metadata cannot be
        # borrowed. Keep hard foreign-context and malformed conflicts fatal.
        if annotation and local and suffix_conflicts == {"UNSCOPED_CONTEXT"}:
            suffix_conflicts = set()
        for key, value in suffix.items():
            if key in combined and re.sub(r"\s+", " ", combined[key]).casefold() != re.sub(r"\s+", " ", value).casefold():
                conflicts.add(key)
            elif key not in combined:
                combined[key] = value
        conflicts.update(suffix_conflicts)
        return combined, conflicts
    return {}, set()


def _treasury_observation_has_complete_provenance(line: str) -> bool:
    """Require concrete, complete provenance values on the same observation line.

    A report may append a diagnostic note after an already complete local
    observation (for example, because other Treasury metrics share the same
    macro sentence). That note must not invalidate the individually scoped
    DGS10 observation. A conflict marker inside an actual provenance value
    remains fatal.
    """
    extracted, conflicting_fields = _us10y_provenance_fields(line)
    if conflicting_fields == {"FOREIGN_CONTEXT"}:
        # Gemini sometimes repeats the exact observation date immediately
        # after a complete local provenance annotation: ``(Datenstand
        # 2026-12-03)``. Find the exact observation (a report line may contain
        # both live ^TNX and macro DGS10) and remove only that redundant note.
        for label_match in _US10Y_EXPLICIT_LABEL_RE.finditer(line):
            value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(
                line[label_match.end():label_match.end() + 100]
            )
            if not value_match:
                continue
            cursor = label_match.end() + value_match.end()
            while cursor < len(line) and line[cursor].isspace():
                cursor += 1
            if cursor >= len(line) or line[cursor] != "(":
                continue
            depth = 0
            annotation_end = None
            for position in range(cursor, len(line)):
                if line[position] == "(":
                    depth += 1
                elif line[position] == ")":
                    depth -= 1
                    if depth == 0:
                        annotation_end = position
                        break
            if annotation_end is None:
                continue
            suffix = line[annotation_end + 1:]
            repeated_date = re.match(
                r"\s*\(\s*(?:Datenstand|Datenstichtag|Beobachtungsdatum)\s*:?\s*"
                r"(?P<date>\d{4}-\d{2}-\d{2})\s*\)", suffix, re.I
            )
            if repeated_date and extracted.get("observed") == repeated_date.group("date"):
                cleaned = line[:annotation_end + 1] + suffix[repeated_date.end():]
                extracted, conflicting_fields = _us10y_provenance_fields(cleaned)
                break
    if conflicting_fields == {"MALFORMED"} and extracted.get("observed"):
        # Narrative prose sometimes repeats the observation date after a
        # complete local annotation: "... (source fields) per 2026-12-03)".
        # Accept only an exact date match, and remove only that redundant
        # suffix before re-parsing the same value-scoped record.
        for label_match in _US10Y_EXPLICIT_LABEL_RE.finditer(line):
            value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(
                line[label_match.end():label_match.end() + 100]
            )
            if not value_match:
                continue
            cursor = label_match.end() + value_match.end()
            while cursor < len(line) and line[cursor].isspace():
                cursor += 1
            annotation = (
                _balanced_parenthetical_span(line, cursor)
                if cursor < len(line) and line[cursor] == "(" else None
            )
            if not annotation:
                continue
            suffix = line[annotation[1] + 1:]
            repeated_date = re.match(
                r"(?i)\s+per\s+(?P<date>\d{4}-\d{2}-\d{2})\s*\)",
                suffix,
            )
            if repeated_date and extracted.get("observed") == repeated_date.group("date"):
                cleaned = line[:annotation[1] + 1] + suffix[repeated_date.end():]
                extracted, conflicting_fields = _us10y_provenance_fields(cleaned)
                break

    if conflicting_fields:
        return False


    placeholder_re = re.compile(
        r"(?i)\b(?:NICHT\s+VERF(?:Ü|UE)GBAR|NICHT\s+VERFUEGBAR|"
        r"NICHT\s+BEKANNT|UNBEKANNT|FEHLT|OFFEN|"
        r"SIEHE\s+OBEN|WIE\s+OBEN|UNKNOWN|NOT\s+AVAILABLE|"
        r"N/?A|TBD|NONE|NULL|KEINE\s+ANGABE|WIRD\s+NACHGEREICHT|"
        r"NOCH\s+ZU\s+PRÜFEN|NOCH\s+ZU\s+PRUEFEN|"
        r"QUELLE\s+VORHANDEN|DATENQUELLE\s+INTERN|"
        r"MEHRFACH\s+WIDERSPRÜCHLICHE(?:\s+ANGABEN)?)\b"
    )
    required_fields = {"source", "retrieved", "observed", "unit", "delay"}
    if any(
        "MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR" in str(extracted.get(key, ""))
        for key in required_fields
    ):
        return False
    if not required_fields.issubset(extracted) or any(
        not extracted[key] or placeholder_re.search(extracted[key])
        for key in required_fields
    ):
        return False

    # A source must identify both a recognizable provider and a concrete
    # series/ticker/instrument. A bare URL, provider name, or generic label is
    # not source provenance. Provider + identifier may include a URL as a
    # supporting locator, but the URL alone is insufficient.
    source = extracted["source"]
    # DFII10 is the 10-year TIPS real yield, never nominal US10Y.
    # Reject it independently of provider naming, including mixed identifiers.
    if re.search(r"(?i)(?<![A-Z0-9])DFII10(?![A-Z0-9])", source):
        return False
    series_ids = re.findall(
        r"(?i)(?<![A-Z0-9])[A-Z]{1,8}\d+[A-Z0-9._-]*(?![A-Z0-9])", source
    )
    normalized_series_ids = {series_id.upper() for series_id in series_ids}
    if "DGS10" in normalized_series_ids and normalized_series_ids != {"DGS10"}:
        return False
    # A FRED-sourced nominal US10Y observation must identify DGS10 exactly.
    if re.search(r"(?i)\b(?:FRED|Federal\s+Reserve\s+Economic\s+Data)\b", source):
        if normalized_series_ids != {"DGS10"}:
            return False
    provider_re = re.compile(
        r"(?i)\b(?:FRED|Federal\s+Reserve\s+Economic\s+Data|"
        r"Yahoo\s+Finance|Bloomberg|Refinitiv|LSEG|Federal\s+Reserve(?:\s+Board)?(?:\s+H\.?15)?|U\.?S\.?\s+Treasury|"
        r"US\s+Treasury|Treasury\.gov|Investing\.com|Trading\s+Economics|"
        r"MarketWatch|Stooq)\b"
    )
    provider_match = provider_re.search(source)
    if not provider_match:
        return False
    source_without_url = re.sub(r"(?i)https?://\S+", " ", source)
    source_without_provider = provider_re.sub(" ", source_without_url)
    # A concrete series/ticker normally contains a digit or a ticker marker
    # (e.g. DGS10, USGG10YR, ^TNX). Provider + URL does not meet this test.
    if not re.search(r"(?i)(?:\b[A-Z]{0,8}\d+[A-Z0-9._-]*\b|\^[A-Z0-9.^_-]{2,})", source_without_provider):
        return False
    if extracted["unit"].casefold() not in {"%", "prozent", "percent"}:
        return False

    try:
        retrieved = datetime.datetime.fromisoformat(
            extracted["retrieved"].replace("Z", "+00:00")
        )
        if retrieved.tzinfo is None or retrieved.utcoffset() is None:
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    try:
        observed_raw = extracted["observed"]
        if "T" in observed_raw:
            observed = datetime.datetime.fromisoformat(observed_raw.replace("Z", "+00:00"))
            if observed.tzinfo is None or observed.utcoffset() is None:
                return False
        else:
            datetime.date.fromisoformat(observed_raw)
    except (TypeError, ValueError, OverflowError):
        return False

    # Delay must be a concrete numeric duration or one of the explicitly
    # supported market-data cadences. Free-form explanations/statuses are not
    # accepted as a substitute for a measurable lag.
    delay = extracted["delay"].strip()
    delay_match = re.search(
        r"(?i)(?:^|[|;(])\s*(?:Verzögerung|Verzoegerung|Delay(?:_Days)?)\s*[:=]\s*([^|;\r\n]+)(?P<tail>[^|\r\n]*)",
        line,
    )
    if delay_match and placeholder_re.search(delay_match.group("tail")):
        return False
    numeric_delay = re.fullmatch(
        r"(?i)\d+(?:[.,]\d+)?\s*(?:kalendertage?n?|tage?n?|"
        r"börsentage?n?|handelstage?n?|minuten?|stunden?|sekunden?|"
        r"days?|business\s+days?|minutes?|hours?)",
        delay,
    )
    cadence_delay = re.fullmatch(
        r"(?i)(?:Tages[- ]Schlusskurs|Tagesabschluss|End[- ]of[- ]Day|EOD|"
        r"Realtime|Echtzeit|Intraday)",
        delay,
    )
    if not (numeric_delay or cadence_delay):
        return False
    return True


def _validate_live_benchmark_completeness(benchmark: str, errors: list[str]) -> None:
    """Validate the position-level completeness evidence emitted by B44."""
    # The LIVE-BENCHMARK heading predates B44 and is present in legacy reports.
    # Only B44-specific evidence markers opt a report into the strict contract.
    b44_marker = re.search(
        r"(?im)^(?:Benchmark-(?:Vollständigkeit|Status|ok|Positionen|Position:|"
        r"Fehlende-(?:Startpreise|Endpreise|Benchmark-Startpreise|Benchmark-Endpreise)|"
        r"Bewertungsstichtag|Außerhalb-Bewertungszeitraum|"
        r"Referenzpositionen ausgeschlossen):|"
        r"Letzter verfügbarer Börsenschluss \(EUNL\.DE\):)",
        benchmark,
    )
    if not b44_marker:
        return
    if "LIVE-BENCHMARK vs. MSCI WORLD" not in benchmark:
        errors.append("B44: B44-Nachweis steht außerhalb des erwarteten Live-Benchmark-Blocks.")
        return

    summary_matches = re.findall(
        r"(?im)^Benchmark-Vollständigkeit:\s*status=(fully|partial|failed);\s*"
        r"expected=(\d+);\s*calculated=(\d+);\s*excluded=(\d+);\s*out_of_scope=(\d+)\s*$",
        benchmark,
    )
    if len(summary_matches) != 1:
        errors.append("B44: Benchmark-Vollständigkeitsnachweis fehlt oder ist nicht eindeutig.")
        return
    status, expected_raw, calculated_raw, excluded_raw, out_of_scope_raw = summary_matches[0]
    expected, calculated, excluded, out_of_scope = map(
        int, (expected_raw, calculated_raw, excluded_raw, out_of_scope_raw)
    )
    if expected != calculated + excluded:
        errors.append("B44: expected muss exakt calculated + excluded entsprechen.")

    status_lines = re.findall(r"(?im)^Benchmark-Status:\s*(fully|partial|failed)\s*$", benchmark)
    if status_lines != [status]:
        errors.append("B44: Benchmark-Status widerspricht dem Vollständigkeitsnachweis.")
    ok_lines = re.findall(r"(?im)^Benchmark-ok:\s*(true|false)\s*$", benchmark)
    expected_ok = "true" if status == "fully" else "false"
    if ok_lines != [expected_ok]:
        errors.append("B44: ok darf nur bei vollständig und nichtleer berechneter Datenbasis true sein.")

    benchmark_start_values = re.findall(r"(?im)^Benchmark-Start:\s*(\d{4}-\d{2}-\d{2})\s*$", benchmark)
    benchmark_start_date = None
    if len(benchmark_start_values) != 1:
        errors.append("B44: Benchmark-Startdatum fehlt oder ist nicht eindeutig.")
    else:
        try:
            benchmark_start_date = datetime.date.fromisoformat(benchmark_start_values[0])
        except ValueError:
            errors.append("B44: Benchmark-Startdatum ist kein gültiges ISO-Datum.")

    valuation = re.findall(r"(?im)^Benchmark-Bewertungsstichtag:\s*(\d{4}-\d{2}-\d{2})\s*$", benchmark)
    valuation_date = None
    if len(valuation) != 1:
        errors.append("B44: Bewertungsstichtag fehlt oder ist nicht eindeutig.")
    else:
        try:
            valuation_date = datetime.date.fromisoformat(valuation[0])
        except ValueError:
            errors.append("B44: Bewertungsstichtag ist kein gültiges ISO-Datum.")

    # Berichtstag und Bewertungsstichtag sind Kalendertage; der Börsenschluss
    # ist dagegen das Datum des tatsächlich letzten verfügbaren EUNL.DE-Close.
    report_days = re.findall(r"(?im)^Berichtstag:\s*(\d{4}-\d{2}-\d{2})\s*$", benchmark)
    report_date = None
    if len(report_days) != 1:
        errors.append("B44: Berichtstag fehlt oder ist nicht eindeutig.")
    else:
        try:
            report_date = datetime.date.fromisoformat(report_days[0])
        except ValueError:
            errors.append("B44: Berichtstag ist kein gültiges ISO-Datum.")

    if benchmark_start_date and benchmark_start_date != datetime.date(2026, 8, 7):
        errors.append("B44: Benchmark-Start muss dem fest definierten 07.08.2026 entsprechen.")
    if report_date and benchmark_start_date and valuation_date:
        expected_valuation = max(report_date, benchmark_start_date)
        if valuation_date != expected_valuation:
            errors.append("B44: Bewertungsstichtag muss dem Berichtstag entsprechen (mindestens Benchmark-Start).")

    last_close_values = re.findall(
        r"(?im)^Letzter verfügbarer Börsenschluss \(EUNL\.DE\):\s*(\d{4}-\d{2}-\d{2}|NICHT VERFÜGBAR)\s*$",
        benchmark,
    )
    last_close_date = None
    if len(last_close_values) != 1:
        errors.append("B44: Datum des letzten verfügbaren EUNL.DE-Börsenschlusses fehlt oder ist nicht eindeutig.")
    elif last_close_values[0] == "NICHT VERFÜGBAR":
        if status != "failed":
            errors.append("B44: Fehlender EUNL.DE-Börsenschluss ist nur bei fehlgeschlagener Benchmark-Datenbasis zulässig.")
    else:
        try:
            last_close_date = datetime.date.fromisoformat(last_close_values[0])
        except ValueError:
            errors.append("B44: Letzter verfügbarer Börsenschluss ist kein gültiges ISO-Datum.")
    if last_close_date and benchmark_start_date and valuation_date:
        if not (benchmark_start_date <= last_close_date <= valuation_date):
            errors.append("B44: Letzter verfügbarer Börsenschluss liegt außerhalb des Benchmark-Zeitraums.")

    if not re.search(r"(?im)^Benchmark:\s*.+\|\s*Ticker:\s*EUNL\.DE\s*$", benchmark):
        errors.append("B44: MSCI World / EUNL.DE ist nicht eindeutig als Benchmark ausgewiesen.")
    if not re.search(r"(?im)^Methode:\s*gleichgewichteter Trade-/Signalvergleich; arithmetischer Mittelwert", benchmark):
        errors.append("B44: bestehende gleichgewichtete Berechnungsmethode ist nicht ausgewiesen.")

    position_lines = re.findall(r"(?im)^Benchmark-Position:\s*(.+)$", benchmark)
    records = []
    calculated_records = []
    identities = set()
    source_rows = set()
    for line in position_lines:
        fields = {}
        for part in line.split("; "):
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            fields[key.strip()] = value.strip()
        identity = fields.get("identity", "")
        row_status = fields.get("status", "")
        try:
            source_row = int(fields.get("source_row", ""))
            if source_row < 0 or source_row in source_rows:
                errors.append("B44: Quellzeilenindex fehlt, ist negativ oder doppelt.")
            source_rows.add(source_row)
        except (TypeError, ValueError):
            errors.append("B44: Positionsnachweis besitzt keinen gültigen Quellzeilenindex.")
        reason = fields.get("reason", "")
        ticker = fields.get("ticker", "")
        if ticker.upper() == "EUNL.DE":
            errors.append("B44: EUNL.DE darf nicht als System-Trade in den Positionsnachweisen vorkommen.")
        if not ticker or ticker == "[ohne Ticker]":
            if "missing_or_invalid_ticker" not in reason:
                errors.append("B44: Position ohne Ticker benötigt einen expliziten Ausschlussgrund.")
        if not re.fullmatch(r"[0-9a-f]{16}", identity):
            errors.append("B44: Positionsidentität fehlt oder ist ungültig.")
        elif identity in identities:
            errors.append("B44: Positionsidentität ist doppelt.")
        identities.add(identity)
        if row_status not in {"calculated", "excluded", "out_of_scope"}:
            errors.append("B44: Positionsstatus muss calculated, excluded oder out_of_scope sein.")
        if row_status in {"excluded", "out_of_scope"} and (not reason or reason == "none"):
            errors.append("B44: Ausgeschlossene/nicht erwartete Position besitzt keinen konkreten Grund.")
        try:
            entry_date = datetime.date.fromisoformat(fields.get("entry", ""))
        except ValueError:
            entry_date = None
        try:
            exit_date = datetime.date.fromisoformat(fields.get("exit", ""))
        except ValueError:
            exit_date = None
        position_status = fields.get("position_status", "")
        if row_status == "out_of_scope":
            closed_before_start = (
                "position_closed_before_benchmark_start" in reason.split(",")
                and position_status in {"gestoppt", "verkauft"}
                and exit_date is not None
                and benchmark_start_date is not None
                and exit_date < benchmark_start_date
            )
            future_entry = (
                "entry_date_after_valuation_date" in reason.split(",")
                and entry_date is not None
                and valuation_date is not None
                and entry_date > valuation_date
            )
            if not (closed_before_start or future_entry):
                errors.append("B44: out_of_scope-Status ist nicht durch Handelszeitraum/Datumsnachweis belegt.")
        elif row_status in {"calculated", "excluded"}:
            if (
                position_status in {"gestoppt", "verkauft"}
                and exit_date is not None
                and benchmark_start_date is not None
                and exit_date < benchmark_start_date
            ):
                errors.append("B44: Vor Benchmark-Start geschlossene Position darf nicht expected sein.")
            if entry_date is not None and valuation_date is not None and entry_date > valuation_date:
                errors.append("B44: Zukünftige Einstiegsposition darf nicht expected sein.")
        if row_status == "calculated":
            if reason != "none":
                errors.append("B44: Berechnete Position enthält gleichzeitig Ausschlussgründe.")
            for date_key in (
                "system_start_date", "system_end_date",
                "benchmark_start_date", "benchmark_end_date",
            ):
                try:
                    parsed = datetime.date.fromisoformat(fields.get(date_key, ""))
                except ValueError:
                    parsed = None
                    errors.append(f"B44: berechnete Position ohne gültiges {date_key}.")
                if parsed and valuation_date and parsed > valuation_date:
                    errors.append(f"B44: {date_key} liegt nach dem Bewertungsstichtag.")
            try:
                sys_start = datetime.date.fromisoformat(fields["system_start_date"])
                sys_end = datetime.date.fromisoformat(fields["system_end_date"])
                bm_start = datetime.date.fromisoformat(fields["benchmark_start_date"])
                bm_end = datetime.date.fromisoformat(fields["benchmark_end_date"])
                if sys_start > sys_end or bm_start > bm_end:
                    errors.append("B44: Kursdaten einer berechneten Position liegen nicht chronologisch.")
                if bm_start < sys_start or bm_end > sys_end:
                    errors.append("B44: Benchmark-Kursdatum liegt außerhalb des belegten System-Trade-Zeitraums.")
                if entry_date is not None and benchmark_start_date is not None:
                    earliest_system_start = max(entry_date, benchmark_start_date)
                    if sys_start < earliest_system_start:
                        errors.append("B44: System-Startkurs liegt vor Einstieg oder Benchmark-Start.")
                if position_status in {"gestoppt", "verkauft"}:
                    if exit_date is None:
                        errors.append("B44: Berechnete geschlossene Position besitzt kein Ausstiegsdatum.")
                    elif sys_end > exit_date:
                        errors.append("B44: System-Endkurs liegt nach dem belegten Ausstiegsdatum.")
            except (KeyError, ValueError):
                pass
            try:
                direction = fields["direction"]
                if direction not in {"LONG", "SHORT"}:
                    raise ValueError("Richtung fehlt/ungültig")
                system_quality = fields["system_quality_status"]
                benchmark_quality = fields["benchmark_quality_status"]
                system_quality_reasons = fields.get("system_quality_reasons", "none")
                benchmark_quality_reasons = fields.get("benchmark_quality_reasons", "none")
                allowed_quality = {"PASS", "PASS_WITH_EXCLUSIONS"}
                if system_quality not in allowed_quality or benchmark_quality not in allowed_quality:
                    raise ValueError("OHLCV-Quality-Gate nicht PASS/PASS_WITH_EXCLUSIONS")
                if system_quality == "PASS_WITH_EXCLUSIONS" and system_quality_reasons == "none":
                    raise ValueError("System-OHLCV-Ausnahmen ohne Reason-Codes")
                if benchmark_quality == "PASS_WITH_EXCLUSIONS" and benchmark_quality_reasons == "none":
                    raise ValueError("Benchmark-OHLCV-Ausnahmen ohne Reason-Codes")
                if system_quality == "PASS" and system_quality_reasons != "none":
                    raise ValueError("System-OHLCV-Reason-Codes widersprechen PASS")
                if benchmark_quality == "PASS" and benchmark_quality_reasons != "none":
                    raise ValueError("Benchmark-OHLCV-Reason-Codes widersprechen PASS")
                if status == "fully":
                    prices = {
                        key: float(fields[key]) for key in (
                            "system_start_price", "system_end_price",
                            "benchmark_start_price", "benchmark_end_price",
                        )
                    }
                    returns = {
                        key: float(fields[key]) for key in ("system_return", "benchmark_return", "delta")
                    }
                    if any(not math.isfinite(value) or value <= 0 for value in prices.values()):
                        raise ValueError("Preis ist nicht endlich/positiv")
                    if any(not math.isfinite(value) for value in returns.values()):
                        raise ValueError("Rendite/Delta ist nicht endlich")
                    expected_system = (
                        (prices["system_start_price"] / prices["system_end_price"] - 1.0) * 100.0
                        if direction == "SHORT"
                        else (prices["system_end_price"] / prices["system_start_price"] - 1.0) * 100.0
                    )
                    expected_benchmark = (
                        prices["benchmark_end_price"] / prices["benchmark_start_price"] - 1.0
                    ) * 100.0
                    if abs(expected_system - returns["system_return"]) > 0.0001:
                        raise ValueError("Systemrendite stimmt nicht mit Einstieg/Ausstieg/Richtung überein")
                    if abs(expected_benchmark - returns["benchmark_return"]) > 0.0001:
                        raise ValueError("Benchmarkrendite stimmt nicht mit EUNL.DE-Kursen überein")
                    if abs(returns["system_return"] - returns["benchmark_return"] - returns["delta"]) > 0.0001:
                        raise ValueError("Delta stimmt nicht mit System minus Benchmark überein")
                    calculated_records.append((returns["system_return"], returns["benchmark_return"], returns["delta"]))
                elif any(key in fields for key in (
                    "system_start_price", "system_end_price", "benchmark_start_price",
                    "benchmark_end_price", "system_return", "benchmark_return", "delta",
                )):
                    raise ValueError("Teilbestand darf keine partiellen Preis-/Renditewerte veröffentlichen")
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                errors.append(f"B44: Preis-/Renditenachweis einer berechneten Position ist ungültig: {exc}")
        if row_status == "excluded":
            for quality_field, prefix in (
                ("system_quality_status", "system_quality_"),
                ("benchmark_quality_status", "benchmark_quality_"),
            ):
                quality_status = fields.get(quality_field, "")
                if quality_status in {"INCOMPLETE", "UNAVAILABLE", "UNVERIFIABLE"}:
                    if prefix + quality_status.lower() not in reason.split(","):
                        errors.append("B44: Ausschluss wegen OHLCV-Qualitätsstatus ist nicht als konkreter Grund dokumentiert.")
        records.append((identity, row_status, reason))

    if len(position_lines) != expected + out_of_scope:
        errors.append("B44: Anzahl der Positionsnachweise stimmt nicht mit expected + out_of_scope überein.")
    position_summary = re.findall(
        r"(?im)^Benchmark-Positionen:\s*expected=(\d+);\s*calculated=(\d+);\s*excluded=(\d+);\s*out_of_scope=(\d+)\s*$",
        benchmark,
    )
    if len(position_summary) != 1 or tuple(map(int, position_summary[0])) != (expected, calculated, excluded, out_of_scope):
        errors.append("B44: Positionszählung im Report widerspricht dem Vollständigkeitsnachweis.")
    actual_calculated = sum(1 for _, row_status, _ in records if row_status == "calculated")
    actual_excluded = sum(1 for _, row_status, _ in records if row_status == "excluded")
    actual_out_of_scope = sum(1 for _, row_status, _ in records if row_status == "out_of_scope")
    if (actual_calculated, actual_excluded, actual_out_of_scope) != (calculated, excluded, out_of_scope):
        errors.append("B44: Positionsnachweise widersprechen calculated/excluded/out_of_scope.")
    out_of_scope_lines = re.findall(r"(?im)^Benchmark-Außerhalb-Bewertungszeitraum:\s*(\d+)\s*$", benchmark)
    if len(out_of_scope_lines) != 1 or int(out_of_scope_lines[0]) != out_of_scope:
        errors.append("B44: Zählung der Positionen außerhalb des Bewertungszeitraums ist inkonsistent.")

    expected_status = (
        "fully" if expected > 0 and calculated == expected and excluded == 0
        else "partial" if calculated > 0 and excluded > 0
        else "failed"
    )
    if status != expected_status:
        errors.append("B44: Status fully/partial/failed ist nicht mit der Datenbasis vereinbar.")
    # Benchmark availability is a report-level information state, not a global
    # report-finality gate. A partial/failed comparison must be explicitly
    # unavailable and must not publish averages from a selected subset. All
    # position counts, identities, exclusion reasons and quality evidence above
    # remain strict and blocking when inconsistent.
    if status != "fully":
        notice = re.findall(
            r"(?im)^Benchmark-Hinweis:\s*Benchmark-Berechnung wegen fehlender aktueller, "
            r"zeitlich kompatibler Kursdaten nicht möglich\.\s*$", benchmark
        )
        if len(notice) != 1:
            errors.append("B44: Unvollständiger Benchmark benötigt genau einen expliziten Nichtverfügbarkeits-Hinweis.")
        for label in (
            "Ø System-Performance",
            "Ø MSCI-World-Performance im jeweils gleichen Zeitraum",
            "Out-/Underperformance",
        ):
            if not re.search(rf"(?im)^{re.escape(label)}:\s*NICHT VERFÜGBAR\s*$", benchmark):
                errors.append(f"B44: Unvollständiger Benchmark darf keinen Teil-Aggregatwert für '{label}' veröffentlichen.")
        if re.search(r"(?im)^TRADE-DETAILS\s*$", benchmark):
            errors.append("B44: Unvollständiger Benchmark darf keine Teil-Trade-Details veröffentlichen.")

    missing_specs = (
        ("Benchmark-Fehlende-Startpreise", "missing_system_start_price"),
        ("Benchmark-Fehlende-Endpreise", "missing_system_end_price"),
        ("Benchmark-Fehlende-Benchmark-Startpreise", "missing_benchmark_start_price"),
        ("Benchmark-Fehlende-Benchmark-Endpreise", "missing_benchmark_end_price"),
    )
    record_by_id = {identity: reason for identity, row_status, reason in records if row_status == "excluded"}
    for label, reason_code in missing_specs:
        matches = re.findall(rf"(?im)^{re.escape(label)}:\s*(KEINE|[0-9a-f,]+)\s*$", benchmark)
        if len(matches) != 1:
            errors.append(f"B44: Nachweis '{label}' fehlt oder ist nicht eindeutig.")
            continue
        listed = [] if matches[0] == "KEINE" else matches[0].split(",")
        if len(listed) != len(set(listed)):
            errors.append(f"B44: Nachweis '{label}' enthält doppelte Positionsidentitäten.")
        for identity in listed:
            if identity not in record_by_id or reason_code not in record_by_id[identity].split(","):
                errors.append(f"B44: '{label}' nennt keine dazu passend ausgeschlossene Position.")
        expected_missing = {
            identity for identity, reason in record_by_id.items()
            if reason_code in reason.split(",")
        }
        if set(listed) != expected_missing:
            errors.append(f"B44: '{label}' stimmt nicht mit den positionsbezogenen Ausschlussgründen überein.")

    if status != "fully":
        if calculated_records:
            errors.append("B44: Unvollständiger Benchmark enthält unerwartet veröffentlichte Positionsrenditen.")
    else:
        aggregate_specs = (
            (r"(?im)^Ø System-Performance:\s*([+-]?\d+(?:[,.]\d+)?)\s*%", 0),
            (r"(?im)^Ø MSCI-World-Performance im jeweils gleichen Zeitraum:\s*([+-]?\d+(?:[,.]\d+)?)\s*%", 1),
            (r"(?im)^Out-/Underperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*%", 2),
        )
        if len(calculated_records) != calculated:
            errors.append("B44: Anzahl der rechnerisch geprüften Positionen stimmt nicht mit calculated überein.")
        for pattern, column in aggregate_specs:
            matches = re.findall(pattern, benchmark)
            if len(matches) != 1 or not calculated_records:
                errors.append("B44: Aggregatwert fehlt oder ist nicht eindeutig für den vollständigen berechneten Teilbestand.")
                continue
            try:
                stated = float(matches[0].replace(",", "."))
                reproduced = sum(row[column] for row in calculated_records) / len(calculated_records)
                if not math.isfinite(stated) or abs(stated - reproduced) > 0.011:
                    errors.append("B44: Aggregatwert stimmt nicht mit dem gleichgewichteten Mittelwert der Positionsnachweise überein.")
            except (ValueError, OverflowError):
                errors.append("B44: Aggregatwert ist nicht numerisch.")
    reference_count = re.findall(
        r"(?im)^Benchmark-Referenzpositionen ausgeschlossen:\s*(\d+)\s*\(EUNL\.DE bleibt ausschließlich Benchmark\)\s*$",
        benchmark,
    )
    if len(reference_count) != 1:
        errors.append("B44: Ausschluss der EUNL.DE-Referenzposition aus dem Systemkorb ist nicht belegt.")
    else:
        reference_lines = re.findall(r"(?im)^Benchmark-Referenzposition:\s*(.+)$", benchmark)
        if len(reference_lines) != int(reference_count[0]):
            errors.append("B44: Anzahl der ausgeschlossenen EUNL.DE-Referenzzeilen stimmt nicht mit dem Referenzzähler überein.")
        for line in reference_lines:
            fields = {}
            for part in line.split("; "):
                if "=" in part:
                    key, value = part.split("=", 1)
                    fields[key.strip()] = value.strip()
            try:
                source_row = int(fields.get("source_row", ""))
                if source_row < 0 or source_row in source_rows:
                    errors.append("B44: EUNL.DE-Referenz besitzt einen ungültigen oder doppelt verwendeten Quellzeilenindex.")
                source_rows.add(source_row)
            except (TypeError, ValueError):
                errors.append("B44: EUNL.DE-Referenz besitzt keinen gültigen Quellzeilenindex.")
            if (
                fields.get("ticker") != "EUNL.DE"
                or fields.get("status") != "excluded"
                or fields.get("reason") != "benchmark_reference_not_system_trade"
            ):
                errors.append("B44: EUNL.DE-Referenzposition besitzt keinen eindeutigen Ausschlussgrund.")

    if status == "fully" and calculated <= 0:
        errors.append("B44: Numerische Benchmarkausgabe ohne berechnete Positionen.")


def _validate_m05_m10(text: str, errors: list[str]) -> None:
    """Check concrete M-05..M-10 report evidence; reject blank placeholders."""
    # M-05: the deterministic Tab-2 source block and row/count comparison are
    # checked in validate_report. Quantity and fees are not contract fields.

    # M-06: each field is evaluated independently. A placeholder cannot be
    # rescued by an unrelated unavailable-status mention elsewhere in the section.
    benchmark = _section_body(text, 7, SECTION_NAMES[6])
    portfolio_labels = (r"Portfolio(?:-Gesamt)?performance", r"Gesamtperformance\s+Portfolio")
    average_labels = (r"(?:Ø|durchschnitt(?:liche|s)?|mittelwert)\s*Positionsperformance",
                      r"Positionsperformance(?:\s*\(?(?:Ø|Durchschnitt|Mittelwert)\)?)?")

    def performance_field_ok(labels):
        label = r"(?:" + "|".join(labels) + r")"
        matches = list(re.finditer(
            rf"(?im)(?:^|[|;]\s*|\n)\s*(?:[-*•]\s*)?{label}\s*[:=]\s*([^|;\r\n]+)",
            benchmark,
        ))
        if matches:
            normalized_values = []
            for match in matches:
                value = match.group(1).strip().strip(". ")
                if _valid_numeric_value(value):
                    numeric = value.strip().replace("%", "").replace(" ", "").replace("’", "").replace("'", "")
                    if "," in numeric and "." in numeric:
                        numeric = numeric.replace(".", "").replace(",", ".") if numeric.rfind(",") > numeric.rfind(".") else numeric.replace(",", "")
                    elif "," in numeric:
                        numeric = numeric.replace(",", ".")
                    try:
                        canonical = f"{float(numeric):.10f}".rstrip("0").rstrip(".")
                    except ValueError:
                        return False
                    normalized_values.append(("numeric", canonical))
                    continue
                if re.fullmatch(
                    r"(?i)(?:NICHT\s+VERFÜGBAR|nicht\s+verifizierbar|nicht\s+vorhanden|fehlt|unklar)(?:\s*\([^)]*\))?",
                    value,
                ):
                    normalized_values.append(("unavailable", "NICHT VERFÜGBAR"))
                    continue
                return False
            return len(set(normalized_values)) == 1
        # Legacy prose form remains accepted only if it is an explicit status.
        return _is_explicit_unavailable(benchmark, labels) or _has_any(
            benchmark,
            (r"Portfolio-Gesamtperformance\s+(?:nicht verfügbar|nicht verifizierbar)",
             r"Positionsperformance\s+(?:nicht verfügbar|nicht verifizierbar)"),
        )

    portfolio_ok = performance_field_ok(portfolio_labels)
    average_ok = performance_field_ok(average_labels)
    if not (portfolio_ok and average_ok):
        errors.append("M-01: Portfolio-Gesamtperformance und durchschnittliche Positionsperformance müssen jeweils einen eindeutigen Zahlenwert oder einen ausdrücklichen Nichtverfügbarkeitsstatus haben.")
    portfolio_numeric = bool(re.search(
        r"(?im)Portfolio(?:-Gesamt)?performance\s*[:=]\s*[-+]?\d",
        benchmark,
    ))
    # The user-defined portfolio metric is the equal-weighted arithmetic mean
    # of each unique trade's percentage return (one unit per trade).
    # Capital weighting and summing percentage points are explicitly forbidden.
    if portfolio_numeric:
        method_ok = bool(
            re.search(
                r"(?is)Berechnungsmethode:.*arithmetischen Mittelwert.*"
                r"individuellen prozentualen Renditen.*jeder Trade zählt genau einmal.*"
                r"genau 1 Stück je Trade.*abgeschlossene Trades zum Ausstiegskurs.*"
                r"offene Trades zum aktuellen Kurs.*Kosten=0.*keine Kapitalgewichtung.*keine Währungsumrechnung",
                benchmark,
            )
            and re.search(
                r"(?im)^Performance-Datenbasis:\s*(\d+) eindeutige Trades; abgeschlossen=(\d+); offen=(\d+)",
                benchmark,
            )
            and re.search(
                r"(?im)^Formel je Trade:.*Long=.*Short=.*Portfolio-Gesamtperformance=.*Anzahl eindeutiger Trades",
                benchmark,
            )
            and re.search(
                r"(?im)^Benchmarkpositionen ausgeschlossen:\s*(?:EUNL\.DE|KEINE)(?:[^\r\n]*)$",
                benchmark,
            )
        )
        count_match = re.search(
            r"(?im)^Performance-Datenbasis:\s*(\d+) eindeutige Trades; abgeschlossen=(\d+); offen=(\d+)",
            benchmark,
        )
        counts_ok = bool(count_match and int(count_match.group(1)) == int(count_match.group(2)) + int(count_match.group(3)))
        if not method_ok or not counts_ok:
            errors.append("M-01: Numerische Gesamtperformance benötigt den dokumentierten gleichgewichteten Mittelwert der Einzelrenditen, genau 1 Stück je Trade, vollständige offene/geschlossene Datenbasis, Benchmark-Abgrenzung und Kosten=0.")
        # Recompute the reported portfolio metric from the per-trade audit rows.
        detail_match = re.search(r"(?im)^Performance-Einzelrenditen:\s*(.+)$", benchmark)
        digest_match = re.search(r"(?im)^Performance-Einzelrenditen-SHA256:\s*([0-9a-f]{64})\s*$", benchmark)
        if not detail_match or detail_match.group(1).strip().upper() == "NICHT VERFÜGBAR":
            errors.append("M-01: Einzelrenditen-Nachweis für die reproduzierbare Portfolioaggregation fehlt.")
        elif not digest_match:
            errors.append("M-01: SHA256-Fingerabdruck der Einzelrenditen fehlt.")
        else:
            detail_payload = detail_match.group(1).strip()
            actual_detail_hash = hashlib.sha256(detail_payload.encode("utf-8")).hexdigest()
            if actual_detail_hash != digest_match.group(1).lower():
                errors.append("M-01: SHA256 der Einzelrenditen stimmt nicht mit dem Detailblock überein.")
            detail_returns = []
            open_returns = []
            detail_keys = set()
            try:
                if count_match is None:
                    raise ValueError("Performance-Datenbasis mit Trade-/Statusanzahl fehlt")
                for item in detail_payload.split(";"):
                    fields = item.split("|")
                    if len(fields) != 8:
                        raise ValueError("falsche Feldanzahl")
                    ticker, entry_date, identity_hash, trade_status, direction, entry_raw, mark_raw, return_raw = fields
                    if ticker.upper() == "EUNL.DE":
                        raise ValueError("externe MSCI-World-Benchmarkposition EUNL.DE darf nicht als System-Trade einfließen")
                    if (not ticker or not _normalize_tab2_entry_date(entry_date)
                            or not re.fullmatch(r"[0-9a-f]{16}", identity_hash)
                            or trade_status not in {"OPEN", "CLOSED"}
                            or direction not in {"LONG", "SHORT"}):
                        raise ValueError("ungültige Trade-Identität/Status/Richtung")
                    identity = (ticker.upper(), entry_date, identity_hash)
                    if identity in detail_keys:
                        raise ValueError("Trade-Identität doppelt")
                    detail_keys.add(identity)
                    entry_value = float(entry_raw)
                    mark_value = float(mark_raw)
                    stated_return = float(return_raw)
                    if not math.isfinite(entry_value) or not math.isfinite(mark_value) or not math.isfinite(stated_return) or entry_value <= 0 or mark_value <= 0:
                        raise ValueError("ungültiger Einstieg/Kurs/Rendite")
                    calculated = ((mark_value - entry_value) if direction == "LONG" else (entry_value - mark_value)) / entry_value * 100.0
                    if abs(calculated - stated_return) > 0.0001:
                        raise ValueError("Einzelrendite stimmt nicht mit Einstieg/Kurs/Richtung überein")
                    detail_returns.append(stated_return)
                    if trade_status == "OPEN":
                        open_returns.append(stated_return)
                if len(detail_returns) != int(count_match.group(1)):
                    raise ValueError("Einzelrenditenanzahl stimmt nicht mit Datenbasis überein")
                if len(detail_returns) != int(count_match.group(2)) + int(count_match.group(3)):
                    raise ValueError("offene/geschlossene Einzelrenditenanzahl widerspricht Datenbasis")
                reproduced = sum(detail_returns) / len(detail_returns)
                portfolio_value_match = re.search(
                    r"(?im)^Portfolio-Gesamtperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
                    benchmark,
                )
                if not portfolio_value_match:
                    raise ValueError("numerische Portfolio-Gesamtperformance fehlt")
                reported = float(portfolio_value_match.group(1).replace(",", "."))
                if abs(reproduced - reported) > 0.01:
                    raise ValueError("gleichgewichteter Mittelwert stimmt nicht mit Portfolio-Gesamtperformance überein")
                open_value_match = re.search(
                    r"(?im)^Ø Positionsperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
                    benchmark,
                )
                if open_returns:
                    if not open_value_match:
                        raise ValueError("offener Positionsdurchschnitt fehlt trotz offener Trades")
                    if abs(sum(open_returns) / len(open_returns) - float(open_value_match.group(1).replace(",", "."))) > 0.01:
                        raise ValueError("offener Positionsdurchschnitt stimmt nicht mit offenen Einzelrenditen überein")
                elif open_value_match:
                    raise ValueError("offener Positionsdurchschnitt numerisch trotz null offener Trades")
            except (ValueError, TypeError, OverflowError) as exc:
                errors.append(f"M-01: Einzelrenditen-/Portfolio-Rekonstruktion fehlgeschlagen: {exc}")
        benchmark_match = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?Benchmark-Performance[^\r\n]*?([+-]?\d+(?:[,.]\d+)?)\s*%",
            benchmark,
        )
        outperformance_match = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?Out-/Underperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*Prozentpunkte",
            benchmark,
        )
        if benchmark_match or re.search(r"(?im)^\s*(?:[-*•]\s*)?Out-/Underperformance:", benchmark):
            live_basis = bool(re.search(
                r"(?im)^Benchmark-Vergleichsbasis:\s*LIVE-SYSTEM\b", benchmark
            ))
            if live_basis:
                system_live_match = re.search(
                    r"(?im)^System-Performance-Live:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
                    benchmark,
                )
                if benchmark_match and system_live_match:
                    expected_delta = float(system_live_match.group(1).replace(",", ".")) - float(benchmark_match.group(1).replace(",", "."))
                    if not outperformance_match or abs(
                        expected_delta - float(outperformance_match.group(1).replace(",", "."))
                    ) > 0.02:
                        errors.append("M-01: Live-System-Out-/Underperformance stimmt nicht mit System-Ø minus MSCI-Ø im gleichen Trade-Zeitraum überein.")
                elif outperformance_match:
                    errors.append("M-01: Live-System-Out-/Underperformance benötigt belegte System- und MSCI-Werte.")
                elif not re.search(r"(?im)^\s*(?:[-*•]\s*)?Out-/Underperformance:\s*NICHT VERFÜGBAR", benchmark):
                    errors.append("M-01: Fehlende Live-System-/Benchmarkgrundlage muss Out-/Underperformance als NICHT VERFÜGBAR ausweisen.")
            else:
                portfolio_match = re.search(
                    r"(?im)^Portfolio-Gesamtperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
                    benchmark,
                )
                if benchmark_match and portfolio_match:
                    expected_delta = float(portfolio_match.group(1).replace(",", ".")) - float(benchmark_match.group(1).replace(",", "."))
                    if not outperformance_match or abs(
                        expected_delta - float(outperformance_match.group(1).replace(",", "."))
                    ) > 0.02:
                        errors.append("M-01: Out-/Underperformance stimmt nicht mit Portfolio-Gesamtperformance minus Benchmark überein.")
                elif outperformance_match:
                    errors.append("M-01: Out-/Underperformance darf ohne Portfolio- und Benchmarkwert nicht numerisch ausgewiesen werden.")
                elif not re.search(r"(?im)^\s*(?:[-*•]\s*)?Out-/Underperformance:\s*NICHT VERFÜGBAR", benchmark):
                    errors.append("M-01: Fehlende Portfolio-/Benchmarkgrundlage muss Out-/Underperformance als NICHT VERFÜGBAR ausweisen.")

    # M-01: numeric live-system/benchmark comparisons are independent of the
    # portfolio-wide aggregate. Validate their identity and arithmetic even
    # when Portfolio-Gesamtperformance is explicitly unavailable.
    benchmark_section = _section_body(text, 7, SECTION_NAMES[6])
    if not portfolio_numeric or re.search(
        r"(?im)^Benchmark-Vergleichsbasis:\s*LIVE-SYSTEM\b", benchmark_section
    ):
        numeric_benchmark = re.search(
            r"(?im)^Benchmark-Performance[^\r\n]*?([+-]?\d+(?:[,.]\d+)?)\s*%",
            benchmark_section,
        )
        numeric_delta = re.search(
            r"(?im)^Out-/Underperformance:\s*([+-]?\d+(?:[,.]\d+)?)\s*Prozentpunkte",
            benchmark_section,
        )
        system_live = re.search(
            r"(?im)^System-Performance-Live:\s*([+-]?\d+(?:[,.]\d+)?)\s*%",
            benchmark_section,
        )
        if numeric_benchmark and (system_live or numeric_delta):
            live_basis = bool(re.search(
                r"(?im)^Benchmark-Vergleichsbasis:\s*LIVE-SYSTEM\b", benchmark_section
            ))
            basis_line = re.search(r"(?im)^Benchmark-Vergleichsbasis:\s*([^\r\n]+)$", benchmark_section)
            if not live_basis or not basis_line or "Benchmark=EUNL.DE" not in basis_line.group(1):
                errors.append("M-01: Numerischer Benchmarkvergleich benötigt die eindeutige Basis LIVE-SYSTEM gegen MSCI World (EUNL.DE).")
            period_match = re.search(
                r"(?im)^Benchmark-Zeitraum:\s*Start=(\d{4}-\d{2}-\d{2});\s*"
                r"Ende=(\d{4}-\d{2}-\d{2})\b[^\r\n]*$",
                benchmark_section,
            )
            basis_start = re.search(r"(?i)\bStart=(\d{4}-\d{2}-\d{2})\b", basis_line.group(1) if basis_line else "")
            basis_end = re.search(r"(?i)\bEnde=(\d{4}-\d{2}-\d{2})\b", basis_line.group(1) if basis_line else "")
            if not period_match or not basis_start or not basis_end:
                errors.append("M-01: Numerischer Benchmarkvergleich benötigt einen expliziten Start- und Endstichtag.")
            else:
                try:
                    period_start = datetime.date.fromisoformat(period_match.group(1))
                    period_end = datetime.date.fromisoformat(period_match.group(2))
                    if (
                        period_end < period_start
                        or basis_start.group(1) != period_match.group(1)
                        or basis_end.group(1) != period_match.group(2)
                    ):
                        errors.append("M-01: Benchmark-Zeitraum und Vergleichsbasis sind widersprüchlich.")
                except ValueError:
                    errors.append("M-01: Benchmark-Zeitraum enthält kein gültiges ISO-Datum.")
            scope_match = re.search(
                r"(?im)^Benchmark-Umfang:\s*expected=(\d+);\s*calculated=(\d+);\s*"
                r"excluded=(\d+);\s*out_of_scope=(\d+)\s*\.?$",
                benchmark_section,
            )
            if not scope_match:
                errors.append("M-01: Benchmark-Umfang (expected/calculated/excluded/out_of_scope) fehlt.")
            else:
                expected_count, calculated_count, excluded_count, _out_of_scope_count = map(int, scope_match.groups())
                if expected_count != calculated_count + excluded_count:
                    errors.append("M-01: Benchmark-Umfang ist rechnerisch inkonsistent.")
                count_line = re.search(
                    r"(?im)^Benchmark-Zählkontrolle:\s*besser=(\d+);\s*schlechter=(\d+);\s*"
                    r"gleichauf=(\d+);\s*gesamt=(\d+)\s*\.?$",
                    benchmark_section,
                )
                if count_line and calculated_count != int(count_line.group(4)):
                    errors.append("M-01: Berechnete Benchmark-Trades stimmen nicht mit der Zählkontrolle überein.")
            if not system_live:
                errors.append("M-01: Numerischer Live-Systemvergleich benötigt System-Performance-Live.")
            if not numeric_delta:
                errors.append("M-01: Numerischer Live-System-/Benchmarkvergleich benötigt die berechnete Out-/Underperformance in Prozentpunkten.")
            if system_live and numeric_delta:
                expected_delta = float(system_live.group(1).replace(",", ".")) - float(numeric_benchmark.group(1).replace(",", "."))
                stated_delta = float(numeric_delta.group(1).replace(",", "."))
                if abs(expected_delta - stated_delta) > 0.02:
                    errors.append("M-01: Live-System-Out-/Underperformance stimmt nicht mit System-Ø minus MSCI-Ø im gleichen Trade-Zeitraum überein.")

    # M-01: the LIVE-SYSTEM aggregate must reconcile with the independently
    # counted better/worse/tied trade population, not only with its delta.
    live_basis_marker = re.search(
        r"(?im)^Benchmark-Vergleichsbasis:\s*LIVE-SYSTEM\b", benchmark_section
    )
    if live_basis_marker:
        count_control = re.search(
            r"(?im)^Benchmark-Zählkontrolle:\s*besser=(\d+);\s*schlechter=(\d+);"
            r"\s*gleichauf=(\d+);\s*gesamt=(\d+)\s*\.?$",
            benchmark_section,
        )
        if not count_control:
            errors.append("M-01: Live-Benchmark benötigt eine vollständige Zählkontrolle besser/schlechter/gleichauf/gesamt.")
        else:
            better, worse, tied, total = map(int, count_control.groups())
            if total <= 0 or better + worse + tied != total:
                errors.append("M-01: Live-Benchmark-Zählkontrolle ist rechnerisch inkonsistent.")
            source_counts = []
            for label in ("besser", "schlechter", "gleichauf"):
                match = re.search(rf"(?im)^Positionen {label} als MSCI World:\s*(\d+)/(\d+)\s*$", benchmark_section)
                if match:
                    source_counts.append((int(match.group(1)), int(match.group(2))))
            if len(source_counts) == 3 and (
                source_counts != [(better, total), (worse, total), (tied, total)]
            ):
                errors.append("M-01: Live-Benchmark-Zählkontrolle widerspricht den Quellzählungen.")

    # M-01: aggregate system-performance claims outside the canonical
    # section are forbidden when the canonical portfolio metric is unavailable.
    canonical_portfolio = re.search(
        r"(?im)^Portfolio-Gesamtperformance:\s*(NICHT VERFÜGBAR|[+-]?\d+(?:[,.]\d+)?)",
        benchmark,
    )
    if canonical_portfolio and canonical_portfolio.group(1).upper() == "NICHT VERFÜGBAR":
        forbidden_aggregate_claims = (
            r"Live-System-Performance\s*[:=]?\s*[+-]?\d",
            r"System-Offenpositionen[^\r\n]*[+-]?\d+(?:[,.]\d+)?\s*%",
            r"Underperformance gegenüber dem MSCI[^\r\n]*[+-]?\d",
            r"Underperformance\s+(?:des\s+)?Portfolios?[^\r\n]*[+-]?\d+(?:[,.]\d+)?\s*%",
            r"Portfolio[^\r\n]*(?:vs\.?|gegenüber|im\s+Vergleich\s+zu)[^\r\n]*[+-]?\d+(?:[,.]\d+)?\s*%",
            r"Systemperformance\s*[+-]\d+(?:[,.]\d+)?\s*%",
            r"Out-/Underperformance\s*[:=]\s*[+-]?\d",
        )
        section7_heading = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?7\s*[.·]\s*MSCI-Vergleich[^\r\n]*$",
            text,
        )
        section8_heading = (
            re.search(
                r"(?im)^[ \t]*(?:#{1,6}\s*)?8\s*[.·]\s*Daten-/Prüfanhang[^\r\n]*$",
                text[section7_heading.end():],
            ) if section7_heading else None
        )
        if section7_heading and section8_heading:
            section7_end = section7_heading.end() + section8_heading.start()
            text_outside_benchmark = text[:section7_heading.start()] + text[section7_end:]
        else:
            text_outside_benchmark = text
        for pattern in forbidden_aggregate_claims:
            if re.search(pattern, text_outside_benchmark, re.I):
                errors.append("M-01: Numerische System-/Benchmark-Performance außerhalb der verfügbaren kanonischen Berechnungsgrundlage.")
                break

    # M-01: the same metric may not be numeric in one place and unavailable
    # elsewhere. Detect this report-wide, not only inside the MSCI subsection.
    for metric_label, pattern in (
        ("Portfolio-Gesamtperformance", r"Portfolio(?:-Gesamt)?performance"),
        ("Ø Positionsperformance", r"(?:Ø|durchschnitt(?:liche|s)?)\s*Positionsperformance"),
    ):
        observations = []
        for line in text.splitlines():
            if re.search(pattern, line, re.I) and re.search(r"(?i)(?:NICHT VERFÜGBAR|FEHLT|UNKLAR)", line):
                observations.append(("unavailable", line.strip()))
            elif re.search(pattern, line, re.I):
                numeric = re.search(r"[-+]?\d+(?:[,.]\d+)?\s*%", line)
                if numeric:
                    raw_number = numeric.group(0).replace("%", "").replace(",", ".").strip()
                    try:
                        canonical = f"{float(raw_number):.10f}".rstrip("0").rstrip(".")
                    except ValueError:
                        canonical = raw_number
                    observations.append(("numeric", canonical))
        kinds = {kind for kind, _ in observations}
        if len(kinds) > 1:
            errors.append(f"M-01: {metric_label} wird im Bericht zugleich numerisch und als NICHT VERFÜGBAR ausgewiesen.")
        numeric_values = []
        for kind, value in observations:
            if kind == "numeric":
                numeric_values.append(value)
        if len(set(numeric_values)) > 1:
            errors.append(f"M-01: {metric_label} hat widersprüchliche numerische Mehrfachangaben.")

    # M-07: identity/version/status values must be populated, not merely labels.
    thesis = _section_body(text, 2, SECTION_NAMES[1])
    thesis_id = _label_value(thesis, (r"Thesen-ID", r"thesis_id"))
    version = _label_value(thesis, (r"Version", r"version"))
    status = _label_value(thesis, (r"Status", r"status"))
    # The validated machine-readable register is also a valid source for these
    # identity fields. JSON keys are quoted, so the prose label parser above
    # intentionally cannot see them; parse only the exact marked block.
    structured_identity_valid = False
    if not (thesis_id and version and status):
        # Readable report variant: one compact line per thesis, e.g.
        # "- THESIS_ID | Version 3 | Status BESTÄTIGT | Konfidenz mittel".
        compact_rows = re.findall(
            r"(?im)^\s*-\s*(?:Thesen-ID\s*:\s*)?([\w.:-]+)\s*\|\s*Version\s*:?\s*(\d+)\s*"
            r"\|\s*Status\s*:?\s*([^|\r\n]+?)(?=\s*\||\s*$)",
            thesis,
        )
        if compact_rows and all(
            int(row_version) >= 1
            and canonicalize_thesis_status(row_status.strip().strip(" .;:")) in CANONICAL_STATUSES
            for _row_id, row_version, row_status in compact_rows
        ):
            thesis_id = thesis_id or ", ".join(row_id for row_id, _version, _status in compact_rows)
            version = version or ", ".join(row_version for _row_id, row_version, _status in compact_rows)
            status = status or ", ".join(
                canonicalize_thesis_status(row_status.strip().strip(" .;:"))
                for _row_id, _version, row_status in compact_rows
            )
            structured_identity_valid = True
        try:
            payload = extract_thesis_payload(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = None
        if payload is not None:
            try:
                records = payload.get("theses", []) if isinstance(payload, dict) else []
                if isinstance(records, list) and records and all(isinstance(item, dict) for item in records):
                    records_by_id = {
                        str(item.get("thesis_id", "")).strip(): item
                        for item in records
                        if str(item.get("thesis_id", "")).strip()
                    }
                    valid_records = (
                        len(records_by_id) == len(records)
                        and all(
                            isinstance(item.get("version"), int)
                            and not isinstance(item.get("version"), bool)
                            and item.get("version", 0) >= 1
                            and canonicalize_thesis_status(item.get("status")) in CANONICAL_STATUSES
                            for item in records
                        )
                    )
                    if valid_records:
                        for item in records:
                            item_status = canonicalize_thesis_status(item.get("status"))
                            if "replaced_by" not in item and item_status != "ERSETZT":
                                item["replaced_by"] = None
                            successor = item.get("replaced_by")
                            if item_status == "ERSETZT":
                                target = records_by_id.get(successor) if isinstance(successor, str) else None
                                if (
                                    not isinstance(successor, str) or not successor.strip()
                                    or successor != successor.strip()
                                    or successor == item.get("thesis_id")
                                    or target is None
                                    or canonicalize_thesis_status(target.get("status")) in TERMINAL_STATUSES
                                ):
                                    valid_records = False
                                    break
                            elif successor is not None:
                                valid_records = False
                                break
                    if valid_records:
                        thesis_id = thesis_id or ", ".join(str(item["thesis_id"]).strip() for item in records)
                        version = version or ", ".join(str(item["version"]) for item in records)
                        status = status or ", ".join(canonicalize_thesis_status(item["status"]) for item in records)
                        structured_identity_valid = True
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
    version_match = re.search(r"\d+", str(version or ""))
    status_values = [
        canonicalize_thesis_status(value.strip().strip(" .;:"))
        for value in str(status or "").split(",")
        if value.strip()
    ]
    status_ok = bool(status_values) and all(
        value in CANONICAL_STATUSES for value in status_values
    )
    no_thesis_update = _has_any(thesis, (
        r"keine\s+neue\s+oder\s+aktualisierte\s+these\s*[;,.]?\s*"
        r"thesenregister\s+geprüft,?\s*keine\s+änderung",
        r"keine\s+neue\s+oder\s+aktualisierte\s+these\s*[;,.]?\s*"
        r"thesenregister\s+geprueft,?\s*keine\s+aenderung",
        r"(?:keine\s+neuen?\s+thesen|keine\s+thesenaktualisierung|"
        r"keine\s+aktualisierung\s+der\s+thesen).{0,120}"
        r"(?:thesenregister.{0,60}(?:geprüft|geprueft|unverändert|unveraendert|keine\s+änderung|keine\s+aenderung)|"
        r"keine\s+änderung(?:en)?\s+am\s+thesenregister)",
        r"thesenregister.{0,80}(?:unverändert|unveraendert|keine\s+änderung|keine\s+aenderung)",
    ))
    def _one_register_value(label: str) -> str | None:
        matches = re.findall(rf"(?im)^{re.escape(label)}:\s*([^\r\n]+)\s*$", thesis)
        return matches[0].strip() if len(matches) == 1 else None

    before_hash = _one_register_value("VORHER-SHA256")
    after_hash = _one_register_value("NACHHER-SHA256")
    comparison_id = _one_register_value("THESENREGISTER-VERGLEICH-ID")

    def _register_rows(id_label: str, version_label: str, active_label: str,
                       status_label: str | None = None, successor_label: str | None = None):
        ids = re.findall(rf"(?im)^{re.escape(id_label)}:\s*([\w.:-]+)\s*$", thesis)
        versions = re.findall(rf"(?im)^{re.escape(version_label)}:\s*(\d+)\s*$", thesis)
        active = re.findall(rf"(?im)^{re.escape(active_label)}:\s*(YES|NO)\s*$", thesis)
        statuses = (re.findall(rf"(?im)^{re.escape(status_label)}:\s*([^\r\n]+?)\s*$", thesis)
                    if status_label else [])
        successors = (re.findall(rf"(?im)^{re.escape(successor_label)}:\s*([^\r\n]+?)\s*$", thesis)
                      if successor_label else [])
        return ids, versions, active, statuses, successors

    previous_ids, previous_versions, previous_active, _previous_statuses, _previous_successors = _register_rows(
        "VORHER-THESIS-ID", "VORHER-REGISTER-VERSION", "VORHER-THESIS-ACTIVE"
    )
    current_ids, current_versions, current_active, current_statuses, current_successors = _register_rows(
        "THESIS_ID", "REGISTER-VERSION", "THESIS_ACTIVE", "THESIS_STATUS", "THESIS_REPLACED_BY"
    )

    def _count(label: str) -> int | None:
        raw = _one_register_value(label)
        return int(raw) if raw is not None and re.fullmatch(r"\d+", raw) else None

    before_count = _count("VORHER_THESEN_COUNT")
    before_active_count = _count("VORHER_AKTIVE_THESEN")
    after_count = _count("NACHHER_THESEN_COUNT")
    after_active_count = _count("NACHHER_AKTIVE_THESEN")
    after_inactive_count = _count("NACHHER_INAKTIVE_THESEN")

    comparison_hash_valid = False
    if before_hash and after_hash and comparison_id:
        comparison_payload = {
            "previous_sha256": before_hash,
            "current_sha256": after_hash,
            "schema": "trading-radar-thesis-register-comparison-v1",
        }
        expected_comparison_id = hashlib.sha256(
            json.dumps(comparison_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        comparison_hash_valid = comparison_id == expected_comparison_id

    previous_rows_valid = bool(
        before_count is not None and before_active_count is not None
        and before_count > 0 and 0 <= before_active_count <= before_count
        and len(previous_ids) == len(previous_versions) == len(previous_active) == before_count
        and len(set(previous_ids)) == len(previous_ids)
        and all(int(version) >= 1 for version in previous_versions)
        and sum(value == "YES" for value in previous_active) == before_active_count
    )
    current_rows_valid = bool(
        after_count is not None and after_active_count is not None
        and after_count > 0 and 0 <= after_active_count <= after_count
        and len(current_ids) == len(current_versions) == len(current_active) == after_count
        and len(set(current_ids)) == len(current_ids)
        and all(int(version) >= 1 for version in current_versions)
        and sum(value == "YES" for value in current_active) == after_active_count
    )

    register_evidence_ok = bool(
        re.search(r"(?im)^THESENREGISTER-VERGLEICH:\s*PASS\s*$", thesis)
        and before_hash and re.fullmatch(r"[0-9a-f]{64}", before_hash)
        and after_hash and re.fullmatch(r"[0-9a-f]{64}", after_hash)
        and comparison_hash_valid
        and previous_rows_valid
        and current_rows_valid
    )
    if not register_evidence_ok:
        errors.append("M-05: Deterministischer Thesenregistervergleich mit PASS sowie Vorher-/Nachher-SHA256 fehlt.")
    if after_inactive_count is not None and current_rows_valid:
        actual_inactive = sum(value == "NO" for value in current_active)
        if after_inactive_count != actual_inactive:
            errors.append(
                "M-05: NACHHER_INAKTIVE_THESEN widerspricht dem Registerbestand "
                f"(gemeldet={after_inactive_count}, ermittelt={actual_inactive})."
            )
        if after_count is not None and after_active_count is not None and after_count != after_active_count + after_inactive_count:
            errors.append("M-05: NACHHER_THESEN_COUNT muss aktive plus inaktive Datensätze ergeben.")
    change_labels = ("THESEN_NEU", "THESEN_AKTUALISIERT", "THESEN_UNVERAENDERT", "THESEN_ARCHIVIERT")
    change_values = {}
    for label in change_labels:
        matches = re.findall(rf"(?im)^{label}:\s*([^\r\n]+)\s*$", thesis)
        if len(matches) != 1 or not matches[0].strip():
            errors.append(f"M-05: Deterministischer Änderungsnachweis {label} fehlt oder ist nicht eindeutig.")
        else:
            change_values[label] = matches[0].strip()
    if change_values and previous_rows_valid and current_rows_valid:
        def _change_ids(label: str) -> set[str] | None:
            raw = change_values.get(label, "").strip()
            if raw.upper() == "KEINE":
                return set()
            values = [item.strip() for item in raw.split(",")]
            if not values or any(not re.fullmatch(r"[\w.:-]+", item) for item in values):
                return None
            if len(values) != len(set(values)):
                return None
            return set(values)

        reported_changes = {
            label: _change_ids(label)
            for label in change_labels
        }
        previous_by_id = {
            thesis_id: (int(version), active == "YES")
            for thesis_id, version, active in zip(
                previous_ids, previous_versions, previous_active
            )
        }
        current_by_id = {
            thesis_id: (int(version), active == "YES")
            for thesis_id, version, active in zip(
                current_ids, current_versions, current_active
            )
        }
        expected_changes = {
            "THESEN_NEU": set(),
            "THESEN_AKTUALISIERT": set(),
            "THESEN_UNVERAENDERT": set(),
            "THESEN_ARCHIVIERT": set(),
        }
        semantic_errors = []
        dropped_ids = set(previous_by_id) - set(current_by_id)
        if dropped_ids:
            semantic_errors.append(
                "Vorherige Thesen wurden ohne Archivierung aus dem Nachregister entfernt: "
                               + ", ".join(sorted(dropped_ids))
            )
        if current_ids and len(current_statuses) != len(current_ids):
            semantic_errors.append(
                "Jede aktuelle These benötigt genau einen deterministischen THESIS_STATUS-Nachweis"
            )
        if current_ids and len(current_successors) != len(current_ids):
            semantic_errors.append(
                "Jede aktuelle These benötigt genau einen THESIS_REPLACED_BY-Nachweis (oder KEINE)"
            )
        current_status_by_id = (
            {thesis_id: canonicalize_thesis_status(status)
             for thesis_id, status in zip(current_ids, current_statuses)}
            if len(current_statuses) == len(current_ids) else {}
        )
        current_successor_by_id = dict(zip(current_ids, current_successors)) if len(current_successors) == len(current_ids) else {}
        for thesis_id, (current_version, current_active) in current_by_id.items():
            previous_record = previous_by_id.get(thesis_id)
            current_status = current_status_by_id.get(thesis_id, "").strip().upper()
            current_successor = current_successor_by_id.get(thesis_id, "").strip()
            if current_status not in CANONICAL_STATUSES and not (
                current_active is False and current_status in LEGACY_ARCHIVE_STATUSES
            ):
                semantic_errors.append(
                    f"These {thesis_id} besitzt einen nicht vertragskonformen Status {current_status!r}"
                )
            if current_status in TERMINAL_STATUSES and current_active:
                semantic_errors.append(
                    f"Terminale These {thesis_id} darf nicht als aktiv ausgewiesen werden"
                )
            if (
                current_status in CANONICAL_STATUSES - TERMINAL_STATUSES
                and not current_active
            ):
                semantic_errors.append(
                    f"Nichtterminale These {thesis_id} darf nicht archiviert sein"
                )
            if current_status == "ERSETZT":
                if (
                    not current_successor or current_successor.upper() == "KEINE"
                    or current_successor not in current_by_id
                    or not current_by_id.get(current_successor, (0, False))[1]
                ):
                    semantic_errors.append(
                        f"These {thesis_id}: ERSETZT benötigt eine vorhandene aktive replaced_by-Nachfolger-ID"
                    )
            elif current_successor.upper() != "KEINE":
                semantic_errors.append(
                    f"These {thesis_id}: replaced_by muss bei Status {current_status} als KEINE belegt sein"
                )
            if previous_record is None:
                if current_version != 1 or not current_active:
                    semantic_errors.append(
                        f"Neue These {thesis_id} muss aktiv mit Version 1 beginnen"
                    )
                if current_status != "NEU":
                    semantic_errors.append(f"Neue These {thesis_id} muss mit explizitem Status NEU belegt sein")
                expected_changes["THESEN_NEU"].add(thesis_id)
                continue
            previous_version, previous_active = previous_record
            if not previous_active and current_active:
                semantic_errors.append(
                    f"Archivierte These {thesis_id} darf nicht reaktiviert werden; neue These benötigt eine neue ID"
                )
            if current_status == "NEU":
                semantic_errors.append(f"Bestehende These {thesis_id} darf nicht erneut Status NEU tragen")
            if current_status in {"INVALIDIERT", "ERSETZT"} and current_active:
                semantic_errors.append(f"These {thesis_id} trägt terminalen Status {current_status}, ist aber weiterhin aktiv")
            if previous_active and not current_active:
                if current_status not in {"INVALIDIERT", "ERSETZT"}:
                    semantic_errors.append(
                        f"Aktive These {thesis_id} wurde ohne expliziten Status INVALIDIERT/ERSETZT archiviert"
                    )
                if current_status == "ERSETZT" and (
                    current_successor not in current_by_id
                    or not current_by_id.get(current_successor, (0, False))[1]
                ):
                    semantic_errors.append(
                        f"These {thesis_id}: ERSETZT benötigt eine aktive vorhandene Nachfolger-ID"
                    )
            if current_version == previous_version + 1:
                if not current_active:
                    if current_status not in {"INVALIDIERT", "ERSETZT"}:
                        semantic_errors.append(
                            f"Archivierte These {thesis_id} benötigt beim Versionsübergang einen expliziten terminalen Status"
                        )
                    else:
                        expected_changes["THESEN_ARCHIVIERT"].add(thesis_id)
                else:
                    expected_changes["THESEN_AKTUALISIERT"].add(thesis_id)
            elif current_version == previous_version:
                if previous_active and not current_active:
                    if current_status in {"INVALIDIERT", "ERSETZT"}:
                        expected_changes["THESEN_ARCHIVIERT"].add(thesis_id)
                    else:
                        semantic_errors.append(f"These {thesis_id} wurde ohne explizite Invalidierung archiviert")
                elif current_active:
                    expected_changes["THESEN_UNVERAENDERT"].add(thesis_id)
            else:
                semantic_errors.append(
                    f"These {thesis_id}: unplausibler Versionsübergang "
                    f"{previous_version} -> {current_version}"
                )
        if any(value is None for value in reported_changes.values()):
            semantic_errors.append("Änderungslisten enthalten ungültige oder doppelte IDs")
        else:
            for label in change_labels:
                if reported_changes[label] != expected_changes[label]:
                    semantic_errors.append(
                        f"{label} widerspricht dem Vorher-/Nachher-Register "
                        f"(gemeldet={sorted(reported_changes[label])}, "
                        f"ermittelt={sorted(expected_changes[label])})"
                    )
        if semantic_errors:
            errors.append(
                "M-05: Semantischer Thesenregistervergleich widersprüchlich: "
                + " | ".join(semantic_errors)
            )
    if no_thesis_update and change_values:
        if any(change_values.get(label, "").upper() != "KEINE"
               for label in ("THESEN_NEU", "THESEN_AKTUALISIERT", "THESEN_ARCHIVIERT")):
            errors.append("M-05: Bericht behauptet 'keine Änderung', Registervergleich weist aber neue/aktualisierte/archivierte Thesen aus.")
    def _m05_record_valid(record_id, record_version, record_status) -> bool:
        record_id = str(record_id or "").strip()
        record_status = canonicalize_thesis_status(record_status)
        if isinstance(record_version, bool):
            return False
        if isinstance(record_version, int):
            parsed_version = record_version
        elif isinstance(record_version, str) and re.fullmatch(r"\d+", record_version.strip()):
            parsed_version = int(record_version.strip())
        else:
            return False
        return bool(
            record_id and not is_placeholder_value(record_id)
            and parsed_version >= 1
            and record_status in CANONICAL_STATUSES
            and not is_placeholder_value(record_status)
        )

    # M-05 and M-07 share the canonical lifecycle enum; M-05 additionally
    # validates replacement links and the deterministic before/after evidence.
    m05_compact_rows = re.findall(
        r"(?im)^\s*[-*•]\s*([\w.:-]+)\s*\|\s*Version\s+(\d+)\s*"
        r"\|\s*Status\s+([^|\r\n]+)",
        thesis,
    )
    try:
        m05_payload = extract_thesis_payload(text)
        m05_payload_error = False
    except (TypeError, ValueError, json.JSONDecodeError):
        m05_payload = None
        m05_payload_error = True
    m05_structured_checks = []
    if m05_compact_rows:
        m05_structured_checks.append(
            all(_m05_record_valid(row_id, row_version, row_status)
                for row_id, row_version, row_status in m05_compact_rows)
        )
    if m05_payload_error:
        m05_structured_checks.append(False)
    elif m05_payload is not None:
        try:
            m05_records = (
                m05_payload.get("theses", [])
                if isinstance(m05_payload, dict) else []
            )
            records_by_id = {
                str(item.get("thesis_id", "")).strip(): item
                for item in m05_records
                if isinstance(item, dict) and str(item.get("thesis_id", "")).strip()
            } if isinstance(m05_records, list) else {}
            records_valid = (
                isinstance(m05_records, list) and bool(m05_records)
                and all(isinstance(item, dict) for item in m05_records)
                and len(records_by_id) == len(m05_records)
                and all(
                    _m05_record_valid(
                        item.get("thesis_id"),
                        item.get("version"),
                        item.get("status"),
                    )
                    for item in m05_records
                )
            )
            if records_valid:
                for item in m05_records:
                    item_status = canonicalize_thesis_status(item.get("status"))
                    if "replaced_by" not in item and item_status != "ERSETZT":
                        item["replaced_by"] = None
                    successor = item.get("replaced_by")
                    if item_status == "ERSETZT":
                        target = records_by_id.get(successor) if isinstance(successor, str) else None
                        if (
                            not isinstance(successor, str) or not successor.strip()
                            or successor != successor.strip()
                            or successor == item.get("thesis_id")
                            or target is None
                            or canonicalize_thesis_status(target.get("status")) in TERMINAL_STATUSES
                        ):
                            records_valid = False
                            break
                    elif successor is not None:
                        records_valid = False
                        break
            m05_structured_checks.append(bool(records_valid))
        except (TypeError, ValueError, json.JSONDecodeError):
            m05_structured_checks.append(False)
    if m05_structured_checks:
        m05_identity_valid = all(m05_structured_checks)
    else:
        m05_thesis_id = _m05_label_value(thesis, (r"Thesen-ID", r"thesis_id"))
        m05_version = _m05_label_value(thesis, (r"Version", r"version"))
        m05_status = _m05_label_value(thesis, (r"Status", r"status"))
        # A status field may carry an explanatory sentence after its canonical
        # status token (for example, "INVALIDIERT. Alle Thesen sind archiviert").
        # Validate the leading complete enum token, not the entire prose value.
        m05_status_prefix = re.match(
            r"(?i)^\s*("
            + "|".join(
                re.escape(value)
                for value in sorted(CANONICAL_STATUSES, key=len, reverse=True)
            )
            + r")(?=$|[\s.,;:])",
            str(m05_status or ""),
        )
        m05_status_value = (
            canonicalize_thesis_status(m05_status_prefix.group(1))
            if m05_status_prefix else m05_status
        )
        m05_version_match = re.fullmatch(r"\d+", str(m05_version or "").strip())
        m05_identity_valid = bool(
            m05_thesis_id and m05_version_match
            and _m05_record_valid(m05_thesis_id, m05_version_match.group(0), m05_status_value)
        )

    if not m05_identity_valid and not (no_thesis_update and register_evidence_ok):
        errors.append("M-05: Thesen-Update benötigt Thesen-ID, positive Version und zulässigen Status oder einen technisch belegten unveränderten Registervergleich.")
    # M-07 uses the same canonical lifecycle enum as the prompt, JSON validator
    # and M-05 evidence contract.
    if not (
        thesis_id and version_match and int(version_match.group(0)) >= 1 and status_ok
    ) and not (no_thesis_update and register_evidence_ok):
        if not thesis_id or not version_match or not status_ok:
            errors.append("M-07: Thesen-Identität, positive Version und zulässiger Status sind nicht vollständig belegt.")

    # M-08: validate each event record independently. A complete event must
    # not mask a second event that lacks its own time/zone/metric/period/value.
    events = _section_body(text, 3, SECTION_NAMES[2])
    event_labels = (
        (r"Uhrzeit", r"Zeit", r"Uhrzeit/Zeitzone"),
        (r"Zeitzone", r"Uhrzeit/Zeitzone"),
        (r"Kennzahl", r"Indikator"),
        (r"Berichtszeitraum", r"Zeitraum"),
    )
    observation_labels = (r"letzter Wert", r"Vorwert", r"Konsens", r"Istwert")
    no_relevant_events = bool(re.fullmatch(
        r"(?is)\s*(?:[-*•]\s*)?(?:Ereignisradar\s*:\s*)?"
        r"keine\s+(?:(?:relevanten|anstehenden)\s+)?ereignisse"
        r"(?:\s+im\s+[^.!?\r\n]+)?[.!]?\s*",
        events,
    ))

    def event_records(section_body):
        """Split bullet/numbered event entries; field-only bullets continue a record."""
        records = []
        current = []
        field_only = re.compile(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)?(?:\*\*)?"
            r"(?:Datum|Date|Event-ID|Event-Name|Uhrzeit/Zeitzone|Ereignis-Uhrzeit|Ereignis Uhrzeit|Uhrzeit|Zeit|Zeitzone|Kennzahl|Indikator|Berichtszeitraum|Zeitraum|"
            r"letzter Wert|Vorwert|Konsens|Istwert|Quelle|Source|Datenquelle|Betroffene These|"
            r"Szenarien(?:\s+(?:unter/entsprechend/über|unter|entsprechend|über|ueber)\s+Konsens)?|"
            r"(?:Unter|Entsprechend|Über|Ueber) (?:Konsens|Erwartung)(?:/Erwartung)?(?:\s*\([^:\r\n]*\))?(?:\s*/\s*[^:\r\n]+)?|"
            r"Unveränderter Zins(?:\s*/\s*Hold)?|"
            r"Zinsschritt\s*/\s*\d+\s*bp\s*(?:Hike|Cut)|"
            r"Zinsschritt(?:\s*\+?\d+\s*bp)?|Pause(?:\s*\([^)]*\))?|Hold|Hike|Reaktionskanäle|Wirkung|Auswirkung|Erwartung|"
            r"Bestätigung\s*/\s*Invalidierung|Bestaetigung\s*/\s*Invalidierung|"
            r"Bestätigung\s*/\s*Widerlegung|Bestaetigung\s*/\s*Widerlegung|"
            r"Was die These bestätigen/widerlegen würde|Wert-Provenienz|Ereigniswerte-Provenienz|Unverifizierter Vorwert|Unverifizierte Markterwartung|Quellenprüfung|Quellenpruefung|"
            r"Betroffene These\s*/\s*Assetklasse\s*/\s*(?:konkrete\s+)?offene Positionen|"
            r"Betroffene Thesen/Assetklassen/Positionen|"
            r"Szenarien(?:\s+(?:unter/entsprechend/über|unter|entsprechend|über|ueber)\s+Konsens)?)(?:\*\*)?\s*[:=](?:\*\*)?"
        )
        bullet = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)(.*)$")
        named_event = re.compile(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)?(?:Ereignis(?:[- ]Uhrzeit)?|Termin|Event)\s*[:=]"
        )
        compact_event_header = re.compile(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)[^|]+\|\s*20\d{2}-\d{2}-\d{2}"
            r"\s*\|\s*(?:[01]?\d|2[0-3]):[0-5]\d\b"
        )
        # Standalone all-caps labels such as "RELEVANTE EREIGNISSE" are
        # section preambles, not event records. Ignore them before the first
        # record boundary; once a record has started, keep its continuation
        # lines unchanged and validate all required fields as before.
        preamble_heading = re.compile(r"^[A-ZÄÖÜ0-9][A-ZÄÖÜ0-9 /&()_-]*$")

        def fomc_event_kind(value):
            """Return a conservative FOMC event identity; unknown kinds never merge."""
            if not re.search(r"(?i)\bFOMC\b", value):
                return None
            if re.search(
                r"(?i)\b(?:minutes|meeting\s+minutes|protokoll(?:s)?|sitzungsprotokoll)\b",
                value,
            ):
                return "minutes"
            # A decision record may also mention its associated press conference.
            if re.search(
                r"(?i)\b(?:zinsentscheid(?:ung)?|rate\s+decision|target\s+range|"
                r"fed\s+funds\s+rate|statement|geldpolitische\s+entscheidung)\b",
                value,
            ):
                return "decision"
            if re.search(r"(?i)\b(?:press\s+conference|pressekonferenz)\b", value):
                return "press_conference"
            return None

        section_lines = section_body.splitlines()
        has_named_event_records = any(
            named_event.match(line)
            or compact_event_header.match(line)
            or (bullet.match(line) and not field_only.match(line))
            or (
                (match := bullet.match(line))
                and re.match(r"(?i)^Ereignis[- ]Uhrzeit\s*[:=]", match.group(1).strip())
            )
            for line in section_lines
        )
        for line in section_lines:
            match = bullet.match(line)
            same_fomc_event = False
            if match and current:
                current_text = "\n".join(current)
                current_date = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", current_text)
                summary_date = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", match.group(1))
                current_kind = fomc_event_kind(current_text)
                summary_kind = fomc_event_kind(match.group(1))
                same_fomc_event = bool(
                    current_date and summary_date
                    and current_date.group(0) == summary_date.group(0)
                    and current_kind is not None
                    and current_kind == summary_kind
                )
            date_led_record = bool(
                match and not has_named_event_records
                and re.match(r"(?i)^Datum\s*[:=]", match.group(1).strip())
            )
            event_clock_header = bool(
                match and re.match(r"(?i)^Ereignis[- ]Uhrzeit\s*[:=]", match.group(1).strip())
            )
            starts_record = (
                ((bool(match) and (not field_only.match(line) or date_led_record)) and not same_fomc_event)
                or (bool(named_event.match(line)) and not field_only.match(line))
                or event_clock_header
            )
            if not current and not starts_record:
                if not line.strip() or preamble_heading.fullmatch(line.strip()):
                    continue
            if starts_record and current:
                records.append("\n".join(current).strip())
                current = []
            current.append(line)
        if current:
            records.append("\n".join(current).strip())
        records = [record for record in records if record]
        return records or ([section_body.strip()] if section_body.strip() else [])

    def field_ok(record, labels, timezone=False):
        label = r"(?:" + "|".join(labels) + r")"
        matches = list(re.finditer(
            rf"(?im)(?:^|[|;]\s*|\n)\s*(?:[-*•]\s+|\d+[.)]\s+)?"
            rf"(?:\*\*)?{label}(?:\*\*)?\s*[:=](?:\*\*)?\s*([^|;\r\n]+)",
            record,
        ))
        if not matches:
            return _is_explicit_unavailable(record, labels)
        for match in matches:
            value = match.group(1).strip().strip(". ")
            if re.fullmatch(
                r"(?i)(?:NICHT\s+VERFÜGBAR|nicht\s+verifizierbar|nicht\s+vorhanden|fehlt|unklar)(?:\s*\([^)]*\))?",
                value,
            ):
                continue
            if _MISSING_VALUE_RE.fullmatch(value):
                return False
            if timezone and not re.search(
                r"(?i)(?:\b(?:ET|EST|EDT|CT|CST|CDT|MT|MST|MDT|PT|PST|PDT|UTC|CET|CEST|GMT)\b|"
                r"\b(?:UTC|GMT)?[+-]\d{1,2}(?::?\d{2})?\b|"
                r"\b[A-Za-z_]+/[A-Za-z_+-]+(?:/[A-Za-z_+-]+)?\b)", value
            ):
                return False
        return True

    if not no_relevant_events:
        records = event_records(events)
        for event_index, record in enumerate(records, start=1):
            values_ok = all(
                field_ok(record, event_labels[i], timezone=(i == 1))
                for i in range(4)
            )
            observation_ok = any(
                _label_value(record, (label,)) is not None
                or _is_explicit_unavailable(record, (label,))
                for label in observation_labels
            )
            if not values_ok or not observation_ok:
                errors.append(
                    f"M-08: Ereignisdatensatz {event_index} benötigt eigene Uhrzeit, "
                    "Zeitzone, Kennzahl, Zeitraum und einen ausgewiesenen Wert/Konsens "
                    "oder expliziten Fehlstatus."
                )
    # M-09: isolate candidate records. A complete candidate must never supply
    # fields for another candidate via section-wide/global label searches.
    candidates = _section_body(text, 5, SECTION_NAMES[4])

    def split_candidate_records(section_body: str) -> list[str]:
        records: list[str] = []
        current: list[str] = []
        # Candidate boundaries are identity-based. Nested metadata bullets
        # (Sektor, Richtung, Datenstichtag, Quelle, ...) belong to the current
        # candidate and must never split it into synthetic records.
        identity_start = re.compile(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)?(?:\*\*)?"
            r"(?:Asset/Ticker|Ticker|Asset)(?:\*\*)?\s*[:=]"
        )
        def flush_candidate():
            nonlocal current
            candidate_text = "\n".join(current).strip()
            # Source inventories, section preambles and M-06 summaries are not
            # candidate records. A record starts only with its own identity key.
            if re.search(
                r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*)?(?:Asset/Ticker|Ticker|Asset)(?:\*\*)?\s*[:=]",
                candidate_text,
            ):
                records.append(candidate_text)
            current = []

        for line in section_body.splitlines():
            if re.match(
                r"(?i)^\s*(?:JETZT TECHNISCH PRÜFEN|AUF TRIGGER WARTEN|EREIGNIS ABWARTEN|"
                r"NICHT HANDELBAR|VERWERFEN\s*/\s*INVALIDIERT)\s*[:：]",
                line,
            ):
                if current:
                    flush_candidate()
                continue
            if re.fullmatch(r"(?i)\s*(?:keine kandidaten(?: in dieser gruppe)?|0 kandidaten|explizit leer|leer)[.!—-]*\s*", line):
                continue
            starts = bool(identity_start.match(line))
            if starts and current:
                flush_candidate()
            # Preserve original indentation and bullet markers: _label_value()
            # accepts them and they are useful forensic evidence in diagnostics.
            current.append(line)
        if current:
            flush_candidate()
        # The report's established one-candidate inline format is a single
        # record. Empty records are ignored, but an explicit no-candidate
        # declaration is handled separately below.
        return [record for record in records if record.strip()]

    def parse_number(value: str | None) -> float | None:
        if value is None or not _valid_numeric_value(value):
            return None
        cleaned = re.sub(r"^(?:EUR|USD|GBP|€|\$|£)\s*", "", value.strip(), flags=re.I)
        cleaned = re.sub(r"\s*(?:EUR|USD|GBP|€|\$|£|%|x|\b(?:Punkte|pts)\b)$", "", cleaned, flags=re.I).strip()
        cleaned = cleaned.replace(" ", "").replace("’", "").replace("'", "")
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(".", "").replace(",", ".") if cleaned.rfind(",") > cleaned.rfind(".") else cleaned.replace(",", "")
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")
        try:
            number = float(cleaned)
            return number if math.isfinite(number) else None
        except (ValueError, NameError):
            return None

    no_actionable_candidates = bool(re.search(
        r"(?im)^\s*(?:Keine belastbaren technischen Kandidaten|"
        r"Keine Kandidaten mit (?:belastbarem|konkretem) Setup|"
        r"Kein belastbarer technischer Kandidat)\b",
        candidates,
    ))
    allowed_candidate_status = re.compile(
        r"JETZT TECHNISCH PRÜFEN|AUF TRIGGER WARTEN|EREIGNIS ABWARTEN|"
        r"NICHT HANDELBAR|VERWERFEN\s*/\s*INVALIDIERT",
        re.IGNORECASE,
    )
    if not no_actionable_candidates:
        records = split_candidate_records(candidates)
        if not records:
            errors.append("M-09: Keine separat prüfbaren Kandidatendatensätze gefunden.")
        for candidate_index, record in enumerate(records, start=1):
            def field(labels: tuple[str, ...]) -> str | None:
                return _label_value(record, labels)

            asset = field((r"Asset/Ticker", r"Ticker", r"Asset"))
            trigger = field((r"Trigger", r"Bestätigung", r"Bestaetigung"))
            entry_text = field((r"Einstieg", r"Entry"))
            stop_text = field((r"Stop", r"Stop-Loss"))
            tp1_text = field((r"TP1", r"Ziel\s*1"))
            tp2_text = field((r"TP2", r"Ziel\s*2"))
            crv_text = field((r"CRV", r"Chance-Risiko"))
            counter = field((r"Gegenargument", r"Risiko"))
            rule_data = field((r"Regel-/Datenstatus", r"Regelstatus", r"Datenstatus"))
            source = field((r"Quelle", r"Source"))
            data_cutoff = field((r"Datenstichtag", r"Daten-Cut-?off", r"Datenstand"))
            status_ok = bool(allowed_candidate_status.search(record))
            nontradable = bool(re.search(r"NICHT HANDELBAR|VERWERFEN\s*/\s*INVALIDIERT", record, re.IGNORECASE))
            level_labels = (
                (r"Einstieg", r"Entry"),
                (r"Stop", r"Stop-Loss"),
                (r"TP1", r"Ziel\s*1"),
                (r"TP2", r"Ziel\s*2"),
                (r"CRV", r"Chance-Risiko"),
            )
            explicit_level_states = all(
                parse_number(field(labels)) is not None
                or _is_explicit_unavailable(record, labels)
                for labels in level_labels
            )
            trigger_present = bool(trigger) or _is_explicit_unavailable(record, (r"Trigger", r"Bestätigung", r"Bestaetigung"))
            required = (asset, trigger_present, counter, rule_data)
            # TP2 is optional at entry; CRV1 is measured against TP1.
            numeric_values = (entry_text, stop_text, tp1_text, crv_text)
            numeric_ok = all(parse_number(value) is not None for value in numeric_values)
            entry_num, stop_num = parse_number(entry_text), parse_number(stop_text)
            tp1_num, crv_num = parse_number(tp1_text), parse_number(crv_text)
            if nontradable:
                # A non-tradable/status-only record may correctly lack levels.
                # It must still name its asset, evidence/trigger, counterargument,
                # explicit non-tradable status, and explicitly account for every
                # unavailable numeric level. No trading math is run for it.
                if not all(required) or not status_ok or not explicit_level_states:
                    errors.append(
                        f"M-09: Nicht handelbarer Kandidat {candidate_index} benötigt Asset, "
                        "Trigger, Gegenargument, Regel-/Datenstatus und explizite numerische Werte "
                        "oder NICHT VERFÜGBAR für Einstieg/Stop/TP1/TP2/CRV."
                    )
                continue
            trigger_ok = _is_objectively_verifiable_trigger(trigger, data_cutoff, source)
            if not all((asset, trigger, entry_text, stop_text, tp1_text, crv_text, counter, rule_data)) or not numeric_ok or not status_ok or not trigger_ok:
                errors.append(
                    f"M-09: Kandidat {candidate_index} benötigt eigene Asset-/Trigger-/Einstiegs-/Stop-/TP-/CRV-/"
                    "Gegenargument-/Regelstatusfelder, Quelle und Datenstichtag; der Trigger muss eine "
                    "numerische Kurs-/Strukturbedingung enthalten. Zahlen müssen numerisch sein."
                )
                continue

            direction_text = field((r"Richtung", r"Side", r"Positionstyp")) or ""
            direction_value = direction_text.strip()
            # Accept a canonical direction token with one explanatory
            # parenthetical note, but never infer the token from arbitrary
            # trailing prose.
            explicit_direction = re.fullmatch(
                r"(?i)(long|short|kauf|verkauf|buy|sell)(?:\s*\(([^()\r\n]*)\))?",
                direction_value,
            )
            if explicit_direction:
                canonical_token = explicit_direction.group(1).casefold()
                note = explicit_direction.group(2) or ""
                opposite_tokens = (
                    {"long", "kauf", "buy"}
                    if canonical_token in {"short", "verkauf", "sell"}
                    else {"short", "verkauf", "sell"}
                )
                if any(
                    re.search(rf"(?i)\b{re.escape(token)}\b", note)
                    for token in opposite_tokens
                ):
                    explicit_direction = None
            unavailable_direction = re.fullmatch(
                r"(?i)(?:NICHT VERFÜGBAR|NICHT VERFUEGBAR|UNBEKANNT|FEHLT|UNKLAR|N/?A|NA)"
                r"(?:\s*\(([^\r\n]*)\))?",
                direction_value,
            )
            direction_is_unavailable = bool(unavailable_direction) or bool(re.fullmatch(
                r"(?i)keine Richtungsangabe in der Scannerquelle",
                direction_value,
            ))
            unavailable_note = unavailable_direction.group(1) if unavailable_direction else ""
            unavailable_note_has_direction = bool(re.search(
                r"(?i)\b(?:LONG|SHORT|KAUF|VERKAUF|BUY|SELL)\b",
                unavailable_note,
            ))
            if explicit_direction:
                direction_text = explicit_direction.group(1).casefold()
            elif direction_is_unavailable:
                # The unavailable marker does not neutralize an explicit
                # direction token embedded in its parenthetical note.
                direction_text = ""
            direction = direction_text.strip().casefold()
            is_short = direction in {"short", "verkauf", "sell"}
            is_long = direction in {"long", "kauf", "buy"}

            # Explicit direction is authoritative. Without one, infer direction
            # only from a fully consistent stop/TP1 geometry; never default to LONG.
            if direction_text.strip() and not (is_short or is_long):
                invalid_geometry = True
            else:
                invalid_geometry = False
                if not direction_text.strip():
                    if stop_num > entry_num and tp1_num < entry_num:
                        is_short = True
                    elif stop_num < entry_num and tp1_num > entry_num:
                        is_long = True
                    else:
                        invalid_geometry = True

            if is_long and (stop_num >= entry_num or tp1_num <= entry_num):
                invalid_geometry = True
            elif is_short and (stop_num <= entry_num or tp1_num >= entry_num):
                invalid_geometry = True
            if unavailable_note_has_direction:
                # A direction token inside an unavailable field is itself a
                # contradictory assertion, even if the price geometry agrees.
                invalid_geometry = True
            if (is_long or is_short) and not _objective_trigger_direction_matches(
                trigger, "LONG" if is_long else "SHORT"
            ):
                errors.append(
                    f"M-09: Kandidat {candidate_index} ({asset}) hat einen objektiven Trigger, "
                    "dessen Richtung nicht zur Handelsrichtung passt."
                )
                continue

            if invalid_geometry:
                errors.append(
                    f"M-09: Kandidat {candidate_index} ({asset}) hat eine unplausible "
                    f"Stop-/TP1-Lage bzw. Stop-Lage (Einstieg={entry_num:g}, Stop={stop_num:g}, "
                    f"TP1={tp1_num:g}, Richtung={direction_text or 'nicht angegeben'})."
                )
                continue

            if is_short:
                risk = stop_num - entry_num
                reward = entry_num - tp1_num
            else:
                risk = entry_num - stop_num
                reward = tp1_num - entry_num
            if risk <= 0:
                errors.append(f"M-09: Kandidat {candidate_index} ({asset}) hat kein positives Risiko zwischen Einstieg und Stop.")
                continue
            computed_crv = reward / risk
            if abs(computed_crv - crv_num) > max(0.35, abs(computed_crv) * 0.20):
                errors.append(
                    f"M-09: Kandidat {candidate_index} ({asset}) weist CRV={crv_num:g} aus, "
                    f"aus Einstieg/Stop/TP1 ergibt sich jedoch {computed_crv:.2f}."
                )
            if crv_num < 1 and re.search(r"JETZT TECHNISCH PRÜFEN", record, re.IGNORECASE):
                errors.append(f"M-09: Kandidat {candidate_index} ({asset}) hat CRV<1 und darf nicht als JETZT TECHNISCH PRÜFEN gelten.")

    # M-10: a concrete OHLCV issue and its candidate impact must both be stated.
    appendix = _section_body(text, 8, SECTION_NAMES[7])
    warning = _has_any(appendix, (
        r"OHLCV.*(?:fehlt|fehlend|missing|luecke|lücke|nicht verfügbar|veraltet)",
        r"(?:fehlt|fehlend|missing|luecke|lücke|nicht verfügbar|veraltet).*OHLCV",
    ))
    impact = _has_any(appendix, (
        r"Kandidat(?:en)?(?:[^\r\n]{0,100})(?:eingeschränkt|nicht prüfbar|nicht valide|gesperrt)",
        r"(?:eingeschränkt|nicht prüfbar|nicht valide|gesperrt)(?:[^\r\n]{0,100})Kandidat(?:en)?",
    ))
    clean_data = _has_any(appendix, (
        r"OHLCV[^\r\n]{0,100}(?:vollständig|vollstaendig|keine\s+(?:Daten)?lücken|keine\s+fehlenden\s+Daten)",
        r"(?:vollständig|vollstaendig|keine\s+(?:Daten)?lücken|keine\s+fehlenden\s+Daten)[^\r\n]{0,100}OHLCV",
    )) and _has_any(appendix, (
        r"Kandidat(?:en)?[^\r\n]{0,100}(?:nicht eingeschränkt|keine Einschränkung|unverändert valide)",
        r"(?:nicht eingeschränkt|keine Einschränkung|unverändert valide)[^\r\n]{0,100}Kandidat(?:en)?",
        # The report's established wording states that no technical OHLCV gaps
        # restrict the sector analysis. When paired with explicit complete
        # OHLCV coverage above, this is equivalent evidence of no candidate
        # restriction and must not be rejected as a false M-10 failure.
        r"keine\s+technischen\s+Datenlücken[^\r\n]{0,100}(?:Sektor-Analyse|Sektoranalyse)[^\r\n]{0,60}einschränken",
        r"keine\s+technischen\s+Datenluecken[^\r\n]{0,100}(?:Sektor-Analyse|Sektoranalyse)[^\r\n]{0,60}einschraenken",
    ))
    if not ((warning and impact) or clean_data):
        errors.append("M-10: OHLCV-Datenlücke/-veraltung und konkrete Auswirkung auf Kandidaten müssen ausgewiesen sein; bei lückenfreien Daten sind vollständige OHLCV-Abdeckung und fehlende Kandidateneinschränkung ausdrücklich zu nennen.")

    # M-03: four mutually exclusive state lists must be present and complete.
    state_names = ("VALID", "MISSING", "STALE", "INVALID")
    state_rows = {}
    for state_name in state_names:
        match = re.search(
            rf"(?im)^OHLCV-Symbole-{state_name}:\s*(.+?)\s*$",
            appendix,
        )
        if match:
            raw_values = match.group(1).strip()
            state_rows[state_name] = [] if raw_values.upper() == "KEINE" else [
                item.strip().upper() for item in raw_values.split(",") if item.strip()
            ]
    if len(state_rows) != 4:
        errors.append("M-03: vollständige OHLCV-Symbolzuordnung für VALID/MISSING/STALE/INVALID fehlt.")
    else:
        flattened = [ticker for values in state_rows.values() for ticker in values]
        if len(flattened) != len(set(flattened)):
            errors.append("M-03: mindestens ein OHLCV-Symbol ist mehreren Statusklassen zugeordnet.")
        counts_match = re.search(
            r"(?i)OHLCV-Qualitätsstatus:.*VALID=(\d+).*MISSING=(\d+).*STALE=(\d+).*INVALID=(\d+).*Summe=(\d+)/(\d+)",
            appendix,
        )
        if not counts_match:
            errors.append("M-03: OHLCV-Zustandszahlen mit Gesamtuniversum fehlen.")
        else:
            expected = [int(counts_match.group(i)) for i in range(1, 5)]
            actual = [len(state_rows[name]) for name in state_names]
            if actual != expected or sum(actual) != int(counts_match.group(6)):
                errors.append("M-03: OHLCV-Symbolzuordnung stimmt nicht mit den vier Zustandszahlen überein.")


    # M-04: comparable 1M/3M windows must be present for the market-rotation
    # comparison. Do not infer a ranking from qualitative or mismatched periods.
    executive = _section_body(text, 1, SECTION_NAMES[0])
    live_lines = [line for line in executive.splitlines()
                  if re.search(r"(?i)\bIndex\b", line)]
    # Executive summaries may pack several separately identified index
    # observations into one semicolon-delimited line. Count observations, not
    # physical lines, otherwise three valid index series are mistaken for one.
    comparable_index_observations = sum(
        len(re.findall(r"(?i)\bIndex\b", line))
        for line in live_lines
        if re.search(r"(?i)\b1M\b[^\r\n]*[-+]?\d", line)
        and re.search(r"(?i)\b3M\b[^\r\n]*[-+]?\d", line)
    )
    if comparable_index_observations < 2:
        errors.append("M-04: Relative-Stärke-Vergleich benötigt mindestens zwei Indexreihen mit vergleichbaren 1M- und 3M-Werten oder explizit begründeten Datenlücken.")
    rotation = _section_body(text, 4, SECTION_NAMES[3])
    if not re.search(r"(?i)Relative[- ]Stärke[- ]Matrix", rotation):
        errors.append("M-04: Relative-Stärke-Matrix für Indizes, Regionen, Sektoren und Anlageklassen fehlt.")
    # M-05: a generic 'no changes' sentence is not evidence of a deterministic
    # register comparison. Require stable IDs/versions and before/after hashes.
    thesis_evidence = re.search(
        r"(?is)THESENREGISTER-VERGLEICH\s*:\s*PASS.*?"
        r"(?:VORHER|PREVIOUS)[-_ ]SHA256\s*[:=]\s*[0-9a-f]{64}.*?"
        r"(?:NACHHER|CURRENT)[-_ ]SHA256\s*[:=]\s*[0-9a-f]{64}.*?"
        r"(?:(?:THESIS_ID|THESEN-ID)\s*[:=]\s*[\w.:-]+.*?"
        r"(?:VERSION|REGISTER-VERSION)\s*[:=]\s*\d+|"
        r"AKTIVE_THESEN\s*[:=]\s*0\b)",
        text,
    )
    if not thesis_evidence:
        errors.append("M-05: Deterministischer Thesenregistervergleich mit Vorher-/Nachher-SHA256, thesis_id und Version ist nicht belegt.")

    # M-07: every distinct nominal US-10Y Treasury observation must have
    # complete provenance on at least one line carrying that exact value.
    # Narrative repetitions of an already sourced value are not new observations.
    observation_records = []
    conflict_observation_records = []
    conflict_observation_groups = []
    snapshot_match = re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->",
        text,
    )
    snapshot_start = snapshot_match.start(1) if snapshot_match else -1
    snapshot_end = snapshot_match.end(1) if snapshot_match else -1
    line_offset = 0
    for raw_line in text.splitlines(keepends=True):
        in_live_snapshot = (
            snapshot_match is not None
            and line_offset >= snapshot_start
            and line_offset < snapshot_end
        )
        line_offset += len(raw_line)
        line = raw_line.rstrip("\r\n")
        # The marked live snapshot row is independently validated by
        # _validate_five_part_live_market_delta_consistency. It mirrors the
        # one canonical Zinsen/Renditen observation and must not be counted
        # as a second formal US-10Y publication.
        if in_live_snapshot and re.search(r"(?i)^\s*-\s*US-10J-Rendite\s*\(\^TNX\):", line):
            continue
        if _is_us10y_conflict_line(line):
            # Keep the role as part of the identity. Equal numeric values do
            # not make Makro and Live interchangeable provenance records.
            role_records = _us10y_conflict_observation_records(line)
            conflict_observation_records.extend(role_records)
            conflict_observation_groups.append(role_records)
            continue
        contextual = _is_run1270_us_curve_context(line)
        observation_records.extend(
            _us10y_observation_records(line, allow_run1270_context=contextual)
        )

    # The executive rates field is the single published US-10Y value. Source
    # comparisons are audit inputs, not additional report observations.
    canonical_rates_lines = [
        line for line in text.splitlines()
        if re.match(r"(?i)^\s*(?:[-*•]\s*)?Zinsen/Renditen\s*:", line)
    ]
    if len(canonical_rates_lines) != 1:
        errors.append(
            "M-07: Genau eine kanonische Zinsen/Renditen-Zeile mit einer US-10Y-Beobachtung ist erforderlich."
        )
    else:
        canonical_rates_records = _us10y_observation_records(canonical_rates_lines[0])
        if len(canonical_rates_records) != 1:
            errors.append(
                "M-07: Die kanonische Zinsen/Renditen-Zeile muss genau einen US-10Y-Wert enthalten."
            )
    formal_observation_records = [
        (value, line)
        for value, line in observation_records
        if not _is_narrative_placeholder_us10y_reference(line)
    ]
    if len(formal_observation_records) != 1:
        errors.append(
            "M-07: Im Bericht ist genau eine formale US-10Y-Beobachtung zulässig; "
            "weitere Quellenwerte gehören ausschließlich in den internen Laufnachweis."
        )
    elif canonical_rates_lines and formal_observation_records[0][1] != canonical_rates_lines[0]:
        errors.append(
            "M-07: Der einzige formale US-10Y-Wert muss in der kanonischen Zinsen/Renditen-Zeile stehen."
        )
    if conflict_observation_groups:
        errors.append(
            "M-07: Separate numerische Makro-/Live-Konfliktzeilen sind nicht zulässig; "
            "nur der kanonische Berichtswert darf als US-10Y-Beobachtung veröffentlicht werden."
        )

    value_bound_observation_records = list(observation_records) + [
        (value, line) for _role, value, line in conflict_observation_records
    ]
    distinct_treasury_values = sorted({
        value for value, _line in value_bound_observation_records
    })
    if observation_records or conflict_observation_records:
        # Paired Makro/Live conflict rows are value-bound source records too.
        # They must count here while still passing the stricter role check below.
        provenance_complete = all(
            any(
                observed_value == expected_value
                and _treasury_observation_has_complete_provenance(line)
                for observed_value, line in value_bound_observation_records
            )
            for expected_value in distinct_treasury_values
        )
        # Paired rows require exactly one complete record for each role.
        # Do not collapse by Decimal value: equal values still have two sources.
        def conflict_group_complete(role_records):
            roles = [role for role, _, _ in role_records]
            return (
                len(role_records) == 2
                and sorted(roles) == ["Live", "Makro"]
                and all(
                    _treasury_observation_has_complete_provenance(record)
                    for _, _, record in role_records
                )
            )

        conflict_roles_complete = all(
            conflict_group_complete(group)
            for group in conflict_observation_groups
        )
        if conflict_observation_groups:
            provenance_complete = provenance_complete and conflict_roles_complete
        provenance_labels = re.compile(
            r"(?i)(?:^|[|;(])\s*(?:Quelle|Source|Abrufzeit|Abrufzeitpunkt|"
            r"Retrieved(?:_At)?|Datenstand|Datenstichtag|Beobachtungsdatum|"
            r"Observation_Date|Einheit|Unit|Verzögerung|Verzoegerung|Delay(?:_Days)?)\s*[:=]"
        )
        # A source-like record with partial metadata must not be hidden by a
        # second complete line carrying the same numeric value. Plain narrative
        # repetitions without provenance fields remain harmless.
        # Do not use numeric equality as observation identity: two distinct
        # observations can share the same yield. Only a narrowly recognizable
        # explanatory prose reference may omit duplicate provenance; a formal
        # Treasury observation outside that context remains a gate failure.
        def repeated_same_yahoo_tnx_reference(observed_value, line):
            """Allow only an exact repeated ^TNX value already sourced on this row."""
            labels = list(_US10Y_EXPLICIT_LABEL_RE.finditer(line))
            if len(labels) < 2:
                return False
            last_label = labels[-1]
            value_match = _US10Y_VALUE_AFTER_LABEL_RE.match(
                line[last_label.end():last_label.end() + 100]
            )
            if not value_match:
                return False
            try:
                local_value = Decimal(value_match.group("value").replace(",", "."))
            except InvalidOperation:
                return False
            if local_value.normalize() != observed_value.normalize():
                return False
            cursor = last_label.end() + value_match.end()
            while cursor < len(line) and line[cursor].isspace():
                cursor += 1
            annotation = _balanced_parenthetical_span(line, cursor) if cursor < len(line) and line[cursor] == "(" else None
            narrative_date = None
            if annotation and re.fullmatch(
                r"(?i)\s*Yahoo\s+Finance(?:\s*\(\s*\^TNX\s*\))?(?:\s+Schlusskurs)?\s*",
                annotation[2],
            ):
                pass
            else:
                # A report may repeat the already sourced Yahoo close in a
                # narrative sentence as "... (^TNX) bei 5.02% per 2026-12-04".
                # Accept this only when both the exact value and date match a
                # separately complete Yahoo ^TNX observation elsewhere.
                ticker_context = line[last_label.end():last_label.end() + value_match.end()]
                date_match = re.match(
                    r"(?i)per\s+(?P<date>\d{4}-\d{2}-\d{2})\b",
                    line[cursor:],
                )
                if not (
                    re.search(r"(?i)\^TNX", ticker_context)
                    and date_match
                ):
                    return False
                narrative_date = date_match.group("date")
            return any(
                other_value.normalize() == observed_value.normalize()
                and _treasury_observation_has_complete_provenance(other_line)
                and re.search(
                    r"(?i)Yahoo\s+Finance\s*\(\s*\^TNX\s*\)",
                    _us10y_provenance_fields(other_line)[0].get("source", ""),
                )
                and (
                    narrative_date is None
                    or _us10y_provenance_fields(other_line)[0].get("observed") == narrative_date
                )
                for other_value, other_line in observation_records
                if other_line != line
            )


        partial_source_records = []
        for observed_value, line in observation_records:
            if not provenance_labels.search(line) or _treasury_observation_has_complete_provenance(line):
                continue
            _fields, conflicts = _us10y_provenance_fields(line)
            # Placeholder provenance must belong to this exact observation.
            # Searching the full prefix line can otherwise borrow the five
            # placeholder fields from an earlier US-10Y label.
            placeholder_value_re = re.compile(
                r"(?i)^(?:NICHT\s+VERF(?:Ü|UE)GBAR|NICHT\s+VERFUEGBAR|"
                r"NICHT\s+BEKANNT|UNBEKANNT|FEHLT|OFFEN|UNKNOWN|"
                r"NOT\s+AVAILABLE|N/?A|TBD|NONE|NULL)(?:\s*\([^()\r\n]*\))?$"
            )
            required_placeholder_fields = {
                "source", "retrieved", "observed", "unit", "delay"
            }
            placeholder_only = (
                required_placeholder_fields.issubset(_fields)
                and all(
                    placeholder_value_re.fullmatch(str(_fields[key]).strip())
                    for key in required_placeholder_fields
                )
                and not (conflicts - {"MALFORMED"})
            )
            # Exempt only clearly abbreviated explanatory prose references.
            # Never infer identity from an equal numeric value: a second
            # formal US-10Y Treasury observation needs its own provenance.
            if not (
                (placeholder_only and _is_narrative_placeholder_us10y_reference(line))
                or repeated_same_yahoo_tnx_reference(observed_value, line)
            ):
                partial_source_records.append(line)
        provenance_complete = provenance_complete and not partial_source_records
        explicit_open = any(
            re.search(r"(?i)QUELLENKONFLIKT\s*:\s*OFFEN", line)
            and "US-10Y" in line.upper()
            for line in text.splitlines()
        )
        if not provenance_complete:
            suffix = " Der Konflikt ist ausdrücklich offen ausgewiesen." if explicit_open else ""
            errors.append(
                "M-07: Jede abweichende 10Y-Treasury-Beobachtung benötigt separat "
                "Quelle, Abrufzeit, Datenstichtag, Einheit und Verzögerung; "
                "eine offene Konfliktmarkierung ersetzt diese Provenienz nicht."
                + suffix
            )


    # M-04: Relative strength must use comparable 1M/3M windows and a common cutoff.
    rotation = _section_body(text, 4, SECTION_NAMES[3])
    if rotation:
        if not re.search(r"(?i)(?:Relative[- ]Stärke|Kapitalrotation).{0,100}(?:Matrix|Vergleich|Ranking)", rotation):
            errors.append("M-04: Relative-Stärke-/Kapitalrotationsvergleich fehlt.")
        for window in ("1M", "3M"):
            if not re.search(rf"(?i)\b{window}\b", rotation):
                errors.append(f"M-04: Vergleichsfenster {window} fehlt im Assetklassenvergleich.")
        if not re.search(r"(?i)(?:gemeinsamer\s+)?Datenstichtag\s*[:=]", rotation):
            errors.append("M-04: gemeinsamer Datenstichtag des Relative-Stärke-Vergleichs fehlt.")
        rotation_concepts = {
            "Gewinner": r"(?:Gewinner|Spitzenreiter)",
            "Verlierer": r"(?:Verlierer|Nachzügler|Nachzuegler)",
            "Divergenz": r"Divergenz",
        }
        for concept, aliases in rotation_concepts.items():
            if not re.search(rf"(?i){aliases}", rotation):
                errors.append(f"M-04: {concept} im vergleichbaren Rotationsbild nicht ausgewiesen.")
        group_aliases = {
            "Regionen": {"regionen", "region"},
            "Indizes": {"indizes", "index"},
            "Sektoren": {"sektoren", "sektor"},
            "Anlageklassen": {"anlageklassen", "assetklassen"},
        }
        category_heading = re.compile(
            r"(?i)^\s*(?:[-*•]\s*)?(?:\*\*)?"
            r"(Regionen|Region|Indizes|Index|Sektoren|Sektor|Anlageklassen|Assetklassen)"
            r"(?:\*\*)?\s*(?:\([^\r\n]*\)\s*)?[:：]\s*(.*)$"
        )
        headings = []
        for line_no, line in enumerate(rotation.splitlines()):
            match = category_heading.match(line)
            if match:
                label = match.group(1).casefold()
                canonical = next(
                    name for name, aliases in group_aliases.items() if label in aliases
                )
                headings.append((line_no, canonical, match.group(2)))
        rotation_lines = rotation.splitlines()
        for group in group_aliases:
            matching = [item for item in headings if item[1] == group]
            if not matching:
                errors.append(f"M-04: {group} fehlen als eigener Vergleichsbereich.")
                continue
            # Each category is a bounded block: heading text plus all following
            # rows until the next category heading. This supports both legacy
            # inline summaries and current multi-row Markdown matrices.
            blocks = []
            for line_no, _canonical, inline_value in matching:
                later = [h[0] for h in headings if h[0] > line_no]
                block_end = min(later) if later else len(rotation_lines)
                block_lines = ([inline_value] if inline_value.strip() else [])
                block_lines.extend(rotation_lines[line_no + 1:block_end])
                blocks.append(block_lines)
            comparable = any(
                re.search(r"(?i)\b1M\b[^\r\n]*?[-+]?\d", line)
                and re.search(r"(?i)\b3M\b[^\r\n]*?[-+]?\d", line)
                for block in blocks for line in block
            )
            unavailable = any(
                re.search(
                    r"(?i)NICHT VERFÜGBAR[^\r\n]*(?:Datenlücke|keine vergleichbaren Reihen|Daten fehlen|keine Vergleichsdaten|"
                    r"kein aktueller gemeinsamer Adj-Close-Stichtag|Adj Close fehlt|"
                    r"ungültige gemeinsame Adj-Close-Werte|weniger als \d+ vorherige gemeinsame Sitzungen)",
                    line,
                )
                for block in blocks for line in block
            )
            if not (comparable or unavailable):
                errors.append(
                    f"M-04: {group} benötigen vergleichbare 1M-/3M-Werte "
                    "oder eine konkrete Datenlücke innerhalb ihres Matrixblocks."
                )


    # M-06: candidate sources, confirmed setups, watchlist and rejected candidates
    # must be distinguishable. A source count is not a candidate count.
    candidate_section = _section_body(text, 5, SECTION_NAMES[4])
    if candidate_section:
        from trading_radar_five_part import _mask_fenced_code
        candidate_section = _mask_fenced_code(candidate_section)
        if not re.search(r"(?i)Kandidatenquellen\s*:", candidate_section):
            errors.append("M-06: Verfügbare Kandidatenquellen müssen mit Quelle/Bestand nachvollziehbar ausgewiesen werden.")
        group_matches = _m06_find_candidate_group_headings(candidate_section)
        required_group_labels = {
            "bestätigte Setups", "Watchlist", "verworfene Kandidaten",
        }
        found_group_labels = {label for label, _ in group_matches}
        group_counts = {label: sum(1 for current, _ in group_matches if current == label)
                        for label in required_group_labels}
        for duplicate_label, duplicate_count in group_counts.items():
            if duplicate_count > 1:
                errors.append(
                    f"M-06: Bereich '{duplicate_label}' ist mehrfach ausgewiesen ({duplicate_count})."
                )
        for missing_label in sorted(required_group_labels - found_group_labels):
            errors.append(
                f"M-06: Abschnitt 5 muss den Bereich '{missing_label}' separat ausweisen (auch explizit leer)."
            )
        # A ticker may appear once per status group. Duplicate source rows are
        # consolidated upstream and retained as multiple Quellzeile references.
        for label, match in group_matches:
            later_starts = [other.start() for _, other in group_matches if other.start() > match.start()]
            group_end = min(later_starts) if later_starts else len(candidate_section)
            group_body = candidate_section[match.end():group_end]
            candidate_lines = re.findall(
                r"(?im)^\s*[-•]?\s*(?:Asset/Ticker|Name|Ticker|Symbol):\s*[^|\r\n]*?\(([A-Z0-9.^=_/-]{2,30})\)([^\r\n]*)",
                group_body,
            )
            # Ticker alone is not a candidate identity: one instrument may have
            # several independent setups. The producer emits a stable Setup-ID.
            # Legacy reports without Setup-ID retain the conservative ticker key.
            identities = []
            for ticker, tail in candidate_lines:
                setup_match = re.search(r"(?i)Setup-ID\s*:\s*([^|;]+)", tail)
                setup_id = re.sub(r"\s+", " ", setup_match.group(1)).strip().casefold() if setup_match else ""
                identities.append((ticker.upper(), setup_id or "<legacy-ticker-only>"))
            if len(identities) != len(set(identities)):
                errors.append(f"M-06: Doppelte Kandidatenidentität im Bereich '{label}' ist nicht konsolidiert.")
        for label, match in group_matches:
            later = [other.start() for _, other in group_matches if other.start() > match.start()]
            end = min(later) if later else min(len(candidate_section), match.end() + 1600)
            content = candidate_section[match.end():end].strip(" :|;.-\n\r")
            explicit_empty = bool(re.search(
                r"(?i)(?:keine|0)\s+(?:bestätigten?\s+)?(?:setups?|kandidaten?|watchlist-einträge|verworfenen kandidaten)|leer|nicht vorhanden",
                content[:400],
            ))
            if len(re.sub(r"\W", "", content)) < 1:
                errors.append(f"M-06: Bereich '{label}' ist leer.")
            elif explicit_empty:
                if not re.search(r"(?i)(?:Begründung|Grund|weil|Datenlücke|keine belastbaren Trigger|nicht ableitbar)\s*[:=]?", content):
                    errors.append(f"M-06: Nullmeldung für '{label}' benötigt eine konkrete Begründung.")
            else:
                has_identity = bool(re.search(r"(?i)(?:Ticker|Symbol|Name)\s*[:=]", content))
                has_source = bool(re.search(r"(?i)(?:Quelle|Source)\s*[:=]", content))
                has_reason = bool(re.search(r"(?i)(?:Begründung|Grund|Setup|Status)\s*[:=]", content))
                trigger_match = re.search(
                    r"(?i)(?:Trigger|Kurslevel|Strukturlevel|Auslöser)\s*[:=]\s*([^|;\r\n]+)",
                    content,
                )
                trigger_text = trigger_match.group(1).strip() if trigger_match else None
                cutoff_match = re.search(r"(?i)Datenstichtag\s*[:=]\s*(\d{4}-\d{2}-\d{2})", content)
                source_match = re.search(r"(?i)(?:Quelle|Source)\s*[:=]\s*([^|;\r\n]+)", content)
                direction_match = re.search(r"(?i)Richtung\s*[:=]\s*(LONG|SHORT|KAUF|VERKAUF|BUY|SELL)\b", content)
                has_trigger = _is_objectively_verifiable_trigger(
                    trigger_text,
                    cutoff_match.group(1) if cutoff_match else None,
                    source_match.group(1) if source_match else None,
                ) and bool(direction_match) and _objective_trigger_direction_matches(
                    trigger_text, direction_match.group(1) if direction_match else None
                )
                if not (has_identity and has_source and has_reason and (has_trigger or label.casefold() == "verworfene kandidaten")):
                    errors.append(f"M-06: Einträge in '{label}' benötigen Identität, Quelle, Begründung/Status und bei Watchlist/Setups einen überprüfbaren Trigger.")

        # A source-level status such as "valide" is not a technical confirmation.
        # The compact confirmed-setups summary must carry the evidence required
        # by Zielarchitektur v2.1; otherwise it may only remain a scanner candidate.
        confirmed_heading = re.search(
            r"(?im)^\s*(?:BESTÄTIGTE\s+SETUPS|FREIGEGEBENE\s+SETUPS)\s*:",
            candidate_section,
        )
        if confirmed_heading:
            next_heading = re.search(
                r"(?im)^\s*(?:WATCHLIST|VERWORFENE\s+KANDIDATEN|ABGELEHNTE\s+KANDIDATEN)\s*:",
                candidate_section[confirmed_heading.end():],
            )
            confirmed_end = (confirmed_heading.end() + next_heading.start()) if next_heading else len(candidate_section)
            confirmed_body = candidate_section[confirmed_heading.end():confirmed_end]
            explicit_no_confirmed_setups = bool(re.search(
                r"(?i)(?:keine\s+bestätigten\s+setups|0\s+bestätigte\s+setups)\b",
                confirmed_body,
            ))
            summary_starts = [
                match.start() for match in re.finditer(
                    r"(?im)^\s*(?:[-*•]\s*)?(?:Name|Asset/Ticker|Ticker)\s*:",
                    confirmed_body,
                )
            ]
            if explicit_no_confirmed_setups and summary_starts:
                errors.append(
                    "M-06: BESTÄTIGTE SETUPS meldet null Setups, enthält aber zugleich Setup-Datensätze."
                )
            if not explicit_no_confirmed_setups:
                summary_records = [
                    confirmed_body[start:(summary_starts[index + 1] if index + 1 < len(summary_starts) else len(confirmed_body))].strip()
                    for index, start in enumerate(summary_starts)
                ]
                if not summary_records:
                    errors.append("M-06: BESTÄTIGTE SETUPS enthält keine einzeln prüfbaren Datensätze.")
                required_confirmation_fields = {
                    "Setup-ID": r"Setup-ID\s*:",
                    "Quelle": r"Quelle\s*:",
                    "Richtung": r"Richtung\s*:",
                    "These": r"(?:Verknüpfte\s+These|Thesen-ID)\s*:",
                    "technische Bestätigung": r"Technische\s+Bestätigung\s*:",
                    "Daten-Cut-off": r"(?:Datenstichtag|Daten-Cut-?off)\s*:",
                    "Einstieg": r"Einstieg\s*:",
                    "Stop": r"Stop\s*:",
                    "CRV": r"CRV\s*:",
                    "Gegenargument": r"Gegenargument\s*:",
                    "Datenlücken": r"Datenlücken?\s*:",
                    "Regelstatus": r"Regel-/Datenstatus\s*:",
                }
                for index, record in enumerate(summary_records, 1):
                    missing_fields = [
                        field for field, pattern in required_confirmation_fields.items()
                        if not re.search(pattern, record, re.I)
                    ]
                    if missing_fields:
                        errors.append(
                            f"M-06: Bestätigtes Setup {index} ist nicht technisch nachgewiesen; "
                            "fehlende Felder: " + ", ".join(missing_fields)
                        )
                        continue
                    technical = _label_value(record, (r"Technische\s+Bestätigung",))
                    if not technical or not re.search(r"(?i)^(?:BESTÄTIGT|CONFIRMED)\b", technical.strip()):
                        errors.append(f"M-06: Bestätigtes Setup {index} hat keine explizite technische Bestätigung.")
                    direction = _label_value(record, (r"Richtung",))
                    if not direction or direction.strip().upper() not in {"LONG", "SHORT"}:
                        errors.append(f"M-06: Bestätigtes Setup {index} hat keine gültige Handelsrichtung LONG/SHORT.")
                    elif not _objective_trigger_direction_matches(
                        _label_value(record, (r"Trigger",)), direction
                    ):
                        errors.append(f"M-06: Bestätigtes Setup {index} hat einen Trigger, der der Handelsrichtung widerspricht oder nicht zugeordnet werden kann.")
                    thesis_value = _label_value(record, (r"Verknüpfte\s+These", r"Thesen-ID"))
                    if not thesis_value or _MISSING_VALUE_RE.fullmatch(thesis_value.strip()):
                        errors.append(f"M-06: Bestätigtes Setup {index} ist keiner belastbaren These zugeordnet.")
                    cutoff = _label_value(record, (r"Datenstichtag", r"Daten-Cut-?off"))
                    if not cutoff or not re.search(r"\d{4}-\d{2}-\d{2}", cutoff):
                        errors.append(f"M-06: Bestätigtes Setup {index} hat keinen ISO-Datenstichtag.")
                    for price_label in ("Einstieg", "Stop"):
                        price = _label_value(record, (price_label,))
                        if not price or not _valid_numeric_value(price):
                            errors.append(f"M-06: Bestätigtes Setup {index} hat keinen numerischen {price_label}.")
                        else:
                            try:
                                numeric_price = price.strip().replace(",", ".").replace("€", "").replace("USD", "").strip()
                                if float(numeric_price) <= 0:
                                    errors.append(f"M-06: Bestätigtes Setup {index} hat einen nicht-positiven {price_label}.")
                            except ValueError:
                                errors.append(f"M-06: Bestätigtes Setup {index} hat einen ungültigen {price_label}.")
                    crv_value = _label_value(record, (r"CRV",))
                    if not crv_value or not _valid_numeric_value(crv_value):
                        errors.append(f"M-06: Bestätigtes Setup {index} hat kein numerisches CRV.")
                    else:
                        numeric_crv = crv_value.strip().replace(",", ".").lower().removesuffix("x")
                        try:
                            if float(numeric_crv) < 1.0:
                                errors.append(f"M-06: Bestätigtes Setup {index} unterschreitet CRV1 >= 1.")
                        except ValueError:
                            errors.append(f"M-06: Bestätigtes Setup {index} hat ein ungültiges CRV.")


    # The first page must show the exact confirmed-setup count from section 5.
    executive_setup_lines = re.findall(
        r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*)?Setup-Status(?:\*\*)?\s*:\s*([^\r\n]+)",
        _section_body(text, 1, SECTION_NAMES[0]),
    )
    confirmed_count = None
    if candidate_section:
        confirmed_heading_for_count = re.search(
            r"(?im)^\s*(?:BESTÄTIGTE\s+SETUPS|FREIGEGEBENE\s+SETUPS)\s*:",
            candidate_section,
        )
        if confirmed_heading_for_count:
            confirmed_tail = candidate_section[confirmed_heading_for_count.end():]
            next_summary = re.search(r"(?im)^\s*(?:WATCHLIST|VERWORFENE\s+KANDIDATEN|ABGELEHNTE\s+KANDIDATEN)\s*:", confirmed_tail)
            confirmed_body_for_count = confirmed_tail[:next_summary.start()] if next_summary else confirmed_tail
            explicit_zero = bool(re.search(r"(?i)\b0\s+bestätigte\s+Setups\b|\bkeine\s+bestätigten\s+Setups\b", confirmed_body_for_count))
            if explicit_zero:
                confirmed_count = 0
            else:
                confirmed_count = len(re.findall(r"(?im)^\s*(?:[-*•]\s*)?(?:Name|Asset/Ticker|Ticker)\s*:", confirmed_body_for_count))
    if len(executive_setup_lines) != 1:
        errors.append("M-06: Setup-Status mit bestätigter Setup-Anzahl muss auf der ersten Reportseite genau einmal erscheinen.")
    elif confirmed_count is not None:
        front_count_match = re.search(r"(?i)\b(\d+)\s+bestätigte\s+Setups\b", executive_setup_lines[0])
        if not front_count_match or int(front_count_match.group(1)) != confirmed_count:
            errors.append(
                f"M-06: Setup-Status auf der ersten Reportseite widerspricht Abschnitt 5 (erwartet {confirmed_count})."
            )

    # Legacy three-scenario content validation was retired in Phase 4.
    # The canonical MAKROPHASE block is validated in validate_report().

    _validate_live_benchmark_completeness(benchmark, errors)


# M-02 source calendars are intentionally independent of the host's local
# timezone. Cboe VIX RTH ends at 16:15 ET; the published 2026/2027 Cboe
# holiday schedule specifies 13:00 ET on its early-close dates. Yahoo labels
# DX-Y.NYB as an ICE Futures delayed quote and timestamps its daily close at
# 16:59:59 ET; the ICE DX futures session ends at 17:00 ET. This gate validates
# the Yahoo feed's daily bar, not the separate ICE Data Indices DXY series,
# which has a different published calculation window. Full ICE closures below
# come from its 2026/2027 Currency/Index holiday calendars. Modified-hours ICE
# sessions are conservatively accepted only after 17:00 ET.
# Sources: cboe.com/about/hours/us-options/; finance.yahoo.com/quote/DX-Y.NYB/history/;
# ice.com/products/194/US-Dollar-Index-USDX-Futures;
# ICE Futures U.S. 2027 holiday calendar:
# ice.com/publicdocs/futures_us/exchange_notices/ICE_Futures_US_Exchange_Notice-2027_Holiday_Calendar_20260604.pdf.
_M02_NEW_YORK = ZoneInfo("America/New_York")
_M02_CBOE_EARLY_CLOSE_DATES = frozenset({
    "2026-11-27", "2026-12-24", "2027-11-26",
})
_M02_ICE_USDX_CLOSED_DATES = frozenset({
    "2026-01-01", "2026-12-25",
    "2027-01-01", "2027-12-24",
})
_M02_CALENDAR_START = datetime.date(2026, 1, 1)
_M02_CALENDAR_END = datetime.date(2028, 1, 3)


def _m02_expected_vix_session_date(at: datetime.datetime) -> datetime.date | None:
    """Latest completed VIX daily session at an aware instant (Cboe/XNYS)."""
    if at.tzinfo is None or at.utcoffset() is None:
        return None
    local_date = at.astimezone(_M02_NEW_YORK).date()
    if not (_M02_CALENDAR_START <= local_date <= _M02_CALENDAR_END):
        return None
    try:
        import exchange_calendars as exchange_cal
        calendar = exchange_cal.get_calendar(
            "XNYS", start=_M02_CALENDAR_START.isoformat(),
            end=_M02_CALENDAR_END.isoformat(),
        )
        for session, row in reversed(list(calendar.schedule.iterrows())):
            session_date = session.date()
            if session_date > local_date:
                continue
            cash_close_local = row["close"].to_pydatetime().astimezone(_M02_NEW_YORK)
            if session_date.isoformat() in _M02_CBOE_EARLY_CLOSE_DATES:
                # Cboe's published holiday schedule gives a 13:00 ET close.
                if cash_close_local.time() != datetime.time(13, 0):
                    return None
                vix_close_local = datetime.datetime.combine(
                    session_date, datetime.time(13, 0), tzinfo=_M02_NEW_YORK
                )
            else:
                # Normal VIX RTH closes at 16:15 ET. Unknown shortened sessions
                # fail closed rather than borrowing the NYSE close or inventing
                # a Cboe close time.
                if cash_close_local.time() != datetime.time(16, 0):
                    return None
                vix_close_local = datetime.datetime.combine(
                    session_date, datetime.time(16, 15), tzinfo=_M02_NEW_YORK
                )
            if vix_close_local <= at.astimezone(_M02_NEW_YORK):
                return session_date
    except Exception:
        return None
    return None


def _m02_expected_dxy_session_date(at: datetime.datetime) -> datetime.date | None:
    """Latest completed Yahoo DX-Y.NYB daily bar at an aware instant.

    Yahoo labels the quote close at 16:59:59 America/New_York; the check uses
    17:00 ET as the completion boundary for that Yahoo daily bar. ICE's
    2026/2027 calendars distinguish currency/index contracts from US cash
    equities: Veterans Day and several US holidays remain sessions. Only the
    explicitly listed full closures are skipped. Outside the published calendar
    window the gate fails closed rather than extrapolating holidays.
    """
    if at.tzinfo is None or at.utcoffset() is None:
        return None
    local = at.astimezone(_M02_NEW_YORK)
    if not (_M02_CALENDAR_START <= local.date() <= _M02_CALENDAR_END):
        return None
    candidate = local.date()
    while candidate >= _M02_CALENDAR_START:
        iso_date = candidate.isoformat()
        if candidate.weekday() < 5 and iso_date not in _M02_ICE_USDX_CLOSED_DATES:
            regular_close = datetime.datetime.combine(
                candidate, datetime.time(17, 0), tzinfo=_M02_NEW_YORK
            )
            if regular_close <= local:
                return candidate
        candidate -= datetime.timedelta(days=1)
    return None


def _m02_expected_common_session_date(at: datetime.datetime) -> datetime.date | None:
    """Latest common completed daily-close date for VIX and ICE USDX."""
    vix_date = _m02_expected_vix_session_date(at)
    dxy_date = _m02_expected_dxy_session_date(at)
    if vix_date is None or dxy_date is None:
        return None
    return min(vix_date, dxy_date)


def _is_objectively_verifiable_trigger(trigger: str | None, data_cutoff: str | None, source: str | None) -> bool:
    """Require a source-bound, dated numeric price/structure condition.

    Setup labels such as "Pullback-Zone" or "Breakout" describe a pattern but
    are not independently testable trigger conditions. The comparator and
    reference level must be explicit; no threshold is inferred here.
    """
    trigger_text = str(trigger or "").strip()
    cutoff_text = str(data_cutoff or "").strip()
    source_text = str(source or "").strip()
    if (
        not trigger_text
        or not source_text
        or _MISSING_VALUE_RE.fullmatch(source_text)
        or re.match(r"(?i)^(?:NICHT VERFÜGBAR|FEHLT|UNBEKANNT|UNKLAR)\b", source_text)
    ):
        return False
    if not re.search(r"\d{4}-\d{2}-\d{2}", cutoff_text):
        return False
    date_match = re.search(r"\d{4}-\d{2}-\d{2}", cutoff_text)
    try:
        datetime.date.fromisoformat(date_match.group(0))
    except (TypeError, ValueError):
        return False
    level_match = re.search(
        r"(?i)(?:>=|<=|>|<|\büber\b|\boberhalb(?:\s+von)?\b|"
        r"\bunter\b|\bunterhalb(?:\s+von)?\b)\s*"
        r"(?P<level>[+-]?\d+(?:[.,]\d+)?)(?=$|[\s,;|.)])",
        trigger_text,
    )
    if not level_match:
        return False
    try:
        level = float(level_match.group("level").replace(",", "."))
    except (TypeError, ValueError):
        return False
    return math.isfinite(level) and level > 0


def _objective_trigger_direction_matches(trigger: str | None, direction: str | None) -> bool:
    """Check only the sign of an explicitly stated trigger comparator."""
    match = re.search(
        r"(?i)(>=|>|<=|<|\büber\b|\boberhalb(?:\s+von)?\b|\bunter\b|\bunterhalb(?:\s+von)?\b)\s*"
        r"[+-]?\d+(?:[.,]\d+)?(?=$|[\s,;|.)])",
        str(trigger or ""),
    )
    if not match:
        return False
    token = match.group(1).casefold()
    direction_value = str(direction or "").strip().casefold()
    long_direction = direction_value in {"long", "kauf", "buy"}
    short_direction = direction_value in {"short", "verkauf", "sell"}
    upward = token in {">", ">=", "über", "oberhalb", "oberhalb von"}
    downward = token in {"<", "<=", "unter", "unterhalb", "unterhalb von"}
    return (upward and long_direction) or (downward and short_direction)


def _is_explicit_predecessor_value(line: str, position: int) -> bool:
    """Return true only when a metric match lies inside a Vorher/Nachher value."""
    for predecessor in re.finditer(r"(?i)\bVorher\s*:", line):
        successor = re.search(r"(?i)→\s*Nachher\s*:", line[predecessor.end():])
        if not successor:
            continue
        predecessor_value_start = predecessor.end()
        successor_marker_start = predecessor.end() + successor.start()
        successor_value_start = predecessor.end() + successor.end()
        if predecessor_value_start <= position < successor_marker_start:
            return True
        tail = line[successor_value_start:]
        quote = re.match(r'\s*(["„])', tail)
        if quote:
            closing_quote = '"' if quote.group(1) == '"' else "“"
            closing = tail.find(closing_quote, quote.end())
            successor_value_end = (
                successor_value_start + closing if closing >= 0 else len(line)
            )
        else:
            # An unquoted Nachher value is the first numeric token (and its
            # optional unit), not the remainder of the sentence. Otherwise a
            # later live claim after a comma can be hidden from the gate.
            value = re.search(
                r"[+-]?\d+(?:[.,]\d+)?"
                r"(?:\s*(?:%|Prozent|Indexpunkte|Punkte(?:n)?|bp|Basispunkte))?",
                tail,
                re.IGNORECASE,
            )
            if value:
                successor_value_end = successor_value_start + value.end()
            else:
                terminator = re.search(r"[);,]|\[(?:GEÄNDERT|GEANDERT)\]", tail)
                successor_value_end = (
                    successor_value_start + terminator.start()
                    if terminator else len(line)
                )
        if successor_value_start <= position < successor_value_end:
            return True
    return False


def _dated_risk_metric_conflicts(text: str) -> list[str]:
    """Reject conflicting DXY/VIX values for the same instrument and date.

    Historical and current observations remain separate. This validates only
    internal same-date consistency; it does not pretend to re-fetch history.
    """
    patterns = {
        "DXY": re.compile(
            r"(?i)(?:US-Dollar-Index\s+)?DXY(?:\s*\((?:DX-Y\.NYB|DX=F)\))?"
            r"\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)"
            r"(?:\s+(?:bei|auf))?|verzeichnet(?:e)?\s+(?:einen\s+)?Schlusskurs\s+von|"
            r"[:=]|\bbei\b)\s*([+-]?\d+(?:[.,]\d+)?)"
        ),
        "VIX": re.compile(
            r"(?i)(?:Cboe\s+Volatility\s+Index(?:\s*\(\^VIX\))?|"
            r"Volatilität\s+VIX|\bVIX)"
            r"\s*(?:[-–—]\s*(?:Erhöhung|Anstieg|Rückgang)\s+auf|"
            r"(?:notiert|notierte|steht|stand|liegt|lag|stieg|fiel|erreicht|erreichte)"
            r"\s+(?:bei|auf)|[:=]|\bbei\b)\s*"
            r"([+-]?\d+(?:[.,]\d+)?)"
        ),
    }
    observations: dict[tuple[str, str], list[float]] = {}
    for line in str(text or "").splitlines():
        line_matches = []
        for instrument, pattern in patterns.items():
            line_matches.extend((match.start(), match.end(), instrument, match) for match in pattern.finditer(line))
        line_matches.sort(key=lambda item: item[0])
        for index, (_start, end, instrument, match) in enumerate(line_matches):
            next_start = line_matches[index + 1][0] if index + 1 < len(line_matches) else len(line)
            # A narrative line can contain several unrelated observations.
            # Bind the date after this metric, before the next metric begins.
            date_match = re.search(
                r"(?i)Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})",
                line[end:next_start],
            )
            if not date_match:
                continue
            try:
                observed_date = datetime.date.fromisoformat(date_match.group(1)).isoformat()
                value = float(match.group(1).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                observations.setdefault((instrument, observed_date), []).append(value)
    errors = []
    for (instrument, observed_date), values in sorted(observations.items()):
        if values and max(values) - min(values) > 0.005:
            errors.append(
                f"M-11-{instrument}: Widersprüchliche {instrument}-Werte für denselben "
                f"Datenstichtag {observed_date}: {values}."
            )
    return errors


def validate_executive_market_metric_consistency(text: str) -> list[str]:
    """Reject contradictory current breadth/sector RS values in sections 1 and 2.

    The dated live SMA50 snapshot is authoritative for breadth. The section-4
    sector matrix at the common cutoff is authoritative for XLE/XLV 3M relative
    strength. Executive prose, thesis counter-evidence and the compact register
    must agree with those current-source values.
    """
    from trading_radar_five_part import extract_public_sections
    five_part_sections = extract_public_sections(str(text or ""))
    if all(key in five_part_sections for key in (
        "gesamtmarkt_marktregime", "relative_staerke_kapitalrotation",
        "thesen_szenarien_vorschau",
    )):
        executive = five_part_sections["gesamtmarkt_marktregime"]
        thesis = five_part_sections["thesen_szenarien_vorschau"]
        asset = five_part_sections["relative_staerke_kapitalrotation"]
    else:
        executive = _section_body(text, 1, SECTION_NAMES[0])
        thesis = _section_body(text, 2, SECTION_NAMES[1])
        asset = _section_body(text, 4, SECTION_NAMES[3])
    # The predecessor delta and its removed-item archive are historical
    # evidence, not current market observations. Keep them in the report, but
    # exclude them from current-value consistency checks (M-11).
    executive_current = re.sub(
        r"(?ims)^[ \t]*(?:2\s*[–-]\s*4\s+)?Wichtigste Veränderungen seit dem letzten Bericht\s*:\s*.*?"
        r"(?=^[ \t]*(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top|Belegte Verlierer|Nächste beobachtbare)\b|\Z)",
        "",
        executive,
    )
    executive_current = re.sub(
        r"(?im)^[ \t]*ENTFALLEN AUS DER DELTA-LISTE\s*:\s*\r?\n"
        r"(?:[ \t]*[-*•][^\r\n]*(?:\r?\n|$))*",
        "",
        executive_current,
    )
    errors: list[str] = []

    snapshot = re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->",
        executive,
    )
    snapshot_breadth = []
    if snapshot:
        snapshot_breadth = [
            (int(m.group(1)), int(m.group(2)))
            for m in re.finditer(
                r"(?i)\bSMA50:\s*(\d+)\s*/\s*(\d+)\b",
                snapshot.group(1),
            )
        ]
    if not snapshot_breadth:
        unverified_summary_values = [
            (int(m.group(1)), int(m.group(2)))
            for m in re.finditer(
                r"(?i)Quantitative Marktbreite(?:\s*\(SMA50[^)]*\))?\s*:?\s*"
                r"(\d+)\s*/\s*(\d+)",
                executive_current,
            )
        ]
        if len(set(unverified_summary_values)) > 1:
            errors.append(
                "M-11-MARKTBREITE: Mehrere unterschiedliche quantitative Marktbreitenwerte "
                "ohne eindeutigen Live-SMA50-Nachweis."
            )

    if snapshot_breadth:
        unique_snapshot = set(snapshot_breadth)
        if len(unique_snapshot) != 1:
            errors.append(
                "M-11-MARKTBREITE: Live-Snapshot enthält mehrere widersprüchliche SMA50-Werte."
            )
        else:
            authoritative_breadth = next(iter(unique_snapshot))
            summary_values = [
                (int(m.group(1)), int(m.group(2)))
                for m in re.finditer(
                    r"(?i)Quantitative Marktbreite(?:\s*\(SMA50[^)]*\))?\s*:?\s*"
                    r"(\d+)\s*/\s*(\d+)",
                    executive_current,
                )
            ]
            if any(value != authoritative_breadth for value in summary_values):
                errors.append(
                    "M-11-MARKTBREITE: Executive-Zusammenfassung widerspricht dem "
                    f"Live-SMA50-Snapshot ({authoritative_breadth[0]}/{authoritative_breadth[1]})."
                )
            for indicators in re.finditer(
                r"(?is)Indikatoren\s*:\s*(.*?)(?=Konsequenz\s*:|$)",
                executive_current,
            ):
                indicator_breadths = [
                    (int(m.group(1)), int(m.group(2)))
                    for m in re.finditer(
                        r"(?i)\bMarktbreite\s+(\d+)\s*/\s*(\d+)",
                        indicators.group(1),
                    )
                ]
                if any(value != authoritative_breadth for value in indicator_breadths):
                    errors.append(
                        "M-11-MARKTBREITE: Szenario-Indikatoren widersprechen dem "
                        f"Live-SMA50-Snapshot ({authoritative_breadth[0]}/{authoritative_breadth[1]})."
                    )
                    break

    # The section-4 matrix cutoff is authoritative. Prefer the date inside
    # the explicit Relative-Stärke-Matrix block; earlier section-4 narratives
    # can contain historical scenario dates and must not become the matrix date.
    matrix_date_pattern = (
        r"(?i)(?:gemeinsamer(?: abgeschlossener)?\s+)?Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})"
    )
    matrix_header = re.search(r"(?i)Relative-Stärke-Matrix", asset)
    matrix_cutoff_match = (
        re.search(matrix_date_pattern, asset[matrix_header.end():])
        if matrix_header else None
    )
    if not matrix_cutoff_match:
        matrix_cutoff_match = re.search(matrix_date_pattern, asset)
    if not matrix_cutoff_match and snapshot:
        matrix_cutoff_match = re.search(
            r"(?i)gemeinsamer abgeschlossener Datenstichtag\s+(\d{4}-\d{2}-\d{2})",
            snapshot.group(1),
        )
    matrix_cutoff = matrix_cutoff_match.group(1) if matrix_cutoff_match else None

    def sector_values(section: str, ticker: str, label: str, *, default_date: str | None = None):
        prefix = rf"(?:{label}\s*\(\s*{ticker}\s*\)|\b{ticker}\b)"
        patterns = (
            re.compile(
                rf"(?i){prefix}[^\r\n]{{0,180}}?\b3M(?:[- ](?:RS|Relative[- ]Stärke))?\s*(?:bei|:)?\s*"
                r"([+-]?\d+(?:[.,]\d+)?)\s*%"
            ),
            # Rotation leader/laggard summaries use the inverse order:
            # ticker (value 3M-RS). Treat them as corroborating observations.
            re.compile(
                rf"(?i){prefix}\s*\(\s*([+-]?\d+(?:[.,]\d+)?)\s*%\s*"
                r"3M(?:[- ](?:RS|Relative[- ]Stärke))?\s*\)"
            ),
        )
        observations = []
        for line in section.splitlines():
            line_date_match = re.search(
                r"(?i)(?:gemeinsamer(?: abgeschlossener)?\s+)?Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})",
                line,
            )
            # Scenario conditions contain threshold statements such as
            # "XLE ... über 0,00%". Those are not observed market values.
            # Only the explicit Indikatoren clause in a scenario line is
            # eligible; ordinary standalone market-observation lines remain
            # eligible as before.
            indicator_match = re.search(r"(?i)\bIndikatoren\s*:", line)
            if indicator_match:
                observation_text = line[indicator_match.end():]
            elif re.search(
                r"(?i)\b(?:Eintrittsbedingung|Bestätigungstrigger|Invalidierungstrigger)\s*:",
                line,
            ):
                continue
            else:
                observation_text = line
            for pattern in patterns:
                for match in pattern.finditer(observation_text):
                    date_match = re.search(
                        r"(?i)(?:gemeinsamer(?: abgeschlossener)?\s+)?Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})",
                        observation_text[match.end():],
                    )
                    # Source citations sometimes carry an explicit ISO date
                    # without repeating the literal label "Datenstichtag".
                    # Accept that date only when it is attached to a Quelle
                    # field on the same observation line; never borrow an
                    # unrelated date from another line or section.
                    source_date_match = re.search(
                        r"(?i)\bQuelle\s*[:=][^\r\n]*?\b(20\d{2}-\d{2}-\d{2})\b",
                        observation_text[match.end():],
                    )
                    observed_date = (
                        date_match.group(1) if date_match
                        else line_date_match.group(1) if line_date_match
                        else source_date_match.group(1) if source_date_match
                        else default_date
                    )
                    try:
                        value = float(match.group(1).replace(",", "."))
                    except (TypeError, ValueError):
                        continue
                    observations.append((value, observed_date))
        return observations

    sector_labels = (
        ("XLB", "Rohstoff-ETF"),
        ("XLC", "Kommunikations-ETF"),
        ("XLE", "Energie-ETF"),
        ("XLF", "Finanz-ETF"),
        ("XLI", "Industrie-ETF"),
        ("XLK", "Technologie-ETF"),
        ("XLP", "Basiskonsum-ETF"),
        ("XLRE", "Immobilien-ETF"),
        ("XLU", "Versorger-ETF"),
        ("XLV", "Gesundheit-ETF"),
        ("XLY", "Zyklischer-Konsum-ETF"),
    )
    for ticker, label in sector_labels:
        matrix_observations = sector_values(asset, ticker, label, default_date=matrix_cutoff)
        if not matrix_observations:
            continue
        # Multiple values for the same matrix cutoff are a hard conflict. If
        # the matrix itself has no date, retain the legacy strict comparison.
        matrix_dates = {observed_date for _value, observed_date in matrix_observations}
        if len(matrix_dates) > 1:
            errors.append(f"M-11-SEKTOR-RS: Abschnitt 4 mischt Datenstichtage für {ticker}.")
            continue
        matrix_values = {value for value, _observed_date in matrix_observations}
        if len(matrix_values) > 1:
            errors.append(
                f"M-11-SEKTOR-RS: Abschnitt 4 enthält mehrere widersprüchliche 3M-Werte für {ticker}."
            )
            continue
        authoritative = next(iter(matrix_values))
        authoritative_date = next(iter(matrix_dates))
        for section_name, section in (("Executive-Abschnitt", executive_current), ("Thesenabschnitt/Kompaktregister", thesis)):
            observations = sector_values(section, ticker, label)
            for value, observed_date in observations:
                if authoritative_date and observed_date is None:
                    errors.append(
                        f"M-11-SEKTOR-RS: {section_name} nennt {ticker} ohne Datenstichtag; "
                        f"Matrixstichtag ist {authoritative_date}."
                    )
                elif authoritative_date and observed_date != authoritative_date:
                    # Historical values remain valid evidence, but are not
                    # directly comparable with the current matrix observation.
                    continue
                elif abs(value - authoritative) > 1e-9:
                    errors.append(
                        f"M-11-SEKTOR-RS: {section_name} widerspricht dem "
                        f"Abschnitt-4-Matrixwert für {ticker} ({authoritative:+.2f} %; "
                        f"Stichtag {authoritative_date or 'nicht ausgewiesen'})."
                    )
    errors.extend(_dated_risk_metric_conflicts(text))
    return errors


def validate_thesis_version_consistency(text: str) -> list[str]:
    """Require readable thesis headers, compact register and JSON to agree on version."""
    section2 = _section_body(text, 2, SECTION_NAMES[1])
    if not section2:
        return []
    compact_marker = re.search(
        r"(?im)^[ \t]*Thesenregister\s*[–-]\s*kompakte Übersicht\s*:",
        section2,
    )
    primary_text = section2[:compact_marker.start()] if compact_marker else section2
    compact_text = section2[compact_marker.end():] if compact_marker else ""

    primary_versions: dict[str, set[int]] = {}
    for match in re.finditer(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:Thesis ID|Thesen-ID)\s*:\s*"
        r"(?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,127})"
        r"\s*\([ \t]*Version[ \t]+(?P<version>\d+)[ \t]*\)",
        primary_text,
    ):
        primary_versions.setdefault(match.group("id"), set()).add(
            int(match.group("version"))
        )

    compact_versions: dict[str, set[int]] = {}
    for match in re.finditer(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:Thesen-ID\s*:\s*)?"
        r"(?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,127})"
        r"\s*\|\s*Version\s*:?[ \t]*(?P<version>\d+)",
        compact_text,
    ):
        compact_versions.setdefault(match.group("id"), set()).add(
            int(match.group("version"))
        )

    json_versions: dict[str, set[int]] = {}
    json_match = re.search(
        r"(?is)```TRADING_RADAR_THESEN_JSON\s*(.*?)\s*```",
        section2,
    )
    if json_match:
        try:
            payload = json.loads(json_match.group(1))
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("theses"), list):
            for item in payload["theses"]:
                if not isinstance(item, dict):
                    continue
                thesis_id = str(item.get("thesis_id") or "").strip()
                version = item.get("version")
                if (
                    thesis_id
                    and isinstance(version, int)
                    and not isinstance(version, bool)
                    and version >= 1
                ):
                    json_versions.setdefault(thesis_id, set()).add(version)

    errors = []
    for thesis_id in sorted(set(primary_versions) | set(compact_versions) | set(json_versions)):
        sources = {
            "Haupttext": primary_versions.get(thesis_id, set()),
            "Kompaktregister": compact_versions.get(thesis_id, set()),
            "JSON": json_versions.get(thesis_id, set()),
        }
        populated = [(label, values) for label, values in sources.items() if values]
        if any(len(values) != 1 for _, values in populated):
            errors.append(
                f"M-12-THESIS-VERSION: {thesis_id} enthält mehrere Versionsstände innerhalb einer Darstellung."
            )
            continue
        distinct = {next(iter(values)) for _, values in populated}
        if len(distinct) > 1:
            details = ", ".join(
                f"{label}={next(iter(values))}"
                for label, values in populated
            )
            errors.append(
                f"M-12-THESIS-VERSION: {thesis_id} widersprüchliche Versionsstände ({details})."
            )
    return errors


def _validate_five_part_live_market_delta_consistency(text: str) -> list[str]:
    """Fail closed when current S&P 500/DXY claims diverge from this run's snapshot.

    The embedded snapshot is the sole authority for current market values.
    Historical ``Vorher`` values are intentionally excluded; changed delta rows
    must carry exactly one current ``Nachher`` value and repeat that value in
    their current claim. No report text is rewritten by this validator.
    """
    from trading_radar_five_part import extract_public_sections

    report = str(text or "")
    sections = extract_public_sections(report)
    executive = sections.get("gesamtmarkt_marktregime", "")
    relative = sections.get("relative_staerke_kapitalrotation", "")
    if not executive:
        return []

    relevant_claims = bool(re.search(
        r"(?i)\^GSPC|S&P\s*500|\bDXY\b|DX-Y\.NYB", executive + "\n" + relative
    ))
    start_token = "TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START"
    end_token = "TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END"
    starts = len(re.findall(re.escape(start_token), executive, re.I))
    ends = len(re.findall(re.escape(end_token), executive, re.I))
    if not relevant_claims and starts == 0 and ends == 0:
        return []
    if starts != 1 or ends != 1:
        return [
            "Live-Markt-Konsistenz: genau ein vollständiger Live-Snapshot muss in Abschnitt 1 enthalten sein "
            f"(Startmarker={starts}, Endmarker={ends})."
        ]

    snapshot_match = re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->", executive,
    )
    if not snapshot_match:
        return ["Live-Markt-Konsistenz: Snapshot-Marker sind nicht korrekt gepaart."]
    snapshot = snapshot_match.group(1)
    errors: list[str] = []
    sp_snapshot_rows = re.findall(
        r"(?im)^\s*-\s*Index\s+[^:\r\n]*\^GSPC[^:\r\n]*:", snapshot
    )
    if len(sp_snapshot_rows) != 1:
        errors.append(
            "Live-Markt-Konsistenz: S&P-500-Snapshotzeile muss genau einmal vorkommen "
            f"(gefunden: {len(sp_snapshot_rows)})."
        )

    def read_unique(pattern: str, label: str):
        matches = list(re.finditer(pattern, snapshot, re.I | re.M))
        if len(matches) != 1:
            errors.append(
                f"Live-Markt-Konsistenz: {label} muss genau einmal im Snapshot vorkommen "
                f"(gefunden: {len(matches)})."
            )
            return None
        try:
            return float(matches[0].group(1).replace(",", "."))
        except (TypeError, ValueError):
            errors.append(f"Live-Markt-Konsistenz: {label} ist numerisch nicht lesbar.")
            return None

    sp_snapshot_line = next((
        line for line in snapshot.splitlines()
        if re.search(r"(?i)^\s*-\s*Index\s+[^:\r\n]*\^GSPC[^:\r\n]*:", line)
    ), "")
    # A disputed Yahoo max/5d close is allowed only as an explicit, structured
    # data gap. It is not a numeric observation and must never be replaced by
    # a cached/macro value. The gap contract requires both unavailable horizons,
    # the exact conflict reason, the source/date and a machine-readable status.
    sp_conflict_gap = bool(
        re.search(r"(?i):\s*NICHT VERFÜGBAR\s*;\s*1M\s+NICHT VERFÜGBAR", sp_snapshot_line)
        and re.search(r"(?i);\s*3M\s+NICHT VERFÜGBAR", sp_snapshot_line)
        and sp_snapshot_line.count("YF_SOURCE_CLOSE_CONFLICT") >= 2
        and re.search(r"(?i)Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}", sp_snapshot_line)
        and re.search(r"(?i)Quelle\s*:\s*Yahoo Finance\s*\(\^GSPC\)", sp_snapshot_line)
        and re.search(r"(?i)Status\s*:\s*SOURCE_CONFLICT", sp_snapshot_line)
        and re.search(r"(?i)Grund\s*:\s*SOURCE_CONFLICT", sp_snapshot_line)
    )
    if sp_conflict_gap:
        # The S&P source conflict is one same-run fact. The RS matrix must not
        # relabel that same unavailable observation as a missing session.
        matrix_sp_rows = [
            line for line in relative.splitlines()
            # Company-name enrichment can wrap the canonical index ticker, e.g.
            # "S&P 500 (S&P 500 Index (^GSPC))". The row identity is the joint
            # presence of the index label and its exact ticker, not the nesting
            # depth of provider display names.
            if re.search(r"(?i)S&P\s*500", line)
            and re.search(r"(?i)\^GSPC", line)
            and re.search(r"(?i)\b1M\b", line)
            and re.search(r"(?i)\b3M\b", line)
        ]
        if len(matrix_sp_rows) != 1:
            errors.append(
                "Live-Markt-Konsistenz: Bei aktivem S&P-500-Quellenkonflikt muss die kanonische "
                "RS-Matrix genau eine S&P-500-Zeile mit 1M und 3M enthalten "
                f"(gefunden: {len(matrix_sp_rows)})."
            )
        else:
            matrix_sp_line = matrix_sp_rows[0]
            if (
                matrix_sp_line.count("YF_SOURCE_CLOSE_CONFLICT") != 2
                or "NO_EXACT_SESSION_OR_NO_DATA" in matrix_sp_line
            ):
                errors.append(
                    "Live-Markt-Konsistenz: S&P-500-Quellenkonflikt im Snapshot und in der RS-Matrix "
                    "muss für 1M und 3M denselben Grund YF_SOURCE_CLOSE_CONFLICT ausweisen."
                )
    expected_sp = None if sp_conflict_gap else read_unique(
        r"^\s*-\s*Index\s+[^:\r\n]*\^GSPC[^:\r\n]*:\s*letzter Schluss\s*"
        r"([0-9]+(?:[.,][0-9]+)?)", "S&P-500-Schlussstand"
    )
    expected_dxy = read_unique(
        r"^\s*-\s*Dollar-Proxy\s+[^:\r\n]+:\s*"
        r"([0-9]+(?:[.,][0-9]+)?)", "Dollar-Proxy-Wert"
    )
    expected_dxy_date_match = re.search(
        r"(?im)^\s*-\s*Dollar-Proxy\s+[^:\r\n]+:[^\r\n]*"
        r"Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    expected_dxy_date = expected_dxy_date_match.group(1) if expected_dxy_date_match else None

    # Isolate the historical predecessor comparison. Prefer explicit paired
    # markers written by the final renderer; legacy reports use a conservative
    # heading boundary. This prevents a dated predecessor value from being
    # mistaken for a current snapshot observation.
    delta_block = None
    current_executive = executive
    history_starts = list(re.finditer(
        r"(?im)^[ \t]*<!--[ \t]*TRADING_RADAR_HISTORICAL_DELTA_START[ \t]*-->[ \t]*$",
        executive,
    ))
    history_ends = list(re.finditer(
        r"(?im)^[ \t]*<!--[ \t]*TRADING_RADAR_HISTORICAL_DELTA_END[ \t]*-->[ \t]*$",
        executive,
    ))
    if history_starts or history_ends:
        if (
            len(history_starts) != 1
            or len(history_ends) != 1
            or history_starts[0].end() >= history_ends[0].start()
        ):
            errors.append(
                "Live-Markt-Konsistenz: historische Delta-Marker sind unvollständig oder mehrdeutig."
            )
        else:
            delta_block = executive[history_starts[0].end():history_ends[0].start()]
            current_executive = (
                executive[:history_starts[0].start()]
                + executive[history_ends[0].end():]
            )
    else:
        delta_match = re.search(
            r"(?ims)^[ \t]*(?:\*\*|__)?Wichtigste Veränderungen seit dem letzten Bericht"
            r"(?:\*\*|__)?\s*:\s*(?P<block>.*?)(?=^[ \t]*(?:\*\*|__)?"
            r"(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top(?:-Profiteur-Kandidaten)?|"
            r"Belegte Verlierer(?:-Kandidaten)?|Nächste beobachtbare|"
            r"Marktregime(?:-Datenstichtag)?|Indizes/Marktbreite|Indizes und Marktbreite|"
            r"Zinsen/Renditen|Dollar/Liquidität/Volatilität)(?:\*\*|__)?\s*:)",
            executive,
        )
        if delta_match:
            delta_block = delta_match.group("block")
            current_executive = executive[:delta_match.start()] + executive[delta_match.end():]
    if delta_block is not None:
        in_removed_delta = False
        for line in delta_block.splitlines():
            if re.match(r"(?i)^\s*ENTFALLEN AUS (?:DER )?DELTA-LISTE\s*:", line):
                in_removed_delta = True
                continue
            if in_removed_delta and re.match(
                r"(?i)^\s*(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top|"
                r"Belegte Verlierer|Nächste beobachtbare|Indizes/Marktbreite|"
                r"Indizes und Marktbreite|Marktregime|Zinsen/Renditen|"
                r"Dollar/Liquidität/Volatilität)\b", line
            ):
                in_removed_delta = False
            if in_removed_delta:
                continue
            if not re.search(r"(?i)\^GSPC|S&P\s*500|\bDXY\b|DX-Y\.NYB|DX=F|\bUUP\b|Dollar-Proxy", line):
                continue
            is_sp = bool(re.search(r"(?i)\^GSPC|S&P\s*500", line))
            is_dxy = bool(re.search(r"(?i)\bDXY\b|DX-Y\.NYB|DX=F|\bUUP\b|Dollar-Proxy", line))
            changed = bool(re.search(r"(?i)\[(?:GEÄNDERT|GEANDERT)\]", line))
            delta_date_match = re.search(
                r"(?i)Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})", line
            )
            if (
                is_dxy
                and expected_dxy_date
                and delta_date_match
                and delta_date_match.group(1) < expected_dxy_date
            ):
                # A dated predecessor observation remains historical. It is
                # not rewritten or compared with a later live snapshot.
                continue
            sp_snapshot_date_match = re.search(
                r"(?i)Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
                sp_snapshot_line,
            )
            if (
                is_sp
                and sp_conflict_gap
                and sp_snapshot_date_match
                and delta_date_match
                and delta_date_match.group(1) < sp_snapshot_date_match.group(1)
            ):
                # A dated S&P observation predating an explicit same-run source
                # conflict is historical evidence, not a current close/return.
                continue
            after_matches = list(re.finditer(
                r"(?i)Nachher\s*:\s*[\"„]?\s*([+-]?[0-9]+(?:[.,][0-9]+)?)", line
            ))
            current_matches = []
            if is_sp:
                # The S&P close and its percentage performance are different
                # metrics. Never compare a signed 1M/3M percentage with index
                # points; bind each claim to the corresponding snapshot field.
                performance_period = (
                    "1M" if re.search(r"(?i)1M[- ]Performance", line)
                    else "3M" if re.search(r"(?i)3M[- ]Performance", line)
                    else None
                )
                if performance_period:
                    snapshot_row = re.search(
                        r"(?im)^\s*-\s*Index\s+[^:\r\n]*\^GSPC[^:\r\n]*:"
                        r"[^\r\n]*;\s*1M\s*([+-]?[0-9]+(?:[.,][0-9]+)?)%"
                        r"\s*;\s*3M\s*([+-]?[0-9]+(?:[.,][0-9]+)?)%",
                        snapshot,
                    )
                    metric_index = 1 if performance_period == "1M" else 2
                    expected = (
                        float(snapshot_row.group(metric_index).replace(",", "."))
                        if snapshot_row else None
                    )
                    current_matches = list(re.finditer(
                        rf"(?i){performance_period}[- ]Performance(?:\s+von)?\s*"
                        rf"([+-]?[0-9]+(?:[.,][0-9]+)?)\s*%",
                        line,
                    ))
                    label = f"S&P 500 {performance_period}-Performance"
                else:
                    current_matches = list(re.finditer(
                        r"(?i)(?:Schlusskurs\s+|"
                        r"(?:schließt|schloss|notiert|steht)\s+(?:bei\s+)?|"
                        r"\^GSPC\)\s*(?:notiert\s+)?bei\s+)"
                        r"([0-9]+(?:[.,][0-9]+)?)", line
                    ))
                    expected, label = expected_sp, "S&P 500"
            elif is_dxy:
                current_matches = list(re.finditer(
                    r"(?i)(?:US-Dollar-Index|Dollar-Index|DXY|Dollar-Proxy|DX-Future|UUP)"
                    r"(?:\s*\([^)]*\))?\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|"
                    r"stieg|fiel)(?:\s+(?:bei|auf))?|verzeichnet(?:e)?\s+(?:einen\s+)?Schlusskurs\s+von|"
                    r"bei|:)?\s*([0-9]+(?:[.,][0-9]+)?)", line
                ))
                expected, label = expected_dxy, "DXY/Dollar-Proxy"
            else:
                continue
            current_matches = [
                match for match in current_matches
                if not _is_explicit_predecessor_value(line, match.start())
            ]
            if changed:
                explicit_sp_gap_delta = bool(
                    sp_conflict_gap and is_sp
                    and not after_matches and not current_matches
                    and len(list(re.finditer(
                        r"(?i)Nachher\s*:\s*NICHT VERFÜGBAR\s*\(DATA_QUALITY_CONFLICT\)", line
                    ))) == 1
                    and len(list(re.finditer(
                        r"(?i)Schlusskurs\s+NICHT VERFÜGBAR\s*\(DATA_QUALITY_CONFLICT\)", line
                    ))) == 1
                )
                if not explicit_sp_gap_delta:
                    if len(after_matches) != 1:
                        errors.append(
                            f"Live-Markt-Konsistenz: [GEÄNDERT]-Delta für {label} muss genau einen Nachher-Wert enthalten."
                        )
                    if len(current_matches) != 1:
                        errors.append(
                            f"Live-Markt-Konsistenz: [GEÄNDERT]-Delta für {label} muss genau einen aktuellen Wert im Aussagewortlaut enthalten."
                        )
            values = [m.group(1) for m in current_matches]
            values.extend(m.group(1) for m in after_matches)
            if sp_conflict_gap and is_sp and values:
                errors.append(
                    "Live-Markt-Konsistenz: S&P-500-Konflikt ist als Datenlücke gesperrt; "
                    "ein numerischer aktueller Delta-/Nachher-Wert ist unzulässig."
                )
            if expected is not None:
                for raw in values:
                    actual = float(raw.replace(",", "."))
                    if abs(actual - expected) > 0.005:
                        errors.append(
                            f"Live-Markt-Konsistenz: aktueller {label}-Wert in der Delta-Liste "
                            f"({raw}) widerspricht Snapshot ({expected:.2f})."
                        )

    # Check all explicitly labelled current executive claims outside the
    # predecessor block, including short forms. Historical values remain in
    # the excluded delta block and are therefore not false positives.
    for line in current_executive.splitlines():
        if sp_conflict_gap and re.search(r"(?i)\^GSPC|S&P\s*500", line):
            sp_anchor = re.search(r"(?i)\^GSPC|S&P\s*500", line)
            sp_claim = line[sp_anchor.start():]
            # Index summaries may put S&P, Nasdaq and Russell on one physical
            # line. Inspect only the S&P semicolon-delimited claim through the
            # next instrument label; unrelated Nasdaq/Russell returns must not
            # be misread as forbidden S&P fallback values.
            next_instrument = re.search(
                r"(?i);\s*(?:Index\s+(?:Nasdaq|Russell|DAX|EuroStoxx)|"
                r"Volatilität\s+VIX|Dollar-Proxy|\bDXY\b|DX-Y\.NYB|"
                r"US-10J-Rendite|SMA50-Sektorbreite|Marktbreite)",
                sp_claim,
            )
            if next_instrument:
                sp_claim = sp_claim[:next_instrument.start()]
            current_sp_numbers = re.findall(
                r"(?i)(?:bei|notiert\s+bei|schließt\s+bei|Schlusskurs\s+|Nachher\s*:\s*)\s*"
                r"([0-9]+(?:[.,][0-9]+)?)", sp_claim
            )
            current_sp_numbers.extend(re.findall(
                r"(?i)\b(?:1M|3M)(?:[- ]Performance)?\s*[:=]?\s*"
                r"([+-]?[0-9]+(?:[.,][0-9]+)?)\s*%", sp_claim
            ))
            if current_sp_numbers:
                errors.append(
                    "Live-Markt-Konsistenz: S&P-500-Konflikt ist als Datenlücke gesperrt; "
                    "ein aktueller numerischer Ersatzwert ist unzulässig."
                )
        if expected_sp is not None and re.search(r"(?i)S&P\s*500", line):
            match = re.search(
                r"(?i)(?:bei|notiert\s+bei|schließt\s+bei)\s*"
                r"([0-9]+(?:[.,][0-9]+)?)\s*(?:Punkten)?", line
            )
            if match and abs(float(match.group(1).replace(",", ".")) - expected_sp) > 0.005:
                errors.append(
                    f"Live-Markt-Konsistenz: S&P-500-Zusammenfassung ({match.group(1)}) "
                    f"widerspricht Snapshot ({expected_sp:.2f})."
                )
        if expected_dxy is not None and re.search(r"(?i)\bDXY\b|DX-Y\.NYB", line):
            match = re.search(
                r"(?i)(?:\bDXY\b(?:\s*\([^)]*\))?\s*\)*\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)(?:\s+(?:bei|auf))?|bei|:|=)?\s*|"
                r"DX-Y\.NYB\s*(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)(?:\s+(?:bei|auf))?|bei|:|=)?\s*)"
                r"([0-9]+(?:[.,][0-9]+)?)", line
            )
            if match and abs(float(match.group(1).replace(",", ".")) - expected_dxy) > 0.005:
                errors.append(
                    f"Live-Markt-Konsistenz: DXY-Zusammenfassung ({match.group(1)}) "
                    f"widerspricht Snapshot ({expected_dxy:.2f})."
                )

    # Section 2 often repeats the dollar level in the relative-strength
    # overview. It is current context, not a historical predecessor value.
    for line in relative.splitlines():
        if sp_conflict_gap and re.search(r"(?i)\^GSPC|S&P\s*500", line) and re.search(
            r"(?i)(?:bei|notiert\s+bei|Schlusskurs\s+|\b1M(?:[- ]Performance)?\s*[:=]?\s*|"
            r"\b3M(?:[- ]Performance)?\s*[:=]?\s*)"
            r"[+-]?[0-9]+(?:[.,][0-9]+)?\s*%?", line
        ):
            errors.append(
                "Live-Markt-Konsistenz: S&P-500-Konflikt ist als Datenlücke gesperrt; "
                "ein aktueller numerischer Ersatzwert in Abschnitt 2 ist unzulässig."
            )
        if expected_dxy is None or not re.search(r"(?i)\bDXY\b|DX-Y\.NYB|DX=F|\bUUP\b|Dollar-Proxy", line):
            continue
        match = re.search(
            r"(?i)(?:\bDXY\b(?:\s*\(DX-Y\.NYB\))?|DX-Y\.NYB|"
            r"DX-Future\s*\(DX=F\)|DX=F|UUP\s*\(US-Dollar-ETF\)|"
            r"\bUUP\b|Dollar-Proxy\s+[^:]+)\s*(?:bei|:)?\s*"
            r"([0-9]+(?:[.,][0-9]+)?)", line
        )
        if match and abs(float(match.group(1).replace(",", ".")) - expected_dxy) > 0.005:
            errors.append(
                f"Live-Markt-Konsistenz: DXY in Abschnitt 2 ({match.group(1)}) "
                f"widerspricht Snapshot ({expected_dxy:.2f})."
            )

    # The conflict lock applies to every current public section, not just the
    # Executive/RS prose. Explicitly historical observations remain permitted.
    if sp_conflict_gap:
        for section_key in (
            "thesen_szenarien_vorschau",
            "technische_kandidaten_trading",
            "portfolio_auswirkung",
        ):
            for line in sections.get(section_key, "").splitlines():
                if not re.search(r"(?i)\^GSPC|S&P\s*500", line):
                    continue
                if re.search(
                    r"(?i)historisch|Vorher|Vorjahr|letzter Bericht|damals|zum damaligen|"
                    r"historical|previous report|prior close",
                    line,
                ):
                    continue
                current_value = re.search(
                    r"(?i)(?:bei|notiert\s+bei|steht\s+bei|Schlusskurs(?:\s+von)?|"
                    r"Schlussstand(?:\s+von)?|Nachher\s*:)\s*"
                    r"([+-]?[0-9]+(?:[.,][0-9]+)?)\s*(?:Punkten|Punkte)?|"
                    r"\b(?:1M|3M)(?:[- ]Performance)?\s*[:=]?\s*"
                    r"([+-]?[0-9]+(?:[.,][0-9]+)?)\s*%",
                    line,
                )
                if current_value:
                    errors.append(
                        "Live-Markt-Konsistenz: S&P-500-Konflikt ist als Datenlücke gesperrt; "
                        f"aktueller numerischer Ersatzwert in {section_key} ist unzulässig."
                    )
    return list(dict.fromkeys(errors))


def _validate_five_part_additional_snapshot_metrics(text: str) -> list[str]:
    """Check repeated current facts for the other core live-snapshot metrics."""
    from trading_radar_five_part import extract_public_sections

    sections = extract_public_sections(str(text or ""))
    executive = sections.get("gesamtmarkt_marktregime", "")
    snapshots = list(re.finditer(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->(.*?)"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->", executive,
    ))
    if len(snapshots) != 1:
        return []
    snapshot = snapshots[0].group(1)
    errors: list[str] = []

    def read_one(pattern: str, label: str):
        found = list(re.finditer(pattern, snapshot, re.I | re.M))
        if len(found) > 1:
            errors.append(f"Live-Markt-Konsistenz: {label} mehrfach im Snapshot.")
            return None
        if not found:
            return None
        try:
            return float(found[0].group(1).replace(",", "."))
        except (TypeError, ValueError):
            errors.append(f"Live-Markt-Konsistenz: {label} nicht numerisch lesbar.")
            return None

    expected = {}
    metric_rows = (
        ("Nasdaq Composite", r"^\s*-\s*Index\s+Nasdaq\s+Composite\s*\([^:\r\n]*\^IXIC[^:\r\n]*\):"),
        ("Russell 2000", r"^\s*-\s*Index\s+Russell\s+2000\s*\([^:\r\n]*\^RUT[^:\r\n]*\):"),
        ("VIX", r"^\s*-\s*Volatilität\s+VIX\s*:"),
        ("US-10J-Rendite", r"^\s*-\s*US-10J-Rendite\s*\(\^TNX\):"),
        ("TLT-1M-Performance", r"^\s*-\s*Anleihe-ETF\s+(?:US-Anleihen\s*\(TLT\)|TLT)\s+1M:"),
    )
    for label, row_pattern in metric_rows:
        if len(re.findall(row_pattern, snapshot, re.I | re.M)) > 1:
            errors.append(f"Live-Markt-Konsistenz: {label} mehrfach im Snapshot.")
    for ticker, label, pattern in (
        ("^IXIC", "Nasdaq Composite", r"^\s*-\s*Index\s+Nasdaq\s+Composite\s*\([^:\r\n]*\^IXIC[^:\r\n]*\):\s*letzter Schluss\s*([0-9]+(?:[.,][0-9]+)?)"),
        ("^RUT", "Russell 2000", r"^\s*-\s*Index\s+Russell\s+2000\s*\([^:\r\n]*\^RUT[^:\r\n]*\):\s*letzter Schluss\s*([0-9]+(?:[.,][0-9]+)?)"),
        ("DOLLAR_PROXY", "DXY", r"(?i)(?:US-Dollar-Index\s*(?:DXY\s*)?\(DX-Y\.NYB\)|Dollar-Proxy\s+DXY(?:\s*\(DX-Y\.NYB\))?|USD-Proxy\s*\(\s*DXY\s*\(\s*DX-Y\.NYB\s*\)\s*\)|\bDXY(?:\s*\(DX-Y\.NYB\))?)\s*\)*\s*(?:(?:stark(?:er|e|es)?|schwach(?:er|e|es)?|fest|robust)\s+)?(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)(?:\s+(?:bei|auf))?|verzeichnet(?:e)?\s+(?:einen\s+)?Schlusskurs\s+von|bei|[:=])?\s*(?!1M\b|3M\b)([0-9]+(?:[.,][0-9]+)?)"),
        ("^VIX", "VIX", r"^\s*-\s*Volatilität\s+VIX\s*:\s*([0-9]+(?:[.,][0-9]+)?)"),
        ("^TNX", "US-10J-Rendite", r"^\s*-\s*US-10J-Rendite\s*\(\^TNX\):\s*([0-9]+(?:[.,][0-9]+)?)\s*%"),
        ("TLT_1M", "TLT-1M-Performance", r"^\s*-\s*Anleihe-ETF\s+(?:US-Anleihen\s*\(TLT\)|TLT)\s+1M:\s*([+-]?[0-9]+(?:[.,][0-9]+)?)\s*%"),
    ):
        value = read_one(pattern, label)
        if value is not None:
            expected[ticker] = value

    breadth_lines = [line for line in snapshot.splitlines() if re.search(r"(?i)\bSMA50:", line)]
    if len(breadth_lines) > 1:
        errors.append("Live-Markt-Konsistenz: SMA50-Marktbreite in mehreren Snapshot-Zeilen.")
    breadth_matches = list(re.finditer(r"(?i)\bSMA50:\s*(\d+)\s*/\s*(\d+)\b", snapshot))
    breadth_values = {(int(match.group(1)), int(match.group(2))) for match in breadth_matches}
    if len(breadth_values) > 1:
        errors.append("Live-Markt-Konsistenz: widersprüchliche SMA50-Marktbreitenwerte im Snapshot.")
    elif breadth_values:
        expected["SMA50"] = next(iter(breadth_values))

    expected_dates = {}
    vix_date_match = re.search(
        r"(?im)^\s*-\s*Volatilität\s+VIX[^\r\n]*?Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    dxy_date_match = re.search(
        r"(?im)^\s*-\s*Dollar-Proxy\s+DXY[^\r\n]*?Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    tnx_date_match = re.search(
        r"(?im)^\s*-\s*US-10J-Rendite[^\r\n]*?Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    breadth_date_match = re.search(
        r"(?i)gemeinsamer abgeschlossener Datenstichtag\s+(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    tlt_date_match = re.search(
        r"(?im)^\s*-\s*Anleihe-ETF\s+TLT\s+1M[^\r\n]*?Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
        snapshot,
    )
    matrix_date_match = re.search(
        r"(?im)^Gemeinsamer Datenstichtag:\s*(20\d{2}-\d{2}-\d{2})",
        sections.get("relative_staerke_kapitalrotation", ""),
    )
    risk_dates = {
        name: match.group(1)
        for name, match in (("VIX", vix_date_match), ("DXY", dxy_date_match), ("US-10Y", tnx_date_match))
        if match
    }
    if any(key in expected for key in ("^VIX", "DOLLAR_PROXY", "^TNX")) and not risk_dates:
        errors.append(
            "Live-Markt-Konsistenz: numerische VIX/DXY/US-10Y-Snapshotwerte benötigen einen expliziten gemeinsamen Risikostichtag."
        )
    if len(set(risk_dates.values())) > 1:
        errors.append(
            "Live-Markt-Konsistenz: VIX, Spot-DXY und US-10Y müssen denselben gemeinsamen Risikostichtag ausweisen."
        )
    risk_date = next(iter(risk_dates.values()), None)
    if risk_date:
        expected_dates["^VIX"] = risk_date
        expected_dates["DOLLAR_PROXY"] = risk_date
    if tnx_date_match:
        expected_dates["^TNX"] = tnx_date_match.group(1)
    if breadth_date_match:
        expected_dates["SMA50"] = breadth_date_match.group(1)
    xnys_date = (
        matrix_date_match.group(1) if matrix_date_match
        else breadth_date_match.group(1) if breadth_date_match else None
    )
    if "TLT_1M" in expected and not xnys_date:
        errors.append(
            "Live-Markt-Konsistenz: numerischer TLT-1M-Snapshotwert benötigt den gemeinsamen XNYS-Datenstichtag."
        )
    if xnys_date:
        for ticker in ("^IXIC", "^RUT"):
            expected_dates[ticker] = xnys_date
        if "TLT_1M" in expected and not tlt_date_match:
            errors.append(
                "Live-Markt-Konsistenz: numerischer TLT-1M-Snapshotwert benötigt einen expliziten XNYS-Datenstichtag."
            )
        if tlt_date_match and tlt_date_match.group(1) != xnys_date:
            errors.append(
                "Live-Markt-Konsistenz: TLT-1M-Snapshotstichtag widerspricht dem gemeinsamen XNYS-Datenstichtag."
            )
        if "TLT_1M" in expected and tlt_date_match:
            expected_dates["TLT_1M"] = tlt_date_match.group(1)
        elif "TLT_1M" in expected:
            expected_dates["TLT_1M"] = xnys_date

    dollar_label_rows = re.findall(r"(?im)^\s*-\s*Dollar-Proxy\s+[^:\r\n]+:", snapshot)
    if len(dollar_label_rows) > 1:
        errors.append("Live-Markt-Konsistenz: Dollar-Proxy mehrfach im Snapshot.")
    dollar_rows = list(re.finditer(
        r"(?im)^\s*-\s*Dollar-Proxy\s+([^:\r\n]+):\s*"
        r"([0-9]+(?:[.,][0-9]+)?)\b",
        snapshot,
    ))
    dollar_identity = dollar_rows[0].group(1).strip() if len(dollar_rows) == 1 else None
    dollar_value = None
    if len(dollar_rows) == 1:
        dollar_value = float(dollar_rows[0].group(2).replace(",", "."))
    elif len(dollar_rows) > 1 and len(dollar_label_rows) <= 1:
        errors.append("Live-Markt-Konsistenz: Dollar-Proxy mehrfach im Snapshot.")

    # Do not scan the snapshot itself. Scan every public section so a stale
    # current figure cannot hide in theses, candidates or portfolio prose.
    scan_sections = dict(sections)
    scan_sections["gesamtmarkt_marktregime"] = (
        executive[:snapshots[0].start()] + executive[snapshots[0].end():]
    )
    delta_block = ""
    executive_clean = scan_sections["gesamtmarkt_marktregime"]
    delta = re.search(
        r"(?ims)^\s*(?:\*\*|__)?Wichtigste Veränderungen seit dem letzten Bericht"
        r"(?:\*\*|__)?\s*:\s*.*?(?=^\s*(?:\*\*|__)?Stärkste Belege(?:\*\*|__)?\s*:)",
        executive_clean,
    )
    if delta:
        delta_block = delta.group(0)
        scan_sections["gesamtmarkt_marktregime"] = (
            executive_clean[:delta.start()] + executive_clean[delta.end():]
        )

    patterns = (
        ("^IXIC", "Nasdaq Composite", r"(?i)(?:Nasdaq\s+Composite(?:\s+Index)?[^\r\n]{0,80}\^IXIC|^\s*\^IXIC)[^\r\n]{0,80}?(?:letzter Schluss(?:kurs)?|Schlussstand|schließt(?:e)?\s+bei|notiert\s+bei|steht\s+bei|\bbei)\s*([0-9]+(?:[.,][0-9]+)?)"),
        ("^RUT", "Russell 2000", r"(?i)(?:Russell\s+2000(?:\s+Index)?[^\r\n]{0,80}\^RUT|^\s*\^RUT)[^\r\n]{0,80}?(?:letzter Schluss(?:kurs)?|Schlussstand|schließt(?:e)?\s+bei|notiert\s+bei|steht\s+bei|\bbei)\s*([0-9]+(?:[.,][0-9]+)?)"),
        ("^VIX", "VIX", r"(?i)(?:Cboe\s+Volatility\s+Index\s*(?:\(\s*\^VIX\s*\))?|Volatilität\s+VIX|\bVIX)\s*(?:[-–—]\s*(?:Erhöhung|Anstieg|Rückgang)\s+auf|(?:notiert|notierte|steht|stand|liegt|lag|stieg|fiel|erreicht|erreichte)\s+(?:bei|auf)|bei|[:=])?\s*([0-9]+(?:[.,][0-9]+)?)"),
        # The numeric value must follow the US10Y label directly. Do not let a
        # source-only parenthetical such as "US 10Y Treasury Yield (^TNX)"
        # capture a later 10Y TIPS value on the same narrative line.
        ("^TNX", "US-10J-Rendite", r"(?i)(?:US-10J-Rendite\s*(?:\([^:\r\n]{0,100}\))*|Nominalrenditen? der US-10J-Staatsanleihen|US\s*10Y(?:\s+Treasury)?(?:\s+Yield)?(?:\s*\(\s*\^TNX\s*\))?|\^TNX)\s*(?:(?:liegen|liegt|stehen|steht|notieren|notiert)\s*)?(?:bei|:|=)\s*([0-9]+(?:[.,][0-9]+)?)\s*%"),
        ("TLT_1M", "TLT-1M-Performance", r"(?i)\bTLT\b[^\r\n]{0,80}?\b1M\b[^\r\n]{0,30}?([+-]?[0-9]+(?:[.,][0-9]+)?)\s*%"),
    )

    def check_line(line: str, location: str, *, always_check: bool = False):
        current = line.strip()
        if location == "Delta-Liste" and not re.search(
            r"(?i)\[(?:GEÄNDERT|GEANDERT)\]", current
        ):
            # [NEU] and [UNVERÄNDERT] entries are dated predecessor observations,
            # not claims of the latest live snapshot.
            return
        is_primary_market_section = location in {
            "gesamtmarkt_marktregime", "relative_staerke_kapitalrotation"
        }
        has_current_context = bool(re.search(
            r"(?i)\b(?:aktuell(?:er|e|es)?|derzeit|gegenwärtig|live|"
            r"letzter Schluss(?:kurs)?|Schlussstand|notiert|schließt|Datenstand|Datenstichtag)\b",
            current,
        ))
        if not (always_check or is_primary_market_section or has_current_context):
            return
        line_dates = set(re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", current))
        explicit_historical = bool(re.search(
            r"(?i)\bhistorisch(?:e|en|er|es)?\b|\bdamals\b|zum damaligen|"
            r"im Rückblick|Vorbericht|Vorjahr",
            current,
        ))
        all_claims = []
        for ticker, label, pattern in patterns:
            for match in re.finditer(pattern, current):
                all_claims.append((match.start(), match.end(), ticker, label, match))
        all_claims.sort(key=lambda item: item[0])
        for claim_index, (_claim_start, claim_end, ticker, label, match) in enumerate(all_claims):
            if _is_explicit_predecessor_value(current, match.start()):
                continue
            value = expected.get(ticker)
            if value is None:
                errors.append(
                    f"Live-Markt-Konsistenz: aktueller {label}-Wert in {location} "
                    "kann nicht gegen einen gültigen Snapshotwert geprüft werden."
                )
                continue
            expected_date = expected_dates.get(ticker)
            next_claim_start = (
                all_claims[claim_index + 1][0]
                if claim_index + 1 < len(all_claims) else len(current)
            )
            attached_text = current[claim_end:next_claim_start]
            attached_date = re.search(
                r"(?i)Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
                attached_text,
            )
            if attached_date and expected_date and attached_date.group(1) != expected_date:
                historical_delta = bool(
                    location == "Delta-Liste" and expected_date
                    and attached_date.group(1) < expected_date
                )
                if explicit_historical or historical_delta:
                    continue
                errors.append(
                    f"Live-Markt-Konsistenz: {label} in {location} nennt den "
                    f"veralteten Datenstichtag {attached_date.group(1)} statt {expected_date}."
                )
                continue
            elif line_dates and not attached_date:
                if explicit_historical:
                    continue
                errors.append(
                    f"Live-Markt-Konsistenz: {label} in {location} hat keinen eindeutig "
                    f"zugeordneten Datenstichtag {expected_date}."
                )
                continue
            actual = float(match.group(1).replace(",", "."))
            if abs(actual - value) > 0.005:
                errors.append(
                    f"Live-Markt-Konsistenz: {label} in {location} ({match.group(1)}) "
                    f"widerspricht Snapshot ({value:.4f})."
                )
        if re.search(r"(?i)SMA50|Marktbreite", current):
            breadth_claims = list(re.finditer(
                r"(?i)(?:SMA50\s*[:=]?\s*|Marktbreite[^\r\n]{0,80}?)(\d+)\s*(?:/\s*|\s+von\s+)(\d+)",
                current,
            ))
            if breadth_claims and "SMA50" not in expected:
                errors.append(
                    f"Live-Markt-Konsistenz: aktuelle SMA50-Marktbreite in {location} "
                    "kann nicht gegen einen gültigen Snapshotwert geprüft werden."
                )
            elif "SMA50" in expected:
                for match in breadth_claims:
                    actual = (int(match.group(1)), int(match.group(2)))
                    if actual != expected["SMA50"]:
                        errors.append(
                            f"Live-Markt-Konsistenz: SMA50-Marktbreite in {location} "
                            f"({actual[0]}/{actual[1]}) widerspricht Snapshot "
                            f"({expected['SMA50'][0]}/{expected['SMA50'][1]})."
                        )
                    # If the report publishes a percentage beside the ratio,
                    # verify the arithmetic instead of accepting a plausible
                    # but incorrect model-generated percentage.
                    suffix = current[match.end():match.end() + 100]
                    percent = re.match(
                        r"(?i)^\s*(?:(?:von\s+\d+\s+)?(?:gültig(?:e|en|er|es)?\s+)?"
                        r"(?:Sektor[- ]?)?ETFs?\s*)?"
                        r"\(\s*(?P<value>[0-9]+(?:[.,][0-9]+)?)\s*%\s*\)",
                        suffix,
                    )
                    if not percent and re.search(r"(?i)Sektor-ETFs", suffix):
                        # Natural-language market breadth often places an
                        # explanatory phrase between the ratio and percentage:
                        # "3 von 11 Sektor-ETFs über SMA50 (18.2%, ...)".
                        percent = re.search(
                            r"(?i)\(\s*(?P<value>[0-9]+(?:[.,][0-9]+)?)\s*%",
                            suffix[:140],
                        )
                    if percent:
                        ratio_pct = (
                            (Decimal(actual[0]) * Decimal(100) / Decimal(actual[1])).quantize(
                                Decimal("0.1"), rounding=ROUND_HALF_UP
                            )
                            if actual[1] else None
                        )
                        shown_pct = Decimal(percent.group("value").replace(",", "."))
                        if ratio_pct is None or abs(shown_pct - ratio_pct) > Decimal("0.05"):
                            expected_pct_text = (
                                f"{ratio_pct:.1f} %" if ratio_pct is not None
                                else "nicht berechenbar (Nenner ist 0)"
                            )
                            errors.append(
                                f"Live-Markt-Konsistenz: Marktbreitenquote in {location} "
                                f"({actual[0]}/{actual[1]} = {shown_pct:.1f} %) ist rechnerisch falsch; "
                                f"erwartet {expected_pct_text}."
                            )
        if dollar_value is not None and re.search(r"(?i)DXY|DX-Y\.NYB|DX=F|\bUUP\b|Dollar-Proxy", current):
            if dollar_identity and "DX-Y.NYB" in dollar_identity:
                identity_pattern = r"(?i)(?:DXY(?:\s*\(DX-Y\.NYB\))?\s*\)*|DX-Y\.NYB)\s*(?:(?:stark(?:er|e|es)?|schwach(?:er|e|es)?|fest|robust)\s+)?(?:(?:erreicht|erreichte|notiert|notierte|steht|stand|liegt|lag|stieg|fiel)(?:\s+(?:bei|auf))?\s*)?(?:bei|:|=)?\s*(?!1M\b|3M\b)([0-9]+(?:[.,][0-9]+)?)"
                if (
                    re.search(r"(?i)DXY|DX-Y\.NYB", current)
                    and re.search(r"(?i)DX=F|\bUUP\b", current)
                    and re.search(r"(?i)gleich|entspricht|identisch|ist\s+(?:der|das)\s+", current)
                    and not re.search(r"(?i)DX-Y\.NYB", current)
                ):
                    errors.append("Live-Markt-Konsistenz: Future/ETF wird nicht als Spot-DXY gleichgesetzt.")
            elif dollar_identity and "DX=F" in dollar_identity:
                identity_pattern = r"(?i)(?:DX-Future\s*\(DX=F\)|DX=F)[^\r\n]{0,50}?(?:bei|:|=)\s*([0-9]+(?:[.,][0-9]+)?)"
                if re.search(r"(?i)DXY\s*\(DX-Y\.NYB\)|DX-Y\.NYB", current):
                    errors.append("Live-Markt-Konsistenz: DX-Future darf nicht als Spot-DXY bezeichnet werden.")
            else:
                identity_pattern = (
                    r"(?i)(?:UUP\s*\(US-Dollar-ETF\)|\bUUP\b)\s*\)?"
                    r"(?!\s*(?:1M|3M)\b)\s*"
                    r"(?:(?:notiert|steht|liegt)\s+(?:bei|auf)\s*|bei\s*|:|=)?"
                    r"\s*([0-9]+(?:[.,][0-9]+)?)(?!\s*%)"
                )
                if (
                    re.search(r"(?i)DXY|DX-Y\.NYB|DX=F", current)
                    and not re.search(r"(?i)NICHT VERFÜGBAR|NOT AVAILABLE", current)
                ):
                    errors.append("Live-Markt-Konsistenz: UUP-ETF darf nicht als DXY-Index oder DX-Future bezeichnet werden.")
            for match in re.finditer(identity_pattern, current):
                if _is_explicit_predecessor_value(current, match.start()):
                    continue
                # Bind a date only when it is in the annotation immediately
                # attached to this DXY value. A separate TIPS/treasury date
                # elsewhere on the sentence must not suppress a stale DXY.
                suffix = current[match.end():]
                annotation_body = None
                parenthetical = re.match(
                    r"\s*\((?P<body>(?:[^()]|\([^()]*\))*)\)", suffix
                )
                if parenthetical:
                    annotation_body = parenthetical.group("body")
                else:
                    comma_annotation = re.match(
                        r"\s*,\s*Quelle\s*:[^;\r\n]*?Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}",
                        suffix,
                        re.I,
                    )
                    if comma_annotation:
                        annotation_body = comma_annotation.group(0)
                dxy_date_match = re.search(
                    r"(?i)Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
                    annotation_body or "",
                )
                expected_dxy_date = expected_dates.get("DOLLAR_PROXY")
                if dxy_date_match and (
                    not expected_dxy_date or dxy_date_match.group(1) != expected_dxy_date
                ):
                    explicitly_historical = bool(re.search(
                        r"(?i)historisch|\bVorher\b|Vorjahr|letzter Bericht|damals|zum damaligen",
                        current,
                    ))
                    historical_delta = bool(
                        location == "Delta-Liste" and expected_dxy_date
                        and dxy_date_match.group(1) < expected_dxy_date
                    )
                    if not explicitly_historical and not historical_delta:
                        errors.append(
                            f"Live-Markt-Konsistenz: DXY-Datenstichtag in {location} "
                            f"({dxy_date_match.group(1)}) widerspricht Snapshot "
                            f"({expected_dxy_date or 'nicht verfügbar'}). "
                            "Ein aktueller DXY-Wert darf nicht mit einem abweichenden Datenstichtag ausgegeben werden."
                        )
                    continue
                actual = float(match.group(1).replace(",", "."))
                if abs(actual - dollar_value) > 0.005:
                    errors.append(
                        f"Live-Markt-Konsistenz: Dollar-Proxy in {location} ({match.group(1)}) "
                        f"widerspricht Snapshot ({dollar_value:.4f})."
                    )

    for section_key, body in scan_sections.items():
        for line in body.splitlines():
            # Portfolio prose is a current assessment, not an archive. An
            # undated DXY figure there must match the same-run snapshot; an
            # explicitly dated historical observation remains distinguishable.
            portfolio_dxy_claim = (
                section_key == "portfolio_auswirkung"
                and bool(re.search(r"(?i)\bDXY\b|DX-Y\.NYB", line))
                and not re.search(r"(?i)historisch|\bVorher\b|Vorjahr|letzter Bericht", line)
            )
            check_line(line, section_key, always_check=portfolio_dxy_claim)
    for line in delta_block.splitlines():
        check_line(line, "Delta-Liste", always_check=True)
    return list(dict.fromkeys(errors))


def _validate_five_part_macro_gate_coherence(text: str, *, require_macro: bool = False) -> list[str]:
    """Validate distinct authoritative data-package and interpretive phase gates."""
    from trading_radar_five_part import extract_public_sections

    sections = extract_public_sections(str(text or ""))
    executive = sections.get("gesamtmarkt_marktregime", "")
    if not executive:
        return ["Makro-Gate-Konsistenz: Abschnitt 1 fehlt."]
    macro_blocks = list(re.finditer(
        r"(?ims)^[ \t]*(?:#{1,6}[ \t]*)?MAKROPHASE[ \t]*\r?\n"
        r"(?P<body>.*?)(?=^[ \t]*---[ \t]*$|^<!--[ \t]*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START|\Z)",
        executive,
    ))
    if len(macro_blocks) != 1:
        if not macro_blocks and not require_macro:
            return []
        return ["Makro-Gate-Konsistenz: genau ein kanonischer MAKROPHASE-Block erforderlich."]
    body = macro_blocks[0].group("body")
    # Some legacy fixtures contain a bare MAKROPHASE heading as prose without
    # the canonical block. Keep those non-production fixtures compatible when
    # macro validation is optional; production passes require_macro=True.
    if not require_macro and not re.search(r"(?im)^[ \t]*Status[ \t]*:", body):
        return []
    status = re.search(
        r"(?im)^\s*Status\s*:\s*(EINDEUTIG|ÜBERGANG|GEMISCHT|NICHT EINDEUTIG)\s*$",
        body,
    )
    data_gate = re.search(
        r"(?im)^\s*Makro-Datenpaket-Gate\s*:\s*(FREIGEGEBEN|GESPERRT)\s*$",
        body,
    )
    phase_gate = re.search(
        r"(?im)^\s*Makrophasen-Gate\s*:\s*(FREIGEGEBEN|GESPERRT)\s*$",
        body,
    )
    legacy_gate = re.search(r"(?im)^\s*Makro-Gate\s*:", body)
    errors = []
    if legacy_gate:
        errors.append(
            "Makro-Gate-Konsistenz: mehrdeutiges Legacy-Feld 'Makro-Gate' im öffentlichen Bericht; "
            "Datenpaket- und Phasen-Gate müssen getrennt ausgewiesen werden."
        )
    if not status:
        errors.append("Makro-Gate-Konsistenz: Makrophasenstatus fehlt oder ist nicht kanonisch.")
    if not data_gate:
        errors.append("Makro-Gate-Konsistenz: autoritatives Makro-Datenpaket-Gate fehlt.")
    if not phase_gate:
        errors.append("Makro-Gate-Konsistenz: eigenständiges Makrophasen-Gate fehlt.")
    if status and data_gate and phase_gate:
        expected_phase_gate = (
            "GESPERRT"
            if status.group(1).upper() in {"NICHT EINDEUTIG", "GEMISCHT"}
            or data_gate.group(1).upper() == "GESPERRT"
            else "FREIGEGEBEN"
        )
        if phase_gate.group(1).upper() != expected_phase_gate:
            errors.append(
                "Makro-Gate-Konsistenz: Makrophasen-Gate muss "
                f"{expected_phase_gate} lauten (Status {status.group(1)}, "
                f"Datenpaket-Gate {data_gate.group(1)})."
            )
    return errors

def _validate_five_part_sector_rs_consistency(text: str) -> list[str]:
    """Bind all current 3M sector-RS claims in all five public sections to section 2.

    The section-2 matrix is the only authority. Both ticker/value orderings are
    recognized. Candidate-data dates are never used as sector-RS dates; missing
    inline RS dates inherit the matrix cutoff, while explicit RS dates must agree.
    Historical predecessor-delta statements are excluded from current checks.
    """
    from trading_radar_five_part import extract_public_sections

    sections = extract_public_sections(str(text or ""))
    keys = (
        "gesamtmarkt_marktregime",
        "relative_staerke_kapitalrotation",
        "thesen_szenarien_vorschau",
        "technische_kandidaten_trading",
        "portfolio_auswirkung",
    )
    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    matrix_section = sections.get("relative_staerke_kapitalrotation", "")
    has_matrix = bool(
        re.search(r"(?im)^\s*Sektoren\s*\(.*\bSPY\b.*relative\s+Verhältnis-RS\)\s*:", matrix_section)
        and re.search(
            r"(?im)^[ \t]*[-*•].*\b1M(?:-RS)?\b.*\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b",
            matrix_section,
        )
    )
    has_any_current_rs_claim = any(
        re.search(r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b", sections.get(key, ""))
        and any(
            re.search(rf"(?i)(?<![A-Z0-9]){ticker}(?![A-Z0-9])", line)
            for line in sections.get(key, "").splitlines()
            for ticker in tickers
        )
        for key in keys
    )
    if not has_matrix:
        return (
            ["M-11-SEKTOR-RS: Abschnitt 2 mit kanonischer Sektor-RS-Matrix fehlt."]
            if has_any_current_rs_claim else []
        )

    date_match = re.search(
        r"(?im)^[ \t]*(?:Gemeinsamer(?: abgeschlossener)?[ \t]+)?Datenstichtag[ \t]*:[ \t]*"
        r"(20\d{2}-\d{2}-\d{2})(?=T|[ \t]|$)",
        matrix_section,
    )
    matrix_date = date_match.group(1) if date_match else None

    marker = re.compile(r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b")

    def line_observations(section: str, ticker: str, *, is_candidate_section: bool = False):
        observations = []
        for line in section.splitlines():
            if not marker.search(line):
                continue
            indicator = re.search(r"(?i)\bIndikatoren\s*:", line)
            if indicator:
                searchable = line[indicator.end():]
            elif re.search(
                r"(?i)\b(?:Eintrittsbedingung|Bestätigungstrigger|Invalidierungstrigger)\s*:",
                line,
            ):
                continue
            else:
                searchable = line

            # Pair each 3M-RS marker with the nearest sector ticker. This is
            # essential for compact multi-ETF summary lines where several
            # tickers and values occur on one line.
            ticker_pattern = re.compile(
                r"(?i)(?<![A-Z0-9])(" + "|".join(tickers) + r")(?![A-Z0-9])"
            )
            ticker_matches = list(ticker_pattern.finditer(searchable))
            if not ticker_matches:
                continue

            for marker_match in marker.finditer(searchable):
                # Parse only the value belonging to this marker. A value may
                # follow the marker (including descriptive "bei" wording) or
                # precede it ("+1.90% 3M-RS").
                tail_start = marker_match.end()
                tail = searchable[tail_start:tail_start + 180]
                value_match = re.match(
                    r"(?i)\s*(?:[:=]\s*)?\(?\s*([+-]?\d+(?:[.,]\d+)?)\s*%?",
                    tail,
                )
                value_position = None
                if value_match is not None:
                    value_position = tail_start + value_match.start(1)
                else:
                    value_match = re.search(
                        r"(?i)\bbei\s*\(?\s*([+-]?\d+(?:[.,]\d+)?)\s*%?",
                        tail,
                    )
                    if value_match is not None:
                        value_position = tail_start + value_match.start(1)
                if value_match is None:
                    prefix_start = max(0, marker_match.start() - 180)
                    prefix = searchable[prefix_start:marker_match.start()]
                    value_match = re.search(
                        r"([+-]?\d+(?:[.,]\d+)?)\s*%?\s*\)?\s*$",
                        prefix,
                    )
                    if value_match is not None:
                        value_position = prefix_start + value_match.start(1)
                if value_match is None or value_position is None:
                    continue

                # Associate by the numeric value's position, not by the 3M
                # marker: in compact summaries the marker may sit closer to
                # the next ticker even though its value belongs to the prior.
                nearest_ticker = min(
                    ticker_matches,
                    key=lambda match: abs(
                        (match.start() + match.end()) / 2 - value_position
                    ),
                )
                if abs(nearest_ticker.start() - value_position) > 180:
                    continue
                try:
                    value = float(value_match.group(1).replace(",", "."))
                except (TypeError, ValueError, OverflowError):
                    continue

                value_end = value_position + len(value_match.group(1))
                next_ticker_starts = [
                    candidate.start() for candidate in ticker_matches
                    if candidate.start() > max(value_end, nearest_ticker.end())
                ]
                observation_end = min(next_ticker_starts) if next_ticker_starts else len(searchable)
                observation_tail = searchable[value_end:observation_end]
                # Bind the date to the exact RS value. A different metric earlier
                # on the same narrative line (e.g. gold futures dated 23 Dec)
                # must not become the date of a later XLE observation dated 24 Dec.
                rs_date_match = re.search(
                    r"(?i)\bSektor-RS-Datenstichtag\s*:\s*(20\d{2}-\d{2}-\d{2})",
                    observation_tail,
                )
                if rs_date_match:
                    observed_date = rs_date_match.group(1)
                elif not is_candidate_section:
                    generic_date = re.search(
                        r"(?i)\b(?:Datenstichtag|Datenstand)\s*:\s*(20\d{2}-\d{2}-\d{2})",
                        observation_tail,
                    )
                    observed_date = generic_date.group(1) if generic_date else matrix_date
                else:
                    observed_date = matrix_date
                if nearest_ticker.group(1).upper() == ticker:
                    observations.append((value, observed_date))
        return observations

    errors: list[str] = []
    if not matrix_date:
        errors.append("M-11-SEKTOR-RS: kanonischer Matrix-Datenstichtag fehlt oder ist nicht ISO-datiert.")

    # The authority consists only of explicit ETF matrix rows carrying both
    # 1M-RS and 3M-RS. Narrative claims elsewhere in section 2 are checked
    # against this authority, never allowed to redefine it.
    matrix_rows = "\n".join(
        line for line in matrix_section.splitlines()
        if re.match(r"^[ \t]*[-*•]", line)
        and re.search(r"(?i)\b1M(?:-RS)?\b", line)
        and re.search(r"(?i)\b3M(?:-RS|[- ]Relative[- ]Stärke)?\b", line)
        and any(
            re.search(rf"(?i)(?<![A-Z0-9]){ticker}(?![A-Z0-9])", line)
            for ticker in tickers
        )
    )
    matrix_values: dict[str, float] = {}
    for ticker in tickers:
        found = line_observations(matrix_rows, ticker)
        if not found:
            errors.append(f"M-11-SEKTOR-RS: kanonische Matrix enthält keinen 3M-RS-Wert für {ticker}.")
            continue
        values = {value for value, _date in found}
        if len(values) != 1:
            errors.append(f"M-11-SEKTOR-RS: Matrix enthält für {ticker} mehrere widersprüchliche 3M-RS-Werte.")
            continue
        dates = {date for _value, date in found}
        if len(dates) > 1:
            errors.append(f"M-11-SEKTOR-RS: Matrix enthält für {ticker} mehrere Datenstichtage.")
            continue
        matrix_values[ticker] = next(iter(values))

    # All five sections participate. The executive predecessor delta is the
    # sole exception because it explicitly describes historical change.
    section_labels = {
        "gesamtmarkt_marktregime": "Executive-Abschnitt",
        "relative_staerke_kapitalrotation": "Matrix-/Relative-Stärke-Abschnitt",
        "thesen_szenarien_vorschau": "Thesenabschnitt",
        "technische_kandidaten_trading": "Technische-Kandidaten-Abschnitt",
        "portfolio_auswirkung": "Portfolio-Abschnitt",
    }
    comparison_sections = []
    for key in keys:
        body = sections.get(key, "")
        if key == "gesamtmarkt_marktregime":
            body = re.sub(
                r"(?ims)^[ \t]*(?:2\s*[–-]\s*4\s+)?Wichtigste Veränderungen seit dem letzten Bericht\s*:\s*.*?"
                r"(?=^[ \t]*(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top|Belegte Verlierer|Nächste beobachtbare)\b|\Z)",
                "", body,
            )
            body = re.sub(
                r"(?im)^[ \t]*ENTFALLEN AUS DER DELTA-LISTE\s*:\s*\r?\n"
                r"(?:[ \t]*[-*•][^\r\n]*(?:\r?\n|$))*", "", body,
            )
        comparison_sections.append((section_labels[key], key, body))

    for ticker in tickers:
        if ticker not in matrix_values:
            continue
        authoritative = matrix_values[ticker]
        for section_name, key, body in comparison_sections:
            observations = line_observations(
                body, ticker, is_candidate_section=(key == "technische_kandidaten_trading")
            )
            for value, observed_date in observations:
                if matrix_date and observed_date and observed_date != matrix_date:
                    errors.append(
                        f"M-11-SEKTOR-RS: {section_name} nennt {ticker} mit Sektor-RS-Datenstichtag "
                        f"{observed_date}, Matrixstichtag ist {matrix_date}."
                    )
                elif abs(value - authoritative) > 1e-9:
                    errors.append(
                        f"M-11-SEKTOR-RS: {section_name} widerspricht dem Matrixwert für {ticker} "
                        f"({authoritative:+.2f} %; Stichtag {matrix_date or 'nicht ausgewiesen'})."
                    )
    return list(dict.fromkeys(errors))



def validate_five_part_report(text: str, *, annex=None, require_macro: bool = False, require_final_marker: bool = False) -> list[str]:
    """Validate the public five-part report and its same-run market snapshot."""
    from trading_radar_five_part import validate_five_part_contract
    report = str(text or "")
    errors = (
        validate_five_part_contract(report, annex=annex)
        + _validate_five_part_live_market_delta_consistency(report)
        + _validate_five_part_additional_snapshot_metrics(report)
        + _validate_five_part_sector_rs_consistency(report)
        + _validate_five_part_macro_gate_coherence(report, require_macro=require_macro)
    )
    if require_final_marker:
        markers = re.findall(
            r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(FINAL|NICHT_FINAL)\s*$",
            report,
        )
        if len(markers) != 1:
            errors.append(
                "Fachlich-FINAL-Gate: genau ein eindeutiger Statusmarker ist erforderlich."
            )
        elif markers[0] != "FINAL":
            errors.append(
                "Fachlich-FINAL-Gate: Bericht trägt NICHT_FINAL und darf nicht freigegeben werden."
            )
    return list(dict.fromkeys(errors))


def _m06_find_candidate_group_headings(candidate_section: str):
    """Find only explicit candidate-group headings, never prose or code examples."""
    from trading_radar_five_part import _mask_fenced_code
    candidate_section = _mask_fenced_code(candidate_section)
    group_patterns = (
        (
            "bestätigte Setups",
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:BESTÄTIGTE\s+SETUPS|FREIGEGEBENE\s+SETUPS)[ \t]*:",
        ),
        (
            "Watchlist",
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?WATCHLIST[ \t]*:",
        ),
        (
            "verworfene Kandidaten",
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:VERWORFENE\s+KANDIDATEN|ABGELEHNTE\s+KANDIDATEN)[ \t]*:",
        ),
    )
    matches = []
    for label, pattern in group_patterns:
        matches.extend((label, match) for match in re.finditer(pattern, candidate_section))
    return matches


def validate_report(text: str) -> list[str]:
    errors: list[str] = []
    if not text.strip():
        return ["Radar-Bericht ist leer"]

    matches = list(HEADER_RE.finditer(text))
    expected = list(SECTION_NAMES)
    found = [(int(m.group("number")), m.group("title").strip(), m.start(), m.end()) for m in matches]

    for number, title in enumerate(expected, start=1):
        matching = [item for item in found if item[0] == number and item[1].casefold() == title.casefold()]
        if len(matching) != 1:
            errors.append(f"Pflichtabschnitt {number} ({title}): erwartet genau einmal, gefunden {len(matching)}")

    valid = [item for item in found if item[1].casefold() in {x.casefold() for x in expected}]
    if len(valid) == 8 and [item[0] for item in valid] != list(range(1, 9)):
        errors.append("Trading-Radar-Abschnitte stehen nicht in Soll-Reihenfolge")

    # Check content only for correctly identified section headings. The body
    # ends at the next numbered expected heading; empty/placeholder bodies fail.
    for number, title, start, end in found:
        if number < 1 or number > 8 or title.casefold() != expected[number - 1].casefold():
            continue
        later = [
            item[2] for item in found
            if item[2] > start and item[0] in range(number + 1, 9)
            and item[1].casefold() == expected[item[0] - 1].casefold()
        ]
        body_end = min(later) if later else len(text)
        body = text[end:body_end].strip()
        body = re.sub(r"(?im)^TRADING_RADAR_FACHLICH_FINAL=.*$", "", body).strip()
        meaningful = re.sub(r"[\W_]", "", body, flags=re.UNICODE)
        if len(meaningful) < 20:
            errors.append(f"Pflichtabschnitt {number} ({title}): Inhalt fehlt/zu kurz")


    # Fachlich unvollständige Berichte dürfen den regulären Publikations-Gate
    # nicht passieren. NICHT_FINAL bleibt ein Fehler-/Teilbericht.
    status = re.findall(r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(FINAL|NICHT_FINAL)\s*$", text)
    if len(status) != 1:
        errors.append("Fachstatusmarker fehlt oder ist nicht eindeutig")
    elif status[0] != "FINAL":
        errors.append("Fachstatus NICHT_FINAL: reguläre Veröffentlichung gesperrt")

    executive = _section_body(text, 1, SECTION_NAMES[0])
    errors.extend(validate_macro_phase_block(executive))
    errors.extend(validate_executive_market_metric_consistency(text))
    errors.extend(validate_thesis_version_consistency(text))

    # M-02: a market-regime label must be tied to the actual market snapshot.
    # A qualitative label alone is insufficient: breadth, rates and
    # dollar/liquidity/volatility observations must be independently visible.
    executive = _section_body(text, 1, SECTION_NAMES[0])
    regime_match = re.search(
        r"(?im)^\s*(?:[-*•]\s*)?Marktregime\s*:\s*([^\r\n]+)", executive
    )
    if not regime_match or _MISSING_VALUE_RE.fullmatch(regime_match.group(1).strip()):
        errors.append("M-02: explizite, nichtleere Marktregime-Einstufung fehlt.")
    cutoff_match = re.search(
        r"(?im)^\s*Marktregime-Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})\s*$",
        executive,
    )
    if not cutoff_match:
        errors.append("M-02: Datenstichtag der Marktregime-Einstufung fehlt oder ist nicht ISO-datiert.")
    breadth_line = next(
        (line for line in executive.splitlines() if re.search(r"(?i)Indizes(?:/|\s+und\s+)Marktbreite\s*:", line)),
        "",
    )
    if not re.search(r"\b\d+\s*/\s*\d+\b", breadth_line):
        errors.append("M-02: Marktbreite benötigt einen numerischen Zähler/Nenner-Nachweis.")
    rates_line = next(
        (line for line in executive.splitlines() if re.search(r"(?i)Zinsen/Renditen\s*:", line)),
        "",
    )
    if not extract_us10y_observations(
        rates_line, allow_run1270_context=_is_run1270_us_curve_context(rates_line)
    ):
        errors.append("M-02: US-10Y-Rendite fehlt als numerische Beobachtung.")
    risk_lines = [
        line for line in executive.splitlines()
        if re.search(r"(?i)Dollar/Liquidität/Volatilität\s*:", line)
    ]
    risk_line = risk_lines[0] if risk_lines else ""
    if len(risk_lines) != 1:
        errors.append("M-02: kanonisches Dollar/Liquidität/Volatilität-Feld muss genau einmal vorkommen.")
    vix_risk_values = re.findall(
        r"(?i)(?<![A-Z0-9])(?:VIX|Cboe\s+Volatility\s+Index(?:\s*\(\^VIX\))?)"
        r"\s*[:=]?\s*([+-]?\d+(?:[,.]\d+)?)",
        risk_line,
    )
    dxy_risk_values = re.findall(
        r"(?i)(?<![A-Z0-9])(?:DXY(?:\s*\((?:DX-Y\.NYB|DX=F)\))?|Dollar[- ]?proxy(?:\s+UUP(?:\s*\(US-Dollar-ETF\))?)?)\s*[:=]?\s*([+-]?\d+(?:[,.]\d+)?)",
        risk_line,
    )
    invalid_dxy_labels = [
        ticker.strip()
        for ticker in re.findall(r"(?i)(?<![A-Z0-9])DXY\s*\(([^)]+)\)", risk_line)
        if ticker.strip().upper() not in {"DX-Y.NYB", "DX=F"}
    ]
    if invalid_dxy_labels:
        errors.append(
            "M-02: DXY-Label enthält unzulässigen Ticker/Proxy "
            + ", ".join(sorted(set(invalid_dxy_labels)))
            + "; nur DX-Y.NYB oder DX=F dürfen als DXY bezeichnet werden (UUP ist ein ETF-Proxy)."
        )
    if len(vix_risk_values) != 1:
        errors.append("M-02: genau eine numerische VIX-Beobachtung im kanonischen Risikofeld erforderlich.")
    if len(dxy_risk_values) != 1:
        errors.append("M-02: genau eine numerische DXY-/Dollarproxy-Beobachtung im kanonischen Risikofeld erforderlich.")

    # M-02 requires the last actually completed VIX and dollar-proxy close.
    # Spot DXY/USDX futures use the common index close; UUP is checked against
    # the completed VIX/ETF session and is never labelled as the DXY index.
    run_match = re.search(
        r"(?im)^\s*(?:[-*•]\s*)?Datenstand UTC\s*:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s*$",
        executive,
    )
    try:
        run_dt = datetime.datetime.fromisoformat(run_match.group(1).replace("Z", "+00:00")) if run_match else None
    except ValueError:
        run_dt = None
    if run_dt is None or run_dt.tzinfo is None:
        errors.append("M-02: timezone-behafteter UTC-Report-/Run-Zeitstempel fehlt oder ist unparsebar.")

    live_specs = (
        ("VIX", r"(?i)^\s*[-*•]\s*Volatilität VIX\s*:", r"(?i)Quelle\s*:\s*Yahoo Finance\s*\(\^VIX\)", r"(?i)Volatilität VIX\s*:\s*([+-]?\d+(?:[,.]\d+)?)"),
        ("Dollarproxy", r"(?i)^\s*[-*•]\s*Dollar-Proxy\b", None, r"(?i)Dollar-Proxy(?:\s+[^:]+)?\s*:\s*([+-]?\d+(?:[,.]\d+)?)"),
    )
    for label, line_re, source_re, value_re in live_specs:
        source_lines = [line for line in executive.splitlines() if re.search(line_re, line)]
        if len(source_lines) != 1:
            errors.append(f"M-02: genau eine Live-Provenienzzeile für {label} erforderlich.")
            continue
        observation_line = source_lines[0]
        retrieved_match = re.search(
            r"(?i)Abrufzeit\s*:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))",
            observation_line,
        )
        observed_match = re.search(r"(?i)Datenstichtag\s*:\s*(\d{4}-\d{2}-\d{2})(?![T\d])", observation_line)
        try:
            retrieved_dt = datetime.datetime.fromisoformat(retrieved_match.group(1).replace("Z", "+00:00")) if retrieved_match else None
            observed_date = datetime.date.fromisoformat(observed_match.group(1)) if observed_match else None
        except ValueError:
            retrieved_dt = observed_date = None
        snapshot_value = re.search(value_re, observation_line)
        risk_values = vix_risk_values if label == "VIX" else dxy_risk_values
        dollar_ticker = None
        if label == "Dollarproxy":
            ticker_match = re.search(r"(?i)\((DX-Y\.NYB|DX=F|UUP)\)", observation_line)
            dollar_ticker = ticker_match.group(1).upper() if ticker_match else None
            source_ok = bool(
                dollar_ticker
                and re.search(
                    rf"(?i)Quelle\s*:\s*Yahoo Finance\s*\({re.escape(dollar_ticker)}\)",
                    observation_line,
                )
            )
            expected_unit = "USD je Anteil" if dollar_ticker == "UUP" else "Indexpunkte"
            unit_ok = bool(re.search(
                rf"(?i)Einheit\s*:\s*{re.escape(expected_unit)}\b", observation_line
            ))
        else:
            source_ok = bool(re.search(source_re, observation_line))
            unit_ok = bool(re.search(r"(?i)Einheit\s*:\s*Indexpunkte\b", observation_line))
        delay_ok = bool(re.search(r"(?i)Verzögerung\s*:\s*Tages-Schlusskurs\b", observation_line))
        date_ok = bool(cutoff_match and observed_date is not None and observed_date.isoformat() == cutoff_match.group(1))
        chronology_ok = False
        if (
            retrieved_dt is not None and retrieved_dt.tzinfo is not None
            and observed_date is not None and run_dt is not None and run_dt.tzinfo is not None
            and run_dt.utcoffset() == datetime.timedelta(0)
        ):
            retrieved_utc = retrieved_dt.astimezone(datetime.timezone.utc)
            run_utc = run_dt.astimezone(datetime.timezone.utc)
            if label == "Dollarproxy" and dollar_ticker == "UUP":
                expected_at_retrieval = _m02_expected_vix_session_date(retrieved_utc)
                expected_at_run = _m02_expected_vix_session_date(run_utc)
            else:
                expected_at_retrieval = _m02_expected_common_session_date(retrieved_utc)
                expected_at_run = _m02_expected_common_session_date(run_utc)
            chronology_ok = bool(
                retrieved_utc <= run_utc
                and expected_at_retrieval is not None
                and expected_at_run is not None
                and observed_date == expected_at_retrieval == expected_at_run
            )
        value_ok = False
        if snapshot_value and len(risk_values) == 1:
            try:
                value_ok = abs(float(snapshot_value.group(1).replace(",", ".")) - float(risk_values[0].replace(",", "."))) <= 0.005
            except (TypeError, ValueError, OverflowError):
                value_ok = False
        if not all((source_ok, unit_ok, delay_ok, date_ok, chronology_ok, value_ok)):
            errors.append(f"M-02: {label}-Beobachtung ist nicht frisch oder ihre Quelle/Zeit-/Einheiten-/Wertprovenienz ist inkonsistent.")

    # Tab 2 muss im Bericht als deterministischer Quellenblock vorkommen und
    # die ausgewiesene Zeilenzahl muss mit den exportierten Datensätzen stimmen.
    # Bound the block at chapter 11, not only at the final status marker.
    # Otherwise method/data-appendix lines are accidentally included in the
    # export digest and a correct SHA-256 appears invalid.
    # The canonical 10.5 block may sit before portfolio row 11. Stop at the
    # first subsequent numbered portfolio row (11+) OR at the semantic
    # methodology heading; otherwise rows 11+ contaminate the Tab-2 digest.
    next_numbered_heading = (
        r"^[ \t]*(?:#{1,6}\s*)?(?:1[1-9]|[2-9]\d)"
        r"(?:\s*[.·](?!\d)|\s+)[^\r\n]*$"
    )
    closed_pattern = re.compile(
        r"(?ims)^[ \t]*(?:#{1,6}\s*)?10\.5[.]?\s+Geschlossene Positionen[^\r\n]*\r?\n(.*?)"
        r"(?=" + next_numbered_heading + r"|^[ \t]*TRADING_RADAR_FACHLICH_FINAL=|\Z)"
    )
    closed_sections = list(closed_pattern.finditer(text))
    if len(closed_sections) > 1:
        errors.append("Mehrere Abschnitte 10.5 Geschlossene Positionen gefunden")
    canonical_sections = [
        match for match in closed_sections
        if re.search(r"(?m)^TAB-2-ANZAHL=\d+\s*$", match.group(1))
        and re.search(r"(?m)^TAB-2-QUELLE=[^\r\n]+\s*$", match.group(1))
    ]
    if len(canonical_sections) == 1:
        closed = canonical_sections[0]
    elif not closed_sections:
        closed = None
        errors.append("Geschlossene-Positionen-Abschnitt 10.5 fehlt")
    elif not canonical_sections:
        closed = closed_sections[0]
    else:
        closed = None
        errors.append("Mehrere kanonische Tab-2-Exportblöcke gefunden")
    if closed is not None:
        body = closed.group(1)
        count_match = re.search(r"(?m)^TAB-2-ANZAHL=(\d+)\s*$", body)
        source_match = re.search(r"(?m)^TAB-2-QUELLE=([^\r\n]+)\s*$", body)
        if not source_match or not source_match.group(1).strip():
            errors.append("Tab-2-Quellenmarker fehlt oder ist leer")
        ticker_values = [
            match.group(1).strip()
            for line in body.splitlines()
            if (match := re.search(r"(?:^\s*(?:[-*•]\s*)?|\|\s*)Ticker:\s*([^|\r\n]+)", line))
        ]
        rows = ticker_values
        if not count_match:
            errors.append("Tab-2-Quellen-/Exportzählung fehlt")
        elif int(count_match.group(1)) != len(rows):
            errors.append(f"Tab-2-Zählung widerspricht Positionszeilen: gemeldet={count_match.group(1)}, erkannt={len(rows)}")
        position_lines = [
            line for line in body.splitlines()
            if re.search(r"(?:^\s*(?:[-*•]\s*)?|\|\s*)Ticker:\s*\S+", line)
        ]
        # Jede Position muss ueber den vereinbarten Schluessel Ticker +
        # Einstiegsdatum identifizierbar sein. Der komplette Zeilentext ist
        # kein geeigneter Schluessel, da Quellzeilennummern unterschiedlich
        # sein koennen und weitere Faktenfelder sich wiederholen duerfen.
        position_keys = []
        invalid_identity_rows = []
        for line in position_lines:
            ticker_match = re.search(r"(?:^\s*(?:[-*•]\s*)?|\|\s*)Ticker:\s*([^|\r\n]+)", line)
            entry_match = re.search(r"(?:^|\s)Einstiegsdatum:\s*([^|\r\n]+)", line)
            source_row_match = re.search(r"(?:^|\s)Quellzeile:\s*(\d+)\b", line)
            ticker = ticker_match.group(1).strip().casefold() if ticker_match else ""
            entry_date = entry_match.group(1).strip() if entry_match else ""
            source_row = source_row_match.group(1) if source_row_match else "?"
            normalized_date = _normalize_tab2_entry_date(entry_date)
            if not ticker or normalized_date is None:
                invalid_identity_rows.append(source_row)
            else:
                position_keys.append((ticker, normalized_date))
        if invalid_identity_rows:
            errors.append(
                "Tab-2-Positionsidentitaet fehlt: Ticker+Einstiegsdatum "
                "nicht verifizierbar bei Quellzeilen " + ", ".join(invalid_identity_rows)
            )
        duplicate_keys = sorted(
            f"{ticker}|{entry_date}"
            for ticker, entry_date in set(position_keys)
            if position_keys.count((ticker, entry_date)) > 1
        )
        if duplicate_keys:
            errors.append(
                "Tab-2-Positionsschluessel Ticker+Einstiegsdatum doppelt: "
                + ", ".join(duplicate_keys)
            )
        source_rows = []
        for line in position_lines:
            source_match_row = re.search(r"(?:^|\s)Quellzeile:\s*(\d+)\b", line)
            if source_match_row:
                source_rows.append(int(source_match_row.group(1)))
        if position_lines and len(source_rows) != len(position_lines):
            errors.append("Tab-2-Quellzeilennummer fehlt bei mindestens einem Positionsdatensatz")
        if len(set(source_rows)) != len(source_rows):
            errors.append("Tab-2-Quellzeilennummer ist doppelt; Quellen-/Exportidentität nicht eindeutig")
        if "TAB-2-QUELLE NICHT VERIFIZIERBAR" in body:
            errors.append("Tab-2-Quelle im Bericht als nicht verifizierbar markiert")
        digest_match = re.search(r"(?m)^TAB-2-EXPORT-SHA256=([0-9a-f]{64})\s*$", body)
        if not digest_match:
            errors.append("Tab-2-Export-Fingerabdruck fehlt oder ist ungueltig")
        else:
            # Hash only the exact Tab-2 payload before its fingerprint line.
            # Report-level findings appended after the fingerprint are outside
            # the exported payload and must not invalidate its digest.
            payload = body[:digest_match.start()]
            export_lines = [line.rstrip() for line in payload.splitlines()]
            while export_lines and not export_lines[0].strip():
                export_lines.pop(0)
            while export_lines and not export_lines[-1].strip():
                export_lines.pop()
            export_lines = [line for line in export_lines
                            if not line.startswith("TAB-2-EXPORT-SHA256=")]
            actual_digest = hashlib.sha256("\n".join(export_lines).encode("utf-8")).hexdigest()
            if actual_digest != digest_match.group(1):
                errors.append("Tab-2-Export-Fingerabdruck stimmt nicht mit gespeicherten Zeilen ueberein")
        if count_match and int(count_match.group(1)) > 0 and not ticker_values:
            errors.append("Tab-2 meldet Positionen, aber keine konkreten Ticker-Datensätze")

    if r"\n" in text:
        errors.append("Bericht enthält literal \\n statt physischer Zeilenumbrüche")

    _validate_m05_m10(text, errors)
    appendix = _section_body(text, 8, SECTION_NAMES[7])
    quality_match = re.search(
        r"(?i)OHLCV-Qualitätsstatus\s*:\s*VALID\s*=\s*(\d+)\s*[,;]\s*"
        r"MISSING\s*=\s*(\d+)\s*[,;]\s*STALE\s*=\s*(\d+)\s*[,;]\s*"
        r"INVALID\s*=\s*(\d+).*?Summe\s*=\s*(\d+)\s*/\s*(\d+)",
        appendix,
    )
    if not quality_match:
        errors.append("M-03: OHLCV-Qualitätsstatus VALID/MISSING/STALE/INVALID mit vollständiger Summenkontrolle fehlt.")
    else:
        valid, missing, stale, invalid, total, universe = map(int, quality_match.groups())
        if valid + missing + stale + invalid != total or total != universe:
            errors.append("M-03: OHLCV-Zustandsklassen sind nicht disjunkt/vollständig oder ihre Summe entspricht nicht dem geprüften Universum.")
        state_lists = {}
        for state in ("VALID", "MISSING", "STALE", "INVALID"):
            match = re.search(rf"(?im)^OHLCV-Symbole-{state}:\s*(.+)$", appendix)
            if not match or match.group(1).strip().casefold() in {"nicht verifizierbar", "fehlt"}:
                errors.append(f"M-03: vollständige Symbolzuordnung für {state} fehlt.")
                continue
            values = [] if match.group(1).strip().upper() == "KEINE" else [
                item.strip().upper() for item in match.group(1).split(",") if item.strip()
            ]
            state_lists[state] = values
            ticker_pattern = re.compile(r"(?:\^[A-Z0-9][A-Z0-9._=/\-]{0,29}|[A-Z0-9][A-Z0-9._=/\-]{0,29})")
            malformed = [ticker for ticker in values if not ticker_pattern.fullmatch(ticker)]
            if malformed:
                errors.append(f"M-03: Symbolzuordnung {state} enthält keine tickerreinen Identitäten: " + ", ".join(malformed[:10]))
            expected_count = {"VALID": valid, "MISSING": missing, "STALE": stale, "INVALID": invalid}[state]
            if len(values) != expected_count:
                errors.append(f"M-03: Symbolanzahl der Klasse {state} stimmt nicht mit der Statuszählung überein.")
        flattened = [ticker for values in state_lists.values() for ticker in values]
        if len(flattened) != len(set(flattened)):
            errors.append("M-03: Ein Symbol ist mehreren OHLCV-Zustandsklassen zugeordnet.")
        if len(flattened) != universe:
            errors.append("M-03: Symbolstatusliste deckt das geprüfte Universum nicht exakt ab.")
        non_valid = missing + stale + invalid
        if non_valid > 0 and re.search(
            r"(?i)OHLCV[^\r\n]{0,180}(?:vollständig\s*,?\s*)?keine\s+"
            r"(?:historischen\s+)?Datenlücken|"
            r"keine\s+fehlenden\s+OHLCV[- ]?(?:Daten|Kerzen|Handelstage)|"
            r"keine\s+(?:historischen\s+)?Datenlücken[^\r\n]{0,180}OHLCV",
            text,
        ):
            errors.append(
                "M-03: Freitext behauptet Datenlückenfreiheit, obwohl die OHLCV-Statuszählung "
                f"{non_valid} nicht-VALID Symbole ausweist."
            )
        mapping_unverifiable = bool(re.search(
            r"(?i)Kandidaten-Mapping\s*:\s*NICHT VERIFIZIERBAR", appendix
        ))
        if mapping_unverifiable and re.search(
            r"(?i)Kandidaten\s+nicht\s+eingeschränkt", appendix
        ):
            errors.append(
                "M-03: Kandidaten-Mapping ist NICHT VERIFIZIERBAR, zugleich werden Kandidaten "
                "als nicht eingeschränkt bezeichnet."
            )
    if not re.search(r"(?i)Kandidaten-Mapping\s*:\s*(?:vollständig|vollstaendig|unvollständig|unvollstaendig|NICHT VERIFIZIERBAR)", appendix):
        errors.append("M-03: Vollständigkeit des Kandidaten-Mappings muss ausdrücklich ausgewiesen werden.")
    return errors


def validate_run_evidence(path: Path, *, require_report_gate: bool = True) -> list[str]:
    errors = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"M-08: Run-Evidence fehlt oder ist unlesbar: {exc}"]
    identity = payload.get("run_identity") if isinstance(payload, dict) else None
    if not isinstance(identity, dict):
        return ["M-08: Run-Evidence enthält keine run_identity."]
    commit = str(identity.get("commit_sha") or "")
    run_id = str(identity.get("workflow_run_id") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit, re.I):
        errors.append("M-08: Commit-SHA fehlt oder ist kein vollständiger Git-SHA.")
    if not run_id.isdigit():
        errors.append("M-08: GitHub-Workflow-Run-ID fehlt.")
    if not str(identity.get("repository") or "").strip() or not str(identity.get("ref") or "").strip():
        errors.append("M-08: Repository und Git-Ref müssen im Run-Evidence-Nachweis vorhanden sein.")
    hashes = identity.get("source_file_hashes")
    required_source_hashes = {
        "Trading_Radar_Alleinauswertung.py",
        "trading_radar_neuauswertung.py",
        "trading_radar_market_first.py",
        "trading_radar_thesen.py",
        "trading_radar_report_gate.py",
        "trading_radar_run_evidence.py",
        "trading_radar_portfolio_performance.py",
        "makro_szenario.py",
        "offene_positionen_check.py",
        "historical_ohlcv.py",
        "historical_ohlcv_pending_queue.py",
        "einzel_check.py",
        "ohlcv_release_bundle.py",
        "scripts/get_gh_release_assets.sh",
        "scripts/restore_ohlcv_release_bundle.sh",
        ".github/workflows/main.yml",
        ".github/workflows/einzel_check.yml",
    }
    if not isinstance(hashes, dict) or not required_source_hashes.issubset(set(hashes or {})) or any(
        not re.fullmatch(r"[0-9a-f]{64}", str(value or ""), re.I)
        for value in (hashes or {}).values()
    ):
        errors.append("M-08: SHA256 der vollständigen kritischen Quellcodedateien fehlen oder sind unvollständig.")
    gates = identity.get("gate_results")
    required_gates = (
        "TRADING_RADAR_CONTRACT_OUTCOME", "TRADING_RADAR_STEP_OUTCOME",
        "TRADING_RADAR_OHLCV_PERSISTENCE_GATE", "TRADING_RADAR_OHLCV_QUEUE_GATE",
        "TRADING_RADAR_MARKET_FIRST_GATE",
        "TRADING_RADAR_FACHLICH_FINAL",
    ) + (("TRADING_RADAR_REPORT_GATE", "TRADING_RADAR_REPORT_GATE_OUTCOME")
         if require_report_gate else ())
    if not isinstance(gates, dict) or any(not gates.get(key) for key in required_gates):
        errors.append("M-08: Datenvertrags-, Lauf-, OHLCV-Persistenz-, Pending-Queue- und Market-First-Gate-Ergebnisse sind nicht vollständig mit dem Laufnachweis verknüpft.")
    elif (
        gates.get("TRADING_RADAR_CONTRACT_OUTCOME") != "success"
        or gates.get("TRADING_RADAR_STEP_OUTCOME") != "success"
        or gates.get("TRADING_RADAR_OHLCV_PERSISTENCE_GATE") != "PASS"
        or gates.get("TRADING_RADAR_OHLCV_QUEUE_GATE") != "PASS"
        or gates.get("TRADING_RADAR_MARKET_FIRST_GATE") != "PASS"
        or (require_report_gate and gates.get("TRADING_RADAR_REPORT_GATE") not in {"PASS", "FAIL"})
        or (require_report_gate and gates.get("TRADING_RADAR_REPORT_GATE_OUTCOME") not in {"success", "failure"})
        or gates.get("TRADING_RADAR_FACHLICH_FINAL") not in {"FINAL", "NICHT_FINAL"}
    ):
        errors.append("M-08: Mindestens ein verpflichtendes technisches Gate (einschliesslich Pending-Queue) ist nicht PASS/success.")
    start = payload.get("start")
    end = payload.get("end")
    if not isinstance(start, dict) or not isinstance(end, dict):
        errors.append("M-08: Start- und Endnachweis sind beide verpflichtend.")
        start = start if isinstance(start, dict) else {}
        end = end if isinstance(end, dict) else {}
    source_entries = end.get("sources") if isinstance(end, dict) else None
    if not isinstance(source_entries, list) or not source_entries or any(
        not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256") or ""), re.I)
        for item in source_entries if isinstance(item, dict)
    ) or any(not isinstance(item, dict) for item in (source_entries or [])):
        errors.append("M-08: Eingangsdaten-/Quellen-SHA256 fehlen im Endnachweis.")
    if start and end:
        start_identity = start.get("run_identity") or {}
        end_identity = end.get("run_identity") or {}
        if start_identity.get("commit_sha") != end_identity.get("commit_sha") or start_identity.get("workflow_run_id") != end_identity.get("workflow_run_id"):
            errors.append("M-08: Start- und Endnachweis stammen nicht vom selben Commit/Lauf.")
    return errors


def main() -> int:
    if len(sys.argv) not in (2, 4) or (len(sys.argv) == 4 and sys.argv[2] != "--evidence"):
        print("Usage: python trading_radar_report_gate.py REPORT.txt [--evidence RUN_EVIDENCE.json]", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"REPORT_CHECK=FAIL | Bericht nicht lesbar: {exc}")
        return 1
    # The command-line report gate is the external publication boundary.
    # It accepts only the canonical five-section public report; the eight-section
    # legacy validator remains available solely to internal migration/tests.
    annex = None
    from trading_radar_five_part import validate_technical_annex
    sections = re.search(
        r"(?is)^\s*5\s*[.·]\s*Portfolio-Auswirkung\s*$"
        r"(?P<body>.*?)(?=^TRADING_RADAR_FACHLICH_FINAL=)",
        text, re.M,
    )
    portfolio_body = sections.group("body") if sections else ""
    file_matches = list(re.finditer(r"(?im)^Datei:\s*(.+?)\s*$", portfolio_body))
    sha_matches = list(re.finditer(r"(?im)^SHA-256:\s*([0-9a-f]{64})\s*$", portfolio_body))
    errors = []
    if len(file_matches) != 1 or len(sha_matches) != 1:
        errors.append(
            "Externe Freigabe: technische Anlage benötigt genau eine eindeutige Datei- und SHA-256-Referenz."
        )
    else:
        annex_name = file_matches[0].group(1).strip()
        annex_sha256 = sha_matches[0].group(1)
        if Path(annex_name).name != annex_name:
            errors.append("Externe Freigabe: ungültiger Anlagen-Dateiname.")
        else:
            annex_path = path.parent / annex_name
            if not annex_path.is_file():
                errors.append(f"Externe Freigabe: technische Anlage fehlt: {annex_name}")
            else:
                try:
                    with zipfile.ZipFile(annex_path, "r") as archive:
                        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                    annex_validation_errors = validate_technical_annex(annex_path, annex_sha256)
                    errors.extend(annex_validation_errors)
                    # Do not pass an invalid/malformed manifest into the report
                    # cross-binding validator. The annex failure already blocks
                    # publication; keeping annex=None also prevents a malformed
                    # manifest from turning a clean gate failure into a traceback.
                    if isinstance(manifest, dict) and not annex_validation_errors:
                        annex = {"path": str(annex_path), "sha256": annex_sha256, "manifest": manifest}
                except Exception as exc:
                    annex = None
                    errors.append(f"Externe Freigabe: technische Anlage nicht lesbar: {type(exc).__name__}: {exc}")
    errors.extend(validate_five_part_report(text, annex=annex, require_macro=True, require_final_marker=True))
    try:
        from trading_radar_neuauswertung import audit_market_first_content
        errors.extend(audit_market_first_content(text))
    except Exception as exc:
        errors.append(
            "Externe Freigabe: unabhängige Markt-/Thesen-/Kandidatenprüfung nicht ausführbar: "
            f"{type(exc).__name__}: {exc}"
        )
    if len(sys.argv) == 4:
        errors.extend(validate_run_evidence(Path(sys.argv[3])))
    if errors:
        for error in dict.fromkeys(errors):
            print(f"REPORT_CHECK=FAIL | {error}")
        return 1
    print("REPORT_CHECK=PASS | exakt fünf öffentliche Hauptabschnitte; Vertrag, Markt-Konsistenz und Anlage geprüft")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
