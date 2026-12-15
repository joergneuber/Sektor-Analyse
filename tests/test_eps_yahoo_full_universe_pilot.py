import importlib.util
import pathlib
import sys
import types
import unittest

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT if (ROOT / "analyse.py").exists() else ROOT / "project_fixture"

# yfinance is not needed for pure-function tests.
if "yfinance" not in sys.modules:
    sys.modules["yfinance"] = types.SimpleNamespace(Ticker=None)

spec = importlib.util.spec_from_file_location(
    "eps_full_pilot", ROOT / "eps_yahoo_full_universe_pilot.py"
)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


class FullUniversePilotTests(unittest.TestCase):
    def test_project_universe_counts_and_roche_alias(self):
        rows, stats = mod.build_universe(REPO)
        self.assertEqual(stats["us_sector_unique_tickers"], 596)
        self.assertEqual(stats["eu_sector_unique_tickers"], 159)
        self.assertEqual(stats["longterm_us"], 69)
        self.assertEqual(stats["longterm_eu"], 10)
        self.assertEqual(stats["us_ticker_count"], 599)
        self.assertEqual(stats["eu_ticker_count"], 166)
        self.assertEqual(stats["universe_ticker_count"], 765)
        self.assertTrue(any(r["ticker"] == "RO.SW" and "ROG.SW" in r["source_tickers"] for r in rows))
        self.assertFalse(any(r["ticker"] == "ROG.SW" for r in rows))
        self.assertFalse(stats["exclusions_applied"])

    def test_cik_dedup_and_unmapped_are_explicit(self):
        rows = [
            {"region": "US", "ticker": "GOOG", "identity_key": "", "identity_basis": "", "identity_status": ""},
            {"region": "US", "ticker": "GOOGL", "identity_key": "", "identity_basis": "", "identity_status": ""},
            {"region": "US", "ticker": "NO_CIK", "identity_key": "", "identity_basis": "", "identity_status": ""},
        ]
        sec = {
            "GOOG": [{"cik": "0000012345", "company_name": "Alphabet"}],
            "GOOGL": [{"cik": "0000012345", "company_name": "Alphabet"}],
        }
        mapped = mod.attach_identities(rows, sec)
        self.assertEqual(mapped[0]["identity_key"], mapped[1]["identity_key"])
        self.assertEqual(mapped[2]["identity_status"], "UNMAPPED_CIK")
        self.assertNotEqual(mapped[2]["identity_key"], mapped[0]["identity_key"])

    def test_methodology_and_counts_are_both_required(self):
        frame = pd.DataFrame([{
            "Period": "+1y", "upLast30days": 3, "downLast30days": 1,
            "currency": "USD", "methodology": "gaap",
        }])
        good = mod.extract_plus_one_year(frame, "gaap")
        bad_method = mod.extract_plus_one_year(frame, "normalized")
        self.assertTrue(good["valid_cohort"])
        self.assertFalse(bad_method["valid_cohort"])
        self.assertEqual(bad_method["reason"], "methodology_missing_or_mismatch")

    def test_share_classes_are_not_summed_and_conflicts_are_visible(self):
        base = {
            "region": "US", "identity_key": "CIK:0000000001",
            "identity_basis": "SEC_CIK", "identity_status": "MAPPED",
            "gaap": {"valid_cohort": True},
        }
        same = [
            {**base, "ticker": "GOOG", "gaap_signal": "POSITIVE"},
            {**base, "ticker": "GOOGL", "gaap_signal": "POSITIVE"},
        ]
        grouped = mod.aggregate_identities(same, "gaap")
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["company_signal"], "POSITIVE")
        self.assertFalse(grouped[0]["revision_counts_summed"])
        conflict = [
            {**base, "ticker": "GOOG", "gaap_signal": "POSITIVE"},
            {**base, "ticker": "GOOGL", "gaap_signal": "NEGATIVE"},
        ]
        grouped_conflict = mod.aggregate_identities(conflict, "gaap")
        self.assertEqual(grouped_conflict[0]["company_signal"], "CONFLICT")
        self.assertEqual(grouped_conflict[0]["aggregation_status"], "SHARE_CLASS_SIGNAL_CONFLICT")

    def test_missing_data_stays_in_coverage_denominator(self):
        identities = [
            {"region": "US", "aggregation_status": "CONSENSUS", "company_signal": "POSITIVE"},
            {"region": "US", "aggregation_status": "MISSING", "company_signal": "MISSING"},
        ]
        summary = mod.cohort_summary(identities, "US")
        self.assertEqual(summary["identity_units"], 2)
        self.assertEqual(summary["covered_identity_units"], 1)
        self.assertEqual(summary["coverage_pct"], 50.0)
        self.assertEqual(summary["missing"], 1)

    def test_sec_map_requires_contact_and_pads_cik(self):
        from unittest.mock import patch

        class FakeResponse:
            status = 200
            headers = {"Last-Modified": "Mon, 14 Dec 2026 12:00:00 GMT", "ETag": '"abc"'}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return b'{"0":{"cik_str":320193,"ticker":"AAPL","title":"Apple Inc."}}'

        with self.assertRaises(RuntimeError):
            mod.fetch_sec_ticker_map("no-email", timeout=1)
        with patch("urllib.request.urlopen", return_value=FakeResponse()):
            mapping, metadata = mod.fetch_sec_ticker_map("Test Project test@example.com", timeout=1)
        self.assertEqual(mapping["AAPL"][0]["cik"], "0000320193")
        self.assertEqual(metadata["record_count"], 1)
        self.assertEqual(metadata["last_modified"], "Mon, 14 Dec 2026 12:00:00 GMT")

    def test_europe_is_not_guessed_into_sec_cik(self):
        row = {
            "region": "EU", "ticker": "SAP.DE",
            "identity_key": "", "identity_basis": "", "identity_status": "",
        }
        mapped = mod.attach_identities([row], {
            "SAP": [{"cik": "0001000184", "company_name": "SAP SE"}]
        })[0]
        self.assertIsNone(mapped["sec_cik"])
        self.assertEqual(mapped["identity_basis"], "EU_TICKER_PROXY")
        self.assertEqual(mapped["identity_status"], "NOT_CIK_MAPPED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
