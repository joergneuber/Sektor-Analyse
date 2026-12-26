from pathlib import Path

import Trading_Radar_Alleinauswertung as production


FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "trading_radar"
    / "run506095_vix_failure_excerpt.txt"
)


def test_run506095_replay_repairs_vix_using_same_run_snapshot_and_removes_stale_audit():
    original = FIXTURE.read_text(encoding="utf-8")
    assert "Cboe Volatility Index (^VIX): 23.77" in original
    assert "Volatilität VIX: 17.39" in original
    assert "23.77 statt 17.39" in original

    replayed, sync_findings = production._trading_radar_five_part_live_market_summary_synchronisieren(
        original
    )
    replayed, consistency_findings = production._trading_radar_apply_report_consistency_gate(
        replayed
    )

    assert sync_findings == []
    assert consistency_findings == []
    assert "Cboe Volatility Index (^VIX): 17.39" in replayed
    assert "23.77 statt 17.39" not in replayed
    assert "Volatilität VIX: 17.39" in replayed
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in replayed
    assert original == FIXTURE.read_text(encoding="utf-8")


def test_historical_replay_pipeline_runs_full_deterministic_repairs_without_findings():
    from scripts.replay_trading_radar_report import repair_report_text

    original = FIXTURE.read_text(encoding="utf-8")
    replayed, findings = repair_report_text(original)

    assert findings == []
    assert "Cboe Volatility Index (^VIX): 17.39" in replayed
    assert "23.77 statt 17.39" not in replayed
    assert "Volatilität VIX: 17.39" in replayed
    assert "TRADING_RADAR_FACHLICH_FINAL=" not in replayed


def test_run506095_replay_is_idempotent_and_preserves_macro_blocker():
    original = FIXTURE.read_text(encoding="utf-8")

    once, findings_once = production._trading_radar_five_part_live_market_summary_synchronisieren(
        original
    )
    once, consistency_once = production._trading_radar_apply_report_consistency_gate(once)
    twice, findings_twice = production._trading_radar_five_part_live_market_summary_synchronisieren(
        once
    )
    twice, consistency_twice = production._trading_radar_apply_report_consistency_gate(twice)

    assert findings_once == findings_twice == []
    assert consistency_once == consistency_twice == []
    assert twice == once
    # The replay may repair stale market prose, but it must not grant macro approval.
    assert "Makrophasen-Gate: GESPERRT" in once


def test_replay_fails_closed_when_snapshot_has_no_unique_dated_vix_observation():
    original = FIXTURE.read_text(encoding="utf-8")
    broken = original.replace(
        "- Volatilität VIX: 17.39 | Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-12-20T11:01:12+00:00; Datenstichtag: 2026-12-18; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.",
        "- Volatilität VIX: NICHT VERFÜGBAR.",
    )
    assert broken != original
    replayed, findings = production._trading_radar_five_part_live_market_summary_synchronisieren(
        broken
    )
    assert findings
    assert "Cboe Volatility Index (^VIX): 23.77" in replayed


def test_us10y_narrative_cleanup_runs_after_public_normalizer_removes_legacy_gate():
    from trading_radar_neuauswertung import normalize_market_first_report_structure

    fixture = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "trading_radar_run49828990419_original.txt"
    )
    normalized = normalize_market_first_report_structure(
        fixture.read_text(encoding="utf-8")
    )
    assert "Makro-Gate:" not in normalized

    repaired = production._trading_radar_makrophase_us10y_narrative_sperren(normalized)

    assert "4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14)" not in repaired
    assert "wird in der kanonischen Zinsen/Renditen-Zeile ausgewiesen" in repaired
    assert "US-10J-Rendite (^TNX): 4.84%" in repaired


def test_us10y_cleanup_without_safe_macro_boundary_preserves_canonical_numeric_row():
    report = """1. Trading-Radar
MAKROPHASE
Status: EINDEUTIG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Test-Makrophase.
Stützende Evidenz: Testquelle.
Gegenbelege: Testgegenbeleg.
Datenlücken und Revisionen: Keine.
Die Rendite der 10-jährigen US-Staatsanleihen verharrt bei 4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14).
Zinsen/Renditen: US-10J-Rendite (^TNX): 4.84% (Quelle: Yahoo Finance (^TNX)).
2. Thesen-Update
"""
    repaired = production._trading_radar_makrophase_us10y_narrative_sperren(report)

    assert "4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14)" not in repaired
    assert "US-10J-Rendite (^TNX): 4.84%" in repaired


def test_us10y_cleanup_without_any_boundary_does_not_rewrite_canonical_row():
    report = """1. Trading-Radar
MAKROPHASE
Status: EINDEUTIG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Die Rendite der 10-jährigen US-Staatsanleihen verharrt bei 4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14).
US-10J-Rendite (^TNX): 4.84% (Quelle: Yahoo Finance (^TNX)).
2. Thesen-Update
"""
    repaired = production._trading_radar_makrophase_us10y_narrative_sperren(report)

    assert "4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14)" not in repaired
    assert "US-10J-Rendite (^TNX): 4.84%" in repaired


def test_replay_runs_full_market_snapshot_sync_before_narrow_final_sync():
    import ast

    replay_source = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "replay_trading_radar_report.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(replay_source)
    repair = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "repair_report_text"
    )
    calls = []
    for node in ast.walk(repair):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute):
            calls.append((node.func.attr, node.lineno))
        elif isinstance(node.func, ast.Name):
            calls.append((node.func.id, node.lineno))
    macro_us10y_cleanup = next(line for name, line in calls
                               if name == "_trading_radar_makrophase_us10y_narrative_sperren")
    canonical_us10y = next(line for name, line in calls
                           if name == "_trading_radar_kanonische_us10y_zeile_normalisieren")
    full_sync = next(line for name, line in calls
                     if name == "_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren")
    sector_rs_sync = next(line for name, line in calls
                          if name == "synchronize_public_sector_rs_claims")
    final_sync = next(line for name, line in calls
                      if name == "_trading_radar_five_part_live_market_summary_synchronisieren")
    additional_snapshot_sync = next(line for name, line in calls
                                    if name == "_trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren")
    assert macro_us10y_cleanup < canonical_us10y < full_sync < additional_snapshot_sync < sector_rs_sync < final_sync


def test_historical_replay_applies_canonical_sector_rs_value_and_date_to_current_claims():
    from trading_radar_five_part import FIVE_SECTION_NAMES, synchronize_public_sector_rs_claims

    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    matrix = ["Gemeinsamer Datenstichtag: 2026-12-18"]
    for ticker in tickers:
        value = "+1.90" if ticker == "XLE" else "+0.00"
        matrix.append(f"- Sektor ({ticker}) 1M-RS +0.00%; 3M-RS {value}%")
    bodies = {
        1: "Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 % (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16).",
        2: "\n".join(["Relative-Stärke-Matrix:", *matrix]),
        3: "Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 % (Quelle: Yahoo Finance, Datenstichtag: 2026-12-11).",
        4: "Keine technischen Kandidaten.",
        5: "Portfolio-Auswirkung: keine Positionen.",
    }
    report = "\n\n".join(
        f"{i}. {title}\n\n{bodies[i]}"
        for i, title in enumerate(FIVE_SECTION_NAMES, start=1)
    )

    repaired = synchronize_public_sector_rs_claims(report)
    assert repaired.count("3M-Relative-Stärke bei +1.90 %") == 2, repaired
    assert repaired.count("Sektor-RS-Datenstichtag: 2026-12-18") == 2, repaired
    assert "Datenstichtag: 2026-12-16" not in repaired
    assert "Datenstichtag: 2026-12-11" not in repaired
    assert "3M-Relative-Stärke bei -2.50 %" not in repaired


def test_historical_annex_evidence_fails_closed_on_run_or_completeness_mismatch():
    from scripts.replay_trading_radar_report import validate_historical_evidence

    manifest = {
        "run_id": "50609516198",
        "commit_sha": "0b818bccd6ee3dffe859968a13dfc0143277cb99",
        "technical_annex": {
            "status": "COMPLETE",
            "missing_sources": [],
            "sha256": "a" * 64,
            "size_bytes": 1024,
            "record_counts": {"open_positions": 19, "closed_positions_full_history": 53},
        },
    }
    assert validate_historical_evidence(
        manifest,
        expected_run_id="50609516198",
        expected_commit_sha="0b818bccd6ee3dffe859968a13dfc0143277cb99",
    ) == []

    broken = {**manifest, "technical_annex": {**manifest["technical_annex"], "status": "INCOMPLETE"}}
    errors = validate_historical_evidence(
        broken,
        expected_run_id="50609516198",
        expected_commit_sha="0b818bccd6ee3dffe859968a13dfc0143277cb99",
    )
    assert any("nicht als COMPLETE" in error for error in errors)
    assert any("nicht zum erwarteten Run-ID" in error for error in validate_historical_evidence(
        manifest,
        expected_run_id="999999",
        expected_commit_sha="0b818bccd6ee3dffe859968a13dfc0143277cb99",
    ))
