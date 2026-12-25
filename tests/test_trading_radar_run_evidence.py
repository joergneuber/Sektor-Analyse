"""Regression tests for source coverage and portfolio risk evidence."""
import csv
import importlib.util
import json
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "trading_radar_run_evidence.py"
spec = importlib.util.spec_from_file_location("radar_evidence", MODULE_PATH)
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class RunEvidenceTests(unittest.TestCase):
    def _write_csv(self, path, headers, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

    def test_available_requires_all_three_source_categories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_csv(root / "Offene_Positionen.csv",
                            ["Ticker", "Einstieg", "Stop", "Richtung", "Stückzahl"],
                            [{"Ticker": "AAA", "Einstieg": "100", "Stop": "95",
                              "Richtung": "LONG", "Stückzahl": "2"}])
            with patch.object(evidence, "ROOT", root):
                snapshot = evidence.collect_snapshot("start")
            self.assertEqual(snapshot["coverage"]["portfolio"]["status"], "AVAILABLE")
            self.assertEqual(snapshot["coverage"]["candidates"]["status"], "MISSING")
            self.assertEqual(snapshot["coverage"]["events"]["status"], "MISSING")
            self.assertEqual(snapshot["overall_status"], "INCOMPLETE")
            self.assertFalse(snapshot["coverage_complete"])

    def test_supported_source_formats_and_all_categories_can_be_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_csv(root / "Offene_Positionen.csv",
                            ["Ticker", "Einstieg", "Stop", "Richtung", "Stückzahl"],
                            [{"Ticker": "AAA", "Einstieg": "100", "Stop": "95",
                              "Richtung": "LONG", "Stückzahl": "2"}])
            self._write_csv(root / "trendwende_scanner.csv",
                            ["Ticker", "Einstieg", "Stop", "CRV"],
                            [{"Ticker": "BBB", "Einstieg": "10", "Stop": "9", "CRV": "1.2"}])
            (root / "fomc_termine.json").write_text(json.dumps([{"date": "2026-11-01"}]), encoding="utf-8")
            with patch.object(evidence, "ROOT", root):
                snapshot = evidence.collect_snapshot("end")
            self.assertEqual(snapshot["overall_status"], "AVAILABLE")
            self.assertTrue(all(snapshot["coverage"][k]["complete"] for k in ("portfolio", "candidates", "events")))
            self.assertTrue(any(s["format"] == "json" for s in snapshot["sources"]))

    def test_b36_disables_monetary_risk_calculation_in_run_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_csv(
                root / "Offene_Positionen.csv",
                ["Ticker", "Einstieg", "Aktueller_Kurs", "Stop", "Richtung", "Stückzahl"],
                [{"Ticker": "AAA", "Einstieg": "100", "Aktueller_Kurs": "110",
                  "Stop": "105", "Richtung": "LONG", "Stückzahl": "99"}],
            )
            with patch.object(evidence, "ROOT", root):
                snapshot = evidence.collect_snapshot("start")
            self.assertEqual(snapshot["risk"], [])
            self.assertFalse(hasattr(evidence, "_risk_metrics"))
            self.assertTrue(any("B36" in item for item in snapshot["limitations"]))
            serialized = json.dumps(snapshot, ensure_ascii=False)
            for forbidden in (
                "monetary_risk", "CALCULATED_ASSUMING_ONE_UNIT_PER_POSITION",
                "assumed_position_quantity_per_position", "locked_in_profit_per_unit",
            ):
                self.assertNotIn(forbidden, serialized)

    def _valid_final_evidence_payloads(self):
        source_files = (
            "Trading_Radar_Alleinauswertung.py", "trading_radar_neuauswertung.py",
            "trading_radar_report_gate.py", "trading_radar_market_first.py",
            "trading_radar_quality_repairs.py", "trading_radar_shared_market.py",
            "trading_radar_five_part.py", "market_cache.py",
            "tests/test_trading_radar_data_contract.py",
            "tests/test_trading_radar_market_first.py",
            "tests/test_trading_radar_matrix_corrections.py",
            "tests/test_trading_radar_run_evidence.py",
            "trading_radar_run_evidence.py", "trading_radar_thesen.py",
            "trading_radar_portfolio_performance.py", "offene_positionen_check.py",
            "historical_ohlcv.py", "historical_ohlcv_pending_queue.py", "einzel_check.py",
            "ohlcv_release_bundle.py", "scripts/get_gh_release_assets.sh",
            "scripts/restore_ohlcv_release_bundle.sh",
            ".github/workflows/main.yml", ".github/workflows/einzel_check.yml",
        )
        hashes = {name: "a" * 64 for name in source_files}
        common = {
            "repository": "owner/repository", "ref": "refs/heads/main",
            "commit_sha": "b" * 40, "workflow_run_id": "41002340994",
            "workflow_run_attempt": "1", "workflow_name": "Trading Radar",
            "source_file_hashes": hashes,
        }
        start_id = dict(common)
        end_id = dict(common)
        end_id["gate_results"] = {
            "TRADING_RADAR_CONTRACT_OUTCOME": "success",
            "TRADING_RADAR_STEP_OUTCOME": "success",
            "TRADING_RADAR_OHLCV_PERSISTENCE_GATE": "PASS",
            "TRADING_RADAR_OHLCV_QUEUE_GATE": "PASS",
            "TRADING_RADAR_MARKET_FIRST_GATE": "PASS",
            "TRADING_RADAR_REPORT_GATE": "PASS",
            "TRADING_RADAR_REPORT_GATE_OUTCOME": "success",
            "TRADING_RADAR_FACHLICH_FINAL": "FINAL",
        }
        start = {"run_identity": start_id, "sources": []}
        end = {
            "run_identity": end_id,
            "sources": [{"path": "Offene_Positionen.csv", "sha256": "c" * 64}],
        }
        summary = {"start": start, "end": end, "run_identity": end_id}
        return end, summary


    def test_failed_gemini_run_records_not_run_gates_as_valid_nicht_final_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end, summary = self._valid_final_evidence_payloads()
            end_file, summary_file = root / "end.json", root / "summary.json"
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            env = {
                "TRADING_RADAR_CONTRACT_OUTCOME": "success",
                "TRADING_RADAR_STEP_OUTCOME": "failure",
                "TRADING_RADAR_OHLCV_PERSISTENCE_GATE": "NOT_RUN",
                "TRADING_RADAR_OHLCV_QUEUE_GATE": "NOT_RUN",
                "TRADING_RADAR_MARKET_FIRST_GATE": "NOT_RUN",
                "TRADING_RADAR_REPORT_GATE": "failure",
                "TRADING_RADAR_FACHLICH_FINAL": "NICHT_FINAL",
            }
            with patch.object(evidence, "ROOT", root), \
                 patch.object(evidence, "END_FILE", end_file), \
                 patch.object(evidence, "SUMMARY_FILE", summary_file), \
                 patch.dict(os.environ, env, clear=False):
                self.assertEqual(evidence.finalize_gate_result(), 0)
                finalized = json.loads(end_file.read_text(encoding="utf-8"))
                gates = finalized["run_identity"]["gate_results"]
                self.assertEqual(gates["TRADING_RADAR_STEP_OUTCOME"], "failure")
                self.assertEqual(gates["TRADING_RADAR_OHLCV_PERSISTENCE_GATE"], "NOT_RUN")
                self.assertEqual(gates["TRADING_RADAR_OHLCV_QUEUE_GATE"], "NOT_RUN")
                self.assertEqual(gates["TRADING_RADAR_MARKET_FIRST_GATE"], "NOT_RUN")
                self.assertEqual(gates["TRADING_RADAR_FACHLICH_FINAL"], "NICHT_FINAL")
                self.assertEqual(evidence.validate_final_evidence(), 0)

    def test_final_evidence_rejects_final_when_pending_queue_gate_failed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end, summary = self._valid_final_evidence_payloads()
            end["run_identity"]["gate_results"]["TRADING_RADAR_OHLCV_QUEUE_GATE"] = "FAIL"
            summary["end"]["run_identity"]["gate_results"]["TRADING_RADAR_OHLCV_QUEUE_GATE"] = "FAIL"
            summary["run_identity"]["gate_results"]["TRADING_RADAR_OHLCV_QUEUE_GATE"] = "FAIL"
            end_file, summary_file = root / "end.json", root / "summary.json"
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            with patch.object(evidence, "ROOT", root), patch.object(evidence, "END_FILE", end_file), patch.object(evidence, "SUMMARY_FILE", summary_file):
                self.assertEqual(evidence.validate_final_evidence(), 1)

    def test_final_evidence_requires_complete_run_identity_and_matching_code_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end, summary = self._valid_final_evidence_payloads()
            end_file, summary_file = root / "end.json", root / "summary.json"
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            with patch.object(evidence, "END_FILE", end_file), patch.object(evidence, "SUMMARY_FILE", summary_file):
                self.assertEqual(evidence.validate_final_evidence(), 0)
                summary["start"]["run_identity"]["source_file_hashes"]["historical_ohlcv.py"] = "d" * 64
                summary_file.write_text(json.dumps(summary), encoding="utf-8")
                self.assertEqual(evidence.validate_final_evidence(), 1)

    def test_final_evidence_rejects_missing_repository_or_commit_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end, summary = self._valid_final_evidence_payloads()
            end["run_identity"]["repository"] = None
            summary["end"] = end
            summary["run_identity"] = end["run_identity"]
            end_file, summary_file = root / "end.json", root / "summary.json"
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            with patch.object(evidence, "END_FILE", end_file), patch.object(evidence, "SUMMARY_FILE", summary_file):
                self.assertEqual(evidence.validate_final_evidence(), 1)

    def test_large_valid_json_is_not_misreported_as_truncated_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "large_cache.json"
            payload = {"items": ["x" * 100 for _ in range(12000)]}
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertGreater(path.stat().st_size, 1_000_000)
            meta = evidence._metadata(path)
            self.assertIsNone(meta["read_error"])
            self.assertEqual(meta["json_top_level_type"], "dict")
            self.assertIn("items", meta["json_top_level_keys"])




    def test_runtime_environment_records_installed_and_missing_distributions(self):
        from importlib.metadata import PackageNotFoundError

        def fake_version(name):
            if name == "exchange-calendars":
                return "9.8.7"
            raise PackageNotFoundError(name)

        with patch("importlib.metadata.version", side_effect=fake_version):
            runtime = evidence._runtime_environment()

        self.assertIn("python_version", runtime)
        self.assertIn("python_implementation", runtime)
        self.assertEqual(
            runtime["distributions"]["exchange-calendars"],
            {"status": "INSTALLED", "version": "9.8.7"},
        )
        self.assertEqual(
            runtime["distributions"]["pandas"],
            {"status": "NOT_INSTALLED", "version": None},
        )

    def test_component_trace_binds_steps_to_run_attempt_and_component_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component.py"
            component.write_text("print('component')\\n", encoding="utf-8")
            identity = {
                "workflow_run_id": "12345",
                "workflow_run_attempt": "2",
                "commit_sha": "a" * 40,
                "source_file_hashes": {".github/workflows/main.yml": "b" * 64},
            }
            payload = {
                "api_filter": "latest",
                "jobs": [{
                    "run_id": 12345,
                    "run_attempt": 2,
                    "head_sha": "a" * 40,
                    "name": "run-scripts",
                    "steps": [
                        {
                            "name": "Test component",
                            "number": 7,
                            "status": "completed",
                            "conclusion": "success",
                            "started_at": "2026-12-12T10:00:00Z",
                            "completed_at": "2026-12-12T10:00:02Z",
                        },
                        {
                            "name": "Skipped component",
                            "number": 8,
                            "status": "completed",
                            "conclusion": "skipped",
                            "started_at": None,
                            "completed_at": None,
                        },
                        {
                            "name": "Code auschecken",
                            "number": 9,
                            "status": "completed",
                            "conclusion": "success",
                            "started_at": "2026-12-12T10:00:03Z",
                            "completed_at": "2026-12-12T10:00:04Z",
                        },
                        {
                            "name": evidence.TRACE_FINALIZER_STEP_NAME,
                            "number": 10,
                            "status": "in_progress",
                            "conclusion": None,
                            "started_at": "2026-12-12T10:00:05Z",
                            "completed_at": None,
                        },
                    ],
                }],
            }
            with patch.object(evidence, "ROOT", root), \
                 patch.dict(evidence.WORKFLOW_COMPONENT_FILES, {"Test component": ("component.py",)}, clear=True), \
                 patch.object(evidence, "_git_value", return_value="c" * 40):
                trace = evidence._build_component_trace(payload, identity)

            self.assertEqual(trace["component_trace_schema_version"], 1)
            self.assertEqual(trace["status"], "COMPLETE")
            self.assertEqual(trace["counts"]["steps"], 3)
            self.assertEqual(trace["counts"]["skipped"], 1)
            self.assertEqual(trace["source_mapping_status"], "PARTIAL")
            self.assertEqual(trace["steps"][0]["mapping_status"], "MAPPED")
            self.assertEqual(trace["steps"][0]["component_files"][0]["sha256"], evidence.sha256(component))
            self.assertEqual(trace["steps"][0]["component_files"][0]["git_blob_sha"], "c" * 40)
            self.assertEqual(trace["steps"][0]["duration_seconds"], 2.0)
            self.assertEqual(trace["steps"][1]["conclusion"], "skipped")
            self.assertIsNone(trace["steps"][1]["started_at_utc"])
            self.assertEqual(trace["steps"][2]["action_ref"], "actions/checkout@v5")
            self.assertEqual(trace["steps"][2]["mapping_status"], "ACTION_REF")

    def test_component_trace_rejects_mismatched_run_commit_or_attempt(self):
        identity = {
            "workflow_run_id": "12345",
            "workflow_run_attempt": "2",
            "commit_sha": "a" * 40,
            "source_file_hashes": {},
        }
        payload = {
            "jobs": [{
                "run_id": 12345,
                "run_attempt": 1,
                "head_sha": "a" * 40,
                "name": "run-scripts",
                "steps": [],
            }]
        }
        trace = evidence._build_component_trace(payload, identity)
        self.assertEqual(trace["status"], "IDENTITY_MISMATCH")
        self.assertIn("ATTEMPT_MISMATCH", trace["reason"])

    def test_workflow_jobs_fetch_is_read_only_and_requires_a_token(self):
        with patch.dict(os.environ, {
            "GITHUB_REPOSITORY": "owner/repository",
            "GITHUB_RUN_ID": "12345",
        }, clear=True):
            payload, error = evidence._fetch_workflow_jobs()
        self.assertEqual(payload, {})
        self.assertEqual(error, "TOKEN_MISSING")

    def test_trace_finalize_is_non_gating_and_preserves_existing_gate_results(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end_file = root / "end.json"
            summary_file = root / "summary.json"
            end = {
                "phase": "end",
                "run_identity": {
                    "workflow_run_id": "12345",
                    "workflow_run_attempt": "1",
                    "commit_sha": "a" * 40,
                    "gate_results": {"TRADING_RADAR_REPORT_GATE": "PASS"},
                },
                "sources": [],
            }
            summary = {
                "start": {"phase": "start"},
                "end": end,
                "run_identity": end["run_identity"],
            }
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            with patch.object(evidence, "END_FILE", end_file), \
                 patch.object(evidence, "SUMMARY_FILE", summary_file), \
                 patch.object(evidence, "_fetch_workflow_jobs", return_value=({}, "TOKEN_MISSING")):
                self.assertEqual(evidence.finalize_workflow_trace(), 0)

            finalized_end = json.loads(end_file.read_text(encoding="utf-8"))
            finalized_summary = json.loads(summary_file.read_text(encoding="utf-8"))
            self.assertEqual(finalized_end["run_identity"]["gate_results"]["TRADING_RADAR_REPORT_GATE"], "PASS")
            self.assertEqual(finalized_end["component_trace"]["status"], "UNAVAILABLE")
            self.assertEqual(finalized_summary["component_trace"]["reason"], "TOKEN_MISSING")
            self.assertEqual(
                finalized_summary["end"]["component_trace"]["status"],
                "UNAVAILABLE",
            )


    def test_trace_finalize_archives_exact_dxy_validator_input_in_existing_run_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end_file = root / "end.json"
            summary_file = root / "summary.json"
            input_text = (
                "1. Gesamtmarkt und Marktregime\n"
                "DXY (DX-Y.NYB): 106.25 (Datenstichtag: 2026-12-23)\n"
            )
            raw = input_text.encode("utf-8")
            digest = hashlib.sha256(raw).hexdigest()
            (root / "trading_radar_dxy_validator_input.txt").write_bytes(raw)
            (root / "trading_radar_dxy_validator_input_audit.json").write_text(
                json.dumps({
                    "byte_length": len(raw),
                    "sha256": digest,
                    "dxy_observations": [{"line": 2, "value": "106.25"}],
                }),
                encoding="utf-8",
            )
            end = {
                "phase": "end",
                "run_identity": {
                    "workflow_run_id": "12345",
                    "workflow_run_attempt": "1",
                    "commit_sha": "a" * 40,
                    "gate_results": {},
                },
                "sources": [],
            }
            summary = {
                "start": {"phase": "start"},
                "end": end,
                "run_identity": end["run_identity"],
            }
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            with patch.object(evidence, "ROOT", root), patch.object(evidence, "END_FILE", end_file), patch.object(evidence, "SUMMARY_FILE", summary_file), patch.object(evidence, "_fetch_workflow_jobs", return_value=({}, "TOKEN_MISSING")):
                self.assertEqual(evidence.finalize_workflow_trace(), 0)
            finalized = json.loads(summary_file.read_text(encoding="utf-8"))
            payload = finalized["dxy_validator_input"]
            self.assertEqual(payload["status"], "VERIFIED")
            self.assertEqual(payload["sha256"], digest)
            self.assertEqual(payload["input_utf8"], input_text)
            self.assertEqual(finalized["end"]["dxy_validator_input"]["status"], "VERIFIED")


    def test_run_identity_includes_runtime_environment_inventory(self):
        with patch.object(evidence, "_runtime_environment", return_value={"python_version": "3.13.test"}):
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "owner/repository",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_SHA": "a" * 40,
                "GITHUB_RUN_ID": "12345",
                "GITHUB_RUN_ATTEMPT": "3",
            }, clear=False):
                identity = evidence._run_identity()
        self.assertEqual(identity["runtime_environment"]["python_version"], "3.13.test")
        self.assertEqual(identity["workflow_run_attempt"], "3")

    def test_workflow_jobs_fetch_uses_authenticated_get_request(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return json.dumps({"jobs": [{"run_id": 12345, "steps": []}]}).encode("utf-8")

        def fake_urlopen(request, timeout):
            captured["method"] = request.get_method()
            captured["url"] = request.full_url
            captured["authorization"] = request.get_header("Authorization")
            captured["api_version"] = request.get_header("X-github-api-version")
            captured["timeout"] = timeout
            return FakeResponse()

        with patch.dict(os.environ, {
            "GH_TOKEN": "test-token-never-logged",
            "GITHUB_REPOSITORY": "owner/repository",
            "GITHUB_RUN_ID": "12345",
        }, clear=True), patch("urllib.request.urlopen", side_effect=fake_urlopen):
            payload, error = evidence._fetch_workflow_jobs()

        self.assertIsNone(error)
        self.assertEqual(captured["method"], "GET")
        self.assertIn("/actions/runs/12345/jobs?filter=latest", captured["url"])
        self.assertEqual(captured["authorization"], "Bearer test-token-never-logged")
        self.assertEqual(captured["api_version"], evidence.GITHUB_API_VERSION)
        self.assertEqual(captured["timeout"], evidence.GITHUB_JOBS_API_TIMEOUT_SECONDS)
        self.assertEqual(payload["api_filter"], "latest")

    def test_main_workflow_finalizes_trace_before_uploading_evidence_artifact(self):
        workflow_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "main.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        trace_name = f"- name: {evidence.TRACE_FINALIZER_STEP_NAME}"
        artifact_name = "- name: Trading-Radar Laufnachweis als Artifact sichern"
        self.assertIn(trace_name, workflow)
        self.assertIn("GH_TOKEN: ${{ github.token }}", workflow)
        self.assertIn("continue-on-error: true", workflow[workflow.index(trace_name):])
        self.assertIn("run: python trading_radar_run_evidence.py trace-finalize", workflow)
        self.assertLess(workflow.index(trace_name), workflow.index(artifact_name))
        self.assertGreater(workflow.index(artifact_name), workflow.index("Technischen Gemini-Fallback per E-Mail melden"))


    def test_main_workflow_steps_before_trace_finalizer_have_source_mapping(self):
        import yaml

        workflow_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "main.yml"
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["run-scripts"]["steps"]
        names = [step.get("name") for step in steps if step.get("name")]
        self.assertEqual(
            evidence.WORKFLOW_COMPONENT_FILES.get(
                "Run-Datenregister fuer Produktionsdatenpfad aktivieren"
            ),
            (".github/workflows/main.yml",),
        )
        finalizer_index = names.index(evidence.TRACE_FINALIZER_STEP_NAME)
        observed = names[:finalizer_index]
        known = (
            set(evidence.WORKFLOW_COMPONENT_FILES)
            | set(evidence.WORKFLOW_ACTION_REFS)
            | set(evidence.WORKFLOW_INFRASTRUCTURE_STEPS)
            | set(evidence.DIRECT_ENTRYPOINT_STEPS)
            | set(evidence.CONDITIONAL_COMMAND_STEPS)
        )
        unmapped = [name for name in observed if name not in known]
        self.assertEqual(unmapped, [], f"Unmapped workflow steps: {unmapped}")


    def test_registry_activation_step_has_complete_source_mapping(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflow_file = root / ".github" / "workflows" / "main.yml"
            workflow_file.parent.mkdir(parents=True)
            workflow_file.write_text("workflow: registry activation\n", encoding="utf-8")
            identity = {
                "workflow_run_id": "12345",
                "workflow_run_attempt": "1",
                "commit_sha": "a" * 40,
                "source_file_hashes": {".github/workflows/main.yml": "b" * 64},
            }
            payload = {
                "jobs": [{
                    "id": 77,
                    "run_id": 12345,
                    "run_attempt": 1,
                    "head_sha": "a" * 40,
                    "name": "run-scripts",
                    "status": "completed",
                    "conclusion": "success",
                    "steps": [
                        {
                            "name": "Run-Datenregister fuer Produktionsdatenpfad aktivieren",
                            "number": 1,
                            "status": "completed",
                            "conclusion": "success",
                            "started_at": "2026-12-25T10:00:00Z",
                            "completed_at": "2026-12-25T10:00:01Z",
                        },
                        {
                            "name": evidence.TRACE_FINALIZER_STEP_NAME,
                            "number": 2,
                            "status": "completed",
                            "conclusion": "success",
                            "started_at": "2026-12-25T10:00:02Z",
                            "completed_at": "2026-12-25T10:00:03Z",
                        },
                    ],
                }]
            }
            with patch.object(evidence, "ROOT", root), patch.object(
                evidence, "_git_value", return_value="c" * 40
            ):
                trace = evidence._build_component_trace(payload, identity)

            self.assertEqual(trace["status"], "COMPLETE")
            self.assertEqual(trace["source_mapping_status"], "COMPLETE")
            self.assertEqual(trace["counts"]["workflow_step_only"], 0)
            self.assertEqual(
                trace["steps"][0]["component_files"][0]["path"],
                ".github/workflows/main.yml",
            )
            self.assertEqual(trace["steps"][0]["mapping_status"], "MAPPED")

    def test_trace_finalize_persists_successful_run_step_timeline_without_gate_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component.py"
            component.write_text("pass\\n", encoding="utf-8")
            end_file = root / "end.json"
            summary_file = root / "summary.json"
            identity = {
                "workflow_run_id": "12345",
                "workflow_run_attempt": "1",
                "commit_sha": "a" * 40,
                "source_file_hashes": {".github/workflows/main.yml": "b" * 64},
                "gate_results": {"TRADING_RADAR_REPORT_GATE": "PASS"},
            }
            end = {"phase": "end", "run_identity": identity, "sources": []}
            summary = {"start": {"phase": "start"}, "end": end, "run_identity": identity}
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            api_payload = {
                "api_filter": "latest",
                "jobs": [{
                    "run_id": 12345,
                    "run_attempt": 1,
                    "head_sha": "a" * 40,
                    "name": "run-scripts",
                    "steps": [
                        {
                            "name": "Test component",
                            "number": 7,
                            "status": "completed",
                            "conclusion": "success",
                            "started_at": "2026-12-12T10:00:00Z",
                            "completed_at": "2026-12-12T10:00:03Z",
                        },
                        {
                            "name": evidence.TRACE_FINALIZER_STEP_NAME,
                            "number": 8,
                            "status": "in_progress",
                            "conclusion": None,
                            "started_at": "2026-12-12T10:00:04Z",
                            "completed_at": None,
                        },
                        {
                            "name": evidence.TRACE_ARTIFACT_STEP_NAME,
                            "number": 9,
                            "status": "queued",
                            "conclusion": None,
                            "started_at": None,
                            "completed_at": None,
                        },
                        {
                            "name": "Complete job",
                            "number": 10,
                            "status": "queued",
                            "conclusion": None,
                            "started_at": None,
                            "completed_at": None,
                        },
                    ],
                }],
            }
            with patch.object(evidence, "ROOT", root), \
                 patch.object(evidence, "END_FILE", end_file), \
                 patch.object(evidence, "SUMMARY_FILE", summary_file), \
                 patch.object(evidence, "_fetch_workflow_jobs", return_value=(api_payload, None)), \
                 patch.object(evidence, "_git_value", return_value="c" * 40), \
                 patch.dict(evidence.WORKFLOW_COMPONENT_FILES, {"Test component": ("component.py",)}, clear=True):
                self.assertEqual(evidence.finalize_workflow_trace(), 0)

            finalized_end = json.loads(end_file.read_text(encoding="utf-8"))
            finalized_summary = json.loads(summary_file.read_text(encoding="utf-8"))
            trace = finalized_end["component_trace"]
            self.assertEqual(trace["status"], "COMPLETE")
            self.assertEqual(trace["counts"]["steps"], 1)
            self.assertEqual(trace["counts"]["completed"], 1)
            self.assertEqual(trace["steps"][0]["duration_seconds"], 3.0)
            self.assertEqual(trace["steps"][0]["component_files"][0]["sha256"], evidence.sha256(component))
            self.assertEqual(trace["steps"][0]["component_files"][0]["git_commit_blob_sha"], "c" * 40)
            self.assertEqual(finalized_summary["end"]["component_trace"]["status"], "COMPLETE")
            self.assertEqual(
                finalized_end["run_identity"]["gate_results"]["TRADING_RADAR_REPORT_GATE"],
                "PASS",
            )


    def test_trace_finalize_retries_eventually_consistent_in_progress_step(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            end_file = root / "end.json"
            summary_file = root / "summary.json"
            identity = {
                "workflow_run_id": "12345", "workflow_run_attempt": "1",
                "commit_sha": "a" * 40, "source_file_hashes": {},
                "gate_results": {"TRADING_RADAR_REPORT_GATE": "PASS"},
            }
            end = {"phase": "end", "run_identity": identity, "sources": []}
            summary = {"start": {"phase": "start"}, "end": end, "run_identity": identity}
            end_file.write_text(json.dumps(end), encoding="utf-8")
            summary_file.write_text(json.dumps(summary), encoding="utf-8")
            prior_step = {
                "name": "Prior artifact upload", "number": 7,
                "started_at": "2026-12-17T05:11:13Z", "completed_at": None,
            }
            partial = {"jobs": [{
                "run_id": 12345, "run_attempt": 1, "head_sha": "a" * 40,
                "name": "run-scripts", "steps": [
                    {**prior_step, "status": "in_progress", "conclusion": None},
                    {"name": evidence.TRACE_FINALIZER_STEP_NAME, "number": 8, "status": "in_progress", "conclusion": None},
                ],
            }]}
            completed = {"jobs": [{
                "run_id": 12345, "run_attempt": 1, "head_sha": "a" * 40,
                "name": "run-scripts", "steps": [
                    {**prior_step, "status": "completed", "conclusion": "success",
                     "completed_at": "2026-12-17T05:11:15Z"},
                    {"name": evidence.TRACE_FINALIZER_STEP_NAME, "number": 8, "status": "in_progress", "conclusion": None},
                ],
            }]}
            with patch.object(evidence, "ROOT", root), \
                 patch.object(evidence, "END_FILE", end_file), \
                 patch.object(evidence, "SUMMARY_FILE", summary_file), \
                 patch.object(evidence, "_fetch_workflow_jobs", side_effect=[(partial, None), (completed, None)]) as fetch, \
                 patch.object(evidence.time, "sleep"):
                self.assertEqual(evidence.finalize_workflow_trace(), 0)
            trace = json.loads(end_file.read_text(encoding="utf-8"))["component_trace"]
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(trace["status"], "COMPLETE")
            self.assertEqual(trace["counts"]["unfinished"], 0)



if __name__ == "__main__":
    unittest.main()
