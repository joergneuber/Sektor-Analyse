import json
import tempfile
import unittest
from pathlib import Path

from scripts.create_trading_radar_diagnostics import create_diagnostics


class TradingRadarDiagnosticsTests(unittest.TestCase):
    def test_copies_only_date_matched_setup_csvs_and_hashes_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            output = root / "diagnostics"
            source.mkdir()
            (source / "Setups(2026-12-12).csv").write_text(
                "Ticker;Einstieg;Stop\nKIM;24.91;24.90\n",
                encoding="utf-8-sig",
            )
            (source / "Setups(2026-12-11).csv").write_text(
                "Ticker\nOLD\n", encoding="utf-8"
            )
            (source / "Offene_Positionen.csv").write_text(
                "sensitive\n", encoding="utf-8"
            )

            manifest = create_diagnostics(
                run_date="2026-12-12",
                run_id="123",
                commit_sha="abc",
                source_dir=source,
                output_dir=output,
            )

            self.assertEqual(
                [item["filename"] for item in manifest["included_files"]],
                ["Setups(2026-12-12).csv"],
            )
            self.assertEqual(
                manifest["included_files"][0]["data_rows"], 1
            )
            self.assertEqual(
                manifest["included_files"][0]["columns"],
                ["Ticker", "Einstieg", "Stop"],
            )
            self.assertEqual(
                len(manifest["included_files"][0]["sha256"]), 64
            )
            self.assertFalse((output / "Offene_Positionen.csv").exists())
            self.assertFalse((output / "Setups(2026-12-11).csv").exists())

    def test_missing_files_are_reported_without_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            output = root / "diagnostics"
            manifest = create_diagnostics(
                run_date="2026-12-12",
                run_id="123",
                commit_sha="abc",
                source_dir=source,
                output_dir=output,
            )
            self.assertEqual(manifest["included_files"], [])
            self.assertEqual(len(manifest["missing_files"]), 4)
            self.assertTrue((output / "manifest.json").is_file())


    def test_refuses_to_replace_source_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(ValueError):
                create_diagnostics(
                    run_date="2026-12-12",
                    run_id="123",
                    commit_sha="abc",
                    source_dir=root,
                    output_dir=root,
                )
            self.assertTrue((root / "keep.txt").exists())

    def test_rejects_invalid_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                create_diagnostics(
                    run_date="../2026-12-12",
                    run_id="123",
                    commit_sha="abc",
                    source_dir=root,
                    output_dir=root / "out",
                )


if __name__ == "__main__":
    unittest.main()
