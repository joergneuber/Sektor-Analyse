"""Ausfuehrbare Vertrags- und Integrationstests fuer den Trading-Radar-Handoff.

Die Tests benoetigen weder Gemini-Zugang noch Google-Drive-Credentials.
Ein fehlender Workflow wird als explizite Skip-Meldung behandelt, nicht als
impliziter Erfolg. Der Report-Speicherpfad wird mit echten temporaeren Dateien
und einem erzeugten Radarbericht durchlaufen.
"""
from pathlib import Path
import ast
import csv
import datetime
import hashlib
import json
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

ROOT = Path(__file__).resolve().parents[1]
RADAR = ROOT / "Trading_Radar_Alleinauswertung.py"
WORKFLOW = ROOT / ".github" / "workflows" / "main.yml"
BENCHMARK = ROOT / "performance_benchmark.py"


def load_radar_module(radar_path=RADAR):
    """Importiert die Datei ohne optionale Projekt-/API-Abhaengigkeiten."""
    trade_story = types.ModuleType("trade_story_universum")
    trade_story.write_trade_story_universe = lambda *a, **k: None
    sources = types.ModuleType("quellenwert_vertrag")
    sources.values_match_display = lambda *a, **k: False
    sources.find_exact_labeled_line = lambda *a, **k: None
    sources.extract_four_week_percent = lambda *a, **k: None
    sources.extract_metal_four_week_value = lambda *a, **k: None
    sys.modules.setdefault("trade_story_universum", trade_story)
    sys.modules.setdefault("quellenwert_vertrag", sources)
    spec = importlib.util.spec_from_file_location("trading_radar_under_test", radar_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TradingRadarDataContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.radar_source = RADAR.read_text(encoding="utf-8-sig")

    def test_pytest_is_installed_before_unittest_imports_pytest_fixture(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        dependency_start = workflow.index("- name: Abhängigkeiten installieren")
        dependency_end = workflow.index("- name: Alpaca-Split-Adjustment-Vertrag", dependency_start)
        dependency_block = workflow[dependency_start:dependency_end]
        contract_test = workflow.index(
            'python -m unittest discover -s tests -p "test_trading_radar_data_contract.py"'
        )
        self.assertRegex(dependency_block, r"(?m)^\s+pip install .*\bpytest\b")
        self.assertLess(dependency_start, contract_test)
        self.assertNotIn("pip install pytest", workflow[contract_test:])

    def test_event_normalizer_is_imported_at_module_scope_without_local_shadowing(self):
        """Prevent a local import from shadowing the earlier report-writer call."""
        tree = ast.parse(self.radar_source)
        writer = next(
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "speichere_ergebnis"
        )
        local_imports = [
            node for node in ast.walk(writer)
            if isinstance(node, ast.ImportFrom)
            and node.module == "trading_radar_market_first"
            and any(alias.name == "normalize_event_section" for alias in node.names)
        ]
        self.assertEqual(
            local_imports, [],
            "normalize_event_section darf innerhalb speichere_ergebnis nicht lokal importiert werden",
        )
        module_imports = [
            node for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "trading_radar_market_first"
            and any(alias.name == "normalize_event_section" for alias in node.names)
        ]
        self.assertTrue(module_imports, "Der Ereignisnormalisierer muss auf Modulebene importiert sein")

    def test_workflow_presence_is_reported_not_assumed(self):
        if not WORKFLOW.is_file():
            self.skipTest("Runner-/Workflow-End-to-End nicht pruefbar: .github/workflows/main.yml fehlt in dieser Anlage")
        workflow = WORKFLOW.read_text(encoding="utf-8-sig")
        self.assertIn("Trading-Radar erstellen", workflow)

    def test_trading_radar_step_exposes_alpaca_secrets_without_printing_values(self):
        workflow = WORKFLOW.read_text(encoding="utf-8-sig")
        start = workflow.index("- name: Trading-Radar erstellen")
        next_step = workflow.find("\n      - name:", start + 1)
        block = workflow[start:next_step if next_step >= 0 else len(workflow)]
        self.assertIn("ALPACA_KEY: ${{ secrets.ALPACA_KEY }}", block)
        self.assertIn("ALPACA_SECRET: ${{ secrets.ALPACA_SECRET }}", block)
        self.assertNotRegex(block, r"(?i)(?:echo|print)\s+.*(?:ALPACA_KEY|ALPACA_SECRET)")
        self.assertIn("Trading-Radar Execution-Trace abschließen", workflow)
        self.assertIn("Trading-Radar Laufnachweis als Artifact sichern", workflow)
        self.assertIn("trading_radar_run_evidence.json", workflow)

    def test_dxy_validator_wrapper_persists_exact_input_bytes_and_hash(self):
        radar = load_radar_module()
        exact_input = (
            "1. Gesamtmarkt und Marktregime\n"
            "DXY (DX-Y.NYB): 106.25 (Datenstichtag: 2026-12-23)\n"
            "TRADING_RADAR_FACHLICH_FINAL=FINAL\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                with patch.object(radar, "validate_trading_radar_report", return_value=[]):
                    result = radar._trading_radar_validate_report_with_dxy_audit(exact_input)
                self.assertEqual(result, [])
                raw = Path(temp_dir, "trading_radar_dxy_validator_input.txt").read_bytes()
                self.assertEqual(raw, exact_input.encode("utf-8"))
                audit = json.loads(
                    Path(temp_dir, "trading_radar_dxy_validator_input_audit.json").read_text(encoding="utf-8")
                )
                self.assertEqual(audit["byte_length"], len(raw))
                self.assertEqual(audit["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertEqual(audit["dxy_observations"][0]["section"], "1. Gesamtmarkt und Marktregime")
                self.assertEqual(audit["dxy_observations"][0]["instrument"], "DX-Y.NYB")
            finally:
                os.chdir(previous_cwd)

    def test_benchmark_contract_only_when_source_is_in_package(self):
        if not BENCHMARK.is_file():
            self.skipTest("Benchmark-Vertrag nicht pruefbar: performance_benchmark.py fehlt in dieser Anlage")
        benchmark = BENCHMARK.read_text(encoding="utf-8-sig")
        self.assertIn('OUTPUT_FILE = Path("Benchmark_Live.txt")', benchmark)

    def test_report_prompt_has_explicit_m05_m10_fields_and_no_fabrication_rules(self):
        self.assertIn("REPORT-GATE-VERTRAG", self.radar_source)
        self.assertIn("Keine neue oder aktualisierte", self.radar_source)
        self.assertIn("Portfolio-Gesamtperformance", self.radar_source)
        self.assertIn("OHLCV-Abdeckung", self.radar_source)

    def test_duplicate_ticker_entry_date_keeps_all_source_rows_but_no_export_markers(self):
        radar = load_radar_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = Path(temp_dir) / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(
                        handle, delimiter=";",
                        fieldnames=["Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"]
                    )
                    writer.writeheader()
                    writer.writerows([
                        {"Name": "Alpha", "Ticker": "AAA", "Status": "Offen", "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9"},
                    ])
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                # Production now requires the pre-Gemini frozen package; this
                # isolated report-save test supplies its already-frozen handle.
                radar._TRADING_RADAR_FROZEN_MARKET_FETCHER = lambda _symbols: None
                radar._TRADING_RADAR_FROZEN_MARKET_AS_OF_TIME = "2026-10-27T00:00:00+00:00"
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=2\nTAB-2-QUELLE=Geschlossene Positionen\n"
                    "Quellzeile: 3 | Ticker: AAA | Einstiegsdatum: 01.01.2026 | Status: Gestoppt\n"
                    "Quellzeile: 4 | Ticker: AAA | Einstiegsdatum: 01.01.2026 | Status: Verkauft"
                )
                report = "\n".join(
                    f"{i}. {title}\n" + ("Ausreichend dokumentierter Abschnittsinhalt und Prüfkontext." * 2)
                    for i, title in enumerate([
                        "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                        "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang"
                    ], start=1)
                ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
                with redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(
                        report, {"Offene Positionen+Check.csv": str(csv_path)}
                    )
                saved = Path(output).read_text(encoding="utf-8-sig")
                closed_start = saved.index("10.5 Geschlossene Positionen")
                closed_end = saved.rfind("TRADING_RADAR_FACHLICH_FINAL=")
                closed_section = saved[closed_start:closed_end]
                self.assertIn("TAB-2-QUELLE NICHT VERIFIZIERBAR", closed_section)
                self.assertIn("Quellzeile: 3 | Ticker: AAA | Einstiegsdatum: 01.01.2026", closed_section)
                self.assertIn("Quellzeile: 4 | Ticker: AAA | Einstiegsdatum: 01.01.2026", closed_section)
                self.assertNotIn("TAB-2-ANZAHL=", closed_section)
                self.assertNotIn("TAB-2-QUELLE=Geschlossene Positionen", closed_section)
                self.assertNotIn("TAB-2-EXPORT-SHA256=", closed_section)
                self.assertTrue(saved.rstrip().endswith("TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL"))
            finally:
                os.chdir(previous_cwd)

    def test_workflow_keeps_non_final_as_artifact_not_regular_publication(self):
        if not WORKFLOW.is_file():
            self.skipTest("Workflow fehlt in dieser Anlage")
        workflow = WORKFLOW.read_text(encoding="utf-8-sig")
        self.assertIn("Trading-Radar-Laufbericht als Historien-Artifact sichern", workflow)
        self.assertIn("trading-radar-${{ steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL || 'NICHT_FINAL' }}-${{ github.run_id }}", workflow)
        self.assertIn("if ! python trading_radar_report_gate.py", workflow)
        self.assertIn("s/^TRADING_RADAR_FACHLICH_FINAL=FINAL$/TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL/", workflow)
        self.assertIn("retention-days: 90", workflow)
        upload_marker = "      - name: Daten hochladen\n"
        self.assertEqual(workflow.count(upload_marker), 1)
        upload = workflow.split(upload_marker, 1)[1].split("\n      # ", 1)[0]
        self.assertIn("steps.trading-radar-report-check.outcome == 'success'", upload)
        self.assertIn("steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL == 'FINAL'", upload)
        self.assertIn(
            "TRADING_RADAR_FACHLICH_FINAL: ${{ steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL || 'NICHT_FINAL' }}",
            upload,
        )
        self.assertNotIn("steps.trading-radar.outputs.fachlich_final == 'FINAL'", upload)

    def test_actual_report_writer_preserves_all_chapter_headings_with_msci_cache(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            isolated_radar = temp_root / "Trading_Radar_Alleinauswertung.py"
            shutil.copy2(RADAR, isolated_radar)
            (temp_root / ".firma_name_cache.json").write_text(
                '{"MSCI": {"name": "MSCI Inc.", "missing": false}, '
                '"CME": {"name": "CME Group Inc.", "missing": false}}',
                encoding="utf-8",
            )
            radar = load_radar_module(isolated_radar)
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = temp_root / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(
                        handle, delimiter=";",
                        fieldnames=["Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"],
                    )
                    writer.writeheader()
                    writer.writerow({
                        "Name": "Alpha", "Ticker": "AAA", "Status": "Offen",
                        "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9",
                    })
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=0\nTAB-2-QUELLE=Geschlossene Positionen\n"
                )
                headings = [
                    "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
                    "4. Assetklassenvergleich", "5. Technische Kandidaten",
                    "6. Portfolio & Risiko", "7. MSCI-Vergleich",
                    "8. Daten-/Prüfanhang", "8.1 Unterkapitel",
                    "9. Risikohinweise", "11. Methodische Hinweise",
                ]
                report = "\n".join(headings) + (
                    "\nMSCI wird im Fliesstext genannt.\n"
                    "MSCI World ist der Benchmark.\n"
                    "CME Group Inc. (CME) wird ebenfalls genannt.\n"
                    "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL\n"
                )
                with redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(
                        report, {"Offene Positionen+Check.csv": str(csv_path)}
                    )
                saved = Path(output).read_text(encoding="utf-8-sig")
                saved_lines = saved.splitlines()
                for heading in headings:
                    with self.subTest(heading=heading):
                        self.assertIn(heading, saved_lines)
                self.assertIn("MSCI Inc. (MSCI) wird im Fliesstext genannt.", saved)
                self.assertIn("MSCI World ist der Benchmark.", saved)
                self.assertNotIn("MSCI Inc. (MSCI) World", saved)
                self.assertIn("CME Group Inc. (CME) wird ebenfalls genannt.", saved)
                self.assertNotIn("CME Group Inc. (CME) Group Inc.", saved)
                self.assertIn("TRADING_RADAR_OFFENE_POSITIONEN_BEGIN", saved)
                self.assertNotIn("Name nicht aufgelöst (TRADING_RADAR_OFFENE)", saved)
                self.assertNotIn("Name nicht aufgelöst (POSITIONEN_BEGIN)", saved)
                self.assertIn("7. MSCI-Vergleich", saved_lines)
                self.assertNotIn("7. MSCI Inc. (MSCI)-Vergleich", saved_lines)
            finally:
                os.chdir(previous_cwd)

    def test_final_verification_has_separate_data_contract_failure_diagnostic(self):
        self.assertTrue(WORKFLOW.is_file(), "main.yml fehlt; Workflow-Diagnose kann nicht verifiziert werden")
        workflow = WORKFLOW.read_text(encoding="utf-8-sig")
        self.assertIn(
            "TRADING_RADAR_CONTRACT_OUTCOME: ${{ steps.trading-radar-contract.outcome }}",
            workflow,
        )
        contract_check = 'if [ "${TRADING_RADAR_CONTRACT_OUTCOME:-}" != "success" ]; then'
        gemini_check = 'if [ "$TRADING_RADAR_STEP_OUTCOME" != "success" ]; then'
        self.assertIn(contract_check, workflow)
        self.assertIn(gemini_check, workflow)
        self.assertLess(workflow.index(contract_check), workflow.index(gemini_check))
        self.assertIn(
            "kein Gemini-Fehler diagnostiziert.",
            workflow,
            "Bei fehlgeschlagener Vorprüfung muss die Meldung den Fehler eindeutig vom Gemini-Ausfall abgrenzen.",
        )
        self.assertIn("REPORT_CHECK=FAIL | Trading-Radar-Datenvertrag-Vorprüfung fehlgeschlagen", workflow)

    def test_report_field_normalizer_explicitly_marks_missing_m06_m08_values(self):
        radar = load_radar_module()
        report = (
            "3. Ereignisradar\nEin Ereignis wird beobachtet, aber Quellenwerte fehlen.\n"
            "4. Assetklassenvergleich\nAssetklassen werden verglichen.\n"
            "7. MSCI-Vergleich\nPortfolio-Gesamtperformance: TBD; Ø Positionsperformance: Platzhalter.\n"
            "8. Daten-/Prüfanhang\nDatenstatus dokumentiert.\n"
        )
        normalized = radar._trading_radar_berichtsfelder_normalisieren(report)
        for field in ("Uhrzeit", "Zeitzone", "Kennzahl", "Berichtszeitraum", "Letzter Wert", "Konsens"):
            self.assertIn(f"{field}: NICHT VERFÜGBAR", normalized)
        self.assertIn("Portfolio-Gesamtperformance: NICHT VERFÜGBAR", normalized)
        self.assertIn("Ø Positionsperformance: NICHT VERFÜGBAR", normalized)
        self.assertNotIn(": TBD", normalized)
        self.assertNotIn(": Platzhalter", normalized)

    def test_m08_normalizer_fills_each_event_record_independently(self):
        radar = load_radar_module()
        report = (
            "3. Ereignisradar\n"
            "- CPI-Veröffentlichung | Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | "
            "Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9\n"
            "- Arbeitsmarktdaten | Uhrzeit: TBD | Zeitzone: ET | Kennzahl: NFP | "
            "Berichtszeitraum: Oktober 2026\n"
            "4. Assetklassenvergleich\nVergleich dokumentiert.\n"
        )
        normalized = radar._trading_radar_berichtsfelder_normalisieren(report)
        event_section = normalized.split("3. Ereignisradar", 1)[1].split("4. Assetklassenvergleich", 1)[0]
        event_bullets = re.findall(r"(?m)^- (?:CPI-Veröffentlichung|Arbeitsmarktdaten)", event_section)
        self.assertEqual(len(event_bullets), 2)
        self.assertIn("Uhrzeit: NICHT VERFÜGBAR", event_section)
        self.assertIn("Letzter Wert: NICHT VERFÜGBAR", event_section)
        self.assertIn("Zeitzone: ET", event_section)
        self.assertIn("Kennzahl: NFP", event_section)
        self.assertNotIn("Uhrzeit: TBD", event_section)

    def test_m08_normalizer_output_passes_event_gate_for_each_record(self):
        radar = load_radar_module()
        gate_spec = importlib.util.spec_from_file_location(
            "trading_radar_gate_m08_integration", ROOT / "trading_radar_report_gate.py"
        )
        gate_module = importlib.util.module_from_spec(gate_spec)
        gate_spec.loader.exec_module(gate_module)
        fixture_spec = importlib.util.spec_from_file_location(
            "trading_radar_gate_fixture", ROOT / "tests" / "test_trading_radar_report_gate.py"
        )
        fixture_module = importlib.util.module_from_spec(fixture_spec)
        fixture_spec.loader.exec_module(fixture_module)
        report = fixture_module.report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "- CPI-Veröffentlichung | Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.\n"
            "- Arbeitsmarktdaten | Uhrzeit: TBD | Zeitzone: ET | Kennzahl: NFP | Berichtszeitraum: Oktober 2026.",
        )
        normalized = radar._trading_radar_berichtsfelder_normalisieren(report)
        errors = gate_module.validate_report(normalized)
        self.assertFalse(any("M-08" in error for error in errors), errors)

    def test_radar_prompt_keeps_a_b_c_as_non_authorization(self):
        self.assertIn("interne Kategorisierungen der Setups", self.radar_source)
        self.assertIn("KEINE finale Kaufentscheidung", self.radar_source)

    def test_radar_filename_contract_exists_at_both_save_paths(self):
        self.assertGreaterEqual(self.radar_source.count("TRADING_RADAR_DATEINAME_UNGUELTIG"), 2)
        self.assertIn(r"Trading_Radar\(\d{4}-\d{2}-\d{2}\)\.txt", self.radar_source)
        self.assertIn("TRADING_RADAR_ABLAGEPFAD_UNGUELTIG", self.radar_source)

    def test_tab2_entry_date_text_parser_rejects_nonempty_invalid_dates(self):
        radar = load_radar_module()
        for invalid_date in ("32.13.2026", "2026-02-30", "Datum unbekannt", "TBD", ""):
            with self.subTest(invalid_date=invalid_date):
                self.assertIsNone(radar._parse_tab2_entry_date_text(invalid_date))
        for valid_date in ("02.08.2026", "2026-08-02", "02/08/2026"):
            with self.subTest(valid_date=valid_date):
                self.assertEqual(
                    radar._parse_tab2_entry_date_text(valid_date),
                    datetime.date(2026, 8, 2),
                )

    def test_generator_marks_nonempty_invalid_entry_date_nonverifiable(self):
        radar = load_radar_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = Path(temp_dir) / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(
                        handle, delimiter=";",
                        fieldnames=["Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"],
                    )
                    writer.writeheader()
                    writer.writerow({
                        "Name": "Alpha", "Ticker": "AAA", "Status": "Offen",
                        "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9",
                    })
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                radar._GEMINI_GESCHlossene_10_5_FINAL = ""
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=1\nTAB-2-QUELLE=Geschlossene Positionen\n"
                    "Quellzeile: 3 | Ticker: AAA | Einstiegsdatum: 32.13.2026 | Status: Verkauft"
                )
                report = "\n".join(
                    f"{i}. {title}\n" + ("Ausreichend dokumentierter Abschnittsinhalt und Prüfkontext." * 2)
                    for i, title in enumerate([
                        "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                        "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang"
                    ], start=1)
                ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
                with redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(
                        report, {"Offene Positionen+Check.csv": str(csv_path)}
                    )
                saved = Path(output).read_text(encoding="utf-8-sig")
                closed_section = saved[saved.index("10.5 Geschlossene Positionen"):saved.rfind("TRADING_RADAR_FACHLICH_FINAL=")]
                self.assertIn("TAB-2-QUELLE NICHT VERIFIZIERBAR", closed_section)
                self.assertIn("Einstiegsdatum: 32.13.2026", closed_section)
                self.assertNotIn("TAB-2-ANZAHL=", closed_section)
                self.assertNotIn("TAB-2-QUELLE=Geschlossene Positionen", closed_section)
                self.assertNotIn("TAB-2-EXPORT-SHA256=", closed_section)
                self.assertTrue(saved.rstrip().endswith("TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL"))
            finally:
                os.chdir(previous_cwd)

    def test_closed_positions_loader_has_no_date_filter_and_keeps_unparseable_dates(self):
        start = self.radar_source.find("def lade_offenen_positionen_check_tab2")
        end = self.radar_source.find("\ndef ", start + 5)
        section = self.radar_source[start:end if end >= 0 else None]
        self.assertGreaterEqual(start, 0)
        self.assertIn("selected = list(zip(source_row_numbers, rows))", section)
        self.assertNotIn("timedelta(days=2)", section)
        self.assertIn("TAB-2-ANZAHL", section)
        self.assertIn("Unparsebare Datumswerte", section)

    def test_open_positions_source_block_has_count_and_rejects_empty_export(self):
        start = self.radar_source.find("def _offene_positionen_quellblock")
        end = self.radar_source.find("\ndef ", start + 5)
        section = self.radar_source[start:end if end >= 0 else None]
        self.assertGreaterEqual(start, 0)
        self.assertIn("OFFENE_POSITIONEN_QUELLANZAHL={offene_quellzeilen}", section)
        self.assertIn("OFFENE_POSITIONEN_ANZAHL={export_count}", section)
        self.assertIn("Quellen-/Exportzählung abweichend", section)
        self.assertIn("nicht zuordenbar", section)
        self.assertIn("Keine offenen Positionen exportiert", section)


    def test_tab2_source_row_numbers_survive_blank_rows(self):
        radar = load_radar_module()
        source_rows = [
            ["AAA", "Closed"],  # sheet row 3
            ["", ""],           # sheet row 4 is blank and omitted
            ["", "Closed"],     # sheet row 5 is populated but missing ticker
            ["BBB", "Closed"],  # sheet row 6
        ]
        nonempty, row_numbers = radar._tab2_nonempty_rows_with_source_numbers(
            source_rows, start_sheet_row=3
        )
        self.assertEqual(nonempty, [source_rows[0], source_rows[2], source_rows[3]])
        self.assertEqual(row_numbers, [3, 5, 6])

    def test_report_section_boundaries_are_robust_and_source_has_no_bom(self):
        source_bytes = RADAR.read_bytes()
        self.assertFalse(source_bytes.startswith(b"\xef\xbb\xbf"))
        source = source_bytes.decode("utf-8")
        self.assertIn(r"11(?:\s*[.·](?!\d)|\s+)", source)
        self.assertIn("ohne belegte Grenze wird Abschnitt 7 nicht verändert", source)
        self.assertIn("Niemals bis EOF erweitern", source)
        self.assertIn(r"(?:\s*[.·](?!\d)|\s+(?!\d))", source)

    def test_actual_report_writer_bounds_performance_section_when_section8_is_missing(self):
        radar = load_radar_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = Path(temp_dir) / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(handle, delimiter=";", fieldnames=[
                        "Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"
                    ])
                    writer.writeheader()
                    writer.writerow({
                        "Name": "Alpha", "Ticker": "AAA", "Status": "Offen",
                        "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9"
                    })
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=0\nTAB-2-QUELLE=Geschlossene Positionen\n"
                )
                # Abschnitt 8 fehlt. Abschnitt 9 muss trotzdem die harte Grenze
                # fuer Abschnitt 7 sein; die Kennzahlen duerfen nicht dahinter landen.
                report = (
                    "7. MSCI-Vergleich\n"
                    "Nur bestehende Angaben aus Abschnitt 7.\n"
                    "8.1 Unterkapitel mit ergänzenden Hinweisen\n"
                    "Dieser Text gehört weiterhin zum Bericht und darf keine Abschnittsgrenze auslösen.\n"
                    "9. Risikohinweise\n"
                    "Dieser Text gehoert ausschliesslich zu Abschnitt 9.\n"
                    "11. Methodische Hinweise und Datenqualität\n"
                    "Methodik bleibt erhalten.\n"
                    "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL\n"
                )
                with redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(
                        report, {"Offene Positionen+Check.csv": str(csv_path)}
                    )
                saved = Path(output).read_text(encoding="utf-8-sig")
                section7_start = saved.index("7. MSCI-Vergleich")
                section9_start = saved.index("9. Risikohinweise")
                section7 = saved[section7_start:section9_start]
                section9_start = saved.index("9. Risikohinweise")
                section11_start = saved.index("11. Methodische Hinweise und Datenqualität")
                section9 = saved[section9_start:section11_start]
                self.assertIn("Portfolio-Gesamtperformance: NICHT VERFÜGBAR", section7)
                self.assertIn("Ø Positionsperformance: NICHT VERFÜGBAR", section7)
                self.assertNotIn("Portfolio-Gesamtperformance: NICHT VERFÜGBAR", section9)
                self.assertNotIn("Ø Positionsperformance: NICHT VERFÜGBAR", section9)
                self.assertIn("8.1 Unterkapitel mit ergänzenden Hinweisen", section7)
                self.assertIn("Dieser Text gehört weiterhin zum Bericht und darf keine Abschnittsgrenze auslösen.", section7)
                self.assertIn("Dieser Text gehoert ausschliesslich zu Abschnitt 9.", section9)
            finally:
                os.chdir(previous_cwd)

    def test_actual_report_writer_creates_canonical_report_and_complete_facts(self):
        radar = load_radar_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = Path(temp_dir) / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(handle, delimiter=";", fieldnames=[
                        "Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"
                    ])
                    writer.writeheader()
                    writer.writerows([
                        {"Name": "Alpha", "Ticker": "AAA", "Status": "Offen", "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9"},
                        {"Name": "Beta", "Ticker": "BBB", "Status": "Offen", "Einstieg": "20", "Einstiegsdatum": "02.01.2026", "Stop": "18"},
                        {"Name": "Closed", "Ticker": "CCC", "Status": "Geschlossen", "Einstieg": "30", "Einstiegsdatum": "03.01.2026", "Stop": "25"},
                    ])
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=51\nTAB-2-QUELLE=Geschlossene Positionen\n"
                    "Quellzeile: 3 | Ticker: OLD | Einstiegsdatum: 01.01.2019 | Ausstiegsdatum: 2019-01-01\n"
                    "Quellzeile: 4 | Ticker: BADDATE | Einstiegsdatum: 02.01.2019 | Ausstiegsdatum: unbekannt\n"
                    + "\n".join(
                        (
                            f"Quellzeile: {i + 4} | Ticker: OLD | Einstiegsdatum: {i + 2:02d}.01.2019 | Ausstiegsdatum: 2019-01-01"
                            if i == 1 else
                            f"Quellzeile: {i + 4} | Ticker: CLOSED{i:02d} | Einstiegsdatum: {(datetime.date(2026, 2, 1) + datetime.timedelta(days=i)).strftime('%d.%m.%Y')} | Ausstiegsdatum: 2026-10-24"
                        )
                        for i in range(1, 50)
                    )
                )
                report = "\n".join(f"{i}. {title}" for i, title in enumerate([
                    "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                    "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang"
                ], start=1)) + (
                    "\n10.5 Geschlossene Positionen\n"
                    "Ticker: STALE | alte Gemini-Zeile darf nicht erhalten bleiben\n"
                    "TAB-2-QUELLE NICHT VERIFIZIERBAR: alter Gemini-Platzhalter\n"
                    "11. Methodische Hinweise und Datenqualität\n"
                    "11.1 Datenstatus\nMethodik-Inhalt muss erhalten bleiben.\n"
                    "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL\n"
                )
                with redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(report, {"Offene Positionen+Check.csv": str(csv_path)})
                output_path = Path(output)
                self.assertEqual(output_path.name, f"Trading_Radar({datetime.date.today().isoformat()}).txt")
                self.assertTrue(output_path.is_file())
                saved = output_path.read_text(encoding="utf-8-sig")
                gate_spec = importlib.util.spec_from_file_location(
                    "trading_radar_gate_integration", ROOT / "trading_radar_report_gate.py"
                )
                gate_module = importlib.util.module_from_spec(gate_spec)
                gate_spec.loader.exec_module(gate_module)
                gate_errors = gate_module.validate_report(saved)
                tab2_errors = [
                    error for error in gate_errors
                    if "Tab-2" in error or "Geschlossene-Positionen-Abschnitt" in error
                ]
                self.assertEqual(tab2_errors, [], gate_errors)
                self.assertIn("OFFENE_POSITIONEN_QUELLANZAHL=2", saved)
                self.assertIn("OFFENE_POSITIONEN_ANZAHL=2", saved)
                self.assertIn("Alpha (AAA)", saved)
                self.assertIn("Beta (BBB)", saved)
                self.assertNotIn("Closed (CCC)", saved)
                self.assertIn("Ticker: OLD | Einstiegsdatum: 01.01.2019 | Ausstiegsdatum: 2019-01-01", saved)
                self.assertIn("Ticker: BADDATE | Einstiegsdatum: 02.01.2019 | Ausstiegsdatum: unbekannt", saved)
                closed_start = saved.index("10.5 Geschlossene Positionen")
                closed_end = saved.index("11. Methodische Hinweise und Datenqualität")
                closed_section = saved[closed_start:closed_end]
                self.assertIn("TAB-2-ANZAHL=51", closed_section)
                self.assertEqual(len(re.findall(r"(?m)^Quellzeile:\s+\d+\s+\|\s+Ticker:\s+\S+", closed_section)), 51)
                # Regression: alter Gemini-10.5-Inhalt muss vollständig weg,
                # der deterministische Quellenblock steht vor Abschnitt 11 und Status.
                self.assertNotIn("Ticker: STALE", saved)
                self.assertNotIn("alter Gemini-Platzhalter", saved)
                self.assertLess(saved.index("10.5 Geschlossene Positionen"), saved.index("11. Methodische Hinweise und Datenqualität"))
                self.assertLess(saved.index("10.5 Geschlossene Positionen"), saved.index("TRADING_RADAR_FACHLICH_FINAL="))
                self.assertIn("11.1 Datenstatus", saved)
                self.assertIn("Methodik-Inhalt muss erhalten bleiben.", saved)
                self.assertEqual(saved.count("10.5 Geschlossene Positionen"), 1)
                self.assertEqual(saved.count("TRADING_RADAR_FACHLICH_FINAL="), 1)
                self.assertIn("Portfolio-Gesamtperformance: NICHT VERFÜGBAR", saved)
                self.assertIn("Ø Positionsperformance: NICHT VERFÜGBAR", saved)
                self.assertEqual(output_path.parent, Path(temp_dir))
            finally:
                os.chdir(previous_cwd)


    def test_independent_radar_section_parser_accepts_middle_dot_and_markdown(self):
        radar = load_radar_module()
        required = (
            "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
            "4. Assetklassenvergleich", "5. Technische Kandidaten",
            "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
        )
        report = "\n\n".join(
            f"### {i} · {title}\nDieser Abschnitt enthält ausreichende konkrete Inhalte für die Vollständigkeitsprüfung."
            for i, title in enumerate((
                "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang",
            ), start=1)
        )
        parsed = radar._gemini_radar_abschnitte(report, required)
        self.assertEqual(set(parsed), set(required))
        self.assertIn("2 · Thesen-Update", parsed["2. Thesen-Update"])

    def test_independent_radar_section_parser_does_not_count_header_only_retry(self):
        radar = load_radar_module()
        required = (
            "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
            "4. Assetklassenvergleich", "5. Technische Kandidaten",
            "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
        )
        report = "\n\n".join(
            f"{i}. {title}\n"
            + ("\n" if title == "Thesen-Update" else "Dieser Abschnitt enthält ausreichende konkrete Inhalte für die Vollständigkeitsprüfung.\n")
            for i, title in enumerate((
                "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang",
            ), start=1)
        )
        original = "\n\n".join(
            f"{i}. {title}\nDieser Abschnitt enthält ausreichende konkrete Inhalte für die Vollständigkeitsprüfung."
            for i, title in enumerate((
                "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang",
            ), start=1)
            if title != "Thesen-Update"
        )
        merged, missing = radar._gemini_radar_abschnitte_zusammenfuehren(
            original, report, required, ["2. Thesen-Update"]
        )
        self.assertIsNotNone(merged)
        self.assertEqual(missing, ["2. Thesen-Update"])
        self.assertNotIn("2. Thesen-Update", radar._gemini_radar_abschnitte(merged, required))

    def test_report_gate_runs_on_final_normalized_text_before_final_status_is_written(self):
        # The authoritative gate must validate the exact report after all
        # scenario, identity, event, and predecessor-delta normalization.
        # Its temporary FINAL marker is only an input contract for the gate;
        # the persisted status is decided from the resulting findings.
        self.assertIn(
            'final_report_gate_input = text.rstrip() + "\\nTRADING_RADAR_FACHLICH_FINAL=FINAL\\n"',
            self.radar_source,
        )
        self.assertIn(
            "final_report_gate_findings = validate_trading_radar_report(\n"
            "                final_report_gate_input\n"
            "            )",
            self.radar_source,
        )
        self.assertNotIn(
            "final_report_gate_findings = _trading_radar_validate_report_with_dxy_audit(",
            self.radar_source,
        )
        self.assertIn(
            "_trading_radar_persist_dxy_validator_input_audit(persisted_report_text)",
            self.radar_source,
        )
        self.assertNotIn("validate_trading_radar_report(report_gate_input)", self.radar_source)
        predecessor_gate = self.radar_source.index(
            "for finding in _pruefe_trading_radar_vorberichtsausgabe("
        )
        final_report_gate = self.radar_source.index("final_report_gate_input = text.rstrip()")
        self.assertLess(predecessor_gate, final_report_gate)

    def test_finality_findings_are_written_to_github_log(self):
        self.assertIn("TRADING_RADAR_FINALITY_FINDINGS_COUNT=", self.radar_source)
        self.assertIn("TRADING_RADAR_FINALITY_FINDING=", self.radar_source)

    def test_report_finality_marker_is_unique_and_last_after_post_save_audits(self):
        radar = load_radar_module()
        report = (
            "Reportinhalt\n"
            "TRADING_RADAR_FACHLICH_FINAL=FINAL\n"
            "### Audit: OHLCV-Pending-Queue\n- Importstatus: COMPLETE\n"
        )
        finalized = radar._trading_radar_report_text_with_final_status_at_eof(
            report, "FINAL"
        )
        self.assertEqual(finalized.count("TRADING_RADAR_FACHLICH_FINAL="), 1)
        self.assertTrue(finalized.endswith("TRADING_RADAR_FACHLICH_FINAL=FINAL\n"))
        self.assertLess(
            finalized.index("### Audit: OHLCV-Pending-Queue"),
            finalized.index("TRADING_RADAR_FACHLICH_FINAL="),
        )
        downgraded = radar._trading_radar_report_text_with_final_status_at_eof(
            finalized, "NICHT_FINAL"
        )
        self.assertEqual(downgraded.count("TRADING_RADAR_FACHLICH_FINAL="), 1)
        self.assertTrue(downgraded.endswith("TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL\n"))

    def test_legacy_closed_section_cleanup_preserves_portfolio_rows_starting_at_12(self):
        radar = load_radar_module()
        report = (
            "10.5 Geschlossene Positionen\n"
            "TAB-2-ANZAHL=1\n"
            "12. American Lithium Corp. (5LA1.F) | Position\n"
            "13. Weitere Position\n"
            "11. Methodische Hinweise und Datenqualität\n"
        )
        cleaned = radar._trading_radar_remove_legacy_closed_section(report)
        self.assertNotIn("TAB-2-ANZAHL=1", cleaned)
        self.assertIn("12. American Lithium", cleaned)
        self.assertIn("13. Weitere Position", cleaned)

    def test_chapter_11_boundary_does_not_match_portfolio_position_eleven(self):
        radar = load_radar_module()
        pattern = re.compile(
            radar._TRADING_RADAR_CHAPTER_11_HEADING_PATTERN,
            re.IGNORECASE | re.MULTILINE,
        )
        report = (
            "10.5 Geschlossene Positionen\n"
            "TAB-2-ANZAHL=1\n"
            "11. American Lithium Corp. (5LA1.F) | Position\n"
            "12. Weitere Position\n"
            "11. Methodische Hinweise und Datenqualität\n"
            "11.1 Datenstatus\n"
        )
        matches = list(pattern.finditer(report))
        self.assertEqual(len(matches), 1)
        self.assertIn("11. Methodische Hinweise", matches[0].group(0))

        cleaned = radar._trading_radar_remove_legacy_closed_section(report)
        self.assertNotIn("TAB-2-ANZAHL=1", cleaned)
        self.assertIn("11. American Lithium", cleaned)
        self.assertIn("12. Weitere Position", cleaned)

    def test_independent_radar_retries_missing_section_and_writes_fallback_status(self):
        source = RADAR.read_text(encoding="utf-8")
        start = source.index("def _gemini_trading_radar_eigenstaendig(")
        end = source.index("\ndef gemini_auswertung_starten(", start)
        function = source[start:end]

        self.assertIn("_gemini_radar_targeted_retry_prompt", function)
        self.assertIn("_gemini_radar_run_targeted_retry", function)
        self.assertIn("Trading-Radar-Abschnittsretry-", function)
        self.assertIn("Trading-Radar-MAKROPHASE-Retry", function)
        self.assertIn("if radar_text and (missing or macro_errors):", function)
        self.assertIn("_gemini_fallback_status_datei(\"write\", fehlermeldung)", function)
        self.assertIn('_gemini_fallback_status_datei(\n                "write", f"{type(exc).__name__}: {exc}"', function)
        self.assertIn(
            "fehlende Pflichtabschnitte:",
            function,
            "Ein zweiter unvollstaendiger Gemini-Bericht muss nachvollziehbar diagnostiziert werden.",
        )

    def test_independent_radar_passes_loaded_tab2_block_to_report_writer(self):
        source = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
        text = source.read_text(encoding="utf-8")
        start = text.index("def _gemini_trading_radar_eigenstaendig(")
        end = text.index("\ndef gemini_auswertung_starten(", start)
        function = text[start:end]
        self.assertIn("global _GEMINI_GESCHLOSSENE_10_5_FINAL", function)
        self.assertIn(
            "_GEMINI_GESCHLOSSENE_10_5_FINAL = geschlossene_positionen_fakten or \"\"",
            function,
        )
        self.assertLess(
            function.index("_GEMINI_GESCHLOSSENE_10_5_FINAL = geschlossene_positionen_fakten or \"\""),
            function.index('prompt = """Du erstellst eine eigenstaendige Trading-Radar-Auswertung'),
        )


    def test_valid_tab2_overrides_model_non_final_marker_after_deterministic_validation(self):
        radar = load_radar_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            os.chdir(temp_dir)
            try:
                csv_path = Path(temp_dir) / "Offene Positionen+Check.csv"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.DictWriter(
                        handle, delimiter=";",
                        fieldnames=["Name", "Ticker", "Status", "Einstieg", "Einstiegsdatum", "Stop"],
                    )
                    writer.writeheader()
                    writer.writerow({
                        "Name": "Alpha", "Ticker": "AAA", "Status": "Offen",
                        "Einstieg": "10", "Einstiegsdatum": "01.01.2026", "Stop": "9",
                    })
                radar._GEMINI_TRADING_RADAR_ONLY_MODE = True
                radar._GEMINI_TRADING_RADAR_STATUS = "EIGENSTAENDIG_ERZEUGT"
                # Production now requires the pre-Gemini frozen package; this
                # isolated report-save test supplies its already-frozen handle.
                radar._TRADING_RADAR_FROZEN_MARKET_FETCHER = lambda _symbols: None
                radar._TRADING_RADAR_FROZEN_MARKET_AS_OF_TIME = "2026-10-27T00:00:00+00:00"
                radar._GEMINI_GESCHlossene_10_5_FINAL = ""
                radar._GEMINI_GESCHLOSSENE_10_5_FINAL = (
                    "TAB-2-ANZAHL=1\nTAB-2-QUELLE=Geschlossene Positionen\n"
                    "Quellzeile: 3 | Ticker: AAA | Einstiegsdatum: 01.02.2026 | Status: Verkauft"
                )
                report_parts = []
                for i, title in enumerate([
                    "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
                    "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang"
                ], start=1):
                    if i == 1:
                        body = "Das Marktregime und das Marktbild bleiben selektiv."
                    elif i == 2:
                        body = "Gegenbelege, alternative Szenarien und beobachtbare Trigger werden geprüft."
                    elif i == 3:
                        body = (
                            "- Ereignis: Testtermin\n  Datum: 2026-10-28\n"
                            "  Quelle: https://www.bls.gov/schedule/news_release/cpi.htm\n"
                            "  Uhrzeit: 10:00\n  Zeitzone: UTC"
                        )
                    elif i == 4:
                        body = "Relative Stärke und Kapitalrotation divergieren zwischen Segmenten."
                    elif i == 5:
                        body = "Keine technischen Kandidaten; Watchlist geprüft."
                    else:
                        body = "Ausreichend dokumentierter Abschnittsinhalt und Prüfkontext. " * 2
                    report_parts.append(f"{i}. {title}\n{body}")
                report = "\n".join(report_parts) + "\nTRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL\n"
                def fake_market_snapshot(text, **_fetchers):
                    self.assertIs(_fetchers.get("fetcher"), radar._TRADING_RADAR_FROZEN_MARKET_FETCHER)
                    self.assertEqual(_fetchers.get("as_of_time"), radar._TRADING_RADAR_FROZEN_MARKET_AS_OF_TIME)
                    evidence = (
                        "\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
                        "**Live-Marktbelege (Yahoo Finance; Schlusskurse, keine Prognose):**\n"
                        "- Index S&P 500 (^GSPC): letzter Schluss 6800.00; 1M +1.20%; 3M +4.20%.\n"
                        "- Index Nasdaq Composite (^IXIC): letzter Schluss 23000.00; 1M +2.20%; 3M +6.20%.\n"
                        "- Volatilität VIX: 18.20\n- Dollar-Proxy DXY (DX-Y.NYB): 99.20\n"
                        "- US-10J-Rendite (^TNX): 4.10%\n- Marktbreite-Proxy: 7/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt.\n"
                        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
                    )
                    return text.replace("2. Thesen-Update", evidence + "2. Thesen-Update"), []
                with patch("historical_ohlcv.audit_snapshot", return_value={
                    "status": "complete", "checked_at": "2026-10-27T00:00:00+00:00",
                    "universe_count": 1, "covered_count": 1, "missing_tickers": [],
                    "stale_tickers": [], "invalid_ohlcv_tickers": [], "affected_candidates": [],
                     "candidate_mapping_complete": True, "candidate_impact": "none_detected_in_checked_candidates",
                    "quality_status_counts": {"VALID": 1, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 1},
                    "quality_status_by_ticker": {"AAA": "VALID"},
                }), patch.object(radar, "append_live_market_snapshot", side_effect=fake_market_snapshot), patch.object(radar, "validate_trading_radar_report", return_value=[]), redirect_stdout(StringIO()):
                    output = radar.speichere_ergebnis(
                        report, {"Offene Positionen+Check.csv": str(csv_path)}
                    )
                saved = Path(output).read_text(encoding="utf-8-sig")
                self.assertIn("TAB-2-ANZAHL=1", saved)
                self.assertIn("TAB-2-QUELLE=Geschlossene Positionen", saved)
                self.assertRegex(saved, r"(?m)^TAB-2-EXPORT-SHA256=[0-9a-f]{64}$")
                self.assertTrue(saved.rstrip().endswith("TRADING_RADAR_FACHLICH_FINAL=FINAL"))
            finally:
                os.chdir(previous_cwd)



    def test_unicode_word_boundary_does_not_split_german_verfuegbar_suffix(self):
        source = Path(__file__).resolve().parents[1].joinpath("Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
        self.assertIn(r"(?<![\w])", source)
        self.assertIn('"BIP", "GDP", "NFP", "CPI", "PCE", "PMI", "ISM", "ADP"', source)

    def test_ohlcv_appendix_uses_structured_audit_and_never_invents_full_coverage(self):
        module = load_radar_module()
        original = getattr(module, "_TRADING_RADAR_OHLCV_AUDIT", None)
        had_original = hasattr(module, "_TRADING_RADAR_OHLCV_AUDIT")
        try:
            if had_original:
                delattr(module, "_TRADING_RADAR_OHLCV_AUDIT")
            text = "8. Daten-/Prüfanhang\nOHLCV-Abdeckung: vollständig für alle Quellen.\n\n9. Weitere Daten"
            result = module._trading_radar_ohlcv_abschnitt8_aktualisieren(text)
            # The current implementation reports the concrete unavailable state
            # and the actual reason; do not require the obsolete label
            # "NICHT VERIFIZIERBAR".
            self.assertIn("Status=unavailable", result)
            self.assertIn("OHLCV-Datenbank fehlt: historical_ohlcv.sqlite", result)
            self.assertIn("Betroffene Setups bis zur Datenprüfung nicht freigeben", result)
            self.assertIn("Kandidatenwirkung nicht als uneingeschränkt bestätigt", result)
            self.assertNotIn("OHLCV-Abdeckung: vollständig", result)
            self.assertNotIn("keine fehlenden oder veralteten OHLCV-Daten", result)
        finally:
            if had_original:
                module._TRADING_RADAR_OHLCV_AUDIT = original
            elif hasattr(module, "_TRADING_RADAR_OHLCV_AUDIT"):
                delattr(module, "_TRADING_RADAR_OHLCV_AUDIT")

    def test_ohlcv_appendix_reports_actual_gaps_and_affected_candidates(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "gaps", "checked_at": "2026-10-26T12:00:00Z",
            "universe_count": 10, "covered_count": 8,
            "missing_tickers": ["ABC", "XYZ"], "stale_tickers": ["DEF"],
            "affected_candidates": ["ABC", "DEF"],
        }
        try:
            result = module._trading_radar_ohlcv_abschnitt8_aktualisieren(
                "8. Daten-/Prüfanhang\nOHLCV-Abdeckung: vollständig.\n\n9. Weitere Daten"
            )
            self.assertIn("8/10 Symbole abgedeckt", result)
            self.assertIn("fehlende OHLCV-Daten: ABC, XYZ", result)
            self.assertIn("veraltete OHLCV-Daten: DEF", result)
            self.assertIn("konkret betroffene Kandidaten: ABC, DEF", result)
            self.assertNotIn("OHLCV-Abdeckung: vollständig.", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_ohlcv_complete_claim_requires_matching_counts_and_no_gaps(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "complete", "checked_at": "2026-10-26T12:00:00Z",
            "universe_count": 10, "covered_count": 10,
            "missing_tickers": [], "stale_tickers": [], "affected_candidates": [],
            "invalid_ohlcv_tickers": [],
            "quality_status_counts": {"VALID": 10, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 10},
            "quality_status_by_ticker": {f"T{i}": "VALID" for i in range(10)},
            "candidate_impact": "none_detected_in_checked_candidates",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("OHLCV-Abdeckung: vollständig (10/10 geprüfte Symbole)", result)
            self.assertIn("OHLCV-Qualitätsstatus: VALID=10, MISSING=0, STALE=0, INVALID=0; Summe=10/10.", result)
            self.assertIn("Kandidaten nicht eingeschränkt", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_ohlcv_appendix_reads_persistent_database_audit_when_no_override(self):
        module = load_radar_module()
        original = getattr(module, "_TRADING_RADAR_OHLCV_AUDIT", None)
        had_original = hasattr(module, "_TRADING_RADAR_OHLCV_AUDIT")
        if had_original:
            delattr(module, "_TRADING_RADAR_OHLCV_AUDIT")
        try:
            with patch(
                "historical_ohlcv.audit_snapshot",
                return_value={
                    "status": "gaps", "checked_at": "2026-10-26T12:00:00Z",
                    "universe_count": 10, "covered_count": 9,
                    "missing_tickers": ["ABC"], "stale_tickers": ["DEF"],
                    "affected_candidates": [],
                    "candidate_impact": "not_individually_mapped",
                },
            ):
                result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("9/10 Symbole abgedeckt", result)
            self.assertIn("fehlende OHLCV-Daten: ABC", result)
            self.assertIn("veraltete OHLCV-Daten: DEF", result)
            self.assertIn("einzelne Kandidaten sind in diesem Universumsnachweis nicht zuordenbar", result)
        finally:
            if had_original:
                module._TRADING_RADAR_OHLCV_AUDIT = original
            elif hasattr(module, "_TRADING_RADAR_OHLCV_AUDIT"):
                delattr(module, "_TRADING_RADAR_OHLCV_AUDIT")

class TradingRadarCandidateSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.radar = load_radar_module()

    def test_candidate_extraction_uses_explicit_ticker_column_only(self):
        report = (
            "5. Technische Kandidaten\n"
            "BIP und NFP werden im Fliesstext erwaehnt; MSCI World ist Benchmark.\n"
            "| Ticker | Setup | Risiko |\n"
            "|---|---|---|\n"
            "| AAPL | Breakout | mittel |\n"
            "| CME | Pullback | niedrig |\n"
            "6. Portfolio & Risiko\n"
        )
        self.assertEqual(
            self.radar._trading_radar_kandidaten_aus_abschnitt5(report),
            ["AAPL", "CME"],
        )

    def test_candidate_extraction_requires_explicit_source(self):
        report = (
            "5. Technische Kandidaten\n"
            "AAPL ist interessant; CME Group und MSCI World werden diskutiert.\n"
            "6. Portfolio & Risiko\n"
        )
        self.assertEqual(
            self.radar._trading_radar_kandidaten_aus_abschnitt5(report), []
        )

    def test_no_structured_candidate_source_cannot_emit_positive_ohlcv_clearance(self):
        report = (
            "5. Technische Kandidaten\n"
            "BIP und NFP werden im Fliesstext erwaehnt; MSCI World ist Benchmark.\n"
            "6. Portfolio & Risiko\n"
        )
        fake_audit = types.ModuleType("historical_ohlcv")

        def audit_snapshot(candidate_tickers, explicit_no_candidates=False):
            self.assertEqual(candidate_tickers, [])
            self.assertFalse(explicit_no_candidates)
            return {
                "status": "complete",
                "checked_at": "2026-10-26T12:00:00Z",
                "universe_count": 10,
                "covered_count": 10,
                "missing_tickers": [],
                "stale_tickers": [],
                "invalid_ohlcv_tickers": [],
                "affected_candidates": [],
                "candidate_impact": "candidate_mapping_incomplete",
                "candidate_mapping_complete": False,
            }

        fake_audit.audit_snapshot = audit_snapshot
        original = sys.modules.get("historical_ohlcv")
        had_global = hasattr(self.radar, "_TRADING_RADAR_OHLCV_AUDIT")
        original_global = getattr(self.radar, "_TRADING_RADAR_OHLCV_AUDIT", None)
        try:
            sys.modules["historical_ohlcv"] = fake_audit
            if had_global:
                delattr(self.radar, "_TRADING_RADAR_OHLCV_AUDIT")
            block = self.radar._trading_radar_ohlcv_nachweisblock(report)
            self.assertNotIn("Kandidaten nicht eingeschränkt", block)
            self.assertNotIn("keine fehlenden oder veralteten OHLCV-Daten", block)
            self.assertIn("Kandidaten", block)
        finally:
            if original is None:
                sys.modules.pop("historical_ohlcv", None)
            else:
                sys.modules["historical_ohlcv"] = original
            if had_global:
                self.radar._TRADING_RADAR_OHLCV_AUDIT = original_global

class TradingRadarHistoricalOnlyOHLCVReportTests(unittest.TestCase):
    def test_historical_only_anomalies_are_reported_but_do_not_block_current_candidate_status(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "complete", "checked_at": "2026-10-27T12:00:00Z",
            "universe_count": 802, "covered_count": 802,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": ["BC8.DE", "BOSS.DE"],
            "recent_invalid_ohlcv_tickers": [],
            "historical_only_invalid_ohlcv_tickers": ["BC8.DE", "BOSS.DE"],
            "quality_status_counts": {"VALID": 802, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 802},
            "quality_status_by_ticker": {**{f"V{i}": "VALID" for i in range(800)}, "BAD1": "VALID", "BAD2": "VALID"},
            "historical_only_invalid_ohlcv_ticker_count": 2,
            "historical_only_invalid_ohlcv_candle_count": 5953,
            "affected_candidates": [],
            "candidate_impact": "none_detected_in_checked_candidates",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("OHLCV-Abdeckung: vollständig (802/802 geprüfte Symbole)", result)
            self.assertIn("Kandidaten nicht eingeschränkt", result)
            self.assertIn("Bekannter historischer INVALID-Bestand außerhalb des 90-Tage-Fensters", result)
            self.assertIn("2 Ticker / 5953 Kerzen", result)
            self.assertIn("keine pauschale Sperre aktueller Handelssignale", result)
            self.assertNotIn("BC8.DE, BOSS.DE", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_recent_trading_day_gaps_prevent_complete_claim_and_are_reported(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "gaps", "checked_at": "2026-11-05T12:00:00Z",
            "universe_count": 1, "covered_count": 1,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": [], "recent_invalid_ohlcv_tickers": [],
            "historical_only_invalid_ohlcv_tickers": [],
            "recent_gap_tickers": ["AAPL"],
            "historical_only_gap_tickers": [],
            "calendar_unverified_tickers": [],
            "quality_status_counts": {"VALID": 1, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 1},
            "quality_status_by_ticker": {"AAPL": "VALID"},
            "affected_candidates": ["AAPL"],
            "candidate_impact": "affected_candidates_detected",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("Status=gaps", result)
            self.assertIn("fehlende Handelstage im jüngsten 90-Tage-Fenster: AAPL", result)
            self.assertIn("konkret betroffene Kandidaten: AAPL", result)
            self.assertNotIn("Kandidaten nicht eingeschränkt", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_historical_only_trading_day_gaps_are_documented_without_current_block(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "complete", "checked_at": "2026-11-05T12:00:00Z",
            "universe_count": 1, "covered_count": 1,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": [], "recent_invalid_ohlcv_tickers": [],
            "historical_only_invalid_ohlcv_tickers": [],
            "recent_gap_tickers": [],
            "historical_only_gap_tickers": ["AAPL"],
            "calendar_unverified_tickers": [],
            "quality_status_counts": {"VALID": 1, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 1},
            "quality_status_by_ticker": {"AAPL": "VALID"},
            "affected_candidates": [],
            "candidate_impact": "none_detected_in_checked_candidates",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("OHLCV-Abdeckung: vollständig (1/1 geprüfte Symbole)", result)
            self.assertIn("Historische Handelstagslücken außerhalb des 90-Tage-Fensters: AAPL", result)
            self.assertIn("Kandidaten nicht eingeschränkt", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_partial_historical_calendar_coverage_is_documented_without_current_gap_claim(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "complete", "checked_at": "2026-11-05T12:00:00Z",
            "universe_count": 1, "covered_count": 1,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": [], "recent_invalid_ohlcv_tickers": [],
            "historical_only_invalid_ohlcv_tickers": [],
            "recent_gap_tickers": [], "historical_only_gap_tickers": [],
            "calendar_unverified_tickers": [],
            "calendar_coverage_incomplete_tickers": ["SAP.DE"],
            "quality_status_counts": {"VALID": 1, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 1},
            "quality_status_by_ticker": {"SAP.DE": "VALID"},
            "affected_candidates": [],
            "candidate_impact": "none_detected_in_checked_candidates",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("OHLCV-Abdeckung: vollständig (1/1 geprüfte Symbole)", result)
            self.assertIn("Kalender-Historie vor dem jeweiligen unterstützten Startdatum nicht vollständig prüfbar: SAP.DE", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_unknown_trading_calendar_prevents_complete_claim(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "gaps", "checked_at": "2026-11-05T12:00:00Z",
            "universe_count": 1, "covered_count": 1,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": [], "recent_invalid_ohlcv_tickers": [],
            "historical_only_invalid_ohlcv_tickers": [],
            "recent_gap_tickers": [],
            "historical_only_gap_tickers": [],
            "calendar_unverified_tickers": ["ABC.UNKNOWN"],
            "quality_status_counts": {"VALID": 1, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 1},
            "quality_status_by_ticker": {"ABC.UNKNOWN": "VALID"},
            "affected_candidates": ["ABC.UNKNOWN"],
            "candidate_impact": "affected_candidates_detected",
            "candidate_mapping_complete": True,
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("Handelskalender nicht verifiziert: ABC.UNKNOWN", result)
            self.assertNotIn("Kandidaten nicht eingeschränkt", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT

    def test_recent_anomalies_still_prevent_complete_claim(self):
        module = load_radar_module()
        module._TRADING_RADAR_OHLCV_AUDIT = {
            "status": "gaps", "checked_at": "2026-10-27T12:00:00Z",
            "universe_count": 802, "covered_count": 802,
            "missing_tickers": [], "stale_tickers": [],
            "invalid_ohlcv_tickers": ["BC8.DE"],
            "recent_invalid_ohlcv_tickers": ["BC8.DE"],
            "historical_only_invalid_ohlcv_tickers": [],
            "affected_candidates": ["BC8.DE"],
        }
        try:
            result = module._trading_radar_ohlcv_nachweisblock()
            self.assertIn("Status=gaps", result)
            self.assertIn("ungültige OHLCV-Felder im jüngsten 90-Tage-Fenster: BC8.DE", result)
            self.assertNotIn("Kandidaten nicht eingeschränkt", result)
        finally:
            del module._TRADING_RADAR_OHLCV_AUDIT



def test_pre_scan_ohlcv_failure_is_a_mandatory_finality_finding():
    module = load_radar_module()
    all_success = {
        "OHLCV_PRE_SCAN_UPDATE": "success",
        "OHLCV_PRE_SCAN_COVERAGE": "success",
        "OHLCV_PRE_SCAN_POSITION_SYNC": "success",
        "OHLCV_PRE_SCAN_POSITION_VERIFY": "success",
    }
    assert module._ohlcv_pre_scan_findings(all_success) == []

    failed_update = dict(all_success, OHLCV_PRE_SCAN_UPDATE="failure")
    findings = module._ohlcv_pre_scan_findings(failed_update)
    assert findings == ["OHLCV-Pre-Scan-Datenbankupdate nicht erfolgreich: failure"]

    missing_coverage = dict(all_success, OHLCV_PRE_SCAN_COVERAGE="missing")
    assert "OHLCV-Pre-Scan-Coverage nicht erfolgreich: missing" in module._ohlcv_pre_scan_findings(missing_coverage)


def test_final_ohlcv_persistence_outcomes_are_wired_into_radar_gate():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
    runner = (root / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert "OHLCV_FINAL_SYNC:" in workflow
    assert "OHLCV_RELEASE_PERSISTENCE:" in workflow
    assert "OHLCV_QUEUE_IMPORT:" in workflow
    assert "OHLCV_PRE_SCAN_UPDATE:" in workflow
    assert "run: python historical_ohlcv.py update --strict" in workflow
    assert "OHLCV_PRE_SCAN_COVERAGE:" in workflow
    assert "OHLCV_PRE_SCAN_POSITION_SYNC:" in workflow
    assert "OHLCV_PRE_SCAN_POSITION_VERIFY:" in workflow
    assert "TRADING_RADAR_OHLCV_QUEUE_GATE:" in workflow
    assert "OHLCV_CACHE_PERSISTENCE:" not in workflow
    assert "TRADING_RADAR_OHLCV_PERSISTENCE_GATE=FAIL" in runner
    assert '"OHLCV-Pre-Scan-Datenbankupdate": environ.get("OHLCV_PRE_SCAN_UPDATE"' in runner
    assert '"OHLCV-Pre-Scan-Coverage": environ.get("OHLCV_PRE_SCAN_COVERAGE"' in runner
    assert '"OHLCV-Pre-Scan-Positionsuniversum": environ.get("OHLCV_PRE_SCAN_POSITION_SYNC"' in runner
    assert '"OHLCV-Pre-Scan-Positionshistorien": environ.get("OHLCV_PRE_SCAN_POSITION_VERIFY"' in runner
    assert "TRADING_RADAR_OHLCV_QUEUE_GATE=" in runner
    assert 'details = queue_payload.get("errors")' in runner
    assert "if details:" in runner
    assert 'queue_payload.get("active_runs_detected") != 0' in runner
    assert 'queue_payload.get("tickers_added") != 0' in runner
    assert 'queue_payload.get("repository") != expected_repo' in runner
    assert 'queue_payload.get("branch") != expected_branch' in runner
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in runner
    assert "Audit: finale OHLCV-Synchronisierung und Persistenz" in runner


def test_final_ohlcv_sync_registers_current_positions_before_full_update():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "main.yml").read_text(encoding="utf-8")
    start = workflow.index("id: ohlcv-final-sync")
    end = workflow.index("- name: Finale OHLCV-Datenbank", start)
    block = workflow[start:end]

    register = "python historical_ohlcv.py sync-open-positions --positions-file Offene_Positionen.csv"
    update = "python historical_ohlcv.py update --strict"
    assert register in block
    assert update in block
    assert block.index(register) < block.index(update)
    assert "position_sync_rc=$?" in block
    assert "--refresh-current-session-gaps" in block
    assert "for attempt in 1 2 3; do" in block
    assert "OHLCV_OPEN_POSITION_REFRESH_RETRY=${attempt}/3" in block
    assert "session_refresh_output" in block
    assert "HIST-OHLCV-SESSION-REFRESH: requested=[0-9]+ stale=[1-9][0-9]*" in block
    assert "sleep 45" in block
    assert "position_sync_rc=$retry_sync_rc" in block
    assert 'if [ "$retry_sync_rc" -ne 0 ]; then' not in block
    assert '"position_sync_exit=${position_sync_rc}"' in block
    assert 'position_sync=${position_sync_rc}' in block
    assert '[ "$position_sync_rc" -eq 0 ]' in block


class TradingRadarMatrixCorrectionTests(unittest.TestCase):
    """Regressionen für die verbindliche Run-51508172544-Korrekturmatrix."""

    @classmethod
    def setUpClass(cls):
        from trading_radar_quality_repairs import (
            synchronize_authoritative_tips_claims,
            synchronize_authoritative_sector_rs_claims,
            deduplicate_finality_findings,
            build_dxy_validator_input_audit,
        )
        cls.sync_tips = staticmethod(synchronize_authoritative_tips_claims)
        cls.sync_rs = staticmethod(synchronize_authoritative_sector_rs_claims)
        cls.dedupe = staticmethod(deduplicate_finality_findings)
        cls.dxy_audit = staticmethod(build_dxy_validator_input_audit)

    MACRO = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | "
        "STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    REPORT = """1. Gesamtmarkt und Marktregime
Marktregime-Datenstichtag: 2026-12-23
Haupthese: Ein restriktives Umfeld mit 10Y-TIPS-Realzins (FRED: DFII10) von 2.81% (Datenstand: 2026-12-16).
Stärkste Belege: Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16); stabile Sektor-Relative-Stärke bei Basiskonsumgüter-ETF (XLP) (+13.76% 3M-RS) und Gesundheit-ETF (XLV) (+10.62% 3M-RS, Quelle: Yahoo Finance, Datenstichtag: 2026-12-16).
MAKROPHASE
Kurzbegründung: Reale Zinsen (10Y TIPS bei 2.81%) stützen ein restriktives Umfeld.
Stützende Evidenz: Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16).
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY; 1M=21 vorherige gemeinsame Sitzungen, 3M=63):
Gemeinsamer Datenstichtag: 2026-12-23T00:00:00+00:00 (XNYS)
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS +1.43%; 3M-RS +3.04% (Quelle: Yahoo Finance Adj Close; Datenstichtag: 2026-12-23)
- Basiskonsum-ETF (XLP) 1M-RS -3.19%; 3M-RS +13.76% (Quelle: Yahoo Finance Adj Close; Datenstichtag: 2026-12-23)
- Gesundheit-ETF (XLV) 1M-RS -1.39%; 3M-RS +10.62% (Quelle: Yahoo Finance Adj Close; Datenstichtag: 2026-12-23)
3. Thesen, Szenarien und Vorschau
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50% (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16)
Historischer Vergleich: XLE 3M-RS -2.50% am 2026-12-16.
Thesenregister – kompakte Übersicht:
- Belege: Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16)
- Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50% (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16)
TRADING_RADAR_THESIS_JSON
{"data_cutoff":"2026-12-23T00:00:00+00:00","theses":[{"thesis_id":"T1","evidence":"Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16)","counter_evidence":"Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50% (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16)"}]}
"""

    def test_tips_current_claims_and_json_are_synchronized_but_history_is_preserved(self):
        repaired, findings = self.sync_tips(self.REPORT, self.MACRO)
        repaired = self.sync_rs(repaired)
        self.assertEqual(findings, [])
        self.assertIn("2.86 %", repaired)
        self.assertNotIn("2.81%", repaired.replace(
            "Historischer Vergleich: XLE 3M-RS -2.50% am 2026-12-16.", ""
        ))
        self.assertIn("Quelle: FRED DFII10, Datenstand: 2026-12-22", repaired)
        self.assertIn(
            '"evidence":"Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.86 %',
            repaired,
        )
        self.assertIn(
            '"counter_evidence":"Energie-ETF (XLE) 3M-Relative-Stärke bei +3.04 %',
            repaired,
        )
        tips_line = next(line for line in repaired.splitlines() if "Stärkste Belege:" in line)
        sector_line = next(line for line in repaired.splitlines() if "Sektor-RS-Belege:" in line)
        self.assertNotIn("(XLP)", tips_line)
        self.assertNotIn("(XLV)", tips_line)
        self.assertIn("Datenstichtag: 2026-12-23", sector_line)
        self.assertIn(
            "Historischer Vergleich: XLE 3M-RS -2.50% am 2026-12-16.",
            repaired,
        )

    def test_tips_fails_closed_without_real_source_valid_cutoff_or_matching_period(self):
        self.assertEqual(
            self.sync_tips(self.REPORT, self.MACRO.replace("STATUS=REAL", "STATUS=PROXY"))[0],
            self.REPORT,
        )
        no_cutoff = self.REPORT.replace("Marktregime-Datenstichtag: 2026-12-23", "")
        self.assertEqual(self.sync_tips(no_cutoff, self.MACRO)[0], no_cutoff)
        future = self.MACRO.replace("2026-12-22", "2026-12-24")
        self.assertEqual(self.sync_tips(self.REPORT, future)[0], self.REPORT)

    def test_tips_updates_unprovenanced_current_claim_from_valid_authoritative_macro_source(self):
        report = (
            "Marktregime-Datenstichtag: 2026-12-23\n"
            "Makrophasen-Kurzbegründung: 10Y TIPS bei 2.81%.\n"
        )
        repaired, findings = self.sync_tips(report, self.MACRO)
        self.assertEqual(findings, [])
        self.assertIn(
            "10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)",
            repaired,
        )

    def test_tips_synchronization_does_not_rewrite_unrelated_foreign_metrics(self):
        report = self.REPORT + "\nUnrelated CPI metric: 2.81% (Quelle: CPI source, Datenstand: 2026-12-16).\n"
        repaired, findings = self.sync_tips(report, self.MACRO)
        self.assertEqual(findings, [])
        self.assertIn("Unrelated CPI metric: 2.81% (Quelle: CPI source, Datenstand: 2026-12-16).", repaired)
        self.assertIn("10Y-TIPS-Realzins", repaired)

    def test_missing_xlc_xlre_matrix_values_never_reuse_stale_numeric_rs(self):
        report = self.REPORT.replace(
            "- Energie-ETF (XLE)",
            "- Kommunikation-ETF (XLC) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR (kein gemeinsamer Adj-Close-Stichtag)\n"
            "- Immobilien-ETF (XLRE) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR (kein gemeinsamer Adj-Close-Stichtag)\n"
            "- Energie-ETF (XLE)",
        )
        report = report.replace(
            "Gegenbelege: Energie-ETF",
            "Aktuelle RS: Kommunikation (XLC) 3M-RS +5.00%; Immobilien (XLRE) 3M-RS -2.00%; Datenstichtag: 2026-12-16.\n"
            "Historischer Vergleich: XLC 3M-RS +5.00% am 2026-12-16.\n"
            "Gegenbelege: Energie-ETF",
        )
        repaired = self.sync_rs(report)
        self.assertIn("Kommunikation (XLC) 3M-RS NICHT VERFÜGBAR", repaired)
        self.assertIn("Immobilien (XLRE) 3M-RS NICHT VERFÜGBAR", repaired)
        self.assertNotIn("Aktuelle RS: Kommunikation (XLC) 3M-RS +5.00%", repaired)
        self.assertNotIn("Immobilien (XLRE) 3M-RS -2.00%", repaired)
        self.assertIn("Historischer Vergleich: XLC 3M-RS +5.00% am 2026-12-16.", repaired)

    def test_tips_refreshes_provenance_even_when_numeric_value_is_unchanged(self):
        report = (
            "Marktregime-Datenstichtag: 2026-12-23\n"
            "Stützende Evidenz: Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.86% "
            "(Quelle: FRED DFII10, Datenstand: 2026-12-16).\n"
        )
        repaired, findings = self.sync_tips(report, self.MACRO)
        self.assertEqual(findings, [])
        self.assertIn("2.86 %", repaired)
        self.assertIn("Datenstand: 2026-12-22", repaired)
        self.assertNotIn("Datenstand: 2026-12-16", repaired)

    def test_sector_rs_claims_follow_matrix_values_dates_and_json(self):
        repaired = self.sync_rs(self.REPORT)
        self.assertIn("Energie-ETF (XLE) 3M-Relative-Stärke bei +3.04 %", repaired)
        self.assertNotIn("XLE) 3M-Relative-Stärke bei -2.50%", repaired)
        self.assertIn("XLP) (+13.76 % 3M-RS", repaired)
        self.assertIn("XLV) (+10.62 % 3M-RS", repaired)
        self.assertIn("Datenstichtag: 2026-12-23", repaired)
        self.assertIn(
            '"counter_evidence":"Energie-ETF (XLE) 3M-Relative-Stärke bei +3.04 %',
            repaired,
        )
        self.assertIn("Historischer Vergleich: XLE 3M-RS -2.50% am 2026-12-16.", repaired)

    def test_sector_rs_source_follows_canonical_matrix_provider(self):
        alpaca_matrix = self.REPORT.replace(
            "Quelle: Yahoo Finance Adj Close", "Quelle: Alpaca Adjustment.ALL"
        )
        repaired = self.sync_rs(alpaca_matrix)
        self.assertIn("Quelle: Alpaca Adjustment.ALL", repaired)
        self.assertIn("Energie-ETF (XLE) 3M-Relative-Stärke bei +3.04 %", repaired)
        self.assertIn("Datenstichtag: 2026-12-23", repaired)

    def test_finding_deduplication_preserves_every_occurrence_and_normalizes_date(self):
        repeated = (
            "Finales Report-Gate: M-11-DXY: Widersprüchliche DXY-Werte für denselben "
            "Datenstichtag 2026-12-23: [106.62, 106.25]."
        )
        findings = [
            repeated,
            "Finales Fünfteil-Gate: M-11-DXY: Widersprüchliche DXY-Werte für denselben Datenstichtag 2026-12-23: [106.62, 106.25].",
            "Berichtskonsistenz: DXY-Konflikt für 2026-12-23.",
            "Market-First: DXY-Konflikt am 23.12.2026.",
            repeated,
            "Finales Report-Gate: S&P 500 Snapshot fehlt.",
        ]
        grouped = self.dedupe(findings)
        dxy = [item for item in grouped if "DXY" in item]
        self.assertEqual(len(dxy), 1)
        self.assertIn("Fundstellen (5)", dxy[0])
        for original in findings[:5]:
            self.assertIn(original, dxy[0])
        self.assertEqual(dxy[0].count(repeated), 3)
        self.assertEqual(len(grouped), 2)

    def test_dxy_audit_records_exact_hash_section_line_source_and_instrument(self):
        validator_input = (
            "1. Gesamtmarkt und Marktregime\n"
            "DXY (DX-Y.NYB) bei 106.62 (Datenstichtag: 2026-12-23); Quelle: Yahoo Finance\n"
            "DXY (DX-Y.NYB) bei 106.62 (Datenstichtag: 2026-12-23); Quelle: Yahoo Finance\n"
            "DXY (DX-Y.NYB): 106.25 (Datenstichtag: 2026-12-23); Quelle: Yahoo Finance\n"
            "DXY (DX-Y.NYB): 106.25 (Datenstichtag: 2026-12-23); Quelle: Yahoo Finance\n"
            "DXY (DX-Y.NYB): 106.25 (Datenstichtag: 2026-12-23); Quelle: Yahoo Finance\n"
            "DX=F Future: 106.50 (Datenstichtag: 2026-12-23)\n"
            "UUP ETF: 26.00 (Datenstichtag: 2026-12-23)\n"
        )
        audit = self.dxy_audit(validator_input)
        raw = validator_input.encode("utf-8")
        self.assertEqual(audit["byte_length"], len(raw))
        self.assertEqual(audit["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual([row["line"] for row in audit["dxy_observations"]], [2, 3, 4, 5, 6])
        self.assertEqual(
            [row["value"] for row in audit["dxy_observations"]],
            ["106.62", "106.62", "106.25", "106.25", "106.25"],
        )
        self.assertTrue(all(row["date"] == "2026-12-23" for row in audit["dxy_observations"]))
        self.assertTrue(all(row["source"] == "Yahoo Finance" for row in audit["dxy_observations"]))
        self.assertEqual(audit["dxy_observations"][0]["section"], "1. Gesamtmarkt und Marktregime")
        self.assertTrue(all(row["instrument"] == "DX-Y.NYB" for row in audit["dxy_observations"]))

if __name__ == "__main__":
    unittest.main(verbosity=2)
