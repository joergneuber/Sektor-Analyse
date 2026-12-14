from __future__ import annotations

import csv
import json
from pathlib import Path

from trade_story_universum import build_trade_story_universe


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> str:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(headers)
        writer.writerows(rows)
    return str(path)


def test_b28_contract_preserves_four_dimensions_and_multiple_setups(tmp_path):
    stock = _write_csv(
        tmp_path / "Trade_Story_Aktienuniversum(2026-12-14).csv",
        ["Ticker", "Name", "Sektor", "Markt", "Waehrung", "Assetdaten_Status"],
        [["ABC", "Alpha", "Technologie", "US", "USD", "AUSGELESEN"]],
    )
    raw = _write_csv(
        tmp_path / "Trade_Story_Setup_Rohuniversum(2026-12-14).csv",
        ["Ticker", "Name", "Sektor", "Markt", "RS_vs_Benchmark%", "Status2"],
        [["ABC", "Alpha", "Technologie", "US", "12.34", "VALIDE"]],
    )
    setups = _write_csv(
        tmp_path / "Setups(2026-12-14).csv",
        ["Ticker", "Name", "Sektor", "Markt", "RS_vs_Benchmark%", "Setup_Typ",
         "Pattern", "Status2", "CRV1", "CRV2", "Einstieg", "Stop", "TP1", "TP2"],
        [["ABC", "Alpha", "Technologie", "US", "12.34", "Breakout",
          "Range-Ausbruch", "VALIDE", "1.75", "2.1", "100", "95", "110", "120"]],
    )
    history_path = tmp_path / "einzel_check_historie.jsonl"
    history = {
        "Datum": "2026-12-13",
        "Ticker": "ABC",
        "Name": "Alpha",
        "Status": "KAUFKANDIDAT A",
        "Sektor": "Technologie",
        "Sektor_ETF": "XLK",
        "Sektor_RS": 3.2,
        "Sektor_RS_verfuegbar": True,
        "Technik": {
            "Momentum": {
                "score": 4,
                "max_score": 4,
                "details": [{"name": "Stochastik", "erfuellt": True}],
                "sector_rs_info": {
                    "verfuegbar": True,
                    "aktie_5t": 5.2,
                    "sektor_5t": 2.0,
                    "outperformance": 3.2,
                    "text": "Aktie 5.2 vs Sektor 2.0",
                },
            },
            "Trendfolge": {
                "Setup_Typ": "Trendfolge-Pullback",
                "Status2": "VALIDE",
                "CRV1": 1.8,
                "Einstieg": 100,
                "Stop": 95,
                "TP1": 110,
            },
            "Trendwende": {
                "Setup_Typ": "Trendwende-Boden",
                "Status2": "ACHTUNG",
                "CRV1": 1.2,
            },
        },
    }
    history_path.write_text(json.dumps(history) + "\n", encoding="utf-8")

    hebel_state = tmp_path / "hebeltrader_einzel_check.json"
    hebel_state.write_text(json.dumps({
        "candidates": [{
            "ticker": "ABC",
            "name": "Alpha",
            "einzel_check": {
                "status": "KAUFKANDIDAT A",
                "momentum": "3/4",
                "gruende": ["Kriterium erfüllt 1", "Kriterium erfüllt 2", "Kriterium erfüllt 3"],
                "risiken": ["Ein Kriterium fehlt"],
                "technischer_zustand": ["TRENDFOLGE: technischer Hinweis aus dem Ticker-Block"],
            },
        }],
    }), encoding="utf-8")

    analysis_path = tmp_path / "Hebeltrader_Analyse_Daten(2026-12-14).json"
    analysis_path.write_text(json.dumps({
        "as_of": "2026-12-14",
        "candidates": [{
            "ticker": "ABC",
            "as_of": "2026-12-14",
            "core_score": 4,
            "criteria": [{"label": "Stochastik", "result": True}],
            "sector_relative_strength": {
                "series_id": "SECTOR_RS_HEBELTRADER",
                "value": 2.5,
                "stock_performance": 4.5,
                "sector_performance": 2.0,
                "sector": "Technologie",
                "period": "5T",
                "source": "analyse.py",
                "source_field": "Eigene_5T minus Performance.5T",
                "as_of": "2026-12-14",
                "available": True,
                "unavailable_reason": None,
            },
        }],
    }), encoding="utf-8")

    paths = {
        "Trade_Story_Aktienuniversum(...).csv": stock,
        "Trade_Story_Setup_Rohuniversum(...).csv": raw,
        "Setups(...).csv": setups,
        "Einzel-Check-Technikhistorie": str(history_path),
        "HEBELTRADER-Einzelcheck": str(hebel_state),
        "HEBELTRADER-Analyse-Daten": str(analysis_path),
    }
    universe = build_trade_story_universe(paths)
    candidate = next(row for row in universe["candidates"] if row["ticker"] == "ABC")

    assert universe["schema_version"] == 3
    assert candidate["stock_relative_strength"]["value"] == 12.34
    assert candidate["stock_relative_strength"]["benchmark"] is None
    assert {row["series_id"] for row in candidate["sector_relative_strengths"]} == {
        "SECTOR_RS_EINZELCHECK", "SECTOR_RS_HEBELTRADER", "SECTOR_RS_OFFENE_POSITION"
    }
    assert {row["definition_id"] for row in candidate["momentum"]["assessments"]} == {
        "EINZELCHECK_MOMENTUM_4_CORE",
        "HEBELTRADER_EINZELCHECK_MOMENTUM_4",
        "ANALYSE_HEBELTRADER_4_CORE",
    }
    setups_by_type = {row["setup_type"] for row in candidate["technical_confirmations"]}
    assert {"Breakout", "Trendfolge-Pullback", "Trendwende-Boden"} <= setups_by_type
    assert len(candidate["technical_confirmations"]) == 3
    assert candidate["technical_evidence"][0]["lines"] == [
        "TRENDFOLGE: technischer Hinweis aus dem Ticker-Block"
    ]
    assert candidate["top_sector"] is False or isinstance(candidate["top_sector"], bool)
    assert candidate["trade_story_status"] == "FINAL_VALIDE"


def test_b28_missing_data_is_explicit_and_never_promoted(tmp_path):
    stock = _write_csv(
        tmp_path / "Trade_Story_Aktienuniversum(2026-12-14).csv",
        ["Ticker", "Name", "Assetdaten_Status"],
        [["XYZ", "Xray", "AUSGELESEN"]],
    )
    universe = build_trade_story_universe({
        "Trade_Story_Aktienuniversum(...).csv": stock,
    })
    candidate = next(row for row in universe["candidates"] if row["ticker"] == "XYZ")

    assert candidate["stock_relative_strength"]["available"] is False
    assert candidate["stock_relative_strength"]["value"] is None
    assert len(candidate["sector_relative_strengths"]) == 3
    assert all(not row["available"] for row in candidate["sector_relative_strengths"])
    assert candidate["momentum"]["available"] is False
    assert candidate["technical_confirmations"] == []
    assert candidate["trade_story_status"] != "FINAL_VALIDE"



def test_b28_existing_hebeltrader_5of5_hit_is_handed_off_without_final_setup_status(tmp_path):
    analysis_path = tmp_path / "Hebeltrader_Analyse_Daten(2026-12-14).json"
    analysis_path.write_text(json.dumps({
        "candidates": [{
            "ticker": "HT5",
            "name": "Hebel Five",
            "market": "US",
            "as_of": "2026-12-14",
            "core_score": 4,
            "criteria": [{"label": "Kriterium 1", "result": True}],
            "existing_5of5_hit": True,
            "sector_relative_strength": {
                "series_id": "SECTOR_RS_HEBELTRADER",
                "value": 4.0,
                "stock_performance": 6.0,
                "sector_performance": 2.0,
                "sector": "Technologie",
                "market": "US",
                "period": "5T",
                "source": "analyse.py",
                "source_field": "Eigene_5T minus Performance.5T",
                "as_of": "2026-12-14",
                "available": True,
                "unavailable_reason": None,
            },
            "technical_values": {
                "Kurs": 100, "Einstieg": 101, "Stop": 95,
                "TP1": 110, "TP2": 120, "CRV1": 1.8, "CRV2": 2.5,
                "Risk_Perc": 5.9,
            },
        }],
    }), encoding="utf-8")

    universe = build_trade_story_universe({
        "HEBELTRADER-Analyse-Daten": str(analysis_path),
    })
    candidate = next(row for row in universe["candidates"] if row["ticker"] == "HT5")
    assert candidate["trade_story_status"] == "VORBEREITET"
    assert candidate["hebeltrader_5of5_hit"] is True
    assert candidate["technical_confirmations"][0]["setup_type"] is None
    assert candidate["technical_confirmations"][0]["status"] is None
    assert candidate["technical_confirmations"][0]["crv1"] == 1.8
    assert candidate["stock_relative_strength"]["available"] is False


def test_b28_gemini_handoff_contains_all_four_separate_sections(tmp_path, monkeypatch):
    import importlib.util
    import sys

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location(
        "b28_radar_handoff_test", root / "Trading_Radar_Alleinauswertung.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    universe_path = tmp_path / "Trade_Story_Universum(2026-12-14).json"
    universe_path.write_text(json.dumps({"candidates": [{
        "ticker": "ABC",
        "name": "Alpha",
        "trade_story_status": "FINAL_VALIDE",
        "stock_relative_strength": {"value": 12.34, "available": True},
        "sector_relative_strengths": [{"series_id": "SECTOR_RS_EINZELCHECK", "value": 23.45}],
        "momentum": {"assessments": [{"definition_id": "EINZELCHECK_MOMENTUM_4_CORE", "score": 4, "max_score": 4}]},
        "technical_confirmations": [{"setup_id": "stable-setup", "setup_type": "Breakout", "crv1": 1.75}],
    }]}), encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    output = module._erstelle_gemini_final_autoritative_fakten(
        {"Trade_Story_Universum(...).json": str(universe_path)},
        "", "", "", "OK", "test",
    )
    handoff = Path(output).read_text(encoding="utf-8")
    assert all(label in handoff for label in (
        "B28_AKTIEN-RS", "B28_SEKTOR-RS", "B28_MOMENTUM", "B28_TECHNIK"
    ))
    assert "SECTOR_RS_EINZELCHECK" in handoff
    assert "stable-setup" in handoff



def test_b28_open_position_sector_rs_is_a_separate_preserved_measurement(tmp_path):
    stock = _write_csv(
        tmp_path / "Trade_Story_Aktienuniversum(2026-12-14).csv",
        ["Ticker", "Name", "Assetdaten_Status"],
        [["OP1", "Open Position", "AUSGELESEN"]],
    )
    open_positions = _write_csv(
        tmp_path / "Offene Positionen+Check.csv",
        ["Ticker", "Sektor", "Relative_Staerke_Sektor"],
        [["OP1", "Technologie", "Stark positiv (+3,4 %-Pkt.; Aktie +5,2% vs. Technologie +1,8%)"]],
    )
    universe = build_trade_story_universe({
        "Trade_Story_Aktienuniversum(...).csv": stock,
        "Offene Positionen+Check.csv": open_positions,
    })
    candidate = next(row for row in universe["candidates"] if row["ticker"] == "OP1")
    sector_row = next(
        row for row in candidate["sector_relative_strengths"]
        if row["series_id"] == "SECTOR_RS_OFFENE_POSITION"
    )
    assert sector_row["available"] is True
    assert sector_row["value"] == 3.4
    assert sector_row["stock_performance"] == 5.2
    assert sector_row["sector_performance"] == 1.8
    assert sector_row["raw_value"].startswith("Stark positiv")
    assert sector_row["sector_etf"] is None


def test_b28_open_position_sector_rs_unparseable_text_is_not_marked_available(tmp_path):
    stock = _write_csv(
        tmp_path / "Trade_Story_Aktienuniversum(2026-12-14).csv",
        ["Ticker", "Name", "Assetdaten_Status"],
        [["OP2", "Open Position 2", "AUSGELESEN"]],
    )
    open_positions = _write_csv(
        tmp_path / "Offene Positionen+Check.csv",
        ["Ticker", "Sektor", "Relative_Staerke_Sektor"],
        [["OP2", "Technologie", "Messwertformat unbekannt"]],
    )
    universe = build_trade_story_universe({
        "Trade_Story_Aktienuniversum(...).csv": stock,
        "Offene Positionen+Check.csv": open_positions,
    })
    candidate = next(row for row in universe["candidates"] if row["ticker"] == "OP2")
    sector_row = next(
        row for row in candidate["sector_relative_strengths"]
        if row["series_id"] == "SECTOR_RS_OFFENE_POSITION"
    )
    assert sector_row["available"] is False
    assert sector_row["value"] is None
    assert sector_row["stock_performance"] is None
    assert sector_row["sector_performance"] is None
    assert "nicht vollständig numerisch geparst" in sector_row["unavailable_reason"]
