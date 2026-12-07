from pathlib import Path

import yaml


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "diagnose_lsug_ohlcv.yml"


def _workflow():
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_workflow_is_dispatch_only_and_defaults_to_original_failed_run():
    workflow = _workflow()
    assert set(workflow["on"]) == {"workflow_dispatch"}
    dispatch = workflow["on"]["workflow_dispatch"]
    assert dispatch["inputs"]["production_run_id"]["default"] == "47881041536"
    assert dispatch["inputs"]["production_run_id"]["required"] == "true"


def test_workflow_permissions_are_strictly_read_only():
    permissions = _workflow()["permissions"]
    assert permissions == {"actions": "read", "contents": "read"}
    assert not any("write" in str(value).lower() for value in permissions.values())


def test_workflow_checks_out_exact_original_production_commit():
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    meta = next(step for step in steps if step.get("id") == "run-meta")
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    assert "actions/runs/${PRODUCTION_RUN_ID}" in meta["run"]
    assert 'workflow_path" == ".github/workflows/main.yml"' in meta["run"]
    assert checkout["with"]["ref"] == "${{ steps.run-meta.outputs.head_sha }}"


def test_workflow_restores_db_only_after_matching_end_evidence_and_remote_digest():
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    restore = next(step for step in steps if "End-Evidence" in step.get("name", ""))
    script = restore["run"]
    assert "trading-radar-run-evidence-${PRODUCTION_RUN_ID}" in script
    assert "trading_radar_run_evidence_end.json" in script
    assert '.run_identity.commit_sha' in script
    assert 'select(.path == "historical_ohlcv.sqlite")' in script
    assert 'historical_ohlcv_bundle_${PRODUCTION_RUN_ID}_${PRODUCTION_RUN_ATTEMPT}.zip' in script
    assert '[[ "$actual_db_sha256" == "$expected_db_sha256" ]]' in script



def test_workflow_expands_diagnostic_to_all_four_production_failure_dates():
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    scope = next(step for step in steps if "Diagnoseumfang" in step.get("name", ""))
    script = scope["run"]
    assert 'TARGET_DATES = ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07")' in script
    assert 'DATE_END_EXCLUSIVE = "2026-12-08"' in script
    assert '"d2": "20261207"' in script
    assert "count != 1" in script
    assert "compile(source" in script


def test_scope_patch_executes_and_compiles_with_exact_four_dates(tmp_path):
    import os
    import subprocess

    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    scope = next(step for step in steps if "Diagnoseumfang" in step.get("name", ""))
    fixture = tmp_path / "diagnose_lsug_ohlcv.py"
    fixture.write_text(
        'TICKER = "LSUG.MI"\n'
        'STOOQ_CANDIDATE = "lsug.it"\n'
        'TARGET_DATES = ("2026-12-02", "2026-12-03", "2026-12-04")\n'
        'DATE_START = "2026-12-01"\n'
        'DATE_END_EXCLUSIVE = "2026-12-06"\n'
        'STOOQ_PARAMS = {"s": STOOQ_CANDIDATE, "d1": "20261202",\n'
        '            "d2": "20261204", "i": "d",\n'
        '}\n',
        encoding="utf-8",
    )
    result = subprocess.run(
        ["bash", "-c", scope["run"]], cwd=tmp_path,
        env=os.environ.copy(), text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    compiled = subprocess.run(
        ["python", "-m", "py_compile", str(fixture)],
        text=True, capture_output=True,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    patched = fixture.read_text(encoding="utf-8")
    assert 'TARGET_DATES = ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07")' in patched
    assert 'DATE_END_EXCLUSIVE = "2026-12-08"' in patched
    assert '"d2": "20261207"' in patched


def test_workflow_runs_only_read_only_lsug_diagnostic_and_uploads_evidence():
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    diagnostic = next(step for step in steps if "Provider- und Datenbankdiagnose" in step.get("name", ""))
    script = diagnostic["run"]
    assert "diagnose_lsug_ohlcv.py" in script
    assert "--db historical_ohlcv.sqlite" in script
    assert "--output-dir lsug_diagnostic" in script
    upload = next(step for step in steps if "Diagnoseartefakt" in step.get("name", ""))
    assert upload["if"] == "always()"
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert "GDRIVE_TOKEN" not in str(workflow := _workflow())
    assert "upload_to_drive.py" not in str(workflow)
    assert "main.yml" not in str(workflow["jobs"]["diagnose-lsug"]["steps"][-2])


def test_restore_shell_has_valid_bash_syntax(tmp_path):
    import shutil
    import subprocess

    if shutil.which("bash") is None:
        return
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    restore = next(step for step in steps if "End-Evidence" in step.get("name", ""))
    script = tmp_path / "restore.sh"
    script.write_text(restore["run"], encoding="utf-8")
    subprocess.run(["bash", "-n", str(script)], check=True, capture_output=True, text=True)


def test_every_workflow_shell_step_passes_bash_syntax(tmp_path):
    import shutil
    import subprocess

    if shutil.which("bash") is None:
        return
    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    for index, step in enumerate(steps):
        if "run" not in step:
            continue
        script = tmp_path / f"step_{index}.sh"
        script.write_text(step["run"], encoding="utf-8")
        result = subprocess.run(
            ["bash", "-n", str(script)], capture_output=True, text=True
        )
        assert result.returncode == 0, f"{step.get('name')}: {result.stderr}"


def _run_restore_harness(tmp_path, *, corrupt_evidence_hash=False):
    import hashlib
    import json
    import os
    import shutil
    import subprocess
    import zipfile

    steps = _workflow()["jobs"]["diagnose-lsug"]["steps"]
    meta_step = next(step for step in steps if step.get("id") == "run-meta")
    restore_step = next(step for step in steps if "End-Evidence" in step.get("name", ""))

    db_bytes = b"exact-test-sqlite-snapshot"
    db_sha = hashlib.sha256(db_bytes).hexdigest()
    expected_sha = ("0" * 64) if corrupt_evidence_hash else db_sha
    evidence = {
        "phase": "end",
        "run_identity": {
            "workflow_run_id": 47881041536,
            "workflow_run_attempt": 1,
            "commit_sha": "2dd5b67968162efedf87cc9f174162b4d7f3acf3",
        },
        "sources": [{"path": "historical_ohlcv.sqlite", "sha256": expected_sha}],
    }
    evidence_file = tmp_path / "trading_radar_run_evidence_end.json"
    evidence_file.write_text(json.dumps(evidence), encoding="utf-8")

    bundle = tmp_path / "historical_ohlcv_bundle_47881041536_1.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("test-payload.txt", "read-only fixture")
    bundle_sha = hashlib.sha256(bundle.read_bytes()).hexdigest()
    bundle_size = bundle.stat().st_size

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    shutil.copy2(evidence_file, fixtures / evidence_file.name)
    shutil.copy2(bundle, fixtures / bundle.name)
    (fixtures / "db.bin").write_bytes(db_bytes)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, shutil, sys\n"
        "args=sys.argv[1:]\n"
        "def val(flag): return args[args.index(flag)+1]\n"
        "if args[0]=='api' and '/actions/runs/' in args[1]:\n"
        " print(json.dumps({'path':'.github/workflows/main.yml','head_sha':'2dd5b67968162efedf87cc9f174162b4d7f3acf3','run_attempt':1,'status':'completed','name':'taegliche Analyse Sektoren'}))\n"
        "elif args[0]=='api' and '/releases/tags/historical-ohlcv' in args[1]:\n"
        f" print(json.dumps({{'assets':[{{'name':'historical_ohlcv_bundle_47881041536_1.zip','size':{bundle_size},'digest':'sha256:{bundle_sha}'}}]}}))\n"
        "elif args[0]=='run' and args[1]=='download':\n"
        " target=val('--dir'); os.makedirs(target,exist_ok=True); shutil.copy2(os.path.join(os.environ['FIXTURES'],'trading_radar_run_evidence_end.json'),target)\n"
        "elif args[0]=='release' and args[1]=='download':\n"
        " target=val('--dir'); os.makedirs(target,exist_ok=True); shutil.copy2(os.path.join(os.environ['FIXTURES'],val('--pattern')),target)\n"
        "else: sys.exit(9)\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    fake_python = bin_dir / "python"
    fake_python.write_text(
        "#!/usr/bin/env python3\n"
        "import os, pathlib, sys\n"
        "args=sys.argv[1:]\n"
        "assert args[:2]==['ohlcv_release_bundle.py','extract']\n"
        "def val(flag): return args[args.index(flag)+1]\n"
        "pathlib.Path(val('--db')).write_bytes(pathlib.Path(os.environ['FIXTURES'],'db.bin').read_bytes())\n"
        "pathlib.Path(val('--universe')).write_text('{}',encoding='utf-8')\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)

    env = os.environ.copy()
    env.update({
        "PATH": f"{bin_dir}:{env['PATH']}",
        "FIXTURES": str(fixtures),
        "GITHUB_OUTPUT": str(tmp_path / "github_output.txt"),
        "GITHUB_REPOSITORY": "joergneuber/Sektor-Analyse",
        "PRODUCTION_RUN_ID": "47881041536",
        "PRODUCTION_RUN_ATTEMPT": "1",
        "EXPECTED_HEAD_SHA": "2dd5b67968162efedf87cc9f174162b4d7f3acf3",
        "NMM_HISTORICAL_OHLCV_DB": str(tmp_path / "historical_ohlcv.sqlite"),
        "NMM_HISTORICAL_OHLCV_DYNAMIC_UNIVERSE": str(tmp_path / "historical_ohlcv_universe.json"),
    })
    meta = subprocess.run(["bash", "-c", meta_step["run"]], env=env, text=True, capture_output=True)
    assert meta.returncode == 0, meta.stdout + meta.stderr
    restore = subprocess.run(["bash", "-c", restore_step["run"]], env=env, text=True, capture_output=True)
    return restore


def test_restore_shell_accepts_exact_matching_run_evidence_and_release_bundle(tmp_path):
    result = _run_restore_harness(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "LSUG_RELEASE_SNAPSHOT=PASS" in result.stdout


def test_restore_shell_fails_closed_when_database_hash_differs_from_run_evidence(tmp_path):
    result = _run_restore_harness(tmp_path, corrupt_evidence_hash=True)
    assert result.returncode != 0
    assert "LSUG_RELEASE_SNAPSHOT=PASS" not in result.stdout
