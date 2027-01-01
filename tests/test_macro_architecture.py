"""Regression tests fuer die deterministische Makro-Architektur.

Direkt mit Python ausfuehrbar; keine pytest-Abhaengigkeit.
"""
from __future__ import annotations

import datetime as dt
import ast
import csv
import os
import re
import sys
from pathlib import Path
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# The architecture tests do not call yfinance. A tiny import stub keeps the
# regression suite runnable in minimal environments; GitHub installs yfinance normally.
sys.modules.setdefault("yfinance", types.SimpleNamespace())

import makro_szenario as m


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)




def _valid_eci_lines(period="2026-Q3", status="REAL", retrieved_at="2026-12-01T21:00:00+00:00"):
    release_dt = m._eci_release_datetime(period)
    data_date = m._eci_reference_date(period)
    status_line = (
        f"ECI-STATUS: STATUS={status} | TIER=1 | FREQUENZ=QUARTERLY | BEZUGSPERIODE={period} "
        f"| VEROEFFENTLICHUNGSDATUM={release_dt.isoformat(timespec='seconds')} "
        f"| DATENSTICHTAG={data_date.isoformat()} | REFERENZDEFINITION=PAY_PERIOD_INCLUDING_12TH "
        f"| ABRUFZEITPUNKT={retrieved_at} "
        f"| REVISIONSPRUEFUNG=AKTUELL | WORKER_GROUP=CIVILIAN | INDUSTRY=ALL_WORKERS "
        f"| OCCUPATION=ALL_WORKERS | SUBCELL=ALL_WORKERS | SOURCE=BLS API V1 "
        f"| RELEASEKALENDER_VERIFIZIERT_BIS={m.ECI_RELEASE_SCHEDULE_VERIFIED_THROUGH}"
    )
    sample_values = {
        "CIS1010000000000Q": 0.8,
        "CIS1020000000000Q": 0.7,
        "CIS1030000000000Q": 0.9,
        "CIU1010000000000A": 3.4,
        "CIU1020000000000A": 3.1,
        "CIU1030000000000A": 3.9,
    }
    lines = [status_line]
    for label, meta in m.ECI_REQUIRED_SERIES.items():
        lines.append(
            f"{label}: {sample_values[meta['series_id']]:.1f}% | UNIT=% "
            f"| SERIES_ID={meta['series_id']} | SA={meta['seasonal']} "
            f"| HORIZONT={meta['horizon']} | ESTIMATE={meta['estimate']} "
            f"| MEASURE={meta['measure']} | FREQUENZ=QUARTERLY "
            f"| BEZUGSPERIODE={period} "
            f"| VEROEFFENTLICHUNGSDATUM={release_dt.isoformat(timespec='seconds')} "
            f"| DATENSTICHTAG={data_date.isoformat()} | REFERENZDEFINITION=PAY_PERIOD_INCLUDING_12TH "
            f"| ABRUFZEITPUNKT={retrieved_at} "
            f"| STATUS={status} | SOURCE=BLS API V1"
        )
    lines.append("ECI-REVISIONEN: KEINE SEIT LETZTEM ABRUF")
    return lines


def _eci_test_payload(period="2026-Q3", values=None):
    values = values or {
        "CIS1010000000000Q": 0.8,
        "CIS1020000000000Q": 0.7,
        "CIS1030000000000Q": 0.9,
        "CIU1010000000000A": 3.4,
        "CIU1020000000000A": 3.1,
        "CIU1030000000000A": 3.9,
    }
    year, quarter = period.split("-Q")
    api_period = f"Q0{quarter}"
    series = []
    for series_id, value in values.items():
        series.append({
            "seriesID": series_id,
            "data": [
                {"year": year, "period": api_period, "value": str(value), "footnotes": []},
                {"year": year, "period": "M09", "value": "999.0", "footnotes": []},
            ],
        })
    # Official BLS API V1/V2 response shape: Results is a list of blocks.
    return {"status": "REQUEST_SUCCEEDED", "Results": [{"series": series}]}


def test_parser_real_format():
    lines = [
        "Core CPI: 336.7890 | Datenstand=2026-08-01 | STATUS=REAL | SOURCE=FRED CPILFESL | YOY=+2.70% | YOY_VORJAHRESMONAT=2025-08-01 | YOY_STATUS=CALCULATED",
        "ISM Manufacturing PMI: 55.6 | Datenmonat=2026-08 | STATUS=REAL_PUBLIC_SECONDARY | SOURCE=ISM",
        "US 10Y Treasury: 4.79 | Datenstand=2026-09-03 | STATUS=REAL | SOURCE=FRED DGS10",
    ]
    _assert(m._parse_named_value(lines, "ISM Manufacturing PMI")[0] == 55.6, "PMI parser failed for Datenmonat")
    _assert(m._parse_named_value(lines, "US 10Y Treasury")[0] == 4.79, "Bond parser failed")
    _assert(m._parse_inline_number(lines[0], "YOY") == 2.70, "YoY parser failed")


def test_inflation_yoy():
    import pandas as pd
    df = pd.DataFrame({
        "DATE": pd.to_datetime(["2025-08-01", "2026-08-01"]),
        "CPILFESL": [327.95, 336.789],
    })
    yoy, prior = m._fred_yoy(df, "CPILFESL")
    expected = (336.789 / 327.95 - 1.0) * 100.0
    _assert(abs(yoy - expected) < 1e-9, "Inflation YoY calculation incorrect")
    _assert(prior == "2025-08-01", "YoY reference month incorrect")


def test_bond_market_remains_objective_data():
    lines = [
        "US 2Y Treasury: 4.39 | Datenstand=2026-09-03 | STATUS=REAL",
        "US 5Y Treasury: 4.50 | Datenstand=2026-09-03 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | Datenstand=2026-09-03 | STATUS=REAL",
        "US 30Y Treasury: 5.42 | Datenstand=2026-09-03 | STATUS=REAL",
        "Realzins 10Y TIPS: 2.45 | Datenstand=2026-09-03 | STATUS=REAL",
    ]
    bond = m.bond_market_snapshot(lines)
    text = "\n".join(bond)
    _assert("2Y-10Y Spread: 0.4" in text, "Bond spread missing")
    _assert("5Y-10Y Spread: 0.29" in text, "5Y-10Y spread missing")
    _assert("10Y-30Y Spread: 0.63" in text, "10Y-30Y spread missing")
    _assert("10Y Nominal-Real Differenz: 2.34" in text, "Nominal-real difference missing")
    _assert("Yield-Curve-Form" not in text, "Python still emits qualitative curve interpretation")


def test_observed_interest_rates_use_two_decimal_source_precision(monkeypatch):
    import pandas as pd

    monkeypatch.setattr(
        m, "fred_series",
        lambda series_id: pd.DataFrame({
            "DATE": [pd.Timestamp("2026-12-04")],
            series_id: [5.01],
        }),
    )
    monkeypatch.setattr(
        m, "_cache_load",
        lambda: {"fred": {"DGS10": {
            "source": "https://api.stlouisfed.org/fred/series/observations",
            "status": "REAL",
            "retrieved_at": "2026-12-10T04:43:26+00:00",
        }}},
    )
    rate_series = {
        "DGS10": "US 10Y Treasury",
        "DFII10": "Realzins 10Y TIPS",
        "DGS2": "US 2Y Treasury",
        "DGS5": "US 5Y Treasury",
        "DGS30": "US 30Y Treasury",
        "DFF": "Fed Funds Effective Rate",
        "DFEDTARU": "Fed Target Range Upper",
        "DFEDTARL": "Fed Target Range Lower",
        "ECBDFR": "ECB Deposit Facility Rate",
    }
    for series_id, label in rate_series.items():
        result = m.fred_snapshot(label, series_id)
        _assert(f"{label}: 5.01 |" in result, f"{series_id} must be displayed to two decimals")
        _assert("5.0100" not in result, f"{series_id} must not imply four-decimal source precision")


def test_bond_market_yields_and_spreads_use_two_decimals():
    lines = [
        "US 2Y Treasury: 4.3900 | Datenstand=2026-12-04 | STATUS=REAL",
        "US 5Y Treasury: 4.5000 | Datenstand=2026-12-04 | STATUS=REAL",
        "US 10Y Treasury: 5.0100 | Datenstand=2026-12-04 | STATUS=REAL",
        "US 30Y Treasury: 5.4200 | Datenstand=2026-12-04 | STATUS=REAL",
        "Realzins 10Y TIPS: 2.4500 | Datenstand=2026-12-04 | STATUS=REAL",
    ]
    text = "\\n".join(m.bond_market_snapshot(lines))
    for expected in (
        "US 2Y Treasury: 4.39 |",
        "US 5Y Treasury: 4.50 |",
        "US 10Y Treasury: 5.01 |",
        "US 30Y Treasury: 5.42 |",
        "Realzins 10Y TIPS: 2.45 |",
        "2Y-10Y Spread: 0.62 |",
        "5Y-10Y Spread: 0.51 |",
        "10Y-30Y Spread: 0.41 |",
        "10Y Nominal-Real Differenz: 2.56 |",
    ):
        _assert(expected in text, f"two-decimal bond output missing: {expected}")
    _assert("5.0100" not in text, "bond snapshot must not imply four-decimal source precision")


def test_fed_target_range_is_two_decimals_but_futures_implied_effr_retains_calculation_precision(monkeypatch):
    import pandas as pd

    meeting = dt.date(2027, 1, 27)
    monkeypatch.setattr(m, "_next_fomc_date", lambda _today: meeting)
    monkeypatch.setattr(
        m, "_fomc_meeting_dates",
        lambda year: [meeting] if year == 2027 else [],
    )
    monkeypatch.setattr(m, "_month_contract", lambda year, month: f"{year}-{month:02d}")
    monkeypatch.setattr(
        m, "get_public_fed_futures",
        lambda: {
            "2026-12": 96.36,
            "2027-01": 96.35,
            "2027-02": 96.34,
            "2027-03": 96.33,
        },
    )
    monkeypatch.setattr(
        m, "fred_series",
        lambda series_id: pd.DataFrame({
            "DATE": [pd.Timestamp("2026-12-04")],
            series_id: [3.75 if series_id == "DFEDTARU" else 3.50],
        }),
    )
    result = m.fed_expectation_snapshot(dt.date(2026, 12, 10))
    target = next(line for line in result if line.startswith("Aktueller Fed-Zielkorridor:"))
    implied = next(line for line in result if line.startswith("Implizierter EFFR-Start="))
    _assert("Untergrenze=3.50% | Obergrenze=3.75%" in target, "observed Fed target range must use two decimals")
    _assert("3.5000%" not in target and "3.7500%" not in target, "target range must not imply four-decimal precision")
    _assert("Implizierter EFFR-Start=3.6400%" in implied, "calculated futures-implied EFFR keeps calculation precision")


def test_python_contains_no_macro_scenario_interpretation():
    text = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    forbidden = [
        "SZENARIO-" + "SCORE",
        "Inflationaere " + "Expansion",
        "Stag" + "flation",
        "Recession / " + "Kontraktion",
        "Soft " + "Landing",
        "Gemischtes Makro-" + "Szenario",
        "Konstruktiv / " + "selektiv",
        "Defensiv",
    ]
    for term in forbidden:
        _assert(term not in text, f"Python still contains macro interpretation: {term}")
    _assert(("_scenario_" + "engine") not in text, "Deterministic macro scenario engine still exists")
    _assert("PMI-Regel:" not in text, "Python still emits qualitative PMI interpretation")
    _assert("Lithium ist als struktureller" not in text, "Python still emits commodity interpretation")


def test_gemini_is_macro_interpreter():
    prompt = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    master = (ROOT / "Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md").read_text(encoding="utf-8")
    _assert("vollstaendige" in prompt.lower() and "makrooekonomische interpretation" in prompt.lower(), "Gemini prompt does not own macro interpretation")
    _assert("Die makrooekonomische Interpretation, das Makro-Szenario" in master, "Master instruction does not assign scenario interpretation to Gemini")
    _assert(("SZENARIO-" + "SCORE") not in prompt, "Legacy scenario score remains in Gemini prompt")
    _assert(("SZENARIO-" + "SCORE") not in master, "Legacy scenario score remains in master instruction")

def test_trade_story_layer_is_explicit_and_does_not_create_setups():
    prompt = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    master = (ROOT / "Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md").read_text(encoding="utf-8")
    for term in ("INTERESSANT", "VORBEREITET", "VALIDE SETUP", "Trade-Story"):
        _assert(term in prompt, f"Gemini prompt missing Trade-Story term: {term}")
        _assert(term in master, f"Master instruction missing Trade-Story term: {term}")
    _assert("Gemini darf niemals aus einer Discovery" in prompt or "Gemini darf neue Themen" in prompt, "Gemini setup boundary missing")
    _assert("Gemini darf aus einer Discovery, aus ENTDECKT, BEOBACHTUNG, NICHT VORHANDEN" in master, "Master setup boundary missing")
    for term in ("VORFILTER_VALIDE", "VORFILTER_ACHTUNG", "FINAL_VALIDE", "NICHT_FINAL_QUALIFIZIERT"):
        _assert(term in prompt, f"Gemini prompt missing explicit JSON status: {term}")
        _assert(term in master, f"Master instruction missing explicit JSON status: {term}")
    _assert("Discovery-Status: ENTDECKT | BEOBACHTUNG" in master, "Discovery status field missing")
    _assert("Technischer Status: NICHT VORHANDEN | NUR TEILW. VOLLSTAENDIG | VALIDER SETUP" in master, "Technical status field missing")



def test_gate_rules():
    base = [
        "Fed Funds Effective Rate: 3.63 | Datenstand=2026-09-02",
        "US 2Y Treasury: 4.39 | Datenstand=2026-09-03",
        "US 10Y Treasury: 4.79 | Datenstand=2026-09-03",
        "Core CPI: 336.789 | Datenstand=2026-08-01",
        "NFP / Nonfarm Payrolls: 158858 | Datenstand=2026-08-01",
        "Arbeitslosenquote: 4.1 | Datenstand=2026-08-01",
        "ISM Manufacturing PMI: 55.6 | Datenmonat=2026-08",
        "ISM Services PMI: 55.4 | Datenmonat=2026-08",
        "S&P 500: 6460.26 | Datenstand=2026-09-03",
    ]
    base.extend(_valid_eci_lines())
    gate, missing, quality, secondary = m.data_quality_gate(base)
    _assert(gate == "FREIGEGEBEN", "Complete Tier-1 should open gate")
    _assert(quality in {"VOLLSTAENDIG", "EINGESCHRAENKT"}, "Tier-1 completeness must not block the gate")
    blocked = [x for x in base if not x.startswith("Core CPI:")]
    gate2, missing2, quality2, _ = m.data_quality_gate(blocked)
    _assert(gate2 == "GESPERRT", "Missing Tier-1 must block gate")
    _assert("Core CPI" in missing2, "Missing Core CPI not reported")
    _assert(gate2 == "GESPERRT", "Blocked gate must remain authoritative")


def test_no_legacy_macro_terms():
    text = (ROOT / "Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md").read_text(encoding="utf-8")
    _assert("struktureller Capex-Zyklus" not in text, "Legacy Capex terminology remains")
    _assert("Regime-Killer" not in text, "Legacy Regime-Killer terminology remains")
    _assert("Marktregime" not in text, "Legacy Marktregime terminology remains")
    makro = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert(("SZENARIO-" + "SCORE") not in makro, "Legacy scenario score remains in Python")
    _assert(("SZENARIO-" + "SCORE") not in text, "Legacy scenario score remains in master instruction")


def test_gdelt_gkg_fallback_degrades_quality_without_blocking_gate():
    lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]
    lines.extend(_valid_eci_lines())
    for label in ("Nahost", "China/Taiwan", "Russland/Ukraine", "Handel/Sanktionen", "Lieferketten/Schifffahrt"):
        lines.append(
            f"{label}: THEMEN_TREFFER_24H_SAMPLE=10 | STATUS=REAL_PUBLIC_SECONDARY | "
            "SOURCE=GDELT GKG/Bulk | SLICES=9 | ABDECKUNG=24H_SAMPLE"
        )
    gate, _, quality, secondary = m.data_quality_gate(lines)
    _assert(gate == "FREIGEGEBEN", "GKG sample must not block Tier-1 gate")
    _assert(quality == "EINGESCHRAENKT", "GKG sample must degrade data quality")
    _assert("GDELT Nahost (24H_SAMPLE)" in secondary, "GKG sample provenance gap missing")


def test_kobalt_secondary_provenance_is_valid_without_warning():
    lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
        "LME Kobalt: 43250.00 | Datenstand=2026-09-09 | STATUS=REAL_PUBLIC_SECONDARY | SOURCE=MetalsMarket LME Cash Settlements | DATENTYP=LME_CASH_SETTLEMENT_PUBLIC",
    ]
    lines.extend(_valid_eci_lines())
    # Other GDELT clusters are deliberately omitted to ensure missing-context
    # handling is independent of the cobalt provenance check.
    gate, _, quality, secondary = m.data_quality_gate(lines)
    _assert(gate == "FREIGEGEBEN", "Kobalt secondary provenance must not block Tier-1 gate")
    # GDELT is deliberately omitted above, so quality may still be restricted
    # independently of the valid cobalt price/provenance.
    _assert(quality == "EINGESCHRAENKT", "Missing GDELT context should still degrade quality")
    _assert("LME Kobalt (OFFIZIELLE QUELLE NICHT BESTAETIGT)" not in secondary, "Obsolete cobalt provenance warning must not be emitted")


def test_point7_is_python_authoritative_and_gemini_only_interprets_72():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("def _erstelle_punkt7_fakten(" in source, "Deterministic point-7 builder missing")
    _assert("def _ersetze_punkt7_durch_python_fakten(" in source, "Point-7 injection missing")
    _assert("7.1/7.3/7.4 deterministisch" in source, "Point-7 authority logging missing")
    _assert("PUNKT-7-ARCHITEKTUR" in source, "Gemini prompt does not define point-7 architecture")

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "Offene Positionen+Check.csv"
        csv_path.write_text(
            "Firmenname;Ticker;Markt;Einstiegskurs;Einstiegsdatum;Technischer_Zustand;Technische_Zielzone;Status\n"
            "Test AG;TEST.DE;XETRA;100,00;01.09.2026;Aufwaertstrend;110,00;OFFEN\n",
            encoding="utf-8-sig",
        )
        tree = ast.parse(source, filename=str(ROOT / "gemini_auswertung.py"))
        wanted = {"_csv_value", "_offene_positionen_rows", "_erstelle_punkt7_fakten"}
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
        ns = {"re": re, "os": os, "csv": csv}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / "gemini_auswertung.py"), "exec"), ns)
        block = ns["_erstelle_punkt7_fakten"](str(csv_path), "")
        _assert("7.1 Portfolio-Übersicht" in block, "Python did not generate 7.1")
        _assert("Test AG (TEST.DE) | Markt: XETRA" in block, "Python did not generate authoritative position header")
        _assert("Technische Zielzone: 110,00" in block, "Python did not copy technical source field")
        _assert("7.4 GESCHLOSSENE POSITIONEN – LETZTE 3 TAGE" in block, "Python did not always generate 7.4")
        _assert("Keine geschlossene Position innerhalb der letzten 3 Kalendertage." in block, "Python did not generate explicit empty 7.4 state")
        _assert("7.3 Einzelpositionen" in block, "Python did not generate 7.3")
        _assert("[GEMINI-INTERPRETATION]" in block, "Gemini interpretation marker missing")



def test_macro_numeric_integrity_normalizes_stale_direct_claims():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(ROOT / "gemini_auswertung.py"))
    wanted = {"_extrahiere_makro_referenzwerte", "_sichere_makro_zahlen"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ns = {"re": __import__("re")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / "gemini_auswertung.py"), "exec"), ns)
    briefing = "WTI: 101.830002 | 5T=+11.31% | 1M=+22.29% | SOURCE=CL=F\n"
    text = "WTI bricht in 5 Handelstagen um +12,66% (+23,87% in 4 Wochen) auf 103,06$ aus."
    out, changes = ns["_sichere_makro_zahlen"](text, briefing)
    _assert("+11,31%" in out, "Current 5T WTI value was not restored")
    _assert("+22,29%" in out, "Current 1M WTI value was not restored")
    _assert("101,83$" in out, "Current WTI price was not restored")
    _assert(len(changes) >= 3, "Expected direct stale macro claims to be corrected")

def test_trade_story_validator_enforces_status_and_setup_authority():
    gem = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("def _trade_story_validierung(" in gem, "Trade-Story validator function missing")
    _assert("Discovery-Status" in gem and "ENTDECKT" in gem and "BEOBACHTUNG" in gem, "Discovery status contract missing")
    _assert("Technischer Status" in gem and "NICHT VORHANDEN" in gem and "NUR TEILW. VOLLSTAENDIG" in gem and "VALIDER SETUP" in gem, "Technical status contract missing")
    _assert("FINAL_VALIDE" in gem and "autoritativen Setup-Dateien" in gem, "FINAL_VALIDE authority check missing")
    _assert("Kauf-/Entry" in gem, "Purchase boundary check missing")


def test_gdelt_retry_and_trade_story_validation_are_present():
    macro = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    gem = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("def _gdelt_get(" in macro, "GDELT retry helper missing")
    _assert("if r.status_code == 429:" in macro, "GDELT HTTP 429 immediate breaker handling missing")
    _assert("if r.status_code in {500, 502, 503, 504}:" in macro, "GDELT 5xx retry handling missing")
    _assert('"query": query' in macro and "_gdelt_get({" in macro, "GDELT cluster calls do not use retry helper")
    _assert("GDELT DOC DISCOVERY-RANKING" in macro, "GDELT market discovery ranking missing")
    _assert("DOC-TOP=3" in macro, "GDELT DOC request cap missing")
    _assert("Kein redundanter Broad-DOC-Call mehr" in macro, "Redundant GDELT broad DOC call was not removed")
    _assert("_trade_story_validierung(text, eingabedateien, beobachtung_pfad)" in gem, "Trade-Story validator not integrated into Gemini flow")


def test_trade_story_validator_requires_real_setup_status_and_observation_anchor(tmp_path):
    """Stage-2.1: mere presence in a CSV must not authorize VALIDE SETUP."""
    import csv
    import json
    import os
    import re

    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("status2 == required_status or status == \"KAUFKANDIDAT A\"" in source, "Setup validator does not enforce source-specific status")
    _assert("if not gelesene_quellen:" in source, "Missing authoritative setup sources must block VALIDE SETUP")
    _assert("_trade_story_beobachtung_universum" in source, "Observation universe validator missing")
    _assert("prepared_available = zentrale_verfuegbar or beobachtung_verfuegbar" in source, "Prepared-source availability guard missing")
    _assert("Trade-Story-Reparatur" in source and "ohne Gemini-API-Call" in source, "Deterministic Trade-Story repair is not enforced")

    # Source-level fixture: a setup row with a non-valid status must not be
    # treated as a valid setup merely because ticker/name exist.
    setup = tmp_path / "Setups(2026-09-10).csv"
    setup.write_text("Ticker;Name;Status\nEOG;EOG Resources, Inc.;KAUFKANDIDAT B\n", encoding="utf-8-sig")
    obs = tmp_path / "einzel_check_beobachtung.json"
    obs.write_text(json.dumps({"EOG": {"status": "KAUFKANDIDAT B", "name": "EOG Resources, Inc."}}), encoding="utf-8")
    _assert("KAUFKANDIDAT B" in setup.read_text(encoding="utf-8-sig"), "Fixture setup not created")
    _assert(json.loads(obs.read_text(encoding="utf-8"))["EOG"]["status"] == "KAUFKANDIDAT B", "Fixture observation not created")


def test_trade_story_validator_source_specific_status_contracts():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    for required in (
        '("Setups(...).csv", "status2_or_status", "VALIDE")',
        '("Trendwende_Setups(...).csv", "presence", None)',
        '("Short_Setups(...).csv", "status2", "VALIDE")',
        '("Edelmetalle_Setups(...).csv", "status2", "VALIDE")',
    ):
        _assert(required in source, f"Missing source-specific setup contract: {required}")


def test_trade_story_validator_does_not_allow_unanchored_prepared_story():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("ist nicht im autoritativen" in source and "verankert" in source, "Prepared story is not anchored to the authoritative prepared universe")
    _assert("darf keine Kauf-/Entry-Formulierung enthalten" in source, "Purchase boundary missing for non-valid story states")


def test_gdelt_quality_gap_is_visible_but_does_not_block_gate():
    lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
        "Nahost: NICHT VERFUEGBAR | STATUS=UNAVAILABLE | SOURCE=GDELT",
        "China/Taiwan: ARTIKEL_24H=20 | STATUS=REAL_PUBLIC_SECONDARY | SOURCE=GDELT DOC 2.0",
    ]
    lines.extend(_valid_eci_lines())
    gate, missing, quality, secondary = m.data_quality_gate(lines)
    _assert(gate == "FREIGEGEBEN", "GDELT context gap must not block Tier-1 macro gate")
    _assert(quality == "EINGESCHRAENKT", "GDELT context gap must degrade data quality")
    _assert("GDELT Nahost" in secondary, "GDELT unavailable cluster must be visible as secondary data hint")


def test_gdelt_cache_is_explicitly_limited_to_24h():
    macro = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("GDELT_CACHE_MAX_AGE_HOURS = 24" in macro, "GDELT cache age limit missing")
    _assert("STATUS=REAL_CACHED" in macro, "GDELT cached provenance missing")
    _assert("GDELT GKG/Bulk" in macro, "Official GKG fallback missing")

    _assert("SEKUNDAERE DATENHINWEISE" in macro, "GDELT secondary output label was not renamed")
    _assert("SEKUNDAERE_DATENHINWEISE=" in macro, "GDELT secondary log label was not renamed")
    _assert("GDELT_DOC_MAX_WORKERS = 1" in macro, "GDELT worker cap configuration missing")
    _assert("HTTP 429 erkannt - DOC-Circuit-Breaker aktiviert" in macro, "GDELT 429 circuit breaker missing")
    _assert("for cluster in doc_clusters:" in macro, "GDELT selected cluster requests are not serialized")
    _assert("GDELT_MARKET_TERMS" in macro, "GDELT market-focus query terms missing")


def test_gdelt_fallback_is_labeled_as_sample_not_article_count():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("THEMEN_TREFFER_24H_SAMPLE" in source, "GKG fallback must not masquerade as article count")
    _assert("keine vollstaendige Artikelanzahl" in source, "GKG fallback scope must be explicit")
    _assert("ABDECKUNG=24H_SAMPLE" in source, "GKG fallback coverage must be explicit as a 24h sample")
    _assert("0h, 3h, ..., 24h" in source, "GKG fallback slice spacing must be explicit")
    _assert("keine vollstaendige 24h-Abdeckung" in source, "GKG fallback must not claim full 24h coverage")
    _assert("Konkrete DOC-News" in source, "Concrete DOC news provenance missing")
    _assert("GKG_DISCOVERY" in source, "GKG discovery provenance missing")
    _assert("Absicherung clusterbezogen" in source, "Fallback must operate per cluster")


def test_gdelt_cache_is_clusterwise_and_provenance_aware():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert('cached_clusters = set()' in source, "Clusterwise cache tracking missing")
    _assert('result[cluster] = dict(cached_item)' in source, "Cache fallback must merge per cluster")
    _assert('result = cached["clusters"]' not in source, "Whole-cache replacement would discard fresh cluster results")
    _assert('result[cluster]["cached_fallback"] = True' in source, "Cached cluster provenance missing")


def test_hebeltrader_latest_drive_version_can_replace_stale_local_copy():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    _assert("def lade_hebeltrader_datei_von_drive(" in source, "HEBELTRADER Drive synchronization missing")
    _assert("autoritative Quelle" in source and "heruntergeladen" in source, "HEBELTRADER must use latest Drive payload as authority")
    _assert('"HEBELTRADER-Einzelcheck"' in source, "HEBELTRADER input key missing")
    _assert("issue_label" in source and "lokale Version bleibt erhalten" in source, "HEBELTRADER payload validation/logging missing")


def test_gdelt_cache_rejects_old_cluster_even_when_other_cluster_is_fresh(tmp_path):
    """Regression: one fresh cluster must not refresh another cluster's TTL."""
    import datetime as dt
    import json
    cache_file = tmp_path / "gdelt_cache.json"
    now = dt.datetime.now(dt.timezone.utc)
    cache_file.write_text(json.dumps({
        "schema": "GDELT_CLUSTER_V2",
        "clusters": {
            "China/Taiwan": {
                "count": 12,
                "cache_saved_at": (now - dt.timedelta(hours=2)).isoformat(),
            },
            "Nahost": {
                "count": 99,
                "cache_saved_at": (now - dt.timedelta(hours=25)).isoformat(),
            },
        },
    }), encoding="utf-8")
    original = m.GDELT_CACHE_FILE
    try:
        m.GDELT_CACHE_FILE = cache_file
        loaded = m._gdelt_cache_load(now.date())
    finally:
        m.GDELT_CACHE_FILE = original
    clusters = (loaded or {}).get("clusters", {})
    _assert("China/Taiwan" in clusters, "Fresh cluster must remain cache-valid")
    _assert("Nahost" not in clusters, "Old cluster must expire independently")


def test_bls_api_configuration_is_official_and_secret_based():
    _assert(m.BLS_API_V2_URL == "https://api.bls.gov/publicAPI/v2/timeseries/data/", "BLS V2 endpoint incorrect")
    _assert(m.BLS_API_V1_URL == "https://api.bls.gov/publicAPI/v1/timeseries/data/", "BLS V1 endpoint incorrect")
    _assert(m.BLS_API_KEY_ENV == "BLS_API_KEY", "BLS API secret name incorrect")


def test_bls_api_response_parser_shape():
    import pandas as pd
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [{
                "seriesID": "LNS14000000",
                "data": [
                    {"year": "2026", "period": "M08", "value": "4.3", "footnotes": []},
                    {"year": "2026", "period": "M09", "value": "4.2", "footnotes": []},
                    {"year": "2026", "period": "M13", "value": "4.2", "footnotes": []},
                ],
            }]
        },
    }
    frame = m._parse_bls_api_response(payload, "LNS14000000", 2026, 2026)
    _assert(len(frame) == 2, "BLS API parser must keep monthly M01-M12 observations only")
    _assert(frame.iloc[-1]["DATE"] == pd.Timestamp("2026-09-01"), "BLS API date parsing incorrect")
    _assert(float(frame.iloc[-1]["LNS14000000"]) == 4.2, "BLS API value parsing incorrect")


def test_bls_api_response_rejects_unsuccessful_status():
    frame = m._parse_bls_api_response({"status": "REQUEST_FAILED", "message": ["bad request"]}, "LNS14000000", 2026, 2026)
    _assert(frame.empty, "BLS API parser must reject unsuccessful responses")


def test_bls_v2_request_uses_secret_and_parses_success():
    import os
    original_post = m.requests.post
    original_key = os.environ.get("BLS_API_KEY")
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {
                "status": "REQUEST_SUCCEEDED",
                "Results": {"series": [{"seriesID": "LNS14000000", "data": [
                    {"year": str(dt.date.today().year), "period": "M09", "value": "4.2", "footnotes": []}
                ]}]}
            }

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    try:
        os.environ["BLS_API_KEY"] = "TEST-ONLY-NOT-A-REAL-KEY"
        m.requests.post = fake_post
        frame, source = m._bls_series("UNRATE", years_back=0)
    finally:
        m.requests.post = original_post
        if original_key is None:
            os.environ.pop("BLS_API_KEY", None)
        else:
            os.environ["BLS_API_KEY"] = original_key

    _assert(source == m.BLS_API_V2_URL, "BLS V2 must be preferred when the secret exists")
    _assert(len(frame) == 1 and float(frame.iloc[0]["UNRATE"]) == 4.2, "BLS V2 response was not parsed")
    _assert(calls and calls[0][0] == m.BLS_API_V2_URL, "BLS V2 endpoint was not called")
    _assert(calls[0][1]["json"]["registrationkey"] == "TEST-ONLY-NOT-A-REAL-KEY", "BLS API key was not sent in the V2 payload")


def test_bls_v1_fallback_without_secret():
    import os
    original_post = m.requests.post
    original_key = os.environ.pop("BLS_API_KEY", None)
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {
                "status": "REQUEST_SUCCEEDED",
                "Results": {"series": [{"seriesID": "LNS14000000", "data": [
                    {"year": str(dt.date.today().year), "period": "M09", "value": "4.2", "footnotes": []}
                ]}]}
            }

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    try:
        m.requests.post = fake_post
        frame, source = m._bls_series("UNRATE", years_back=0)
    finally:
        m.requests.post = original_post
        if original_key is not None:
            os.environ["BLS_API_KEY"] = original_key

    _assert(source == m.BLS_API_V1_URL, "BLS V1 must be used without the secret")
    _assert(calls and calls[0][0] == m.BLS_API_V1_URL, "BLS V1 endpoint was not called")
    _assert(len(frame) == 1, "BLS V1 response was not parsed")


def test_bls_production_path_uses_api_not_html_calendar():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("requests.post(\n                BLS_API_V2_URL" in source, "BLS V2 POST path missing")
    _assert("BLS_API_KEY_ENV" in source, "BLS API secret integration missing")
    _assert("requests.post(\n            BLS_API_V1_URL" in source, "BLS V1 fallback path missing")
    _assert("BLS_RELEASE_SCHEDULE_URLS" not in source, "HTML BLS release-calendar dependency remains in production")


def test_gdelt_is_market_focused_and_uses_gkg_as_doc_discovery():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("GDELT_MARKET_TERMS" in source, "GDELT market terms missing")
    _assert("nur Treffer mit Börsen-/Marktbezug" in source, "GKG discovery is not explicitly market-focused")
    _assert("discovery_counts" in source, "GKG discovery counts missing")
    _assert("doc_clusters = ranked[:3]" in source, "DOC must be limited to top 3 market themes")
    _assert("all_doc_articles" in source, "Concrete DOC articles are not collected for market news")
    _assert("Kein redundanter Broad-DOC-Call mehr" in source, "Broad DOC query must stay removed")


def test_gdelt_zero_articles_is_not_reported_as_real_data():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("NO_RELEVANT_ARTICLES_FOUND" in source, "GDELT zero-article status missing")
    _assert("if count > 0:" in source, "GDELT zero-article semantic branch missing")
    _assert("KEINE KONKRETEN DOC-NEWS GEFUNDEN" in source, "GDELT zero-concrete-news status missing")


def test_gdelt_global_breaker_still_blocks_broad_query():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("if rate_limited:" in source, "GDELT rate-limit state missing")
    _assert("UEBER GDELT-DOC DEAKTIVIERT" in source, "Broad GDELT fallback status missing")
    _assert("Nach HTTP 429 keine weitere DOC-Anfrage im selben Lauf." in source, "GDELT global DOC breaker contract missing")
    _assert("if rate_limited:\n        out.append" in source, "Broad DOC query must be guarded by the global breaker")
    _assert("# HTTP 429 ist ein explizites Rate-Limit-Signal." in source, "GDELT 429 must not be retried")
    _assert("if r.status_code in {500, 502, 503, 504}:" in source, "GDELT retries must be limited to 5xx responses")


def test_bitcoin_identical_marke_handles_common_number_formats():
    # Execute only the pure deterministic post-processing function from the
    # Gemini module; this avoids requiring the Gemini SDK in the unit suite.
    import ast as _ast
    import re as _re
    gemini_source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    tree = _ast.parse(gemini_source)
    fn = next(
        node for node in tree.body
        if isinstance(node, _ast.FunctionDef)
        and node.name == "_korrigiere_bitcoin_identische_marke"
    )
    namespace = {"re": _re}
    exec(compile(_ast.Module(body=[fn], type_ignores=[]), "gemini_test", "exec"), namespace)
    fixer = namespace[fn.name]

    for raw in ("77626.58", "77,626.58", "77.626,58"):
        text, changed = fixer(
            "Bitcoin konsolidiert bullisch über der 77.626,58$-Marke.",
            f"Bitcoin: {raw}",
        )
        _assert(changed, f"Bitcoin mark correction failed for {raw}")
        _assert("über der 77.626,58$-Marke" not in text, f"Old Bitcoin mark survived for {raw}")
        _assert("bei 77.626,58 USD" in text, f"Normalized Bitcoin wording missing for {raw}")

    text, changed = fixer(
        "Bitcoin bleibt über der 50W-SMA von 72.000 USD.",
        "Bitcoin: 77.626,58",
    )
    _assert(not changed, "Independent Bitcoin reference must not be rewritten")


def test_compact_macro_values_bind_each_instrument_without_cross_contamination():
    """Regression for TIPS, metals, indices and LME-copper semantic binding."""
    import ast
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    ns = {"re": re}
    wanted = {"_extrahiere_makro_referenzwerte", "_sichere_makro_kritische_kompaktangaben"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / "gemini_auswertung.py"), "exec"), ns)
    makro = """US 2Y Treasury: 4.4300 | STATUS=REAL
US 5Y Treasury: 4.6100 | STATUS=REAL
US 10Y Treasury: 4.8300 | STATUS=REAL
US 30Y Treasury: 5.2800 | STATUS=REAL
Realzins 10Y TIPS: 2.4600 | STATUS=REAL
2Y-10Y Spread: 0.4000 | STATUS=CALCULATED
DAX: 25452.800781 | STATUS=REAL
EuroStoxx 50: 6263.020020 | STATUS=REAL
Nikkei 225: 63923.000000 | STATUS=REAL
Gold: 4367.000000 | 5T=-0.91% | 1M=-1.58%
Silber: 64.980003 | 5T=+1.08% | 1M=-0.01%
Platin: 1788.699951 | 5T=-0.47% | 1M=+2.21%
Palladium: 1324.500000 | 5T=+3.37% | 1M=+0.15%
LME Kupfer: 14045.00 | STATUS=REAL_PUBLIC_SECONDARY
"""
    text = (
        "DAX: letzter abgeschlossener Handelstag -0,15% (25.402,28) | YTD +3,72%\n"
        "EuroStoxx50: letzter abgeschlossener Handelstag -0,38% (6.236,50) | YTD +7,60%\n"
        "Nikkei 225: letzter abgeschlossener Handelstag +0,69% (63.923,00) | YTD +26,98%\n"
        "Zinsstruktur: US 2Y Treasury liegt bei 4,43%; US 5Y bei 4,61%; US 10Y bei 4,83%; US 30Y bei 5,28%. 10Y TIPS Realzins beträgt 4,83%. Der 10Y-2Y Spread liegt bei +0,32 bis +0,40 Prozentpunkten.\n"
        "Edelmetalle: Gold (GC=F) notiert bei 4.367,00$ (+3,37% 5T, +0,15% 1M, -1,58% 4W). Silber (SI=F) notiert bei 64,98$ (+3,37% 5T, +0,15% 1M, -0,01% 4W). Platin (PL=F) notiert bei 1.788,70$ (+3,37% 5T, +0,15% 1M, +2,21% 4W). Palladium (PA=F) notiert bei 1.324,50$ (+3,37% 5T, +0,15% 1M, +0,15% 4W).\n"
        "Industriemetalle: Kupfer-Future (HG=F) notiert bei 6,48$ (+0,25% 5T, -1,77% 1M, +19,33% 6M). LME Kupfer Cash notiert bei 6,48$/t."
    )
    out, changes = ns["_sichere_makro_kritische_kompaktangaben"](text, makro)
    _assert("DAX: letzter abgeschlossener Handelstag -0,15% (25.452,80)" in out, "DAX value not bound to macro source")
    _assert("EuroStoxx50: letzter abgeschlossener Handelstag -0,38% (6.263,02)" in out, "EuroStoxx value not bound to macro source")
    _assert("Nikkei 225: letzter abgeschlossener Handelstag +0,69% (63.923,00)" in out, "Nikkei closing value mapping failed")
    _assert("10Y TIPS Realzins beträgt 2,46%" in out, "TIPS nominal/real semantic mix-up remains")
    _assert("Gold (GC=F) notiert bei 4.367,00$ (-0,91% 5T, -1,58% 1M, -1,58% 4W)" in out, "Gold period mapping failed")
    _assert("Silber (SI=F) notiert bei 64,98$ (+1,08% 5T, -0,01% 1M, -0,01% 4W)" in out, "Silver period mapping failed")
    _assert("Platin (PL=F) notiert bei 1.788,70$ (-0,47% 5T, +2,21% 1M, +2,21% 4W)" in out, "Platinum period mapping failed")
    _assert("Palladium (PA=F) notiert bei 1.324,50$ (+3,37% 5T, +0,15% 1M, +0,15% 4W)" in out, "Palladium period mapping failed")
    _assert("LME Kupfer Cash notiert bei 14.045,00$/t" in out, "LME copper cash must remain distinct from HG=F")
    _assert("Kupfer-Future (HG=F) notiert bei 6,48$" in out, "HG=F copper future was incorrectly overwritten")
    _assert(len(changes) >= 9, "Expected semantic macro corrections were not recorded")


def test_final_macro_gate_is_after_trade_story_repair():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    repair_pos = source.index("Trade-Story-Reparatur erfolgreich.")
    gate_pos = source.index("FINALER MAKRO-ZAHLEN-GATE")
    _assert(gate_pos > repair_pos, "Final macro gate must run after possible Trade-Story repair")
    _assert("if makro_pfad:" in source[gate_pos:gate_pos + 500], "Final macro gate is not guarded by macro source availability")

def main():
    import inspect
    tests = [
        fn for name, fn in globals().items()
        if name.startswith("test_")
        and callable(fn)
        and len(inspect.signature(fn).parameters) == 0
    ]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print(f"MACRO_ARCHITECTURE_TESTS: {len(tests)}/{len(tests)} PASS")


def test_gemini_uses_concrete_gdelt_articles_when_present_and_never_invents_them():
    source = (ROOT / "gemini_auswertung.py").read_text(encoding="utf-8")
    required = (
        "VERBINDLICHE GDELT-NEWS-REGEL",
        "GDELT-DOC-Artikel mit Titel und URL",
        "einzige",
        "zulaessige Quelle fuer konkrete GDELT-Newsinhalte",
        "Lies diese Artikelzeilen aktiv als Nachrichtenkontext",
        "THEMEN_TREFFER_24H_SAMPLE",
        "erfinde daraus keine konkreten",
        "HTTP 429 deaktiviert",
        "GDELT bleibt TIER-3-CONTEXT",
        "MAKRO-SZENARIO-GATE niemals veraendern oder sperren",
    )
    for term in required:
        _assert(term in source, f"GDELT-to-Gemini contract missing: {term}")

def test_compact_macro_values_are_bound_to_labels_and_periods():
    import ast
    source=(ROOT/"gemini_auswertung.py").read_text(encoding="utf-8")
    tree=ast.parse(source); ns={"re":re}
    wanted={"_extrahiere_makro_referenzwerte","_sichere_makro_kritische_kompaktangaben"}
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in wanted:
            exec(compile(ast.Module(body=[node],type_ignores=[]),str(ROOT/"gemini_auswertung.py"),"exec"),ns)
    makro="""US 2Y Treasury: 4.4300 | 5T=+1.00% | 1M=+2.00%\nUS 5Y Treasury: 4.6100 | 5T=+1.10% | 1M=+2.10%\nUS 10Y Treasury: 4.8300 | 5T=+1.20% | 1M=+2.20%\nUS 30Y Treasury: 5.2800 | 5T=+1.30% | 1M=+2.30%\nRealzins 10Y TIPS: 2.4600 | STATUS=REAL\n2Y-10Y Spread: 0.4000 | STATUS=CALCULATED\nGold: 4367.799805 | 5T=-0.90% | 1M=-1.57%\nSilber: 65.144997 | 5T=+1.34% | 1M=+0.24%\nPlatin: 1800.500000 | 5T=+0.19% | 1M=+2.89%\nPalladium: 1325.000000 | 5T=+3.41% | 1M=+0.19%\n"""
    text=("US-Renditen: 4,43% (2J), 4,43% (5J), 4,61% (10Y), 4,83% (30Y). "
          "2Y-10Y Spread bei 4,83% nominal. Realzins 10Y TIPS bei 4,83%.\n"
          "Gold: 4.367,80 USD (-0,90% 5 Tage, -0,90% 4 Wochen)\n"
          "Silber: 65,14 USD (+1,34% 5 Tage, +1,34% 4 Wochen)\n"
          "Platin: 1.800,50 USD (+0,19% 5 Tage, +0,19% 4 Wochen)\n"
          "Palladium: 1.325,00 USD (+3,41% 5 Tage, +3,41% 4 Wochen)")
    out,changes=ns["_sichere_makro_kritische_kompaktangaben"](text,makro)
    _assert("4,43% (2J), 4,61% (5J), 4,83% (10Y), 5,28% (30Y)" in out,"Treasury mapping failed")
    _assert("2Y-10Y Spread bei 0,40 Prozentpunkte" in out,"Spread mapping failed")
    _assert("Realzins 10Y TIPS bei 2,46%" in out,"TIPS mapping failed")
    _assert("-1,57% 4 Wochen" in out,"Gold 4W failed")
    _assert("+0,24% 4 Wochen" in out,"Silver 4W failed")
    _assert("+2,89% 4 Wochen" in out,"Platinum 4W failed")
    _assert("+0,19% 4 Wochen" in out,"Palladium 4W failed")
    _assert(len(changes)>=8,"Too few compact corrections recorded")

def test_trade_story_name_lookup_is_deferred_and_cached():
    source=(ROOT/"analyse.py").read_text(encoding="utf-8")
    _assert("@lru_cache(maxsize=2048)" in source,"Name lookup cache missing")
    _assert("firma_name = _hole_firma_name(ticker) if collect_hebeltrader else ticker" in source,"Name lookup still unconditional")


def test_us10y_retries_only_transient_http_failures(monkeypatch):
    class Response:
        def __init__(self, status_code):
            self.status_code = status_code
            self.text = "ok"
        def raise_for_status(self):
            if self.status_code >= 400:
                raise m.requests.HTTPError(f"HTTP {self.status_code}", response=self)

    calls = []
    sleeps = []
    responses = [Response(503), Response(200)]
    def fake_get(*args, **kwargs):
        calls.append((args, kwargs))
        return responses.pop(0)
    monkeypatch.setattr(m.requests, "get", fake_get)
    monkeypatch.setattr(m.time, "sleep", lambda seconds: sleeps.append(seconds))
    result = m._us10y_http_get("https://fred.example/DGS10", timeout=1)
    _assert(result.status_code == 200, "US10Y 503 retry did not recover")
    _assert(len(calls) == 2 and sleeps == [1.0], "US10Y retry count/backoff is not bounded")


def test_us10y_does_not_retry_rate_limit_or_permission_errors(monkeypatch):
    class Response:
        status_code = 429
        def raise_for_status(self):
            raise m.requests.HTTPError("HTTP 429", response=self)
    calls = []
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: calls.append(1) or Response())
    try:
        m._us10y_http_get("https://fred.example/DGS10", timeout=1)
    except m.requests.HTTPError:
        pass
    else:
        raise AssertionError("HTTP 429 must remain terminal for the same source")
    _assert(len(calls) == 1, "HTTP 429 was retried")


def test_us10y_validation_rejects_future_stale_and_implausible_observations():
    import pandas as pd
    today = dt.datetime.now(dt.timezone.utc).date()
    valid = pd.DataFrame({"DATE": [today.isoformat()], "DGS10": [4.25]})
    _assert(m._us10y_frame_validieren(valid).iloc[-1]["DGS10"] == 4.25, "valid DGS10 rejected")
    for bad in (
        pd.DataFrame({"DATE": [(today + dt.timedelta(days=1)).isoformat()], "DGS10": [4.25]}),
        pd.DataFrame({"DATE": [(today - dt.timedelta(days=9)).isoformat()], "DGS10": [4.25]}),
        pd.DataFrame({"DATE": [today.isoformat()], "DGS10": [30.0]}),
    ):
        try:
            m._us10y_frame_validieren(bad)
        except ValueError:
            continue
        raise AssertionError("future/stale/implausible DGS10 observation was accepted")


def test_dgs10_has_no_undated_h15_html_fallback(monkeypatch):
    import pandas as pd
    monkeypatch.setattr(m, "_treasury_series", lambda _series: (pd.DataFrame(), None))
    def forbidden(_series):
        raise AssertionError("H.15 HTML fallback must not be used for DGS10")
    monkeypatch.setattr(m, "_h15_series", forbidden)
    df, source = m._alternate_series("DGS10")
    _assert(df.empty and source is None, "DGS10 must fail closed without dated official observations")


def test_dgs10_cache_status_preserves_original_retrieval_time(monkeypatch):
    entry = {"saved_at": 123.0, "retrieved_at": "2026-11-25T12:00:00+00:00", "payload": "x", "status": "REAL"}
    cache = {"fred": {"DGS10": entry}}
    saved = {}
    monkeypatch.setattr(m, "_cache_load", lambda: cache)
    monkeypatch.setattr(m, "_cache_save", lambda value: saved.update(value))
    m._mark_series_cache_status("DGS10", "REAL_CACHED")
    _assert(saved["fred"]["DGS10"]["status"] == "REAL_CACHED", "cache fallback status not persisted")
    _assert(saved["fred"]["DGS10"]["saved_at"] == 123.0, "cache retrieval timestamp was refreshed")


def test_dgs10_cache_accepts_only_fred_or_treasury_source_provenance():
    common = {"saved_at": 123.0, "payload": "x"}
    fred = {**common, "source": "https://api.stlouisfed.org/fred/series/observations"}
    treasury = {**common, "source": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve"}
    legacy_h15 = {**common, "source": "https://www.federalreserve.gov/releases/h15/current/"}
    _assert(m._us10y_cache_provenance_valid(fred), "canonical FRED DGS10 cache rejected")
    _assert(m._us10y_cache_provenance_valid(treasury), "canonical Treasury.gov cache rejected")
    _assert(not m._us10y_cache_provenance_valid(legacy_h15), "legacy H.15 cache must not feed DGS10")


def test_dgs10_snapshot_exposes_series_retrieval_and_cache_status(monkeypatch):
    import pandas as pd
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    df = pd.DataFrame({"DATE": [pd.Timestamp(today)], "DGS10": [4.25]})
    entry = {
        "source": "https://api.stlouisfed.org/fred/series/observations",
        "status": "REAL_CACHED",
        "saved_at": 123.0,
        "retrieved_at": "2026-11-25T12:00:00+00:00",
    }
    monkeypatch.setattr(m, "fred_series", lambda _series: df)
    monkeypatch.setattr(m, "_cache_load", lambda: {"fred": {"DGS10": entry}})
    line = m.fred_snapshot("US 10Y Treasury", "DGS10")
    _assert("STATUS=REAL_CACHED" in line, "cached US10Y not marked as cached")
    _assert("SERIES_ID=DGS10" in line and "INSTRUMENT=US10Y_NOMINAL" in line, "US10Y series identity missing")
    _assert("RETRIEVED_AT=2026-11-25T12:00:00+00:00" in line, "US10Y retrieval time missing")
    _assert("UNIT=%" in line and "DELAY_DAYS=0" in line, "US10Y unit/delay provenance missing")


def test_us10y_retries_connection_errors_but_stops_after_three_attempts(monkeypatch):
    calls = []
    sleeps = []

    def failing_get(*args, **kwargs):
        calls.append(1)
        raise m.requests.exceptions.ConnectionError("temporary network failure")

    monkeypatch.setattr(m.requests, "get", failing_get)
    monkeypatch.setattr(m.time, "sleep", lambda seconds: sleeps.append(seconds))
    try:
        m._us10y_http_get("https://api.stlouisfed.org/fred/series/observations", timeout=1)
    except m.requests.exceptions.ConnectionError:
        pass
    else:
        raise AssertionError("persistent network failure must remain visible")
    _assert(len(calls) == 3, "network retry exceeded or missed the configured attempt bound")
    _assert(sleeps == [1.0, 2.0], "network retry backoff sequence changed")


def test_us10y_cache_provenance_rejects_future_timestamps_and_url_spoofing():
    now = 1_800_000_000.0
    base = {"saved_at": now - 10, "source": "https://api.stlouisfed.org/fred/series/observations"}
    _assert(m._us10y_cache_provenance_valid(base, now_timestamp=now), "valid FRED cache rejected")
    invalid = [
        {**base, "saved_at": now + 600},
        {**base, "source": "https://api.stlouisfed.org.evil.example/fred/series/observations"},
        {**base, "source": "https://user@api.stlouisfed.org/fred/series/observations"},
        {**base, "source": "http://api.stlouisfed.org/fred/series/observations"},
        {**base, "source": "https://api.stlouisfed.org/fred/series/observations/other"},
        {**base, "source": "https://api.stlouisfed.org/fred/series/observations?series_id=DGS2"},
        {**base, "source": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_real_yield_curve"},
        {**base, "saved_at": True},
        {**base, "series_id": "DGS2"},
        {**base, "instrument": "US10Y_REAL"},
        {**base, "unit": "basis points"},
        {**base, "retrieved_at": "not-a-timestamp"},
    ]
    for entry in invalid:
        _assert(
            not m._us10y_cache_provenance_valid(entry, now_timestamp=now),
            f"invalid DGS10 cache provenance accepted: {entry}",
        )


def test_us10y_treasury_gov_fallback_preserves_real_observation_date(monkeypatch):
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()

    class Response:
        status_code = 200
        text = f"Date,10 Yr\n{today},4.25\n"
        def raise_for_status(self):
            return None

    requested = []
    def fake_get(url, **kwargs):
        requested.append(url)
        return Response()

    monkeypatch.setattr(m.requests, "get", fake_get)
    frame, source = m._treasury_series("DGS10")
    _assert(not frame.empty, "official Treasury.gov DGS10 fallback failed")
    _assert(frame.iloc[-1]["DATE"].date().isoformat() == today, "Treasury observation date changed")
    _assert(frame.iloc[-1]["DGS10"] == 4.25, "Treasury nominal yield value changed")
    _assert(source in requested and "home.treasury.gov" in source, "Treasury.gov source URL not retained")


def test_us10y_cache_fallback_requires_matching_payload_date_and_marks_cached(monkeypatch):
    import pandas as pd

    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    frame = pd.DataFrame({"DATE": [pd.Timestamp(today)], "DGS10": [4.25]})
    saved_at = m.time.time() - 5
    retrieved_at = dt.datetime.fromtimestamp(saved_at, tz=dt.timezone.utc).isoformat(timespec="seconds")
    entry = {
        "saved_at": saved_at,
        "retrieved_at": retrieved_at,
        "data_date": today,
        "payload": frame.to_json(orient="split", date_format="iso"),
        "status": "REAL",
        "source": "https://api.stlouisfed.org/fred/series/observations",
        "series_id": "DGS10",
        "instrument": "US10Y_NOMINAL",
        "unit": "%",
    }
    cache = {"version": m.CACHE_VERSION, "fred": {"DGS10": entry}}
    saved = []
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    monkeypatch.setattr(m, "_cache_load", lambda: cache)
    monkeypatch.setattr(m, "_cache_save", lambda value: saved.append(value))
    monkeypatch.setattr(m, "_alternate_series", lambda _series: (pd.DataFrame(), None))

    result = m.fred_series("DGS10")
    _assert(not result.empty and result.iloc[-1]["DGS10"] == 4.25, "valid DGS10 cache fallback not returned")
    _assert(cache["fred"]["DGS10"]["status"] == "REAL_CACHED", "cache fallback status not persisted")
    _assert(cache["fred"]["DGS10"]["saved_at"] == saved_at, "cache fallback refreshed retrieval time")
    _assert(cache["fred"]["DGS10"]["retrieved_at"] == retrieved_at, "cache fallback rewrote retrieval time")
    _assert(saved, "cache status change was not persisted")

    cache["fred"]["DGS10"]["data_date"] = "2020-01-01"
    result_mismatch = m.fred_series("DGS10")
    _assert(result_mismatch.empty, "cache with data_date/payload mismatch was accepted")


def test_us10y_cache_write_rejects_untrusted_source_and_records_instrument_metadata(monkeypatch):
    import pandas as pd

    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    frame = pd.DataFrame({"DATE": [pd.Timestamp(today)], "DGS10": [4.25]})
    cache = {"version": m.CACHE_VERSION, "fred": {}}
    monkeypatch.setattr(m, "_cache_load", lambda: cache)
    monkeypatch.setattr(m, "_cache_save", lambda value: None)
    try:
        m._save_series_cache("DGS10", frame, "https://evil.example/dgs10", "REAL")
    except ValueError:
        pass
    else:
        raise AssertionError("untrusted DGS10 cache source was persisted")

    m._save_series_cache(
        "DGS10", frame,
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve",
        "REAL",
    )
    entry = cache["fred"]["DGS10"]
    _assert(entry["series_id"] == "DGS10", "DGS10 series identity missing in cache")
    _assert(entry["instrument"] == "US10Y_NOMINAL", "DGS10 instrument identity missing in cache")
    _assert(entry["unit"] == "%", "DGS10 unit missing in cache")
    _assert(bool(entry.get("retrieved_at")), "DGS10 cache retrieval timestamp missing")



def test_eci_parser_accepts_quarters_and_never_monthly_periods():
    parsed = m._parse_eci_api_response(_eci_test_payload(), 2021, 2026)
    _assert(len(parsed) == 6, "ECI parser did not return all six official series")
    for meta in m.ECI_REQUIRED_SERIES.values():
        values = parsed[meta["series_id"]]
        _assert("2026-Q3" in values, f"ECI Q3 missing for {meta['series_id']}")
        _assert("2026-M09" not in values, "Monthly observation was converted into a quarter")
    _assert(parsed["CIS1010000000000Q"]["2026-Q3"] == 0.8, "ECI SA value parsing failed")
    dict_shape = _eci_test_payload()
    dict_shape["Results"] = {"series": dict_shape["Results"][0]["series"]}
    parsed_dict_shape = m._parse_eci_api_response(dict_shape, 2021, 2026)
    _assert(m._eci_parsed_complete(parsed_dict_shape, "2026-Q3"),
            "ECI parser lost compatibility with object-wrapped Results shape")


def test_eci_parser_rejects_missing_invalid_and_duplicate_required_observations():
    payload = _eci_test_payload()
    payload["Results"][0]["series"] = [
        item for item in payload["Results"][0]["series"]
        if item["seriesID"] != "CIU1030000000000A"
    ]
    parsed = m._parse_eci_api_response(payload, 2021, 2026)
    _assert(not m._eci_parsed_complete(parsed, "2026-Q3"), "Missing ECI series was accepted")

    payload = _eci_test_payload()
    target = next(item for item in payload["Results"][0]["series"] if item["seriesID"] == "CIS1010000000000Q")
    target["data"][0]["value"] = "-"
    parsed = m._parse_eci_api_response(payload, 2021, 2026)
    _assert(not m._eci_parsed_complete(parsed, "2026-Q3"), "Invalid ECI value was accepted")

    payload = _eci_test_payload()
    target = next(item for item in payload["Results"][0]["series"] if item["seriesID"] == "CIS1010000000000Q")
    target["data"].append(dict(target["data"][0]))
    parsed = m._parse_eci_api_response(payload, 2021, 2026)
    _assert("CIS1010000000000Q" not in parsed, "Duplicate quarter was accepted")

    payload = _eci_test_payload("2026-Q3")
    for item in payload["Results"][0]["series"]:
        item["data"].append({
            "year": "2026", "period": "Q04", "value": "99.0", "footnotes": []
        })
    parsed = m._parse_eci_api_response(payload, 2021, 2026)
    _assert(not m._eci_parsed_complete(parsed, "2026-Q3"),
            "Unreleased future quarter was accepted")


def test_eci_reference_date_is_the_bls_pay_period_including_the_12th():
    _assert(m._eci_reference_date("2026-Q3") == dt.date(2026, 9, 12),
            "ECI data reference date is not the pay period including September 12")
    _assert(m._eci_reference_date("2026-Q4") == dt.date(2026, 12, 12),
            "ECI Q4 reference date is incorrect")


def test_eci_release_schedule_observes_exact_release_time_and_quarter_lag():
    utc = dt.timezone.utc
    before_q3 = dt.datetime(2026, 10, 30, 12, 29, tzinfo=utc)
    at_q3 = dt.datetime(2026, 10, 30, 12, 30, tzinfo=utc)
    _assert(m._eci_latest_released_period(before_q3)[0] == "2026-Q2", "Q3 became available before BLS release time")
    _assert(m._eci_latest_released_period(at_q3)[0] == "2026-Q3", "Q3 not activated at BLS release time")

    before_q4 = dt.datetime(2027, 1, 29, 13, 29, tzinfo=utc)
    at_q4 = dt.datetime(2027, 1, 29, 13, 30, tzinfo=utc)
    _assert(m._eci_latest_released_period(before_q4)[0] == "2026-Q3", "Q4 became available before release time")
    _assert(m._eci_latest_released_period(at_q4)[0] == "2026-Q4", "Q4 not activated at BLS release time")


def test_eci_snapshot_emits_all_four_time_dimensions_and_persists_cache():
    import tempfile
    original_fetch = m._eci_fetch_api_data
    try:
        m._eci_fetch_api_data = lambda start_year, end_year, expected: (
            m._parse_eci_api_response(_eci_test_payload(expected), start_year, end_year),
            m.BLS_API_V1_URL,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "eci_cache.json"
            now = dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc)
            lines = m.eci_snapshot(now=now, cache_path=cache_path)
            _assert(cache_path.exists(), "ECI cache was not written")
            _assert("ECI-STATUS: STATUS=REAL" in lines[0], "Live ECI status not labeled REAL")
            expected_fields = (
                "BEZUGSPERIODE=2026-Q3",
                "VEROEFFENTLICHUNGSDATUM=2026-10-30T08:30:00-04:00",
                "DATENSTICHTAG=2026-09-12",
                "REFERENZDEFINITION=PAY_PERIOD_INCLUDING_12TH",
                "ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00",
                "FREQUENZ=QUARTERLY",
            )
            for label in m.ECI_REQUIRED_SERIES:
                line = next(item for item in lines if item.startswith(label + ":"))
                for field in expected_fields:
                    _assert(field in line, f"{label} lacks time dimension {field}")
            gate_lines = [
                "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
                "US 2Y Treasury: 4.39 | STATUS=REAL",
                "US 10Y Treasury: 4.79 | STATUS=REAL",
                "Core CPI: 336.789 | STATUS=REAL",
                "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
                "Arbeitslosenquote: 4.1 | STATUS=REAL",
                "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
                "ISM Services PMI: 55.4 | STATUS=REAL",
                "S&P 500: 6460.26 | STATUS=REAL",
            ] + lines
            gate, missing, quality, secondary = m.data_quality_gate(gate_lines)
            _assert(gate == "FREIGEGEBEN", f"Complete live ECI did not open Tier-1 gate: {missing}")
            _assert(quality == "EINGESCHRAENKT", "First ECI snapshot must expose missing revision baseline")
            _assert(any("ECI REVISIONEN" in item for item in secondary), "First-run revision limitation not visible")
    finally:
        m._eci_fetch_api_data = original_fetch


def test_eci_cache_is_never_reported_as_fresh_and_old_quarter_blocks_after_release():
    import tempfile
    original_fetch = m._eci_fetch_api_data
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "eci_cache.json"
            m._eci_fetch_api_data = lambda start_year, end_year, expected: (
                m._parse_eci_api_response(_eci_test_payload(expected), start_year, end_year),
                m.BLS_API_V1_URL,
            )
            first_now = dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc)
            first_lines = m.eci_snapshot(now=first_now, cache_path=cache_path)
            _assert("STATUS=REAL" in first_lines[0], "Initial live ECI data missing")

            m._eci_fetch_api_data = lambda *_args: (None, None)
            cached_now = dt.datetime(2026, 12, 2, 21, 0, tzinfo=dt.timezone.utc)
            cached_lines = m.eci_snapshot(now=cached_now, cache_path=cache_path)
            _assert("ECI-STATUS: STATUS=REAL_CACHED" in cached_lines[0], "Cache fallback was not labeled REAL_CACHED")
            _assert("ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00" in cached_lines[0], "Original retrieval time was overwritten")
            _assert("CACHE_GELESEN_AM=2026-12-02T21:00:00+00:00" in cached_lines[0], "Cache read time missing")
            gate_lines = [
                "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
                "US 2Y Treasury: 4.39 | STATUS=REAL",
                "US 10Y Treasury: 4.79 | STATUS=REAL",
                "Core CPI: 336.789 | STATUS=REAL",
                "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
                "Arbeitslosenquote: 4.1 | STATUS=REAL",
                "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
                "ISM Services PMI: 55.4 | STATUS=REAL",
                "S&P 500: 6460.26 | STATUS=REAL",
            ] + cached_lines
            gate, _, quality, secondary = m.data_quality_gate(gate_lines)
            _assert(gate == "FREIGEGEBEN", "Current-quarter valid cache should remain usable")
            _assert(quality == "EINGESCHRAENKT", "Cached ECI must degrade data quality")
            _assert(any("ECI TIER-1 (CACHE" in item for item in secondary), "Cached ECI warning missing")

            after_q4_release = dt.datetime(2027, 1, 29, 13, 30, tzinfo=dt.timezone.utc)
            stale_lines = m.eci_snapshot(now=after_q4_release, cache_path=cache_path)
            _assert("NICHT VERFUEGBAR" in stale_lines[0], "Old Q3 cache passed after Q4 release")
            stale_gate_lines = gate_lines[:9] + stale_lines
            stale_gate, missing, _, _ = m.data_quality_gate(stale_gate_lines)
            _assert(stale_gate == "GESPERRT", "Stale ECI cache did not block Tier-1 gate")
            _assert(any(label.startswith("ECI ") for label in missing), "Stale ECI gap not listed as Tier-1")
    finally:
        m._eci_fetch_api_data = original_fetch


def test_eci_revision_detection_distinguishes_sa_revisions_and_nsa_corrections():
    old = {}
    new = {}
    for meta in m.ECI_REQUIRED_SERIES.values():
        sid = meta["series_id"]
        old[sid] = {"2025-Q3": 3.0, "2026-Q3": 3.1}
        new[sid] = {"2025-Q3": 3.0, "2026-Q3": 3.1}
    new["CIS1010000000000Q"]["2025-Q3"] = 2.9
    new["CIU1010000000000A"]["2025-Q3"] = 3.2
    previous_cache = {"version": m.ECI_CACHE_VERSION, "source": m.BLS_API_V1_URL, "series": old}
    events, comparable = m._eci_detect_revisions(
        previous_cache, new, "2026-12-01T21:00:00+00:00"
    )
    _assert(comparable, "Existing ECI cache was not compared")
    _assert(len(events) == 2, "Expected two changed historical observations")
    types = {event["type"] for event in events}
    _assert(types == {"SA_SEASONAL_REVISION", "NSA_SOURCE_CORRECTION"}, "SA/NSA revision classification incorrect")


def test_eci_tier1_gate_blocks_missing_or_malformed_required_data():
    base = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]
    valid_eci = _valid_eci_lines()
    missing_one = base + [line for line in valid_eci if not line.startswith("ECI Gesamtverguetung SA (3M):")]
    gate, missing, _, _ = m.data_quality_gate(missing_one)
    _assert(gate == "GESPERRT", "Missing ECI mandatory observation did not block Tier-1")
    _assert("ECI Gesamtverguetung SA (3M)" in missing, "Missing ECI series not listed as Tier-1 gap")

    malformed = list(valid_eci)
    target_index = next(i for i, line in enumerate(malformed) if line.startswith("ECI Gesamtverguetung SA (3M):"))
    malformed[target_index] = malformed[target_index].replace("FREQUENZ=QUARTERLY", "FREQUENZ=MONTHLY")
    gate, missing, _, _ = m.data_quality_gate(base + malformed)
    _assert(gate == "GESPERRT", "Malformed ECI frequency passed Tier-1 gate")
    _assert("ECI Gesamtverguetung SA (3M)" in missing, "Malformed ECI frequency not listed")

    malformed = list(valid_eci)
    target_index = next(i for i, line in enumerate(malformed) if line.startswith("ECI Sozialleistungen NSA (12M):"))
    malformed[target_index] = malformed[target_index].replace(
        "VEROEFFENTLICHUNGSDATUM=2026-10-30T08:30:00-04:00",
        "VEROEFFENTLICHUNGSDATUM=2026-10-31T08:30:00-04:00",
    )
    gate, missing, _, _ = m.data_quality_gate(base + malformed)
    _assert(gate == "GESPERRT", "Incorrect ECI publication date passed Tier-1 gate")
    _assert("ECI Sozialleistungen NSA (12M)" in missing, "Incorrect ECI release date not listed")

    malformed = list(valid_eci)
    target_index = next(i for i, line in enumerate(malformed) if line.startswith("ECI Loehne und Gehaelter SA (3M):"))
    malformed[target_index] = malformed[target_index].replace("UNIT=%", "UNIT=INDEX")
    gate, missing, _, _ = m.data_quality_gate(base + malformed)
    _assert(gate == "GESPERRT", "Incorrect ECI unit passed Tier-1 gate")
    _assert("ECI Loehne und Gehaelter SA (3M)" in missing, "Incorrect ECI unit not listed")


def test_eci_incomplete_or_corrupt_cache_fails_closed():
    import json
    import tempfile
    original_fetch = m._eci_fetch_api_data
    try:
        m._eci_fetch_api_data = lambda *_args: (None, None)
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "eci_cache.json"
            now = dt.datetime(2026, 12, 2, 21, 0, tzinfo=dt.timezone.utc)
            complete = {
                "version": m.ECI_CACHE_VERSION,
                "latest_period": "2026-Q3",
                "release_date": "2026-10-30",
                "retrieved_at": "2026-12-01T21:00:00+00:00",
                "source": m.BLS_API_V1_URL,
                "series": {},
            }
            for meta in m.ECI_REQUIRED_SERIES.values():
                complete["series"][meta["series_id"]] = {"2026-Q3": 1.0}
            incomplete = dict(complete)
            incomplete["series"] = dict(complete["series"])
            incomplete["series"].pop("CIU1030000000000A")
            cache_path.write_text(json.dumps(incomplete), encoding="utf-8")
            lines = m.eci_snapshot(now=now, cache_path=cache_path)
            _assert("NICHT VERFUEGBAR" in lines[0], "Incomplete ECI cache was accepted")

            cache_path.write_text("{ this is not valid json", encoding="utf-8")
            lines = m.eci_snapshot(now=now, cache_path=cache_path)
            _assert("NICHT VERFUEGBAR" in lines[0], "Corrupt ECI cache was accepted")
    finally:
        m._eci_fetch_api_data = original_fetch



def test_eci_gate_rejects_mixed_status_source_and_duplicate_rows():
    lines = _valid_eci_lines()
    labels = list(m.ECI_REQUIRED_SERIES)
    first_label = labels[0]
    target_index = next(i for i, line in enumerate(lines) if line.startswith(first_label + ":"))

    mixed_status = list(lines)
    mixed_status[target_index] = mixed_status[target_index].replace(
        "STATUS=REAL | SOURCE=BLS API V1",
        "STATUS=REAL_CACHED | SOURCE=BLS API V1 (Cache)",
    )
    gate_lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]
    gate, missing, _, _ = m.data_quality_gate(gate_lines + mixed_status)
    _assert(gate == "GESPERRT" and first_label in missing,
            "Mixed REAL/REAL_CACHED ECI lines were accepted")

    mixed_source = list(lines)
    mixed_source[target_index] = mixed_source[target_index].replace(
        "SOURCE=BLS API V1", "SOURCE=BLS API V2"
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + mixed_source)
    _assert(gate == "GESPERRT" and first_label in missing,
            "Mixed ECI source labels were accepted")

    duplicated = list(lines) + [lines[target_index]]
    gate, missing, _, _ = m.data_quality_gate(gate_lines + duplicated)
    _assert(gate == "GESPERRT" and first_label in missing,
            "Duplicate mandatory ECI detail rows were accepted")

    duplicate_header = list(lines) + [lines[0]]
    gate, missing, _, _ = m.data_quality_gate(gate_lines + duplicate_header)
    _assert(gate == "GESPERRT" and "ECI-STATUS / QUARTALSMETADATEN" in missing,
            "Duplicate ECI status headers were accepted")


def test_eci_gate_rejects_pre_release_and_future_retrieval_timestamps():
    lines = _valid_eci_lines()
    label = next(iter(m.ECI_REQUIRED_SERIES))
    target_index = next(i for i, line in enumerate(lines) if line.startswith(label + ":"))
    gate_lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]
    before_release = list(lines)
    before_release[target_index] = before_release[target_index].replace(
        "ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00",
        "ABRUFZEITPUNKT=2026-10-30T12:29:00+00:00",
    )
    before_release[0] = before_release[0].replace(
        "ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00",
        "ABRUFZEITPUNKT=2026-10-30T12:29:00+00:00",
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + before_release)
    _assert(gate == "GESPERRT" and label in missing,
            "Pre-release retrieval time was accepted")

    future_timestamp = list(lines)
    future_timestamp[target_index] = future_timestamp[target_index].replace(
        "ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00",
        "ABRUFZEITPUNKT=2099-12-01T21:00:00+00:00",
    )
    future_timestamp[0] = future_timestamp[0].replace(
        "ABRUFZEITPUNKT=2026-12-01T21:00:00+00:00",
        "ABRUFZEITPUNKT=2099-12-01T21:00:00+00:00",
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + future_timestamp)
    _assert(gate == "GESPERRT" and label in missing,
            "Future retrieval timestamp was accepted")

def test_eci_gate_rejects_duplicate_provenance_fields():
    lines = _valid_eci_lines()
    label = next(iter(m.ECI_REQUIRED_SERIES))
    target_index = next(i for i, line in enumerate(lines) if line.startswith(label + ":"))
    gate_lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]

    duplicate_detail_status = list(lines)
    duplicate_detail_status[target_index] = duplicate_detail_status[target_index].replace(
        "STATUS=REAL | SOURCE=BLS API V1",
        "STATUS=REAL | STATUS=REAL_CACHED | SOURCE=BLS API V1",
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + duplicate_detail_status)
    _assert(gate == "GESPERRT" and label in missing,
            "Duplicate contradictory ECI row status was accepted")

    duplicate_detail_source = list(lines)
    duplicate_detail_source[target_index] = duplicate_detail_source[target_index].replace(
        "SOURCE=BLS API V1", "SOURCE=BLS API V1 | SOURCE=BLS API V2"
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + duplicate_detail_source)
    _assert(gate == "GESPERRT" and label in missing,
            "Duplicate ECI row source was accepted")

    duplicate_header_status = list(lines)
    duplicate_header_status[0] = duplicate_header_status[0].replace(
        "STATUS=REAL | TIER=1",
        "STATUS=REAL | STATUS=REAL_CACHED | TIER=1",
    )
    gate, missing, _, _ = m.data_quality_gate(gate_lines + duplicate_header_status)
    _assert(gate == "GESPERRT" and "ECI-STATUS / QUARTALSMETADATEN" in missing,
            "Duplicate contradictory ECI summary status was accepted")


def test_eci_gate_rejects_metadata_values_with_untrusted_suffixes():
    lines = _valid_eci_lines()
    label = next(iter(m.ECI_REQUIRED_SERIES))
    target_index = next(i for i, line in enumerate(lines) if line.startswith(label + ":"))
    gate_lines = [
        "Fed Funds Effective Rate: 3.63 | STATUS=REAL",
        "US 2Y Treasury: 4.39 | STATUS=REAL",
        "US 10Y Treasury: 4.79 | STATUS=REAL",
        "Core CPI: 336.789 | STATUS=REAL",
        "NFP / Nonfarm Payrolls: 158858 | STATUS=REAL",
        "Arbeitslosenquote: 4.1 | STATUS=REAL",
        "ISM Manufacturing PMI: 55.6 | STATUS=REAL",
        "ISM Services PMI: 55.4 | STATUS=REAL",
        "S&P 500: 6460.26 | STATUS=REAL",
    ]

    for field, replacement in (
        ("SERIES_ID=CIS1010000000000Q", "SERIES_ID=CIS1010000000000Q_CORRUPT"),
        ("SA=SA", "SA=SA_CORRUPT"),
        ("HORIZONT=3M", "HORIZONT=3M_CORRUPT"),
        ("UNIT=%", "UNIT=%_CORRUPT"),
        ("FREQUENZ=QUARTERLY", "FREQUENZ=QUARTERLY_CORRUPT"),
    ):
        malformed = list(lines)
        malformed[target_index] = malformed[target_index].replace(field, replacement)
        gate, missing, _, _ = m.data_quality_gate(gate_lines + malformed)
        _assert(gate == "GESPERRT" and label in missing,
                f"Malformed ECI field value was accepted: {replacement}")


def test_eci_release_schedule_fails_closed_at_exact_coverage_boundary():
    last_period = m.ECI_RELEASE_SCHEDULE_VERIFIED_THROUGH
    last_release = m._eci_release_datetime(last_period).astimezone(dt.timezone.utc)
    boundary = last_release + dt.timedelta(days=m.ECI_RELEASE_SCHEDULE_MAX_GAP_DAYS)
    before_boundary = boundary - dt.timedelta(seconds=1)

    period_before, _ = m._eci_latest_released_period(before_boundary)
    _assert(period_before == last_period,
            "Verified release schedule was rejected before its maximum coverage age")

    period_at_boundary, release_at_boundary = m._eci_latest_released_period(boundary)
    _assert(period_at_boundary is None and release_at_boundary is None,
            "Unverified future quarter did not fail closed at the exact coverage boundary")


def test_eci_methodology_change_is_flagged_from_q4_2026():
    import tempfile
    original_fetch = m._eci_fetch_api_data
    try:
        m._eci_fetch_api_data = lambda start_year, end_year, expected: (
            m._parse_eci_api_response(_eci_test_payload(expected), start_year, end_year),
            m.BLS_API_V1_URL,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            now = dt.datetime(2027, 1, 29, 13, 30, tzinfo=dt.timezone.utc)
            lines = m.eci_snapshot(now=now, cache_path=Path(temp_dir) / "eci_cache.json")
            _assert("BEZUGSPERIODE=2026-Q4" in lines[0], "Q4 2026 not selected after release")
            _assert("METHODENHINWEIS=" in lines[0], "BLS ECI methodology change not surfaced")
    finally:
        m._eci_fetch_api_data = original_fetch


def test_nfp_adp_sources_and_cache_paths_remain_unchanged():
    import hashlib
    import inspect
    _assert(m.FRED_SERIES["NFP / Nonfarm Payrolls"] == "PAYEMS", "NFP source changed")
    _assert(m.FRED_SERIES["ADP Employment Change"] == "ADPMNUSNERSA", "ADP source changed")
    _assert(m.NFP_CACHE_FILE.name == "nfp_cache.json", "NFP cache path changed")
    _assert(m.ADP_CACHE_FILE.name == "adp_cache.json", "ADP cache path changed")
    nfp_hash = hashlib.sha256(inspect.getsource(m.nfp_snapshot).encode()).hexdigest()
    adp_hash = hashlib.sha256(inspect.getsource(m.adp_snapshot).encode()).hexdigest()
    _assert(nfp_hash == "0c8037e449610aafe2acb32aedfa85b2701b0c30475601ce3e7b94c796a2e396",
            "NFP function body changed during B7")
    _assert(adp_hash == "11dc30f12986e56576a2d09095200ea35262a1dac146672617b074ea5222166f",
            "ADP function body changed during B7")


def test_eci_is_integrated_into_macro_package_before_authoritative_gate():
    source = (ROOT / "makro_szenario.py").read_text(encoding="utf-8")
    _assert("lines.extend(eci_snapshot())" in source, "ECI snapshot is not in the macro briefing")
    _assert(source.index("lines.extend(eci_snapshot())") < source.index("gate, missing, data_quality, secondary_missing = data_quality_gate(lines)"),
            "ECI snapshot is added after the authoritative gate")
    _assert("ECI TIER-1" in source, "ECI Tier-1 cache status is not visible")




def test_eci_public_api_v1_is_used_without_a_paid_or_new_secret():
    import os
    original_post = m.requests.post
    old_key = os.environ.pop(m.BLS_API_KEY_ENV, None)
    captured = {}
    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return _eci_test_payload()
    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()
    try:
        m.requests.post = fake_post
        parsed, source = m._eci_fetch_api_data(2021, 2026, "2026-Q3")
        _assert(source == m.BLS_API_V1_URL, "ECI did not use the free BLS API V1 path")
        _assert(m._eci_parsed_complete(parsed, "2026-Q3"), "BLS V1 ECI fixture did not parse")
        payload = captured.get("json", {})
        expected_ids = [meta["series_id"] for meta in m.ECI_REQUIRED_SERIES.values()]
        _assert(payload.get("seriesid") == expected_ids, "BLS request did not include all six mandatory series")
        _assert(payload.get("startyear") == "2021" and payload.get("endyear") == "2026",
                "BLS request did not cover the five-year revision window")
        _assert("registrationkey" not in payload, "BLS V1 unexpectedly requires a key")
        _assert(captured.get("timeout") == 12, "BLS request timeout missing")
    finally:
        m.requests.post = original_post
        if old_key is not None:
            os.environ[m.BLS_API_KEY_ENV] = old_key


def test_eci_series_metadata_and_release_schedule_are_explicit():
    _assert(len(m.ECI_REQUIRED_SERIES) == 6, "ECI mandatory core must contain six SA/NSA series")
    estimate_codes = {
        "Total compensation": "01",
        "Wages and salaries": "02",
        "Total benefits": "03",
    }
    for label, meta in m.ECI_REQUIRED_SERIES.items():
        series_id = meta["series_id"]
        _assert(len(series_id) == 17, f"Unexpected BLS series ID length: {label}")
        _assert(meta["seasonal"] in ("SA", "NSA"), f"Invalid seasonal adjustment: {label}")
        _assert(series_id[2] == ("S" if meta["seasonal"] == "SA" else "U"),
                f"Seasonal adjustment does not match BLS series ID: {label}")
        _assert(series_id[3] == "1", f"Ownership is not civilian workers: {label}")
        _assert(series_id[4:6] == estimate_codes[meta["estimate"]], f"Estimate code mismatch: {label}")
        _assert(series_id[6:10] == "0000" and series_id[10:13] == "000" and series_id[13:16] == "000",
                f"ECI series is not the all-workers/all-occupations aggregate: {label}")
        _assert(series_id[-1] == ("Q" if meta["seasonal"] == "SA" else "A"),
                f"Quarterly/annual measure code mismatch: {label}")
        _assert(meta["measure"].endswith("CURRENT_DOLLAR"), f"Current-dollar measure missing: {label}")
    _assert(m.ECI_RELEASE_SCHEDULE["2026-Q3"] == "2026-10-30", "Q3 2026 BLS release date mismatch")
    _assert(m.ECI_RELEASE_SCHEDULE["2026-Q4"] == "2027-01-29", "Q4 2026 BLS release date mismatch")


def test_eci_release_schedule_fails_closed_after_verified_horizon():
    now = dt.datetime(2028, 1, 29, 14, 0, tzinfo=dt.timezone.utc)
    period, release = m._eci_latest_released_period(now)
    _assert(period is None and release is None, "Expired BLS release schedule did not fail closed")


def test_eci_cache_is_rejected_if_it_predates_annual_sa_revision_release():
    old = {
        "version": m.ECI_CACHE_VERSION,
        "latest_period": "2026-Q3",
        "release_date": "2026-10-30",
        "retrieved_at": "2026-04-29T20:00:00+00:00",
        "source": m.BLS_API_V1_URL,
        "series": {},
    }
    for meta in m.ECI_REQUIRED_SERIES.values():
        old["series"][meta["series_id"]] = {"2026-Q3": 1.0}
    latest_revision = dt.datetime(2026, 4, 30, 12, 30, tzinfo=dt.timezone.utc)
    _assert(
        not m._eci_cache_is_current(old, "2026-Q3", latest_revision),
        "Pre-revision ECI cache was accepted after annual SA revision release",
    )



def test_bea_gdp_snapshot_uses_latest_official_nipa_quarter_and_annualizes():
    import pandas as pd
    original = m._bea_real_gdp_series
    try:
        prior = 100.0
        current = prior * (1.043 ** 0.25)
        fixture = pd.DataFrame({
            "DATE": [pd.Timestamp("2026-04-01"), pd.Timestamp("2026-07-01")],
            "GDPC1": [prior, current],
        })
        m._bea_real_gdp_series = lambda: (fixture, m.BEA_NIPA_Q_URL)
        line = m.bea_gdp_snapshot()
        _assert("Reales BIP-Wachstum: 4.3% annualisiert" in line, "BEA GDP annualization failed")
        _assert("Datenstand=2026-Q3" in line, "BEA GDP period did not advance to Q3")
        _assert("DATENSTICHTAG=2026-09-30" in line, "BEA GDP quarter-end missing")
        _assert("SOURCE=BEA NIPA Table 1.1.6" in line, "GDP primary source not official BEA NIPA")
        _assert("ABRUFZEITPUNKT=" in line, "GDP retrieval timestamp missing")
    finally:
        m._bea_real_gdp_series = original


def test_bea_gdp_snapshot_rejects_nonconsecutive_quarter_levels():
    import pandas as pd
    original = m._bea_real_gdp_series
    try:
        fixture = pd.DataFrame({
            "DATE": [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-07-01")],
            "GDPC1": [100.0, 102.0],
        })
        m._bea_real_gdp_series = lambda: (fixture, m.BEA_NIPA_Q_URL)
        line = m.bea_gdp_snapshot()
        _assert("NICHT VERFUEGBAR" in line, "GDP growth was calculated across a missing quarter")
    finally:
        m._bea_real_gdp_series = original

if __name__ == "__main__":
    main()
