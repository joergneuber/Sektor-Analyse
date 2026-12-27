import json
from pathlib import Path

from trading_radar_market_first import report_has_explicit_empty_candidate_groups
from Trading_Radar_Alleinauswertung import _trading_radar_kandidatenquellen_absichern


def report(groups):
    return "# 5. Technische Kandidaten\n\n" + groups + "\n\n# 6. Fazit\nWeiterer Inhalt.\n"


def test_all_four_explicitly_empty_groups_are_accepted():
    text = report("\n".join([
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten",
        "AUF TRIGGER WARTEN: Keine Kandidaten",
        "EREIGNIS ABWARTEN: Keine Kandidaten",
        "NICHT HANDELBAR: Keine Kandidaten",
    ]))
    assert report_has_explicit_empty_candidate_groups(text)


def test_missing_group_is_rejected():
    text = report("\n".join([
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten",
        "AUF TRIGGER WARTEN: Keine Kandidaten",
        "EREIGNIS ABWARTEN: Keine Kandidaten",
    ]))
    assert not report_has_explicit_empty_candidate_groups(text)


def test_candidate_record_in_zero_candidate_report_is_rejected():
    text = report("\n".join([
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten",
        "AUF TRIGGER WARTEN: Keine Kandidaten",
        "EREIGNIS ABWARTEN: Keine Kandidaten",
        "NICHT HANDELBAR: Keine Kandidaten",
        "Asset/Ticker: ABC",
    ]))
    assert not report_has_explicit_empty_candidate_groups(text)


def test_duplicate_group_is_rejected():
    text = report("\n".join([
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten",
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten",
        "AUF TRIGGER WARTEN: Keine Kandidaten",
        "EREIGNIS ABWARTEN: Keine Kandidaten",
        "NICHT HANDELBAR: Keine Kandidaten",
    ]))
    assert not report_has_explicit_empty_candidate_groups(text)


def test_plain_language_statement_without_four_groups_is_not_enough():
    assert not report_has_explicit_empty_candidate_groups(
        report("Keine belastbaren technischen Kandidaten vorhanden.")
    )



def test_market_first_context_files_are_not_candidate_scanner_sources(tmp_path):
    inputs = {}
    for filename in (
        "Setups(2026-12-27).csv",
        "Trendwende_Setups(2026-12-27).csv",
        "Edelmetalle_Setups(2026-12-27).csv",
    ):
        path = tmp_path / filename
        path.write_text("Ticker,Name,Status\n", encoding="utf-8")
        inputs[filename] = str(path)

    context_files = {
        "Trading_Radar_Market_First_Datenpaket.json": json.dumps({
            "as_of_date": "2026-12-24",
            "market_snapshot": {"SP500": "DATA_QUALITY_CONFLICT"},
        }),
        "Trading_Radar_Market_First_Gemini_Evidenz.txt": "Marktevidenz ohne Kandidatenliste.",
        "Trading_Radar(2026-12-17).txt": "Historischer Bericht.",
    }
    for filename, content in context_files.items():
        path = tmp_path / filename
        path.write_text(content, encoding="utf-8")
        inputs[filename] = str(path)

    legacy_report = """1. Trading-Radar

2. Thesen-Update

3. Ereignisradar

4. Assetklassenvergleich

5. Technische Kandidaten

6. Portfolio & Risiko

7. MSCI-Vergleich

8. Daten-/Prüfanhang
"""
    repaired = _trading_radar_kandidatenquellen_absichern(legacy_report, inputs)

    candidate_sources_line = next(
        line for line in repaired.splitlines() if line.startswith("Kandidatenquellen:")
    )
    assert "Kandidatenquellen-Prüfstatus: VOLLSTÄNDIG" in repaired
    assert "Trading_Radar_Market_First_Datenpaket.json" not in candidate_sources_line
    assert "Trading_Radar_Market_First_Gemini_Evidenz.txt" not in candidate_sources_line
    assert "Trading_Radar(2026-12-17).txt" not in candidate_sources_line
    assert repaired.count("Tabellenkopf vorhanden, aber 0 Kandidatenzeilen") == 3
