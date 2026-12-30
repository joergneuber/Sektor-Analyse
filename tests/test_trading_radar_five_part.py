import csv
import datetime as dt
import json
import zipfile
import pytest
from pathlib import Path

import trading_radar_five_part as five


def _write_csv(path: Path, headers, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    return path


def _legacy_report(nontradable_count=2):
    nontradable_rows = "\n".join(
        f"- Asset/Ticker: Test Asset T{i:03d} (T{i:03d}) | Setup-ID: SETUP-{i:03d} | "
        f"Quelle: aktuelle_Kandidatenquelle.csv | Quellzeile: {i + 1}\n"
        "  - Statusgruppe: NICHT HANDELBAR"
        for i in range(nontradable_count)
    )
    bodies = {
        1: "Marktregime: neutral\nMarktregime-Datenstichtag: 2026-12-17\nMAKROPHASE\nPhase: Erholung",
        2: "Thesenregister geprüft.\n```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-17T00:00:00Z\",\"theses\":[]}\n```",
        3: "Keine relevanten Ereignisse im geprüften Zeitraum.",
        4: "RS-Matrix: Sektor A stärker, Datenstand 2026-12-17.",
        5: "JETZT TECHNISCH PRÜFEN\nkeine Kandidaten\nAUF TRIGGER WARTEN\nkeine Kandidaten\nEREIGNIS ABWARTEN\nkeine Kandidaten\nNICHT HANDELBAR:\n" + nontradable_rows,
        6: "Portfolio-Auswirkung: Positionen werden nachgelagert bewertet.",
        7: "Benchmarkvergleich: NICHT VERFÜGBAR.",
        8: "OHLCV-Qualität: Datenstand 2026-12-17.",
    }
    return "Neuber Macro & Markets\nDatum: 17.12.2026\n\n" + "\n\n".join(
        f"{i}. {five.LEGACY_SECTION_NAMES[i-1]}\n{bodies[i]}" for i in range(1, 9)
    ) + "\n\n9. Risikohinweise\nMethodikbeleg.\n"


def _sources(tmp_path: Path, *, recent_closed=False):
    open_csv = _write_csv(
        tmp_path / "Offene Positionen+Check.csv",
        ["Ticker", "Name", "Einstiegsdatum", "Status", "Einstieg", "Stop", "Aktueller_Kurs"],
        [
            {"Ticker": "ABC.DE", "Name": "ABC AG", "Einstiegsdatum": "2026-01-02", "Status": "Offen", "Einstieg": "10", "Stop": "9", "Aktueller_Kurs": "10.5"},
            {"Ticker": "XYZ", "Name": "XYZ Inc", "Einstiegsdatum": "2026-02-02", "Status": "Offen", "Einstieg": "20", "Stop": "18", "Aktueller_Kurs": "21"},
        ],
    )
    first_exit_date = "2026-12-16" if recent_closed else "2026-11-19"
    closed_csv = _write_csv(
        tmp_path / "Geschlossene Positionen_Tab2.csv",
        ["Ticker", "Name", "Einstiegsdatum", "Ausstiegsdatum", "Status", "Einstieg", "Ausstiegskurs"],
        [
            {"Ticker": "ABC.DE", "Name": "ABC AG", "Einstiegsdatum": "2025-01-02", "Ausstiegsdatum": first_exit_date, "Status": "Verkauft", "Einstieg": "10", "Ausstiegskurs": "12"},
            {"Ticker": "XYZ", "Name": "XYZ Inc", "Einstiegsdatum": "2025-02-02", "Ausstiegsdatum": "2026-10-01", "Status": "Gestoppt", "Einstieg": "20", "Ausstiegskurs": "17"},
        ],
    )
    universe = tmp_path / "Trade_Story_Universum(2026-12-17).json"
    universe.write_text(json.dumps({"schema_version": 3, "candidates": [
        {"trade_story_status": "FINAL_VALIDE", "normal_setup_status": "VORFILTER_VALIDE", "hebeltrader_status": "KAUFKANDIDAT A"},
        {"trade_story_status": "VORBEREITET", "normal_setup_status": "VORFILTER_ACHTUNG", "hebeltrader_status": "KEIN KANDIDAT"},
        {"trade_story_status": "NICHT_FINAL_QUALIFIZIERT", "normal_setup_status": "NICHT_FINAL_QUALIFIZIERT", "hebeltrader_status": "KEIN KANDIDAT"},
    ]}), encoding="utf-8")
    raw_csv = _write_csv(
        tmp_path / "Trade_Story_Setup_Rohuniversum(2026-12-17).csv",
        ["Ticker", "Status"],
        [{"Ticker": "ABC.DE", "Status": "WATCHLIST"}, {"Ticker": "XYZ", "Status": "NICHT_FINAL"}],
    )
    secondary_xlsx = tmp_path / "Offene_Positionen.xlsx"
    import openpyxl
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Offene_Positionen"
    worksheet.append(["Ticker", "Name", "Einstiegsdatum", "Status", "Einstieg", "Stop", "Aktueller_Kurs"])
    worksheet.append(["ABC.DE", "ABC AG", dt.datetime(2026, 1, 2), "Offen", 10, 9, 11.0])
    worksheet.append(["XYZ", "XYZ Inc", dt.datetime(2026, 2, 2), "Offen", 20, 18, 21])
    workbook.save(secondary_xlsx)
    workbook.close()
    master_xlsx = tmp_path / "Offene Positionen+Check.xlsx"
    master_workbook = openpyxl.Workbook()
    open_sheet = master_workbook.active
    open_sheet.title = "Offene Positionen+Check"
    open_sheet.append(["Ticker", "Name", "Einstiegsdatum", "Status", "Einstieg", "Stop", "Aktueller_Kurs"])
    open_sheet.append(["ABC.DE", "ABC AG", dt.datetime(2026, 1, 2), "Offen", 10, 9, 10.5])
    open_sheet.append(["XYZ", "XYZ Inc", dt.datetime(2026, 2, 2), "Offen", 20, 18, 21])
    closed_sheet = master_workbook.create_sheet("Geschlossene Positionen")
    closed_sheet.append(["Ticker", "Name", "Einstiegsdatum", "Ausstiegsdatum", "Status", "Einstieg", "Ausstiegskurs"])
    closed_sheet.append(["ABC.DE", "ABC AG", dt.datetime(2025, 1, 2), dt.datetime.fromisoformat(first_exit_date), "Verkauft", 10, 12])
    closed_sheet.append(["XYZ", "XYZ Inc", dt.datetime(2025, 2, 2), dt.datetime(2026, 10, 1), "Gestoppt", 20, 17])
    master_workbook.save(master_xlsx)
    master_workbook.close()
    inputs = {
        "Offene Positionen+Check.csv": str(open_csv),
        "Offene Positionen+Check.xlsx": str(master_xlsx),
        "Offene_Positionen.xlsx": str(secondary_xlsx),
        "Trade_Story_Universum(...).json": str(universe),
        "Trade_Story_Setup_Rohuniversum(...).csv": str(raw_csv),
    }
    return inputs, closed_csv


def test_annex_manifest_hashes_counts_and_original_sources(tmp_path):
    inputs, closed_csv = _sources(tmp_path)
    result = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    assert result["manifest"]["completeness_status"] == "COMPLETE"
    assert result["manifest"]["record_counts"]["open_positions"] == 2
    assert result["manifest"]["record_counts"]["closed_positions_full_history"] == 2
    assert result["manifest"]["record_counts"]["closed_positions_main_report_10_trading_days"] == 0
    assert "historical_nontradable_present" not in result["manifest"]["record_counts"]
    assert "historical_nontradable_source" not in result["manifest"]
    assert five.validate_technical_annex(Path(result["path"]), result["sha256"]) == []
    with zipfile.ZipFile(result["path"]) as archive:
        original_json = next(n for n in archive.namelist() if n.startswith("original_sources/Trade_Story_Universum"))
        assert archive.read(original_json) == Path(inputs["Trade_Story_Universum(...).json"]).read_bytes()
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["candidate_status_counts"]["trade_story_status"]["FINAL_VALIDE"] == 1


def test_secondary_xlsx_is_plausibility_only_and_differences_are_recorded(tmp_path, monkeypatch):
    inputs, closed_csv = _sources(tmp_path)
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    comparison = annex["manifest"]["secondary_open_positions_comparison"]
    assert comparison["status"] == "IDENTITIES_MATCH"
    assert len(comparison["field_differences"]) == 1
    assert comparison["field_differences"][0]["field"] == "Aktueller_Kurs"
    with zipfile.ZipFile(annex["path"]) as archive:
        positions = json.loads(archive.read("positions/positions.json"))
    assert positions["open_positions"][0]["Aktueller_Kurs"] == "10.5"


def test_event_normalizer_only_touches_marked_subblock():
    from trading_radar_market_first import normalize_event_section
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Marktregime: risk-on; diese Marktzeile bleibt unverändert.\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "Keine relevanten Ereignisse im geprüften Zeitraum.\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
        "2. Relative Stärke und Kapitalrotation\nRS-Matrix: bleibt erhalten."
    )
    normalized, findings = normalize_event_section(report, today="2026-12-17")
    assert findings == []
    assert "Marktregime: risk-on; diese Marktzeile bleibt unverändert." in normalized
    assert "* Keine relevanten Ereignisse im geprüften Zeitraum." in normalized
    assert "RS-Matrix: bleibt erhalten." in normalized


def test_five_part_render_keeps_only_five_main_sections_and_position_subset(tmp_path):
    inputs, closed_csv = _sources(tmp_path)
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    rendered, errors = five.render_five_part_report(
        _legacy_report(), annex=annex, input_files=inputs, report_date=dt.date(2026, 12, 17),
    )
    assert five.validate_five_part_structure(rendered) == []
    assert not errors
    assert len(list(five.FIVE_HEADER_RE.finditer(rendered))) == 5
    assert "ABC AG" in rendered and "XYZ Inc" in rendered
    assert "[[TRADING_RADAR_EVENTS_BEGIN]]" in rendered
    assert "Geschlossene Positionen – letzte 10 tatsächliche Handelstage" in rendered
    assert "Datei: " + Path(annex["path"]).name in rendered
    assert "168 NICHT-HANDELBAR-Datensätze" not in rendered
    assert five.validate_five_part_contract(rendered, annex=annex) == []
    from trading_radar_report_gate import validate_five_part_report
    assert validate_five_part_report(rendered, annex=annex) == []
    tampered = rendered.replace(
        "OFFEN #1 | Ticker=ABC.DE",
        "OFFEN #1 | Ticker=WRONG",
        1,
    )
    findings = five.validate_five_part_contract(tampered, annex=annex)
    assert any("offene Positionszeilen weichen" in item for item in findings)


def test_nontradable_candidate_count_is_not_a_historical_annex_completeness_gate(tmp_path):
    inputs, closed_csv = _sources(tmp_path)
    report = _legacy_report(nontradable_count=2)
    annex = five.build_technical_annex(
        report_text=report, input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    assert annex["manifest"]["completeness_status"] == "COMPLETE"
    assert "historical_nontradable_source" not in annex["manifest"]
    assert "historical_nontradable_expected" not in annex["manifest"]["record_counts"]
    assert five.validate_technical_annex(Path(annex["path"]), annex["sha256"]) == []
    with zipfile.ZipFile(annex["path"]) as archive:
        assert not any("nontradable_candidates_from_current_report_section_5" in name
                       for name in archive.namelist())


def test_closed_selection_is_strict_subset_of_full_history(tmp_path):
    inputs, closed_csv = _sources(tmp_path, recent_closed=True)
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    with zipfile.ZipFile(annex["path"]) as archive:
        positions = json.loads(archive.read("positions/positions.json"))
    assert positions["main_report_closed_positions_last_10_trading_days"] == positions["closed_positions"][:1]


def test_drive_upload_helper_requires_matching_annex_hash_and_complete_manifest(tmp_path, monkeypatch):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        import upload_to_drive
    inputs, closed_csv = _sources(tmp_path)
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    report_path = tmp_path / "Trading_Radar(2026-12-17).txt"
    report_path.write_text(
        "TECHNISCHE ANLAGE\nDatei: " + Path(annex["path"]).name +
        "\nSHA-256: " + annex["sha256"] + "\n", encoding="utf-8",
    )
    assert upload_to_drive.validierter_trading_radar_annex(report_path) == annex["path"]
    report_path.write_text(
        "TECHNISCHE ANLAGE\nDatei: " + Path(annex["path"]).name +
        "\nSHA-256: " + ("0" * 64) + "\n", encoding="utf-8",
    )
    assert upload_to_drive.validierter_trading_radar_annex(report_path) is None



def test_public_report_gate_accepts_exact_five_part_structure():
    from trading_radar_report_gate import validate_five_part_report
    body = "\n\n".join(
        f"{index}. {name}\n" + (
            (
                "Portfolio-Auswirkung: Positionen werden nachgelagert bewertet.\n"
                "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
                "Datensätze: 0\n"
                "Geschlossene Positionen – letzte 10 tatsächliche Handelstage\n"
                "Datensätze: 0\nTECHNISCHE ANLAGE\nDatei: annex.zip\nSHA-256: " + "a" * 64
            ) if index == 5 else f"Beleggebundener Inhalt für Abschnitt {index}."
        )
        for index, name in enumerate(five.FIVE_SECTION_NAMES, start=1)
    )
    report = body.replace(
        "Beleggebundener Inhalt für Abschnitt 1.",
        "Beleggebundener Inhalt für Abschnitt 1.\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\nKeine relevanten Ereignisse.\n"
        "[[TRADING_RADAR_EVENTS_END]]",
    ).replace(
        "Beleggebundener Inhalt für Abschnitt 3.",
        "Beleggebundener Inhalt für Abschnitt 3.\n"
        "```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-17T00:00:00Z\",\"theses\":[]}\n```",
    )
    assert validate_five_part_report(report) == []
    assert validate_five_part_report(report.replace("5. Portfolio-Auswirkung", "6. Portfolio-Auswirkung"))


def test_drive_report_upload_preserves_legacy_and_requires_complete_five_part_report(tmp_path, monkeypatch):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        import upload_to_drive
    inputs, closed_csv = _sources(tmp_path)
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="12345",
        commit_sha="0c103961c22fa8a6215b6934baf3f218bcb196eb", closed_csv=closed_csv,
    )
    report_path = tmp_path / "Trading_Radar(2026-12-17).txt"
    legacy = _legacy_report() + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    report_path.write_text(legacy, encoding="utf-8")
    assert upload_to_drive.validierter_trading_radar_report(
        "SUCCESS", "FINAL", str(report_path), "success"
    ) == str(report_path)

    public_body = "\n\n".join(
        f"{index}. {name}\nBeleggebundener Inhalt für Abschnitt {index}."
        for index, name in enumerate(five.FIVE_SECTION_NAMES, start=1)
    )
    public_body = public_body.replace(
        "Beleggebundener Inhalt für Abschnitt 1.",
        "Beleggebundener Inhalt für Abschnitt 1.\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\nKeine relevanten Ereignisse.\n"
        "[[TRADING_RADAR_EVENTS_END]]",
    ).replace(
        "Beleggebundener Inhalt für Abschnitt 3.",
        "Beleggebundener Inhalt für Abschnitt 3.\n"
        "```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-17T00:00:00Z\",\"theses\":[]}\n```",
    )
    public_body += (
        "\n\nTECHNISCHE ANLAGE\nDatei: " + Path(annex["path"]).name +
        "\nSHA-256: " + annex["sha256"] + "\n"
    )
    report_path.write_text(public_body, encoding="utf-8")
    assert upload_to_drive.validierter_trading_radar_report("SUCCESS", "FINAL", str(report_path), "success") == str(report_path)


def test_thesis_json_restored_after_legacy_readability_compression():
    report = "1. Trading-Radar\nMarkt\n2. Thesen-Update\nThesenregister – kompakte Übersicht:\n3. Ereignisradar\nEvents\n4. Assetklassenvergleich\nRS"
    block = "```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-17T00:00:00Z\",\"theses\":[]}\n```"
    restored, errors = five.restore_legacy_thesis_json_before_events(report, block)
    assert errors == []
    assert restored.index("2. Thesen-Update") < restored.index(block) < restored.index("3. Ereignisradar")
    assert restored.count("TRADING_RADAR_THESEN_JSON") == 1


def test_fallback_prompt_and_public_section_contract_are_synchronized():
    import chatgpt_fallback_paket as fallback
    from trading_radar_neuauswertung import PUBLIC_RADAR_SECTIONS
    expected = (
        "1 · Gesamtmarkt und Marktregime",
        "2 · Relative Stärke und Kapitalrotation",
        "3 · Thesen, Szenarien und Vorschau",
        "4 · Technische Kandidaten und Trading",
        "5 · Portfolio-Auswirkung",
    )
    assert PUBLIC_RADAR_SECTIONS == expected
    for title in (
        "1. GESAMTMARKT UND MARKTREGIME",
        "2. RELATIVE STÄRKE UND KAPITALROTATION",
        "3. THESEN, SZENARIEN UND VORSCHAU",
        "4. TECHNISCHE KANDIDATEN UND TRADING",
        "5. PORTFOLIO-AUSWIRKUNG",
    ):
        assert title in fallback.REPORT_WRITING_SPEC
    assert "letzten zehn tatsächlichen Handelstagen" in fallback.REPORT_WRITING_SPEC
    assert "numerischen oder erfundenen Wahrscheinlichkeiten" in fallback.REPORT_WRITING_SPEC
    assert "Chancen außerhalb des Portfolios müssen sichtbar bleiben" in fallback.REPORT_WRITING_SPEC
    assert "nachfolgende fünfteilige" in fallback.FALLBACK_INSTRUCTION
    assert "dürfen die fünf Hauptabschnitte nicht" in fallback.FALLBACK_INSTRUCTION
    assert "hat Vorrang vor älteren" in fallback.REPORT_WRITING_SPEC


def test_closed_position_duplicate_detection_uses_trade_row_identity():
    rows = [
        {"Ticker": "ABC", "Einstiegsdatum": "2026-01-02", "Ausstiegsdatum": "2026-02-01", "Nr.": "17"},
        {"Ticker": "ABC", "Einstiegsdatum": "2026-01-02", "Ausstiegsdatum": "2026-02-03", "Nr.": "18"},
    ]
    assert five._identity_errors(rows, "Geschlossene Positionen") == []
    assert five._identity_errors([rows[0], rows[0]], "Geschlossene Positionen")



def test_closed_position_identity_ignores_display_nr_column():
    xlsx_row = {
        "Ticker": "SRT3.DE",
        "Einstiegsdatum": dt.datetime(2026, 7, 13),
        "Ausstiegsdatum": dt.datetime(2026, 7, 21),
        "Richtung": "Long",
        "Einstieg": 247.0,
        "Ausstiegskurs": 216.4,
        "Nr.": 1.0,
    }
    csv_row = {
        "Ticker": "SRT3.DE",
        "Einstiegsdatum": "13.07.2026",
        "Ausstiegsdatum": "21.07.2026",
        "Richtung": "Long",
        "Einstieg": "247",
        "Ausstiegskurs": "216.4",
        "Nr.": "1",
    }
    assert five._position_identity_key(xlsx_row) == five._position_identity_key(csv_row)


def test_secondary_blank_fields_are_non_assertions_not_field_conflicts():
    primary = [{
        "Ticker": "PPFD.SG",
        "Name": "iShares Physical Metals plc - iShares Physical Silver ETC",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 57.2,
        "Richtung": "Long",
        "Sektor": "Edelmetalle / Silber",
    }]
    secondary = [{
        "Ticker": "PPFD.SG",
        "Name": "iShares Physical Metals plc - iShares Physical Silver ETC",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 57.2,
        "Richtung": "Long",
        "Sektor": "",
    }]
    comparison = five._compare_secondary_positions(primary, secondary)
    assert comparison["status"] == "IDENTITIES_MATCH"
    assert comparison["field_differences"] == []


def test_secondary_numeric_zero_is_a_value_not_a_blank():
    primary = [{
        "Ticker": "ZERO.DE",
        "Name": "Zero Test",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 0.0,
        "Richtung": "Long",
        "Sektor": "Energie",
    }]
    secondary = [{
        "Ticker": "ZERO.DE",
        "Name": "Zero Test",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 1.0,
        "Richtung": "Long",
        "Sektor": "Energie",
    }]
    comparison = five._compare_secondary_positions(primary, secondary)
    assert comparison["status"] == "IDENTITIES_DIFFER"
    assert len(comparison["only_primary"]) == 1
    assert len(comparison["only_secondary"]) == 1
    assert comparison["only_primary"][0][-1] == "0"
    assert comparison["only_secondary"][0][-1] == "1"


def test_secondary_equal_numeric_zero_values_match():
    primary = [{
        "Ticker": "ZERO.DE",
        "Name": "Zero Test",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 0.0,
        "Richtung": "Long",
        "Sektor": "Energie",
    }]
    secondary = [{
        "Ticker": "ZERO.DE",
        "Name": "Zero Test",
        "Einstiegsdatum": dt.datetime(2026, 2, 17),
        "Einstieg": 0,
        "Richtung": "Long",
        "Sektor": "Energie",
    }]
    comparison = five._compare_secondary_positions(primary, secondary)
    assert comparison["field_differences"] == []


def test_public_sector_rs_sync_removes_superseded_legacy_matrix_only_when_live_matrix_exists():
    from trading_radar_report_gate import _validate_five_part_sector_rs_consistency

    tickers = (
        ("XLB", "+4.39"), ("XLC", "+5.29"), ("XLE", "+1.90"),
        ("XLF", "+4.12"), ("XLI", "+3.50"), ("XLK", "-8.47"),
        ("XLP", "+15.34"), ("XLRE", "+10.25"), ("XLU", "+12.02"),
        ("XLV", "+11.66"), ("XLY", "+11.13"),
    )
    old_rows = "\n".join(
        f"- {ticker} 1M-RS +0.10%; 3M-RS +0.20%" for ticker, _ in tickers
    )
    live_rows = "\n".join(
        f"- {ticker} 1M-RS +0.30%; 3M-RS {value}%" for ticker, value in tickers
    )
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "- Historischer Vorher-Wert bleibt unverändert: XLE -2.50%.\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "Aktuelle Rotation wird anhand der folgenden Matrix bewertet.\n"
        "### Relative-Stärke-Matrix (Gemeinsamer Datenstichtag: 2026-12-16, Quelle: Yahoo Finance)\n"
        + old_rows + "\n"
        "- US-Anleihen (TLT) 1M +3.26%; 3M +1.06%\n---\n"
        "Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY; "
        "1M=21 vorherige gemeinsame Sitzungen, 3M=63):\n"
        "Gemeinsamer Datenstichtag: 2026-12-18T00:00:00+00:00 (XNYS)\n"
        "Sektoren (SPY-relative Verhältnis-RS):\n" + live_rows + "\n"
        "Anlageklassen (absolute Adj-Close-Performance):\n"
        "- US-Anleihen (TLT) 1M +0.96%; 3M -0.17%\n"
        "3. Thesen, Szenarien und Vorschau\nThesen geprüft.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nPortfolio geprüft.\n"
    )
    updated = five.synchronize_public_sector_rs_claims(report)
    section2 = five.extract_public_sections(updated)["relative_staerke_kapitalrotation"]

    assert "2026-12-16" not in section2
    assert "3M-RS +0.20%" not in section2
    assert "1M +3.26%; 3M +1.06%" not in section2
    assert "1M +0.96%; 3M -0.17%" in section2
    assert "Gemeinsamer Datenstichtag: 2026-12-18T00:00:00+00:00" in section2
    assert _validate_five_part_sector_rs_consistency(updated) == []
    assert "Historischer Vorher-Wert bleibt unverändert: XLE -2.50%." in updated


def test_numbered_open_position_rows_are_rendered_as_list_items_not_public_headings():
    source = (
        "Vollständige Prüfung aller 19 autoritativen offenen Positionen:\n"
        "1. **Position Eins**:\n    - Details eins\n"
        "6. **Position Sechs**:\n    - Details sechs\n"
        "19. **Position Neunzehn**:\n    - Details neunzehn\n"
        "### Risikocluster & Portfolio-Konzentration:\n"
        "6. Ein echter nummerierter Inhalt außerhalb der Positionsliste.\n"
    )
    updated = five._normalize_numbered_open_position_entries(source)

    assert "- **Position Eins**:" in updated
    assert "- **Position Sechs**:" in updated
    assert "- **Position Neunzehn**:" in updated
    assert "6. **Position Sechs**:" not in updated
    assert "6. Ein echter nummerierter Inhalt außerhalb der Positionsliste." in updated
    position_block = updated.split("### Risikocluster", 1)[0]
    assert five._additional_public_heading_lines(
        "1. Gesamtmarkt und Marktregime\n2. Relative Stärke und Kapitalrotation\n"
        "3. Thesen, Szenarien und Vorschau\n4. Technische Kandidaten und Trading\n"
        "5. Portfolio-Auswirkung\n" + position_block
    ) == []


def test_xle_current_three_month_rs_claims_follow_canonical_matrix_but_delta_is_preserved():
    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    rows = []
    for ticker in tickers:
        value = "+3.98" if ticker == "XLE" else "+0.00"
        rows.append(f"- Sector ETF ({ticker}) 1M-RS +0.00%; 3M-RS {value}%.")
    bodies = {
        1: (
            "Wichtigste Veränderungen seit dem letzten Bericht:\n"
            "- [GEÄNDERT] XLE 3M-RS -2.50% (Datenstichtag: 2026-12-16).\n"
            "Stärkste Belege:\n"
            "- Aktuelle XLE 3M-Relative-Stärke -2.50% (Datenstichtag: 2026-12-16)."
        ),
        2: "Gemeinsamer Datenstichtag: 2026-12-21\n" + "\n".join(rows),
        3: (
            "Thesenregister geprüft.\n"
            "```TRADING_RADAR_THESEN_JSON\n"
            + json.dumps({"theses": [{
                "thesis_id": "test_xle_rs",
                "counter_evidence": [
                    "Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50% "
                    "(Quelle: Yahoo Finance, Datenstichtag: 2026-12-16)"
                ],
            }]})
            + "\n```"
        ),
        4: "Keine Kandidaten.",
        5: "Portfolio unverändert.",
    }
    report = "\n\n".join(
        f"{i}. {five.FIVE_SECTION_NAMES[i - 1]}\n\n{bodies[i]}"
        for i in range(1, 6)
    )
    synchronized = five.synchronize_public_sector_rs_claims(report)
    section1 = five.extract_public_sections(synchronized)["gesamtmarkt_marktregime"]
    assert "- [GEÄNDERT] XLE 3M-RS -2.50% (Datenstichtag: 2026-12-16)." in section1
    assert "Aktuelle XLE 3M-Relative-Stärke +3.98%" in section1
    assert "Sektor-RS-Datenstichtag: 2026-12-21" in section1
    from trading_radar_neuauswertung import extract_thesis_json
    payload = extract_thesis_json(synchronized)
    assert payload["theses"][0]["counter_evidence"][0] == (
        "Energie-ETF (XLE) 3M-Relative-Stärke bei +3.98% "
        "(Quelle: Yahoo Finance, Datenstichtag: 2026-12-21); "
        "Sektor-RS-Datenstichtag: 2026-12-21"
    )


def test_run_bound_master_snapshot_overlays_only_technical_fields_and_preserves_tab2():
    import io
    import openpyxl
    from trading_radar_five_part import (
        _build_run_bound_master_snapshot,
        _xlsx_master_position_rows_from_bytes,
    )

    workbook = openpyxl.Workbook()
    open_tab = workbook.active
    open_tab.title = "Offene Positionen+Check"
    open_tab.append(["Ticker", "Name", "Einstiegsdatum", "Aktueller_Kurs", "Technischer_Zustand"])
    open_tab.append(["PPFD.SG", "PPFD", "2026-03-01", "1.20", "ALT"])
    closed = workbook.create_sheet("Geschlossene Positionen")
    closed.append(["Ticker", "Einstiegsdatum", "Status"])
    closed.append(["OLD", "2025-01-01", "Geschlossen"])
    source = io.BytesIO()
    workbook.save(source)
    master_bytes = source.getvalue()

    headers = ["Ticker", "Name", "Einstiegsdatum", "Aktueller_Kurs", "Technischer_Zustand"]
    csv_rows = [{
        "Ticker": "PPFD.SG",
        "Name": "PPFD",
        "Einstiegsdatum": "2026-03-01",
        "Aktueller_Kurs": "1.25",
        "Technischer_Zustand": "TECHNISCH GESPERRT",
    }]
    snapshot_bytes, differences = _build_run_bound_master_snapshot(
        master_bytes, headers, csv_rows
    )
    assert master_bytes != snapshot_bytes
    assert {item["field"] for item in differences} == {"Aktueller_Kurs", "Technischer_Zustand"}
    snapshot = _xlsx_master_position_rows_from_bytes(snapshot_bytes)
    original = _xlsx_master_position_rows_from_bytes(master_bytes)
    assert snapshot["open_positions"][0]["Aktueller_Kurs"] == "1.25"
    assert snapshot["open_positions"][0]["Technischer_Zustand"] == "TECHNISCH GESPERRT"
    assert snapshot["closed_positions"] == original["closed_positions"]
    assert original["open_positions"][0]["Aktueller_Kurs"] == "1.20"


def test_run_bound_master_snapshot_rejects_non_technical_master_field_changes():
    import io
    import openpyxl
    from trading_radar_five_part import _build_run_bound_master_snapshot

    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws.title = "Offene Positionen+Check"
    ws.append(["Ticker", "Name", "Einstiegsdatum", "Status"])
    ws.append(["PPFD.SG", "PPFD", "2026-03-01", "Offen"])
    closed = workbook.create_sheet("Geschlossene Positionen")
    closed.append(["Ticker", "Einstiegsdatum", "Status"])
    closed.append(["OLD", "2025-01-01", "Geschlossen"])
    buf = io.BytesIO()
    workbook.save(buf)
    with pytest.raises(ValueError, match="Nicht-technisches Masterfeld"):
        _build_run_bound_master_snapshot(
            buf.getvalue(),
            ["Ticker", "Name", "Einstiegsdatum", "Status"],
            [{"Ticker": "PPFD.SG", "Name": "Renamed", "Einstiegsdatum": "2026-03-01", "Status": "Offen"}],
        )


def test_closed_tab_numeric_xlsx_roundtrip_preserves_authoritative_master_rows(tmp_path):
    """Integral float serialization in Tab 2 must not create false master drift."""
    import io
    import re
    import zipfile
    import openpyxl

    inputs, closed_csv = _sources(tmp_path)
    master_path = Path(inputs["Offene Positionen+Check.xlsx"])
    workbook = openpyxl.load_workbook(master_path, data_only=False)
    closed = workbook["Geschlossene Positionen"]
    closed["F2"].number_format = "0.00"
    closed["G2"].number_format = "0.00"
    closed["H1"] = "Nr."
    closed["H2"] = 1.0
    closed["H3"] = 2.0
    closed["H2"].number_format = "0"
    closed["H3"].number_format = "0"
    source = io.BytesIO()
    workbook.save(source)
    workbook.close()

    # Model the actual Drive XLSX representation: a numerically integral
    # number is stored as a floating-point XML value and reserialized as int.
    source_zip = zipfile.ZipFile(io.BytesIO(source.getvalue()))
    master_buffer = io.BytesIO()
    with zipfile.ZipFile(master_buffer, "w", zipfile.ZIP_DEFLATED) as target_zip:
        for name in source_zip.namelist():
            content = source_zip.read(name)
            if name == "xl/worksheets/sheet2.xml":
                xml = content.decode("utf-8")
                for reference, value in (("F2", "10.0"), ("G2", "12.0"), ("H2", "1.0")):
                    xml, replacements = re.subn(
                        rf'(<c\b[^>]*\br="{reference}"[^>]*>.*?<v>)(.*?)(</v>)',
                        rf"\g<1>{value}\g<3>", xml, count=1, flags=re.DOTALL,
                    )
                    assert replacements == 1
                content = xml.encode("utf-8")
            target_zip.writestr(name, content)
    source_zip.close()
    master_path.write_bytes(master_buffer.getvalue())

    original_rows = five._xlsx_master_position_rows_from_bytes(master_path.read_bytes())["closed_positions"]
    annex = five.build_technical_annex(
        report_text=_legacy_report(), input_files=inputs, output_dir=tmp_path,
        report_date=dt.date(2026, 12, 17), run_id="52700259226",
        commit_sha="ddaf4b222b88ee45c0605a736171c6812cec8f81", closed_csv=closed_csv,
    )
    assert annex["manifest"]["completeness_status"] == "COMPLETE"
    assert five.validate_technical_annex(Path(annex["path"]), annex["sha256"]) == []
    with zipfile.ZipFile(annex["path"]) as archive:
        positions = json.loads(archive.read("positions/positions.json"))
        snapshot_rows = five._xlsx_master_position_rows_from_bytes(
            archive.read("run_snapshot/Offene Positionen+Check_Snapshot.xlsx")
        )["closed_positions"]
    assert positions["closed_positions"] == original_rows
    assert original_rows[0]["Nr."] == "1.0"
    assert snapshot_rows[0]["Nr."] == "1"
    assert five._position_rows_match_snapshot_semantics(snapshot_rows, original_rows)
    assert snapshot_rows != original_rows
