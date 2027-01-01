import json
import os
import tempfile
import unittest
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from trading_radar_data_registry import TradingRadarDataRegistry


class TradingRadarDataRegistryTests(unittest.TestCase):
    def test_records_and_restores_dataframe_with_date_column_and_range_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            frame = pd.DataFrame({
                "DATE": pd.to_datetime(["2026-12-22", "2026-12-23"]),
                "DFII10": [2.86, 2.88],
            })
            result = registry.record_frame(
                "macro:FRED:DFII10:limit=5000", frame,
                source="FRED DFII10", series_id="DFII10", unit="percent",
            )
            self.assertEqual(result["status"], "RECORDED")
            restored = registry.get_frame("macro:FRED:DFII10:limit=5000")
            self.assertEqual(restored["DFII10"].tolist(), [2.86, 2.88])
            self.assertEqual(restored["DATE"].iloc[-1].date().isoformat(), "2026-12-23")
            record = registry.get("macro:FRED:DFII10:limit=5000")
            self.assertEqual(record["observation_date"], "2026-12-23")
            self.assertEqual(record["source"], "FRED DFII10")

    def test_identical_replay_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            first = registry.record("x", {"value": 1}, source="source", series_id="X")
            second = registry.record("x", {"value": 1}, source="source", series_id="X")
            self.assertEqual(first["status"], "RECORDED")
            self.assertEqual(second["status"], "REUSED")
            self.assertEqual(registry.summary()["record_count"], 1)
            self.assertEqual(registry.summary()["conflict_count"], 0)

    def test_changed_replay_is_preserved_as_conflict_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            first = registry.record("x", {"value": 1}, source="source", series_id="X")
            second = registry.record("x", {"value": 2}, source="source", series_id="X")
            stored = registry.get("x")
            self.assertEqual(first["status"], "RECORDED")
            self.assertEqual(second["status"], "CONFLICT")
            self.assertEqual(stored["payload"], {"value": 1})
            self.assertEqual(registry.summary()["conflict_count"], 1)

    def test_raw_payload_and_metadata_are_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            registry.record(
                "x", {"value": 1}, source="FRED", series_id="DFII10",
                raw_payload={"observations": [{"date": "2026-12-22", "value": "2.86"}]},
                metadata={"unit": "percent"},
            )
            record = registry.get("x")
            self.assertEqual(record["raw_payload"]["observations"][0]["value"], "2.86")
            self.assertEqual(record["metadata"]["unit"], "percent")
            self.assertEqual(len(record["metadata"]["raw_payload_sha256"]), 64)

    def test_export_contains_records_conflicts_and_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            registry.record("x", {"value": 1}, source="source", series_id="X")
            output = Path(tmp) / "export.json"
            payload = registry.export(output)
            disk = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(disk["summary"]["record_count"], 1)
            self.assertEqual(len(disk["records"][0]["payload_sha256"]), 64)
            self.assertEqual(payload["records"][0]["logical_key"], "x")

    def test_market_cache_reads_same_run_registry_before_fetching_again(self):
        import market_cache
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                frame = pd.DataFrame({"Close": [100.0, 101.0]},
                                     index=pd.to_datetime(["2026-12-22", "2026-12-23"]))
                first = market_cache.get_or_fetch_dataframe(
                    "registry-test-symbol", lambda: frame.copy()
                )
                second = market_cache.get_or_fetch_dataframe(
                    "registry-test-symbol",
                    lambda: (_ for _ in ()).throw(AssertionError("second fetch must not occur")),
                )
                self.assertEqual(first["Close"].tolist(), [100.0, 101.0])
                self.assertEqual(second["Close"].tolist(), [100.0, 101.0])


    def test_fred_series_uses_one_registry_record_across_consumers(self):
        from unittest.mock import Mock
        fake_yfinance = types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame())
        with patch.dict(sys.modules, {"yfinance": fake_yfinance}):
            import makro_szenario as macro
        with tempfile.TemporaryDirectory() as tmp:
            response = Mock()
            response.json.return_value = {
                "observations": [
                    {"date": "2026-12-22", "value": "2.86"},
                    {"date": "2026-12-23", "value": "2.88"},
                ]
            }
            response.raise_for_status.return_value = None
            with patch.dict(os.environ, {
                "TRADING_RADAR_DATA_REGISTRY_PATH": str(Path(tmp) / "registry.sqlite"),
                "FRED_API_KEY": "test-key",
            }):
                with patch.object(macro, "_cache_load", return_value={"fred": {}}), \
                     patch.object(macro, "_save_series_cache"), \
                     patch.object(macro.requests, "get", return_value=response) as request:
                    first = macro.fred_series("DFII10", limit_days=5000)
                    second = macro.fred_series("DFII10", limit_days=5000)
                    self.assertEqual(request.call_count, 1)
                    self.assertEqual(first["DFII10"].tolist(), [2.86, 2.88])
                    self.assertEqual(second["DFII10"].tolist(), [2.86, 2.88])
                    registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
                    self.assertEqual(registry.summary()["record_count"], 1)
                    stored = registry.get("macro:FRED:DFII10:limit=5000")
                    self.assertEqual(stored["raw_payload"]["observations"][-1]["value"], "2.88")


    def test_dxy_report_audit_binds_to_canonical_market_registry(self):
        import trading_radar_quality_repairs as quality_repairs
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            market_frame = pd.DataFrame(
                {"Close": [106.62]},
                index=pd.to_datetime(["2026-12-24"]),
            )
            registry.record_frame(
                "market_cache:dataframe:yf:DX-Y.NYB", market_frame,
                source="Yahoo Finance", series_id="DX-Y.NYB",
            )
            registry.record(
                "trading_radar:canonical_market_snapshot",
                {"source": "Yahoo Finance", "data": "{}"},
                source="Yahoo Finance", series_id="TRADING_RADAR_MARKET_SNAPSHOT",
                observation_date="2026-12-24",
                metadata={"snapshot_sha256": "a" * 64, "risk_session": "2026-12-24"},
            )
            report = (
                "1. Gesamtmarkt und Marktregime\\n"
                "- DXY (DX-Y.NYB): 106.62 | Quelle: Yahoo Finance (DX-Y.NYB); "
                "Datenstichtag: 2026-12-24\\n"
            )
            with patch.dict(os.environ, {
                "TRADING_RADAR_DATA_REGISTRY_PATH": str(Path(tmp) / "registry.sqlite")
            }):
                audit = quality_repairs.build_dxy_validator_input_audit(report)
            binding = audit["canonical_registry_binding"]
            self.assertEqual(binding["status"], "PASS")
            self.assertEqual(binding["value"], 106.62)
            self.assertEqual(binding["matched_report_observations"], 1)

    def test_dxy_report_audit_detects_canonical_value_mismatch(self):
        import trading_radar_quality_repairs as quality_repairs
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            market_frame = pd.DataFrame(
                {"Close": [106.62]},
                index=pd.to_datetime(["2026-12-24"]),
            )
            registry.record_frame(
                "market_cache:dataframe:yf:DX-Y.NYB", market_frame,
                source="Yahoo Finance", series_id="DX-Y.NYB",
            )
            registry.record(
                "trading_radar:canonical_market_snapshot",
                {"source": "Yahoo Finance", "data": "{}"},
                source="Yahoo Finance", series_id="TRADING_RADAR_MARKET_SNAPSHOT",
                observation_date="2026-12-24",
                metadata={"snapshot_sha256": "a" * 64, "risk_session": "2026-12-24"},
            )
            report = (
                "1. Gesamtmarkt und Marktregime\\n"
                "- DXY (DX-Y.NYB): 106.06 | Quelle: Yahoo Finance (DX-Y.NYB); "
                "Datenstichtag: 2026-12-24\\n"
            )
            with patch.dict(os.environ, {
                "TRADING_RADAR_DATA_REGISTRY_PATH": str(Path(tmp) / "registry.sqlite")
            }):
                audit = quality_repairs.build_dxy_validator_input_audit(report)
            self.assertEqual(audit["canonical_registry_binding"]["status"], "MISMATCH")


    def test_export_fails_when_required_canonical_records_are_missing(self):
        from trading_radar_data_registry import main
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "registry.sqlite"
            registry = TradingRadarDataRegistry(db)
            registry.record("present", {"v": 1}, source="source", series_id="X")
            with self.assertRaises(SystemExit):
                main(["export", "--db", str(db), "--output", str(Path(tmp) / "export.json"),
                      "--require-keys", "trading_radar:canonical_market_snapshot"])

    def test_export_fails_on_any_record_conflict(self):
        from trading_radar_data_registry import main
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "registry.sqlite"
            registry = TradingRadarDataRegistry(db)
            registry.record("x", {"v": 1}, source="source", series_id="X")
            registry.record("x", {"v": 2}, source="source", series_id="X")
            with self.assertRaises(SystemExit):
                main(["export", "--db", str(db), "--output", str(Path(tmp) / "export.json"),
                      "--fail-on-conflicts"])


    def test_concurrent_macro_workers_write_without_losing_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = TradingRadarDataRegistry(Path(tmp) / "registry.sqlite")
            def write_one(index):
                return registry.record(
                    f"FRED:{index}", {"value": index},
                    source="FRED", series_id=f"SERIES_{index}",
                )
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(write_one, range(24)))
            self.assertTrue(all(item["status"] == "RECORDED" for item in results))
            self.assertEqual(registry.summary()["record_count"], 24)
            self.assertEqual(registry.summary()["conflict_count"], 0)



    def test_market_cache_series_reads_same_run_registry_before_fetching_again(self):
        import market_cache
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            series = pd.Series(
                [1.25, 1.30],
                index=pd.to_datetime(["2026-12-22", "2026-12-23"]),
                name="Close",
            )
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                first = market_cache.get_or_fetch_series(
                    "registry-test-series", lambda: series.copy()
                )
                second = market_cache.get_or_fetch_series(
                    "registry-test-series",
                    lambda: (_ for _ in ()).throw(AssertionError("second fetch must not occur")),
                )
                self.assertEqual(first.tolist(), [1.25, 1.30])
                self.assertEqual(second.tolist(), [1.25, 1.30])

    def test_macro_snapshot_consumer_is_read_from_registry_after_first_capture(self):
        fake_yfinance = types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame())
        with patch.dict(sys.modules, {"yfinance": fake_yfinance}):
            import makro_szenario as macro
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            def fake_snapshot(day):
                calls.append(day)
                return [f"series={day}", "value=2.86"]
            wrapped = macro._registry_cached_macro_snapshot(fake_snapshot)
            with patch.dict(os.environ, {
                "TRADING_RADAR_DATA_REGISTRY_PATH": str(Path(tmp) / "registry.sqlite")
            }):
                first = wrapped("2026-12-25")
                second = wrapped("2026-12-25")
            self.assertEqual(first, second)
            self.assertEqual(len(calls), 1)


    def test_shared_yahoo_batch_history_is_reused_by_registry(self):
        import market_cache
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            end = pd.Timestamp.today().normalize() - pd.offsets.BDay(1)
            index = pd.bdate_range(end=end, periods=300)
            frame = pd.DataFrame({
                "Open": 100.0, "High": 102.0, "Low": 99.0,
                "Close": 101.0, "Volume": 1000000,
            }, index=index)
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                registry = TradingRadarDataRegistry(registry_path)
                registry.record_frame(
                    "market_cache:dataframe:yf:TEST", frame,
                    source="Yahoo Finance", series_id="TEST",
                )
                result = market_cache._get_yf_histories_raw(
                    ["TEST"], include_persistent_ohlcv=False
                )
            self.assertIn("TEST", result)
            self.assertEqual(result["TEST"]["Close"].iloc[-1], 101.0)

    def test_macro_market_history_uses_the_same_yahoo_registry_record(self):
        fake_yfinance = types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame())
        with patch.dict(sys.modules, {"yfinance": fake_yfinance}):
            import makro_szenario as macro
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            index = pd.to_datetime(["2026-12-22", "2026-12-23"])
            frame = pd.DataFrame({"Close": [106.0, 106.5]}, index=index)
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                registry = TradingRadarDataRegistry(registry_path)
                registry.record_frame(
                    "market_cache:dataframe:yf:DX-Y.NYB", frame,
                    source="Yahoo Finance", series_id="DX-Y.NYB",
                )
                with patch.object(macro, "get_yf_histories", return_value={"DX-Y.NYB": frame}):
                    close, status = macro._market_history("DX-Y.NYB", today=pd.Timestamp("2026-12-25").date())
                self.assertEqual(close.tolist(), [106.0, 106.5])
                self.assertEqual(status, "REAL")
                derived = registry.get("macro:MARKET:DX-Y.NYB")
                self.assertEqual(
                    derived["metadata"]["input_record_key"],
                    "market_cache:dataframe:yf:DX-Y.NYB",
                )


    def test_unavailable_yahoo_record_prevents_second_fetch_in_same_run(self):
        import market_cache
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                registry = TradingRadarDataRegistry(registry_path)
                registry.record(
                    "market_cache:dataframe:yf:MISS",
                    {"ticker": "MISS", "status": "UNAVAILABLE", "reason_codes": ["NO_DATA"]},
                    source="Yahoo Finance", series_id="MISS", status="UNAVAILABLE",
                )
                result = market_cache._get_yf_histories_raw(
                    ["MISS"], include_persistent_ohlcv=False
                )
            self.assertIn("MISS", result)
            self.assertTrue(result["MISS"].empty)
            self.assertEqual(registry.summary()["record_count"], 1)


    def test_sp500_legacy_source_conflict_registry_record_does_not_block_fresh_dual_source(self):
        import market_cache
        import pandas as pd
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = str(Path(tmp) / "registry.sqlite")
            frame = pd.DataFrame(
                {"Open": [7300.0], "High": [7320.0], "Low": [7280.0],
                 "Close": [7318.07], "Volume": [100]},
                index=pd.to_datetime(["2026-12-22"]),
            )
            with patch.dict(os.environ, {"TRADING_RADAR_DATA_REGISTRY_PATH": registry_path}):
                registry = TradingRadarDataRegistry(registry_path)
                registry.record(
                    "market_cache:dataframe:yf:^GSPC",
                    {"ticker": "^GSPC", "status": "SOURCE_CONFLICT",
                     "conflicts": [{"date": "2026-12-22"}]},
                    source="Yahoo Finance", series_id="^GSPC", status="SOURCE_CONFLICT",
                )
                with patch.object(market_cache, "_fetch_yf_history_fresh", return_value=frame):
                    result = market_cache._get_yf_histories_raw(
                        ["^GSPC"], include_persistent_ohlcv=False
                    )
            self.assertFalse(result["^GSPC"].empty)
            self.assertEqual(float(result["^GSPC"].iloc[-1]["Close"]), 7318.07)
            # Append-only historical evidence remains intact but is no longer a runtime lock.
            self.assertEqual(registry.get("market_cache:dataframe:yf:^GSPC")["status"], "SOURCE_CONFLICT")


    def test_registry_disabled_without_explicit_run_path(self):
        from trading_radar_data_registry import get_registry
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(get_registry())


if __name__ == "__main__":
    unittest.main()
