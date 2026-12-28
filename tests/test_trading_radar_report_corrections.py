import ast
import datetime
import math
import re
import unittest
from pathlib import Path

from trading_radar_five_part import public_section_matches


ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "Trading_Radar_Alleinauswertung.py"


def load_correction_helpers():
    source = GENERATOR.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(GENERATOR))
    names = {
        "_trading_radar_index_delta_datenstand_synchronisieren",
        "_trading_radar_relative_staerke_matrix_duplikate_bereinigen",
        "_trading_radar_relative_staerke_matrix_kanonischen_block",
        "_trading_radar_thesenregister_nachweis_text",
        "_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren",
        "_trading_radar_sp500_delta_live_snapshot_synchronisieren",
        "_trading_radar_false_rs_entity_expansion_normalisieren",
    }
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    namespace = {"re": re, "datetime": datetime, "math": math, "_trading_radar_public_section_matches": public_section_matches}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GENERATOR), "exec"), namespace)
    return namespace, {node.name: node for node in nodes}


class TradingRadarReportCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers, cls.nodes = load_correction_helpers()

    def test_current_index_delta_date_uses_completed_matrix_session_and_preserves_history(self):
        line = (
            '1. [GEÄNDERT] S&P 500 (^GSPC) (Datenstand 2026-12-13) '
            '(Vorher: "Datenstand 2026-12-10" → '
            'Nachher: "Datenstand 2026-12-13").'
        )
        result = self.helpers["_trading_radar_index_delta_datenstand_synchronisieren"](
            line, "2026-12-11"
        )
        self.assertIn('(Datenstand 2026-12-11)', result)
        self.assertIn('Vorher: "Datenstand 2026-12-10"', result)
        self.assertIn('Nachher: "Datenstand 2026-12-11"', result)

    def test_delta_date_is_not_changed_without_valid_matrix_cutoff(self):
        line = "1. [GEÄNDERT] S&P 500 (^GSPC) (Datenstand 2026-12-13)"
        for cutoff in (None, "2026-99-99", "nicht verfügbar"):
            with self.subTest(cutoff=cutoff):
                self.assertEqual(
                    self.helpers["_trading_radar_index_delta_datenstand_synchronisieren"](
                        line, cutoff
                    ),
                    line,
                )

    def test_matrix_selection_uses_canonical_matrix_date_and_values(self):
        asset = """Relative-Stärke-Matrix (Adj Close; legacy):
Gemeinsamer Datenstichtag: 2026-12-10
Sektoren (USA (SPY)-relative Verhältnis-RS):
- Rohstoff-ETF (XLB) 1M-RS +0.5%; 3M-RS -2.0%

Relative-Stärke-Matrix (Adj Close; canonical):
Gemeinsamer Datenstichtag: 2026-12-11
Sektoren (SPY-relative Verhältnis-RS):
- Rohstoff-ETF (XLB) 1M-RS +1.0%; 3M-RS +2.0%
Sektor-RS-Gewinner: XLB
"""
        selected = self.helpers[
            "_trading_radar_relative_staerke_matrix_kanonischen_block"
        ](asset)
        self.assertIn("Gemeinsamer Datenstichtag: 2026-12-11", selected)
        self.assertIn("3M-RS +2.0%", selected)
        self.assertNotIn("2026-12-10", selected)
        self.assertNotIn("3M-RS -2.0%", selected)

    def test_duplicate_malformed_matrix_is_removed_and_canonical_matrix_retained(self):
        report = """# 1. Trading-Radar
Executive.
# 2. Thesen-Update
Thesen.
# 3. Ereignisradar
Events.
# 4. Assetklassenvergleich
- Aktien: neutral.
Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY):
Sektoren (USA (SPY)-relative Verhältnis-Reliance, Inc. (RS)):
- Rohstoff-ETF (XLB) 1M-Reliance, Inc. (RS) +1.0%; 3M-Reliance, Inc. (RS) +2.0%

Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY):
Sektoren (SPY-relative Verhältnis-RS):
- Rohstoff-ETF (XLB) 1M-RS +1.0%; 3M-RS +2.0%
Sektor-RS-Gewinner: XLB
# 5. Technische Kandidaten
Candidates.
"""
        result = self.helpers["_trading_radar_relative_staerke_matrix_duplikate_bereinigen"](report)
        section4 = result.split("# 4. Assetklassenvergleich", 1)[1].split(
            "# 5. Technische Kandidaten", 1
        )[0]
        self.assertEqual(section4.count("Relative-Stärke-Matrix"), 1)
        self.assertIn("Sektoren (SPY-relative Verhältnis-RS)", section4)
        self.assertIn("1M-RS +1.0%; 3M-RS +2.0%", section4)
        self.assertNotIn("Reliance, Inc.", section4)
        self.assertIn("- Aktien: neutral.", section4)
        self.assertIn("Candidates.", result)

    def test_single_legacy_matrix_gets_only_false_entity_expansion_corrected(self):
        report = """# 4. Assetklassenvergleich
Relative-Stärke-Matrix (Adj Close; legacy):
Sektoren (USA (SPY)-relative Verhältnis-Reliance, Inc. (RS)):
- Rohstoff-ETF (XLB) 1M-Reliance, Inc. (RS) +1.0%; 3M-Reliance, Inc. (RS) +2.0%
# 5. Technische Kandidaten
"""
        result = self.helpers["_trading_radar_relative_staerke_matrix_duplikate_bereinigen"](report)
        self.assertNotIn("Reliance, Inc.", result)
        self.assertIn("Verhältnis-RS", result)

    def test_genuine_reliance_company_reference_after_matrix_is_preserved(self):
        report = """# 4. Assetklassenvergleich
Relative-Stärke-Matrix (Adj Close; legacy):
Sektoren (USA (SPY)-relative Verhältnis-Reliance, Inc. (RS)):
- Rohstoff-ETF (XLB) 1M-Reliance, Inc. (RS) +1.0%; 3M-Reliance, Inc. (RS) +2.0%
Reliance, Inc. (RS) is an actual issuer mentioned in the narrative.
# 5. Technische Kandidaten
"""
        result = self.helpers["_trading_radar_relative_staerke_matrix_duplikate_bereinigen"](report)
        self.assertIn("Sektoren (USA (SPY)-relative Verhältnis-RS)", result)
        self.assertIn(
            "Reliance, Inc. (RS) is an actual issuer mentioned in the narrative.",
            result,
        )

    def test_register_evidence_overrides_false_positive_update_sentence(self):
        report = """# 2. Thesen-Update
Registeränderungen laut Vergleich: Aktualisiert: makro_zins_infrastruktur_2026 (Version auf 29 erhöht).
# 3. Ereignisradar
"""
        evidence = [
            "THESENREGISTER-VERGLEICH: PASS",
            "THESEN_NEU: KEINE",
            "THESEN_AKTUALISIERT: KEINE",
            "THESEN_ARCHIVIERT: KEINE",
        ]
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](report, evidence)
        self.assertIn("Registeränderungen laut Vergleich: Keine Änderungen.", result)
        self.assertNotIn("Version auf 29 erhöht", result)

    def test_register_evidence_reports_real_update_and_removes_false_no_change(self):
        report = """# 2. Thesen-Update
Keine neuen oder aktualisierten Thesen.
# 3. Ereignisradar
"""
        evidence = [
            "THESENREGISTER-VERGLEICH: PASS",
            "THESEN_NEU: KEINE",
            "THESEN_AKTUALISIERT: thesis_alpha (Version 3 -> 4)",
            "THESEN_ARCHIVIERT: KEINE",
        ]
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](report, evidence)
        self.assertIn(
            "Registeränderungen laut Vergleich: Aktualisiert: thesis_alpha (Version 3 -> 4).",
            result,
        )
        self.assertNotIn("Keine neuen oder aktualisierten Thesen", result)

    def test_pass_status_with_missing_change_categories_is_not_misreported_as_no_change(self):
        report = """# 2. Thesen-Update
Registeränderungen laut Vergleich: Keine Änderungen.
# 3. Ereignisradar
"""
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](
            report,
            [
                "THESENREGISTER-VERGLEICH: PASS",
                "THESEN_NEU: KEINE",
                "THESEN_AKTUALISIERT: KEINE",
            ],
        )
        self.assertIn("NICHT VERIFIZIERT", result)
        self.assertNotIn("Keine Änderungen.", result)

    def test_nonpassing_register_comparison_invalidates_any_stale_change_claim(self):
        report = """# 2. Thesen-Update
Registeränderungen laut Vergleich: Aktualisiert: stale_claim.
# 3. Ereignisradar
"""
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](
            report, ["THESENREGISTER-VERGLEICH: FAIL"]
        )
        self.assertIn("NICHT VERIFIZIERT", result)
        self.assertNotIn("stale_claim", result)

    def test_duplicate_register_summaries_collapse_to_exactly_one_line(self):
        report = """# 2. Thesen-Update
Registeränderungen laut Vergleich: Aktualisiert: stale_claim.
Keine neuen oder aktualisierten Thesen.
Registeränderungen laut Vergleich: Keine Änderungen.
# 3. Ereignisradar
"""
        evidence = [
            "THESENREGISTER-VERGLEICH: PASS",
            "THESEN_NEU: KEINE",
            "THESEN_AKTUALISIERT: KEINE",
            "THESEN_ARCHIVIERT: KEINE",
        ]
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](report, evidence)
        section2 = result.split("# 2. Thesen-Update", 1)[1].split("# 3. Ereignisradar", 1)[0]
        self.assertEqual(section2.count("Registeränderungen laut Vergleich:"), 1)
        self.assertIn("Registeränderungen laut Vergleich: Keine Änderungen.", section2)
        self.assertNotIn("Keine neuen oder aktualisierten Thesen", section2)
        self.assertNotIn("stale_claim", section2)

    def test_matrix_cutoff_parser_is_wired_to_completed_session_date(self):
        sync = self.nodes["_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren"]
        patterns = [
            node.args[0].value
            for node in ast.walk(sync)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "search"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value.startswith("(?im)^Gemeinsamer Datenstichtag")
        ]
        self.assertEqual(len(patterns), 1)
        match = re.search(patterns[0], "Gemeinsamer Datenstichtag: 2026-12-11")
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "2026-12-11")

    def test_missing_register_change_line_is_appended_as_real_line_breaks(self):
        report = """# 2. Thesen-Update
Thesenstatus.
# 3. Ereignisradar
"""
        result = self.helpers["_trading_radar_thesenregister_nachweis_text"](
            report,
            [
                "THESENREGISTER-VERGLEICH: PASS",
                "THESEN_NEU: KEINE",
                "THESEN_AKTUALISIERT: KEINE",
                "THESEN_ARCHIVIERT: KEINE",
            ],
        )
        self.assertIn("\nRegisteränderungen laut Vergleich: Keine Änderungen.\n", result)
        self.assertNotIn("\\\\nRegisteränderungen", result)

    def test_correction_helpers_are_wired_into_production_report_pipeline(self):
        sync = self.nodes["_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren"]
        calls = {
            node.func.id
            for node in ast.walk(sync)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("_trading_radar_index_delta_datenstand_synchronisieren", calls)
        self.assertIn("_trading_radar_relative_staerke_matrix_duplikate_bereinigen", calls)
        self.assertIn("_trading_radar_relative_staerke_matrix_kanonischen_block", calls)
        self.assertIn("_trading_radar_sp500_delta_live_snapshot_synchronisieren", calls)
        self.assertIn("_trading_radar_false_rs_entity_expansion_normalisieren", calls)



    def test_sp500_delta_separates_stale_predecessor_value_from_live_snapshot(self):
        helper = self.helpers["_trading_radar_sp500_delta_live_snapshot_synchronisieren"]
        executive = (
            "Wichtigste Veränderungen seit dem letzten Bericht:\n"
            "3. [UNVERÄNDERT] Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von "
            "7066.17 bei einer 1M-Performance von -7.26% (Datenstand 2026-12-14).\n"
            "Stärkste Belege: S&P 500 Index (^GSPC) bei 6984.58.\n"
        )
        metrics = {"^GSPC": {"close": 6984.58, "one": -8.01, "three": -9.12}}

        updated = helper(executive, metrics, "2026-12-14")

        assert "[GEÄNDERT]" in updated
        assert "7066.17" in updated and "-7.26%" in updated
        assert "6984.58" in updated and "-8.01%" in updated
        assert "Datenkorrektur, keine neue Handelssitzung" in updated
        assert helper(updated, metrics, "2026-12-14") == updated

    def test_sp500_delta_is_unchanged_when_snapshot_values_match(self):
        helper = self.helpers["_trading_radar_sp500_delta_live_snapshot_synchronisieren"]
        executive = (
            "Wichtigste Veränderungen seit dem letzten Bericht:\n"
            "1. [UNVERÄNDERT] Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von "
            "6984.58 bei einer 1M-Performance von -8.01% (Datenstand 2026-12-14).\n"
            "Stärkste Belege: Indexdaten.\n"
        )
        metrics = {"^GSPC": {"close": 6984.58, "one": -8.01, "three": -9.12}}
        assert helper(executive, metrics, "2026-12-14") == executive

    def test_false_rs_entity_expansion_is_fixed_without_changing_real_issuer_name(self):
        helper = self.helpers["_trading_radar_false_rs_entity_expansion_normalisieren"]
        report = (
            "3M-Reliance, Inc. (RS) +15.7%; 1M-Reliance, Inc. (RS) -1.2%; "
            "Verhältnis-Reliance, Inc. (RS).\n"
            "Reliance, Inc. (RS) is an actual issuer reference.\n"
        )
        normalized = helper(report)
        assert "3M-RS" in normalized and "1M-RS" in normalized
        assert "Verhältnis-RS" in normalized
        assert "Reliance, Inc. (RS) is an actual issuer reference." in normalized


if __name__ == "__main__":
    unittest.main()
