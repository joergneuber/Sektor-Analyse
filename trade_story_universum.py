from __future__ import annotations

"""Deterministic daily Trade-Story candidate universe.

This module only aggregates already-produced rule-based outputs. It does not
score, rank, invent candidates, or apply new technical thresholds.
"""

import csv
import json
import os
import re
from datetime import date, datetime, timezone
import hashlib
from typing import Any


FINAL_VALID_STATUS = "FINAL_VALIDE"
VALID_STATUS = FINAL_VALID_STATUS
PREPARED_STATUS = "VORBEREITET"
PREFILTER_VALID_STATUS = "VORFILTER_VALIDE"
PREFILTER_ATTENTION_STATUS = "VORFILTER_ACHTUNG"
EXCLUDED_HEBEL = {"NICHT AUSGELESEN"}
UNIVERSE_ONLY_HEBEL_STATUS = "KEIN KANDIDAT"
NO_SETUP_STATUS = "NICHT_FINAL_QUALIFIZIERT"
NAME_FIELDS = ("Name", "Firmenname", "name", "firmenname")
TICKER_FIELDS = ("Ticker", "ticker", "Yahoo-Ticker", "Yahoo_Ticker", "yahoo-ticker")


def _value(row: dict[str, Any], *names: str) -> str:
    lowered = {str(k).strip().casefold(): v for k, v in row.items()}
    for name in names:
        v = lowered.get(name.casefold())
        if v is not None and str(v).strip() and str(v).strip().lower() != "nan":
            return str(v).strip()
    return ""


def _ticker(value: str) -> str:
    return str(value or "").strip().upper()


def _read_csv(path: str) -> list[dict[str, str]]:
    if not path or not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
            dialect.delimiter = ";"
        return [dict(r) for r in csv.DictReader(f, dialect=dialect)]



def _raw_value(row: dict[str, Any], *names: str) -> Any:
    lowered = {str(k).strip().casefold(): v for k, v in row.items()}
    for name in names:
        value = lowered.get(name.casefold())
        if value is not None and str(value).strip() and str(value).strip().lower() not in {"nan", "none"}:
            return value
    return None


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        number = float(str(value).strip().replace("%", "").replace(",", "."))
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError, OverflowError):
        return None


def _date_from_path(path: str | None) -> str | None:
    match = re.search(r"(20\d{2}-\d{2}-\d{2})", os.path.basename(path or ""))
    return match.group(1) if match else None


def _provenance(source: str, source_field: str | None, as_of: str | None,
                period: str | None = None, benchmark: str | None = None,
                sector_etf: str | None = None) -> dict[str, Any]:
    return {
        "source": source,
        "source_field": source_field,
        "as_of": as_of,
        "period": period,
        "benchmark": benchmark,
        "sector_etf": sector_etf,
    }


def _setup_id(ticker: str, strategy: str, source: str, as_of: str | None,
              setup_type: Any, pattern: Any) -> str:
    raw = "|".join(str(x or "") for x in (ticker, strategy, source, as_of, setup_type, pattern))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _technical_setup(row: dict[str, Any], source: str, status: str,
                     direction: str = "Long", as_of: str | None = None,
                     strategy: str | None = None) -> dict[str, Any] | None:
    ticker = _ticker(_value(row, *TICKER_FIELDS))
    setup_type = _value(row, "Setup_Typ", "Trendfolge_Setup", "Trendwende_Setup") or None
    pattern = _value(row, "Pattern") or None
    technical_keys = (
        "Setup_Typ", "Pattern", "Status2", "Status_Grund", "CRV1", "CRV2",
        "Kurs", "Einstieg", "Stop", "TP1", "TP2", "Risk_Perc",
    )
    if not any(_raw_value(row, key) is not None for key in technical_keys):
        return None
    strategy_name = strategy or source.upper().replace("-", "_").replace(" ", "_")
    field_map = {
        "setup_type": setup_type,
        "pattern": pattern,
        "status": _value(row, "Status2", "Status") or status,
        "status_reason": _value(row, "Status_Grund") or None,
        "crv1": _number(_raw_value(row, "CRV1")),
        "crv2": _number(_raw_value(row, "CRV2")),
        "course": _number(_raw_value(row, "Kurs")),
        "entry": _number(_raw_value(row, "Einstieg", "Entry")),
        "stop": _number(_raw_value(row, "Stop")),
        "tp1": _number(_raw_value(row, "TP1")),
        "tp2": _number(_raw_value(row, "TP2")),
        "risk_perc": _number(_raw_value(row, "Risk_Perc")),
        "direction": direction,
        "source": source,
        "as_of": as_of,
    }
    field_map["setup_id"] = _setup_id(ticker, strategy_name, source, as_of, setup_type, pattern)
    field_map["available"] = True
    field_map["unavailable_reason"] = None
    return field_map


def _append_unique(target: list, value: dict[str, Any], identity: str) -> None:
    def identity_value(entry: dict[str, Any]) -> Any:
        if identity == "series_id":
            return tuple(entry.get(field) for field in (
                "series_id", "market", "benchmark", "period", "sector_etf"
            ))
        return entry.get(identity)

    key = identity_value(value)
    if identity == "series_id":
        value.setdefault("series_instance_id", "|".join(str(part or "") for part in key))
    for index, existing in enumerate(target):
        if not isinstance(existing, dict) or identity_value(existing) != key:
            continue
        old_date = str(existing.get("as_of") or "")
        new_date = str(value.get("as_of") or "")
        if new_date and (not old_date or new_date > old_date):
            target[index] = value
        return
    target.append(value)


def _candidate_from_row(row: dict[str, Any], source: str, status: str,
                        direction: str = "Long", extra: dict[str, Any] | None = None,
                        as_of: str | None = None) -> dict[str, Any] | None:
    tk = _ticker(_value(row, *TICKER_FIELDS))
    name = _value(row, *NAME_FIELDS)
    if not tk and not name:
        return None
    item = {
        "ticker": tk or None,
        "name": name or None,
        "direction": direction,
        "trade_story_status": status,
        "sources": [source],
    }
    for key in (
        "Sektor", "Markt", "Waehrung", "Setup_Typ", "Pattern", "Status_Grund",
        "CRV1", "CRV2", "Kurs", "Einstieg", "Stop", "TP1", "TP2",
        "Risk_Perc", "RS_vs_Benchmark%", "Vol_Ratio", "Trend",
    ):
        v = _value(row, key)
        if v:
            item[key] = v

    rs_value = _number(_raw_value(row, "RS_vs_Benchmark%"))
    benchmark = _value(row, "Benchmark", "RS_Benchmark") or None
    if rs_value is not None or benchmark:
        item["stock_relative_strength"] = {
            "value": rs_value,
            "unit": "%",
            "benchmark": benchmark,
            "period": _value(row, "RS_Period", "RS_Zeitraum") or None,
            **_provenance(source, "RS_vs_Benchmark%", as_of, benchmark=benchmark),
            "available": rs_value is not None,
            "unavailable_reason": None if rs_value is not None else "Quellwert nicht vorhanden",
        }

    setup_sources = {"Trendwende", "Short-Setup", "Edelmetalle-Setup"}
    setup = _technical_setup(row, source, status, direction, as_of) if source in setup_sources else None
    if setup:
        item["technical_confirmations"] = [setup]
    if extra:
        item.update(extra)
    return item

def _merge(target: dict[str, dict[str, Any]], item: dict[str, Any]) -> None:
    key = item.get("ticker") or str(item.get("name") or "").casefold()
    if not key:
        return
    if key not in target:
        target[key] = item
        return
    old = target[key]
    old_direction = str(old.get("direction") or "").strip()
    new_direction = str(item.get("direction") or "").strip()
    if old_direction and new_direction and old_direction != new_direction:
        old["direction"] = "CONFLICT"
        old["trade_story_status"] = "STATUSKONFLIKT"
        old["status_conflict"] = True
        old.setdefault("conflicting_directions", [])
        for direction in (old_direction, new_direction):
            if direction not in old["conflicting_directions"]:
                old["conflicting_directions"].append(direction)
    for field in ("name", "ticker"):
        if not old.get(field) and item.get(field):
            old[field] = item[field]
    old.setdefault("sources", [])
    for source in item.get("sources", []):
        if source not in old["sources"]:
            old["sources"].append(source)
    if old.get("trade_story_status") != "STATUSKONFLIKT":
        if item.get("trade_story_status") == FINAL_VALID_STATUS:
            old["trade_story_status"] = FINAL_VALID_STATUS
        elif (old.get("trade_story_status") == NO_SETUP_STATUS and
              item.get("trade_story_status") == PREPARED_STATUS):
            old["trade_story_status"] = PREPARED_STATUS
    for collection in ("technical_confirmations", "sector_relative_strengths", "momentum_assessments"):
        old.setdefault(collection, [])
        for entry in item.get(collection, []) if isinstance(item.get(collection), list) else []:
            identity = "setup_id" if collection == "technical_confirmations" else (
                "series_id" if collection == "sector_relative_strengths" else "definition_id"
            )
            _append_unique(old[collection], entry, identity)
    for field in ("stock_relative_strength", "momentum"):
        if item.get(field) is None:
            continue
        if field not in old or (
            isinstance(old.get(field), dict) and isinstance(item.get(field), dict)
            and not old[field].get("available") and item[field].get("available")
        ):
            old[field] = item[field]
    for k, v in item.items():
        if k in {"sources", "trade_story_status", "technical_confirmations",
                 "sector_relative_strengths", "momentum_assessments",
                 "stock_relative_strength", "momentum"}:
            continue
        if v not in (None, "") and k not in old:
            old[k] = v

def _normal_setup_rows(paths: dict[str, str]) -> list[dict[str, Any]]:
    """Build the stock universe before technical qualification.

    The raw setup universe and the project performance exports are treated as
    discovery sources. A ticker is therefore admitted when it is readable
    from one of these sources; technical status is assigned afterwards.
    Explicit ``NICHT AUSGELESEN`` rows are the only normal-stock exclusion.
    """
    stock_universe = _read_csv(paths.get("Trade_Story_Aktienuniversum(...).csv", ""))
    raw = _read_csv(paths.get("Trade_Story_Setup_Rohuniversum(...).csv", ""))
    final = _read_csv(paths.get("Setups(...).csv", ""))
    us_perf = _read_csv(paths.get("Performance(...).csv", ""))
    eu_perf = _read_csv(paths.get("Performance_EU(...).csv", ""))

    def top_sectors(rows, limit):
        ranked = []
        for r in rows:
            sector = _value(r, "Sektor")
            try:
                score = float(_value(r, "Rotation-Score").replace(",", "."))
            except (TypeError, ValueError):
                continue
            if sector:
                ranked.append((score, sector))
        return {sector for _, sector in sorted(ranked, reverse=True)[:limit]}

    top_us = top_sectors(us_perf, 8)
    top_eu = top_sectors(eu_perf, 5)

    # Discovery order: the successfully-read stock universe is the primary
    # membership source. Technical setup exports remain enrichment sources and
    # may enrich a member with VORFILTER_VALIDE/VORFILTER_ACHTUNG and may assign FINAL_VALIDE only from final Setups.csv, but may never
    # remove a successfully-read stock from the universe.
    discovery_rows: list[tuple[dict[str, Any], str]] = []
    for row in stock_universe:
        discovery_rows.append((row, "Trade_Story_Aktienuniversum"))
    for row in raw:
        discovery_rows.append((row, "Normales Setup"))
    for row in us_perf:
        discovery_rows.append((row, "Performance US"))
    for row in eu_perf:
        discovery_rows.append((row, "Performance EU"))
    for row in final:
        discovery_rows.append((row, "Setups"))

    by_ticker: dict[str, tuple[dict[str, Any], list[str]]] = {}
    for row, source in discovery_rows:
        tk = _ticker(_value(row, *TICKER_FIELDS))
        name = _value(row, *NAME_FIELDS)
        if not tk and not name:
            continue
        asset_status = _value(row, "Assetdaten_Status").upper()
        status = _value(row, "Status2").upper()
        if source == "Trade_Story_Aktienuniversum":
            # This CSV is authoritative for the only membership gate:
            # AUSGELESEN enters; everything else is outside the stock universe.
            if asset_status != "AUSGELESEN":
                continue
            status = ""
        elif status == "NICHT AUSGELESEN":
            continue
        key = tk or name.casefold()
        if key not in by_ticker:
            by_ticker[key] = (dict(row), [source])
        else:
            existing, sources = by_ticker[key]
            if source not in sources:
                sources.append(source)
            # Prefer non-empty values while keeping the first discovery record
            # as the stable base row.
            for field, value in row.items():
                if _value(existing, field) == "" and _value(row, field) != "":
                    existing[field] = value

    out = []
    def identity_key(source_row: dict[str, Any]) -> str:
        ticker = _ticker(_value(source_row, *TICKER_FIELDS))
        name = _value(source_row, *NAME_FIELDS)
        return ticker or name.casefold()

    raw_by_identity = {
        identity_key(r): r for r in raw if identity_key(r)
    }
    final_by_identity = {
        identity_key(r): r for r in final if identity_key(r)
    }

    for row, sources in by_ticker.values():
        tk = _ticker(_value(row, *TICKER_FIELDS))
        key = identity_key(row)
        raw_status = _value(raw_by_identity.get(key, {}), "Trade_Story_Status", "Status2").upper()
        effective = final_by_identity.get(key, {})
        final_status = _value(effective, "Status2").upper()

        # Status2 aus dem Rohuniversum ist ausschließlich ein Vorfilter-
        # Zwischenstatus. Er darf niemals als finale Setup-Bestätigung gelten.
        if raw_status in {"VALIDE", PREFILTER_VALID_STATUS}:
            prefilter_status = PREFILTER_VALID_STATUS
        elif raw_status in {"ACHTUNG", PREFILTER_ATTENTION_STATUS}:
            prefilter_status = PREFILTER_ATTENTION_STATUS
        else:
            prefilter_status = NO_SETUP_STATUS

        # Nur die finale Setups.csv darf ein normales Setup final bestätigen.
        # ACHTUNG bleibt ein vorbereiteter, nicht kaufbarer Zustand.
        if final_status == "VALIDE":
            story_status = FINAL_VALID_STATUS
        elif final_status == "ACHTUNG":
            story_status = PREPARED_STATUS
        else:
            story_status = NO_SETUP_STATUS

        item = _candidate_from_row(
            row, sources[0], story_status, "Long",
            {"normal_setup_status": prefilter_status},
            as_of=_date_from_path(paths.get("Setups(...).csv")),
        )
        if not item:
            continue
        if item.get("stock_relative_strength"):
            if _raw_value(effective, "RS_vs_Benchmark%") is not None:
                rs_source = "Normal-Scanner/Setups.csv"
                rs_as_of = _date_from_path(paths.get("Setups(...).csv"))
            elif _raw_value(raw_by_identity.get(key, {}), "RS_vs_Benchmark%") is not None:
                rs_source = "Normal-Scanner/Trade_Story_Setup_Rohuniversum.csv"
                rs_as_of = _date_from_path(paths.get("Trade_Story_Setup_Rohuniversum(...).csv"))
            else:
                rs_source = sources[0]
                rs_as_of = None
            item["stock_relative_strength"]["source"] = rs_source
            item["stock_relative_strength"]["source_field"] = "RS_vs_Benchmark%"
            item["stock_relative_strength"]["as_of"] = rs_as_of
        if len(sources) > 1:
            item["sources"] = sources
        if final_status == "VALIDE":
            item["final_setup_status"] = FINAL_VALID_STATUS
        elif final_status == "ACHTUNG":
            item["final_setup_status"] = "ACHTUNG"
        reason = _value(effective, "Status_Grund") if final_status in {"VALIDE", "ACHTUNG"} else ""
        if reason:
            item["Status_Grund"] = reason
        final_setup = _technical_setup(
            effective, "Normal-Scanner/Setups.csv",
            FINAL_VALID_STATUS if final_status == "VALIDE" else PREPARED_STATUS,
            "Long", _date_from_path(paths.get("Setups(...).csv")),
            strategy="NORMAL_SCANNER",
        )
        if final_setup:
            item["technical_confirmations"] = [final_setup]

        markt = str(item.get("Markt") or "").strip().upper()
        sektor = str(item.get("Sektor") or "").strip()
        item["top_sector"] = (
            sektor in (top_us if markt == "US" else top_eu)
            if sektor else False
        )
        item["universe_membership"] = True
        out.append(item)
    return out

def build_trade_story_universe(paths: dict[str, str], observation_path: str | None = None) -> dict[str, Any]:
    candidates: dict[str, dict[str, Any]] = {}

    # The stock-universe CSV is the authoritative asset-data gate. A ticker
    # explicitly marked NICHT AUSGELESEN is excluded globally, even if another
    # downstream source (e.g. HEBELTRADER) happens to mention it.
    stock_universe_rows = _read_csv(paths.get("Trade_Story_Aktienuniversum(...).csv", ""))
    nicht_ausgelesen_ticker = {
        _ticker(_value(row, *TICKER_FIELDS))
        for row in stock_universe_rows
        if _value(row, "Assetdaten_Status").upper() == "NICHT AUSGELESEN"
        and _ticker(_value(row, *TICKER_FIELDS))
    }

    # Normal setup: raw pre-presentation-filter universe, with final Setups.csv
    # status used when that ticker survived the existing presentation pipeline.
    for item in _normal_setup_rows(paths):
        _merge(candidates, item)

    # The asset-data gate overrides all technical/discovery sources.
    for tk in nicht_ausgelesen_ticker:
        candidates.pop(tk, None)

    # Trendwende: every emitted data row is a scanner-confirmed setup.
    for row in _read_csv(paths.get("Trendwende_Setups(...).csv", "")):
        if any(str(v or "").strip() for v in row.values()):
            item = _candidate_from_row(
                row, "Trendwende", VALID_STATUS, _value(row, "Richtung") or "Long",
                as_of=_date_from_path(paths.get("Trendwende_Setups(...).csv")),
            )
            if item:
                _merge(candidates, item)

    # Short: only explicitly valid rows.
    for row in _read_csv(paths.get("Short_Setups(...).csv", "")):
        if _value(row, "Status2").upper() != "VALIDE":
            continue
        item = _candidate_from_row(
            row, "Short-Setup", VALID_STATUS, "Short",
            as_of=_date_from_path(paths.get("Short_Setups(...).csv")),
        )
        if item:
            _merge(candidates, item)

    # Edelmetals: VALID is confirmed; ACHTUNG is prepared.
    for row in _read_csv(paths.get("Edelmetalle_Setups(...).csv", "")):
        status = _value(row, "Status2").upper()
        if status not in {"VALIDE", "ACHTUNG"}:
            continue
        item = _candidate_from_row(
            row, "Edelmetalle-Setup",
            VALID_STATUS if status == "VALIDE" else PREPARED_STATUS,
            _value(row, "Richtung") or "Long",
            {"edelmetalle_status": status},
            as_of=_date_from_path(paths.get("Edelmetalle_Setups(...).csv")),
        )
        if item:
            _merge(candidates, item)

    # Name-Master fuer zeitverschobene HEBELTRADER-Status:
    # Die Beobachtungsliste enthaelt bewusst nur den Status. Die technische
    # Historie besitzt dagegen den zuletzt berechneten Namen je Ticker. Ohne
    # diesen Fallback wuerden B-Kandidaten wie BP.L/RVTY/TMO im Universum mit
    # name=null landen und spaeter als unvollstaendige Trade-Story erscheinen.
    hebel_name_by_ticker: dict[str, str] = {}
    history_path = paths.get("Einzel-Check-Technikhistorie", "")
    if history_path and os.path.isfile(history_path):
        try:
            with open(history_path, encoding="utf-8-sig") as f:
                for raw_line in f:
                    try:
                        row = json.loads(raw_line)
                    except (TypeError, ValueError):
                        continue
                    tk = _ticker(row.get("Ticker"))
                    name = str(row.get("Name") or "").strip()
                    if tk and name:
                        hebel_name_by_ticker[tk] = name
        except Exception as exc:
            print(f"WARNUNG: HEBELTRADER-Technikhistorie fuer Namensauflösung unlesbar: {exc}")

    # HEBELTRADER status is time-shifted by design:
    # the Einzel-Check/Beobachtungsliste is updated around 10:00 MESZ and is
    # therefore consumed by the next main run. Do NOT require letzter_check
    # == today; use the latest available per-ticker observation with a date
    # <= today. This is the authoritative A/B/C/KEIN-KANDIDAT snapshot for
    # the current main run.
    current_hebel: dict[str, tuple[str, str, dict[str, Any]]] = {}
    priority = {"structured": 1, "a_message": 2, "observation": 3}

    def _record_hebel(ticker, status, source, name="", issue="", check_date=""):
        tk = _ticker(ticker)
        st = str(status or "").strip().upper()
        if not tk or st not in {"KAUFKANDIDAT A", "KAUFKANDIDAT B", "KAUFKANDIDAT C", "KEIN KANDIDAT", "NICHT AUSGELESEN"}:
            return
        resolved_name = str(name or "").strip() or hebel_name_by_ticker.get(tk, "")
        old = current_hebel.get(tk)
        if old is None or priority[source] >= priority[old[1]]:
            # Bei einer hoeher priorisierten Quelle niemals einen bereits
            # bekannten Namen durch null/leer ueberschreiben.
            previous_name = old[2].get("name", "") if old else ""
            # Preserve the displaced status so a dated negative observation can
            # remove a stale positive candidate, while a standalone negative
            # status (e.g. IBM) remains visible as universe-only context.
            previous_status = old[0] if old else ""
            previous_source = old[1] if old else ""
            current_hebel[tk] = (
                st,
                source,
                {
                    "name": resolved_name or previous_name,
                    "issue": str(issue or "").strip(),
                    "check_date": str(check_date or "").strip(),
                    "previous_status": previous_status,
                    "previous_source": previous_source,
                },
            )

    def _collect_rows(node):
        found = []
        if isinstance(node, dict):
            check = node.get("einzel_check") if isinstance(node.get("einzel_check"), dict) else {}
            status = str(check.get("status") or node.get("status") or "").strip().upper()
            tk = _ticker(str(node.get("ticker") or check.get("ticker") or ""))
            if tk and status in {"KAUFKANDIDAT A", "KAUFKANDIDAT B", "KAUFKANDIDAT C", "KEIN KANDIDAT", "NICHT AUSGELESEN"}:
                found.append((node, check, tk, status))
            for value in node.values():
                if isinstance(value, (dict, list)):
                    found.extend(_collect_rows(value))
        elif isinstance(node, list):
            for value in node:
                found.extend(_collect_rows(value))
        return found

    def _parse_current_stdout(text):
        rx = re.compile(r"^\s*([A-Za-z0-9.\-^]+)\s+(KAUFKANDIDAT\s+[ABC]|KEIN KANDIDAT|NICHT AUSGELESEN)\b", re.IGNORECASE)
        for line in str(text or "").splitlines():
            match = rx.match(line)
            if match:
                _record_hebel(match.group(1), match.group(2), "structured")

    if hebel_path := paths.get("HEBELTRADER-Einzelcheck", ""):
        if os.path.isfile(hebel_path):
            try:
                with open(hebel_path, encoding="utf-8") as f:
                    data = json.load(f)
                for row, check, tk, status in _collect_rows(data):
                    _record_hebel(tk, status, "structured", row.get("name") or check.get("name"), row.get("quelle") or check.get("quelle"), row.get("letzter_check") or check.get("letzter_check"))
                if isinstance(data, dict):
                    _parse_current_stdout(data.get("einzel_check_stdout", ""))
            except Exception as exc:
                print(f"WARNUNG: HEBELTRADER-Einzelcheck fuer Trade-Story-Universum unlesbar: {exc}")

    # A-messages are dated artifacts from the 10:00 run. On the next main
    # run (and only then) they are valid input. Accept the newest artifact
    # whose embedded date is not in the future.
    a_path = paths.get("Einzel_Check_A_Meldungen(...).txt", "")
    if a_path and os.path.isfile(a_path):
        try:
            filename = os.path.basename(a_path)
            dm = re.search(r"(\d{4}-\d{2}-\d{2})", filename)
            artifact_date = dm.group(1) if dm else ""
            run_date = date.today().isoformat()
            if artifact_date and artifact_date <= run_date:
                rx = re.compile(r"^\s*(?:Name:.*?\|\s*)?Ticker:\s*([A-Za-z0-9.\-^]+).*?KAUFKANDIDAT\s+A\b", re.IGNORECASE)
                with open(a_path, encoding="utf-8-sig") as f:
                    for line in f:
                        match = rx.search(line)
                        if match:
                            _record_hebel(match.group(1), "KAUFKANDIDAT A", "a_message", check_date=artifact_date)
        except Exception as exc:
            print(f"WARNUNG: HEBELTRADER-A-Meldungen unlesbar: {exc}")

    # The observation list is the authoritative time-shifted daily status.
    # Resolve the newest non-future status independently for every ticker.
    # This deliberately permits 16.09. data to feed the 17.09. 05:17 main run.
    if observation_path and os.path.isfile(observation_path):
        try:
            with open(observation_path, encoding="utf-8") as f:
                observation = json.load(f)
            run_date = date.today().isoformat()
            if isinstance(observation, dict):
                for tk_raw, row in observation.items():
                    if not isinstance(row, dict):
                        continue
                    check_date = str(row.get("letzter_check") or "").strip()
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", check_date) or check_date > run_date:
                        continue
                    status = str(row.get("status") or "").strip().upper()
                    last_candidate_date = str(row.get("last_candidate_date") or "").strip()
                    # Positive statuses need an actual candidate date no later
                    # than the check date. Negative statuses remain authoritative
                    # even when their last positive candidate is older.
                    if status in {"KAUFKANDIDAT A", "KAUFKANDIDAT B"}:
                        if not last_candidate_date or last_candidate_date > check_date:
                            continue
                    _record_hebel(
                        tk_raw, status, "observation",
                        row.get("name"), row.get("quelle"), check_date,
                    )
        except Exception as exc:
            print(f"WARNUNG: HEBELTRADER-Beobachtungsliste fuer Trade-Story-Universum unlesbar: {exc}")

    # Latest technical confirmation per ticker. HEBELTRADER-A alone is not
    # sufficient to assign FINAL_VALIDE: the Einzel-Check must have
    # recorded a confirmed Trendfolge- oder Trendwende-Setup on the same
    # candidate date. This prevents A-status and technische ACHTUNG/absence
    # from being semantically mixed.
    hebel_valid_by_ticker_date: set[tuple[str, str]] = set()
    if history_path and os.path.isfile(history_path):
        try:
            with open(history_path, encoding="utf-8-sig") as f:
                for raw_line in f:
                    try:
                        row = json.loads(raw_line)
                    except (TypeError, ValueError):
                        continue
                    tk = _ticker(row.get("Ticker"))
                    status_date = str(row.get("Datum") or "").strip()
                    if not tk or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", status_date):
                        continue
                    if str(row.get("Status") or "").strip().upper() != "KAUFKANDIDAT A":
                        continue
                    tf = row.get("Trendfolge") if isinstance(row.get("Trendfolge"), dict) else {}
                    tw = row.get("Trendwende") if isinstance(row.get("Trendwende"), dict) else {}
                    if (str(tf.get("Status2") or "").upper() == "VALIDE" or
                            str(tw.get("Status2") or "").upper() == "VALIDE" or
                            str(row.get("Trendfolge_Status") or "").upper() == "VALIDE" or
                            str(row.get("Trendwende_Status") or "").upper() == "VALIDE"):
                        hebel_valid_by_ticker_date.add((tk, status_date))
        except Exception as exc:
            print(f"WARNUNG: HEBELTRADER-Technikhistorie fuer Setup-Bestaetigung unlesbar: {exc}")

    # Jeder echte HEBELTRADER-Fund gehoert zum Universum. Das gilt fuer A/B/C
    # ebenso wie fuer KEIN KANDIDAT und ist unabhaengig von technischer Validitaet.
    # NICHT AUSGELESEN ist dagegen kein verwertbarer Fund und bleibt ausgeschlossen.
    # KEIN KANDIDAT ist dabei universum-only: Er darf nicht als konkreter Trade-Story-
    # Kandidat bzw. Setup-Quelle behandelt werden. A ist nur bei bestaetigter
    # Tages-Technikhistorie VALIDE, sonst VORBEREITET; B/C bleiben VORBEREITET.
    for tk, (status, source, meta) in current_hebel.items():
        # A ticker absent from the asset-data CSV is not implicitly excluded:
        # downstream discovery/status sources may legitimately introduce it.
        # Only an explicit NICHT AUSGELESEN row is a global asset-data block.
        # A dated observation is the authoritative next-run snapshot. Its
        # explicit negative result removes a stale candidate from earlier
        # A-message/structured sources; a structured negative without such an
        # observation remains visible as a universe-only status.
        if status in EXCLUDED_HEBEL or tk in nicht_ausgelesen_ticker:
            candidates.pop(tk, None)
            continue
        if (
            status == "KEIN KANDIDAT"
            and source == "observation"
            and meta.get("previous_status") in {"KAUFKANDIDAT A", "KAUFKANDIDAT B", "KAUFKANDIDAT C"}
        ):
            # A dated negative observation invalidates an older positive
            # structured/A-message status. A standalone negative observation
            # is retained below as universe-only context.
            candidates.pop(tk, None)
            continue
        if status == "KAUFKANDIDAT C" and source == "observation":
            # C from the dated snapshot is a watch/early signal, not an
            # actionable Trade-Story item. Structured current payloads retain C.
            candidates.pop(tk, None)
            continue
        item = {
            "ticker": tk,
            "name": meta.get("name") or None,
            "direction": "Long",
            "trade_story_status": (
                UNIVERSE_ONLY_HEBEL_STATUS
                if status == "KEIN KANDIDAT"
                else (
                    VALID_STATUS
                    if status == "KAUFKANDIDAT A" and (tk, str(meta.get("check_date") or "").strip()) in hebel_valid_by_ticker_date
                    else PREPARED_STATUS
                )
            ),
            "sources": ["Hebeltrader-Einzel-Check"],
            "hebeltrader_status": status,
            "universe_membership": True,
        }
        if meta.get("issue"):
            item["hebeltrader_issue"] = meta["issue"]
        _merge(candidates, item)

    # B28: technische Historie ist eine Enrichment-Quelle für bereits
    # vorhandene Kandidaten. Sie erzeugt keine neue Universumsmitgliedschaft.
    if history_path and os.path.isfile(history_path):
        try:
            with open(history_path, encoding="utf-8-sig") as f:
                for raw_line in f:
                    try:
                        snapshot = json.loads(raw_line)
                    except (TypeError, ValueError):
                        continue
                    tk = _ticker(snapshot.get("Ticker"))
                    candidate = candidates.get(tk)
                    if not candidate:
                        continue
                    as_of = str(snapshot.get("Datum") or "").strip() or None
                    technique = snapshot.get("Technik") if isinstance(snapshot.get("Technik"), dict) else {}
                    momentum_data = technique.get("Momentum") if isinstance(technique.get("Momentum"), dict) else {}
                    sector_info = momentum_data.get("sector_rs_info") if isinstance(momentum_data.get("sector_rs_info"), dict) else {}
                    if not sector_info:
                        sector_info = {
                            "verfuegbar": bool(snapshot.get("Sektor_RS_verfuegbar", False)),
                            "outperformance": snapshot.get("Sektor_RS"),
                            "aktie_5t": None,
                            "sektor_5t": None,
                        }
                    sector_value = _number(sector_info.get("outperformance"))
                    sector_available = bool(sector_info.get("verfuegbar")) and sector_value is not None
                    sector_entry = {
                        "series_id": "SECTOR_RS_EINZELCHECK",
                        "value": sector_value,
                        "stock_performance": _number(sector_info.get("aktie_5t")),
                        "sector_performance": _number(sector_info.get("sektor_5t")),
                        "sector": snapshot.get("Sektor"),
                        "sector_etf": snapshot.get("Sektor_ETF"),
                        **_provenance(
                            "einzel_check.py",
                            "Technik.Momentum.sector_rs_info.outperformance",
                            as_of, period="5T", sector_etf=snapshot.get("Sektor_ETF"),
                        ),
                        "available": sector_available,
                        "unavailable_reason": None if sector_available else str(sector_info.get("text") or "Sektor-RS nicht verfügbar"),
                    }
                    candidate.setdefault("sector_relative_strengths", [])
                    _append_unique(candidate["sector_relative_strengths"], sector_entry, "series_id")

                    if momentum_data:
                        details = momentum_data.get("details")
                        momentum_entry = {
                            "definition_id": "EINZELCHECK_MOMENTUM_4_CORE",
                            "score": momentum_data.get("score"),
                            "max_score": momentum_data.get("max_score"),
                            "criteria": details if isinstance(details, list) else [],
                            **_provenance("einzel_check.py", "Technik.Momentum", as_of),
                            "available": isinstance(details, list),
                            "unavailable_reason": None if isinstance(details, list) else "Momentum-Kriterien nicht gespeichert",
                        }
                        candidate.setdefault("momentum_assessments", [])
                        _append_unique(candidate["momentum_assessments"], momentum_entry, "definition_id")

                    for strategy_key, strategy_name in (("Trendfolge", "TRENDFOLGE"), ("Trendwende", "TRENDWENDE")):
                        setup_data = technique.get(strategy_key)
                        if not isinstance(setup_data, dict) or not setup_data:
                            continue
                        setup_row = dict(setup_data)
                        setup_row.update({
                            "Ticker": tk,
                            "Setup_Typ": setup_data.get("Setup_Typ") or snapshot.get(f"{strategy_key}_Setup"),
                            "CRV1": setup_data.get("CRV1", snapshot.get(f"{strategy_key}_CRV1")),
                            "CRV2": setup_data.get("CRV2", snapshot.get(f"{strategy_key}_CRV2")),
                            "Status2": setup_data.get("Status2") or snapshot.get(f"{strategy_key}_Status"),
                        })
                        setup = _technical_setup(
                            setup_row, "Einzel-Check-Technikhistorie",
                            str(setup_row.get("Status2") or ""),
                            "Long", as_of, strategy=strategy_name,
                        )
                        if setup:
                            candidate.setdefault("technical_confirmations", [])
                            _append_unique(candidate["technical_confirmations"], setup, "setup_id")
        except Exception as exc:
            print(f"WARNUNG: B28-Technikhistorie konnte nicht vollständig angereichert werden: {exc}")

    # B28: geparste HEBELTRADER-Einzelcheck-Momentumdaten getrennt von
    # Einzel-Check-Score und analyse.py-5/5-Funnel erhalten.
    for tk, (status, source, meta) in current_hebel.items():
        candidate = candidates.get(tk)
        if not candidate:
            continue
        state_path = paths.get("HEBELTRADER-Einzelcheck", "")
        try:
            with open(state_path, encoding="utf-8") as f:
                state = json.load(f)
            rows = state.get("candidates", []) if isinstance(state, dict) else []
            row = next((x for x in rows if isinstance(x, dict) and _ticker(x.get("ticker")) == tk), {})
            check = row.get("einzel_check") if isinstance(row.get("einzel_check"), dict) else {}
            momentum_text = str(check.get("momentum") or "")
            score_match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", momentum_text)
            technical_lines = check.get("technischer_zustand")
            if isinstance(technical_lines, list) and technical_lines:
                candidate.setdefault("technical_evidence", [])
                _append_unique(
                    candidate["technical_evidence"],
                    {
                        "source": "hebeltrader_einzel_check.py",
                        "source_field": "candidates[].einzel_check.technischer_zustand",
                        "as_of": meta.get("check_date") or None,
                        "lines": [str(line) for line in technical_lines if str(line).strip()],
                        "available": True,
                        "unavailable_reason": None,
                    },
                    "source_field",
                )
            if score_match:
                criteria = []
                for result in check.get("gruende", []) or []:
                    criteria.append({"label": str(result), "result": True})
                for result in check.get("risiken", []) or []:
                    criteria.append({"label": str(result), "result": False})
                momentum_entry = {
                    "definition_id": "HEBELTRADER_EINZELCHECK_MOMENTUM_4",
                    "score": int(score_match.group(1)),
                    "max_score": int(score_match.group(2)),
                    "criteria": criteria,
                    **_provenance("hebeltrader_einzel_check.py", "candidates[].einzel_check.momentum", meta.get("check_date") or None),
                    "available": True,
                    "unavailable_reason": None,
                }
                candidate.setdefault("momentum_assessments", [])
                _append_unique(candidate["momentum_assessments"], momentum_entry, "definition_id")
        except (OSError, ValueError, TypeError):
            pass

    # B28: optionale, im selben analyse.py-Lauf erzeugte 5/5-Daten.
    hebel_analysis_path = paths.get("HEBELTRADER-Analyse-Daten", "")
    if hebel_analysis_path and os.path.isfile(hebel_analysis_path):
        try:
            with open(hebel_analysis_path, encoding="utf-8") as f:
                analysis_data = json.load(f)
            for record in analysis_data.get("candidates", []) if isinstance(analysis_data, dict) else []:
                if not isinstance(record, dict):
                    continue
                tk = _ticker(record.get("ticker"))
                candidate = candidates.get(tk)
                # Ein echter Treffer der bestehenden 5/5-Logik darf als
                # vorbereiteter Kandidat sichtbar werden, falls kein anderer
                # Pfad ihn bereits aufgenommen hat. 5/5 allein erzeugt niemals
                # FINAL_VALIDE oder einen technischen Setupstatus.
                if not candidate and record.get("existing_5of5_hit") and tk and tk not in nicht_ausgelesen_ticker:
                    if tk in current_hebel:
                        continue
                    candidate = {
                        "ticker": tk,
                        "name": str(record.get("name") or "") or None,
                        "direction": "Long",
                        "trade_story_status": PREPARED_STATUS,
                        "sources": ["analyse.py-HEBELTRADER"],
                        "hebeltrader_5of5_hit": True,
                        "universe_membership": True,
                    }
                    candidates[tk] = candidate
                if not candidate:
                    continue
                as_of = record.get("as_of")
                if record.get("existing_5of5_hit"):
                    candidate["hebeltrader_5of5_hit"] = True
                criteria = record.get("criteria") if isinstance(record.get("criteria"), list) else []
                momentum_entry = {
                    "definition_id": "ANALYSE_HEBELTRADER_4_CORE",
                    "criteria": criteria,
                    **_provenance("analyse.py", "HEBELTRADER_KANDIDATEN.Kriterien", as_of),
                    "available": bool(criteria),
                    "unavailable_reason": None if criteria else "Kriterien nicht verfügbar",
                }
                candidate.setdefault("momentum_assessments", [])
                _append_unique(candidate["momentum_assessments"], momentum_entry, "definition_id")
                sector_rs = record.get("sector_relative_strength")
                if isinstance(sector_rs, dict):
                    sector_entry = dict(sector_rs)
                    sector_entry["series_id"] = "SECTOR_RS_HEBELTRADER"
                    sector_entry.setdefault("market", record.get("market"))
                    candidate.setdefault("sector_relative_strengths", [])
                    _append_unique(candidate["sector_relative_strengths"], sector_entry, "series_id")
                technical_values = record.get("technical_values") if isinstance(record.get("technical_values"), dict) else {}
                if candidate.get("hebeltrader_5of5_hit") and technical_values:
                    technical = {
                        "setup_id": _setup_id(tk, "HEBELTRADER_5OF5", "analyse.py", as_of, None, None),
                        "strategy": "HEBELTRADER_5OF5",
                        "setup_type": None,
                        "pattern": None,
                        "status": None,
                        "status_reason": "analyse.py liefert für diesen 5/5-Datensatz keinen Status2-/Setup-Typ.",
                        "course": _number(technical_values.get("Kurs")),
                        "entry": _number(technical_values.get("Einstieg")),
                        "stop": _number(technical_values.get("Stop")),
                        "tp1": _number(technical_values.get("TP1")),
                        "tp2": _number(technical_values.get("TP2")),
                        "crv1": _number(technical_values.get("CRV1")),
                        "crv2": _number(technical_values.get("CRV2")),
                        "risk_perc": _number(technical_values.get("Risk_Perc")),
                        "source": "analyse.py",
                        "as_of": as_of,
                        "available": True,
                        "unavailable_reason": "Setup-Typ, Pattern und technischer Status werden von diesem Pfad nicht geliefert.",
                    }
                    candidate.setdefault("technical_confirmations", [])
                    _append_unique(candidate["technical_confirmations"], technical, "setup_id")
        except (OSError, ValueError, TypeError) as exc:
            print(f"WARNUNG: B28-Hebeltrader-Analyse-Daten unlesbar: {exc}")

    # Bitcoin is a distinct source, not a stock setup and not a normal CRV
    # setup. Only confirmed Long events enter VALID; prealerts remain prepared.
    btc_path = paths.get("Trade_Story_Bitcoin(...).json", "")
    if btc_path and os.path.isfile(btc_path):
        try:
            btc = json.load(open(btc_path, encoding="utf-8"))
            pi = btc.get("pi_cycle_bottom") or {}
            sma = btc.get("sma50w") or {}
            for source, result in (("Bitcoin Pi-Cycle Bottom", pi), ("Bitcoin 50W-SMA", sma)):
                signal_type = str(result.get("signal_type", "")).upper()
                if signal_type in {"BOTTOM_LONG", "CROSS_UP"}:
                    item = {
                        "ticker": "BTC-USD",
                        "name": "Bitcoin",
                        "direction": "Long",
                        "trade_story_status": VALID_STATUS,
                        "sources": [source],
                        "bitcoin_signal_type": signal_type,
                        "bitcoin_trade_action": result.get("trade_action") or ("LONG" if signal_type in {"BOTTOM_LONG", "CROSS_UP"} else ""),
                        "bitcoin_signal_date": str(result.get("date") or result.get("cross_date") or ""),
                    }
                    _merge(candidates, item)
                elif signal_type == "PREALERT":
                    item = {
                        "ticker": "BTC-USD",
                        "name": "Bitcoin",
                        "direction": "Long",
                        "trade_story_status": PREPARED_STATUS,
                        "sources": [source],
                        "bitcoin_signal_type": signal_type,
                    }
                    _merge(candidates, item)
        except Exception:
            pass

    # B28: eigenständige Sektor-RS-Messreihe aus dem offenen
    # Positionscheck. Der originale Textwert bleibt erhalten; numerische
    # Bestandteile werden nur aus den explizit ausgegebenen Textteilen gelesen.
    open_position_rows = _read_csv(paths.get("Offene Positionen+Check.csv", ""))
    open_position_by_ticker = {
        _ticker(_value(row, *TICKER_FIELDS)): row
        for row in open_position_rows
        if _ticker(_value(row, *TICKER_FIELDS))
    }
    for tk, candidate in candidates.items():
        row = open_position_by_ticker.get(_ticker(tk))
        raw_rs = _value(row or {}, "Relative_Staerke_Sektor") if row else ""
        if raw_rs:
            diff_match = re.search(r"\(([+-]?\d+(?:[.,]\d+)?)\s*%-Pkt\.", raw_rs, re.IGNORECASE)
            stock_match = re.search(r"Aktie\s+([+-]?\d+(?:[.,]\d+)?)\s*%", raw_rs, re.IGNORECASE)
            sector_match = re.search(r"\bvs\.?\s+.+?\s+([+-]?\d+(?:[.,]\d+)?)\s*%\s*\)", raw_rs, re.IGNORECASE)
            parsed_value = _number(diff_match.group(1)) if diff_match else None
            parsed_stock = _number(stock_match.group(1)) if stock_match else None
            parsed_sector = _number(sector_match.group(1)) if sector_match else None
            source_unavailable = "nicht verfügbar" in raw_rs.casefold()
            available = (
                not source_unavailable
                and parsed_value is not None
                and parsed_stock is not None
                and parsed_sector is not None
            )
            entry = {
                "series_id": "SECTOR_RS_OFFENE_POSITION",
                "value": parsed_value,
                "stock_performance": parsed_stock,
                "sector_performance": parsed_sector,
                "raw_value": raw_rs,
                "sector": _value(row, "Sektor") or None,
                "sector_etf": None,
                **_provenance(
                    "offene_positionen_check.py",
                    "Relative_Staerke_Sektor",
                    _date_from_path(paths.get("Offene Positionen+Check.csv")),
                    period="5T",
                ),
                "available": available,
                "unavailable_reason": None if available else (
                    raw_rs if source_unavailable else
                    "Relative_Staerke_Sektor-Text konnte nicht vollständig numerisch geparst werden"
                ),
            }
        else:
            entry = {
                "series_id": "SECTOR_RS_OFFENE_POSITION",
                "value": None,
                "stock_performance": None,
                "sector_performance": None,
                "raw_value": None,
                "sector": None,
                "sector_etf": None,
                **_provenance(
                    "offene_positionen_check.py",
                    "Relative_Staerke_Sektor",
                    _date_from_path(paths.get("Offene Positionen+Check.csv")),
                    period="5T",
                ),
                "available": False,
                "unavailable_reason": "Kein entsprechender Datensatz in Offene Positionen+Check.csv",
            }
        candidate.setdefault("sector_relative_strengths", [])
        _append_unique(candidate["sector_relative_strengths"], entry, "series_id")

    # Portfolio is context only and never removes a candidate.
    portfolio_tickers = set()
    for row in _read_csv(paths.get("Offene Positionen+Check.csv", "")):
        status = _value(row, "Status").casefold()
        if status == "offen":
            tk = _ticker(_value(row, *TICKER_FIELDS))
            if tk:
                portfolio_tickers.add(tk)
    for item in candidates.values():
        if item.get("ticker") in portfolio_tickers:
            item["portfolio_status"] = "OFFENE POSITION"
            item["portfolio_context_only"] = True

    # B28: vollständige, explizite Vier-Bereiche-Struktur auch bei fehlenden
    # Quellen. Fehlende Werte bleiben null/available=false und werden nie
    # aus Statusfeldern oder Sektorzuordnungen abgeleitet.
    for candidate in candidates.values():
        candidate.setdefault("stock_relative_strength", {
            "value": None, "unit": "%", "benchmark": None, "period": None,
            **_provenance("nicht verfügbar", None, None),
            "available": False,
            "unavailable_reason": "Kein Aktien-RS-Quellwert im verfügbaren Kandidatendatensatz",
        })
        candidate.setdefault("sector_relative_strengths", [])
        existing_series = {
            entry.get("series_id") for entry in candidate["sector_relative_strengths"]
            if isinstance(entry, dict)
        }
        for series_id, source_name, source_field, reason in (
            ("SECTOR_RS_EINZELCHECK", "einzel_check.py", "Technik.Momentum.sector_rs_info", "Kein Einzel-Check-Sektor-RS-Snapshot verfügbar"),
            ("SECTOR_RS_HEBELTRADER", "analyse.py", "HEBELTRADER_KANDIDATEN/Performance.5T", "Kein HEBELTRADER-Sektorvergleich verfügbar"),
            ("SECTOR_RS_OFFENE_POSITION", "offene_positionen_check.py", "Relative_Staerke_Sektor", "Kein Positionscheck-Sektor-RS verfügbar"),
        ):
            if series_id not in existing_series:
                _append_unique(candidate["sector_relative_strengths"], {
                    "series_id": series_id,
                    "value": None,
                    "stock_performance": None,
                    "sector_performance": None,
                    "sector": None,
                    "sector_etf": None,
                    **_provenance(source_name, source_field, None, period="5T"),
                    "available": False,
                    "unavailable_reason": reason,
                }, "series_id")
        assessments = candidate.pop("momentum_assessments", [])
        candidate["momentum"] = {
            "assessments": assessments,
            "available": bool(assessments),
            "unavailable_reason": None if assessments else "Keine Momentum-Quelldaten verfügbar",
        }
        candidate.setdefault("technical_confirmations", [])
        candidate.setdefault("technical_evidence", [])

    candidates_list = sorted(
        candidates.values(),
        key=lambda x: (0 if x.get("trade_story_status") == VALID_STATUS else 1,
                       str(x.get("ticker") or x.get("name") or ""))
    )
    return {
        "schema_version": 3,
        "generated_at": date.today().isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data_contract": "B28_VARIANTE_3",
        "principles": {
            "valid": FINAL_VALID_STATUS,
            "prepared": PREPARED_STATUS,
            "no_setup": NO_SETUP_STATUS,
            "prefilter_valid": PREFILTER_VALID_STATUS,
            "prefilter_attention": PREFILTER_ATTENTION_STATUS,
            "universe_rule": "Trade_Story_Aktienuniversum: AUSGELESEN -> UNIVERSUM; NICHT AUSGELESEN -> ausgeschlossen",
            "hebeltrader_excluded": sorted(EXCLUDED_HEBEL),
            "hebeltrader_universe_only_status": UNIVERSE_ONLY_HEBEL_STATUS,
            "portfolio_is_context": True,
            "top_sector_is_not_candidate_filter": True,
        },
        "candidates": candidates_list,
    }


def write_trade_story_universe(paths: dict[str, str], output_path: str,
                               observation_path: str | None = None) -> str:
    universe = build_trade_story_universe(paths, observation_path)
    tmp = output_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(universe, f, ensure_ascii=False, indent=2, default=str)
        f.write("\n")
    os.replace(tmp, output_path)
    return output_path
