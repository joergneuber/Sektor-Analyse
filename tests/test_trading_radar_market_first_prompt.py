from pathlib import Path
from trading_radar_neuauswertung import (
    FIVE_PHASE_REPORT_CONTRACT,
    RADAR_INSTRUCTION,
    audit_market_first_content,
    validate_macro_phase_block,
    validate_thesis_ids_match_report,
)


def test_prompt_declares_market_first_and_portfolio_last():
    assert RADAR_INSTRUCTION.index("GESAMTMARKT UND MARKTREGIME") < RADAR_INSTRUCTION.index("RELATIVE STAERKE")
    assert RADAR_INSTRUCTION.index("RELATIVE STAERKE") < RADAR_INSTRUCTION.index("MAKROPHASE UND AUSBLICK")
    assert RADAR_INSTRUCTION.index("MAKROPHASE UND AUSBLICK") < RADAR_INSTRUCTION.index("TECHNISCHE KANDIDATEN")
    assert RADAR_INSTRUCTION.index("TECHNISCHE KANDIDATEN") < RADAR_INSTRUCTION.index("PORTFOLIO-AUSWIRKUNG")


def test_market_first_audit_flags_missing_rotation_and_regime():
    report = """1 · Trading-Radar
Portfolio war schwach.
2 · Thesen-Update
Keine Thesen.
3 · Ereignisradar
Ein Ereignis.
4 · Assetklassenvergleich
Keine Daten.
5 · Technische Kandidaten
Keine Kandidaten.
6 · Portfolio & Risiko
Viele Positionen.
7 · MSCI-Vergleich
Vergleich.
8 · Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert any("Marktregime" in e for e in errors)
    assert any("Kapitalrotation" in e for e in errors)


def test_market_first_audit_accepts_market_led_structure():
    # Keep this acceptance fixture aligned with the production gate contract:
    # individually labeled market fields, a complete thesis record, and all
    # four required candidate groups explicitly represented (empty is valid).
    report = """### 1. Trading-Radar
Indizes und Marktbreite: S&P 500 and Nasdaq breadth weaken.
Zinsen/Renditen: US 10Y Treasury yield rises to 4.2%.
Dollar/Liquidität/Volatilität: DXY 102.3 and VIX 18.4 rise; liquidity remains tight.
Marktregime: risk-off.
### MAKROPHASE
Status: EINDEUTIG
Phase: Hochkonjunktur
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Robustes nominales Wachstum bei anhaltendem Preisdruck.
Stützende Evidenz: ISM und Inflationsdaten aus dem aktuellen Makro-Briefing.
Gegenbelege: Schwächere Frühindikatoren begrenzen die Sicherheit.
Datenlücken und Revisionen: Keine bekannten Revisionen; einzelne Zeitreihen sind verzögert.
Makro-Gate: FREIGEGEBEN
### 2. Thesen-Update
These T1:
Gegenbelege: Earnings remain resilient despite weak breadth.
Alternative: sideways market if volatility fades.
Bestätigungstrigger: breadth improves across several sessions.
Invalidierungstrigger: S&P 500 falls below the last confirmed swing low.
### 3. Ereignisradar
FOMC.
### 4. Assetklassenvergleich
Relative Stärke zeigt Rotation aus Growth in Energie; Gewinner und Verlierer divergieren.
### 5. Technische Kandidaten
### JETZT TECHNISCH PRÜFEN
Keine Kandidaten.
### AUF TRIGGER WARTEN
Keine Kandidaten.
### EREIGNIS ABWARTEN
Keine Kandidaten.
### NICHT HANDELBAR
Keine Kandidaten.
### 6. Portfolio & Risiko
Relevante Auswirkungen.
### 7. MSCI-Vergleich
Vergleich.
### 8. Daten-/Prüfanhang
Daten."""
    assert audit_market_first_content(report) == []


def test_market_first_normalizer_adds_evidence_labels_and_explicit_empty_groups():
    from trading_radar_neuauswertung import normalize_market_first_report_structure, audit_market_first_content

    report = """1. Trading-Radar
Hauptaussage: Eine flächendeckende aggressive Rally ist nicht tragfähig; disziplinierte Kapitalrotation dominiert. US 10Y Treasury bei 5,0000%, 10Y TIPS bei 2,6600%.

**Live-Marktbelege (Yahoo Finance; Schlusskurse, keine Prognose):**
- Index S&P 500 (^GSPC): letzter Schluss 7722.60; 1M +0.67%; 3M +1.61%.
- Index Nasdaq Composite (^IXIC): letzter Schluss 26477.81; 1M -1.19%; 3M +2.18%.
- Index Russell 2000 (^RUT): letzter Schluss 2818.87; 1M +0.39%; 3M -5.47%.
- Volatilität VIX: 17.40
- Dollar-Proxy DXY (DX-Y.NYB): 102.32
- Anleihe-ETF TLT 1M: +4.77%.
- Marktbreite-Proxy: 7/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt.

2. Thesen-Update
- Keine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung.

3. Ereignisradar
- Keine relevanten Ereignisse im geprüften Zeitraum.

4. Assetklassenvergleich
Relative Stärke und Kapitalrotation zeigen selektive Gewinner und Verlierer.

5. Technische Kandidaten
Keine belastbaren technischen Kandidaten; keine Handelsfreigabe.

6. Portfolio & Risiko
Portfolio bleibt getrennt von der Marktregimebewertung.
"""
    normalized = normalize_market_first_report_structure(report)
    assert "Indizes/Marktbreite:" in normalized
    assert "Zinsen/Renditen:" in normalized
    assert "Dollar/Liquidität/Volatilität:" in normalized
    assert "Marktregime:" in normalized
    assert "Basisszenario:" not in normalized  # no synthetic legacy field without MAKROPHASE
    assert normalized.count("JETZT TECHNISCH PRÜFEN: Keine Kandidaten") == 1
    assert any("MAKROPHASE: kanonischer Block fehlt" in error for error in audit_market_first_content(normalized))


def test_reusable_prompt_requires_five_phase_contract_and_stable_active_thesis_ids():
    for value in ("EINDEUTIG", "ÜBERGANG", "GEMISCHT", "NICHT EINDEUTIG"):
        assert value in RADAR_INSTRUCTION
    for phase in ("Aufschwung", "Hochkonjunktur", "Abschwung", "Tiefpunkt", "Erholung"):
        assert phase in RADAR_INSTRUCTION
    assert "Sonderzustand: <STAGFLATION|KEINER>" in RADAR_INSTRUCTION
    assert "überlappender Sonderzustand" in RADAR_INSTRUCTION
    assert "unter derselben thesis_id" in RADAR_INSTRUCTION
    assert "replaced_by" in RADAR_INSTRUCTION
    assert "Keine drei Szenarien" in RADAR_INSTRUCTION
    assert "Makrophase, SPY-relative Sektorstärke und deskriptive Marktbreite" in RADAR_INSTRUCTION
    from pathlib import Path
    fallback_source = (Path(__file__).resolve().parents[1] / "chatgpt_fallback_paket.py").read_text(encoding="utf-8")
    assert "Phase: <Aufschwung|Hochkonjunktur|Abschwung|Tiefpunkt|Erholung oder leer>" in fallback_source
    assert "Sonderzustand: <STAGFLATION|KEINER>" in fallback_source
    assert "FRED: DFII10" in fallback_source
    assert "Phase: <Frühzyklus|Mittlerer Zyklus|Spätzyklus/Inflation|Stagflation|Rezession" not in fallback_source


def test_all_production_and_retry_prompts_share_one_canonical_thesis_status_contract():
    from pathlib import Path
    from trading_radar_thesen import CANONICAL_STATUSES, VALID_STATUS

    root = Path(__file__).resolve().parents[1]
    main_prompt = (root / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    expected = (
        "NEU", "BESTÄTIGT", "ABGESCHWÄCHT",
        "WARTET AUF EREIGNIS", "INVALIDIERT", "ERSETZT",
    )
    assert CANONICAL_STATUSES == frozenset(expected)
    assert VALID_STATUS == CANONICAL_STATUSES | {
        "BESTAETIGT", "ABGESCHWAECHT", "WARTET_AUF_EVENT"
    }

    canonical_pipe = "|".join(expected)
    assert main_prompt.count(canonical_pipe) == 2  # production JSON + bounded retry JSON
    assert "Zulässige Status ausschließlich exakt: " + ", ".join(expected) in main_prompt
    normalized_prompt = " ".join(RADAR_INSTRUCTION.split())
    assert "Nur diese Thesenstatus verwenden: " + ", ".join(expected) in normalized_prompt
    assert "VERSTAERKT|ABGESCHWAECHT|WARTET_AUF_EVENT|WIDERLEGT|ERSETZT|UNKLAR" not in main_prompt
    assert "VERSTAERKT|ABGESCHWAECHT|WARTET_AUF_EVENT|WIDERLEGT|ERSETZT|UNKLAR" not in RADAR_INSTRUCTION


def test_replaced_by_is_required_in_every_production_and_retry_json_schema():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    main_prompt = (root / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert main_prompt.count('"replaced_by":null') == 1
    assert main_prompt.count(r'\"replaced_by\":null') == 2
    assert "replaced_by ist immer vorhanden" in main_prompt
    assert "replaced_by ist Pflicht" in main_prompt
    assert '"replaced_by":null' in RADAR_INSTRUCTION
    assert "sonst null" in RADAR_INSTRUCTION


def test_shared_register_validator_rejects_noncanonical_lifecycle_states():
    from trading_radar_neuauswertung import validate_thesis_register

    def item(status, replaced_by=None, thesis_id="T-1"):
        return {
            "thesis_id": thesis_id,
            "version": 1,
            "updated_at": "2026-11-02T08:11:03+00:00",
            "data_cutoff": "2026-11-02T08:11:03+00:00",
            "thesis": "Belegte These",
            "horizon": "4 Wochen",
            "alternative": "Gegenhypothese",
            "evidence": ["Beleg"],
            "counter_evidence": ["Gegenbeleg"],
            "confidence": "mittel",
            "confirm_triggers": ["Trigger"],
            "invalidate_triggers": ["Invalidierung"],
            "event_dependencies": [],
            "asset_classes": ["Aktien"],
            "candidates": [],
            "status": status,
            "replaced_by": replaced_by,
        }

    for invalid_status in ("VERSTAERKT", "WIDERLEGT", "UNKLAR"):
        payload = {
            "data_cutoff": "2026-11-02T08:11:03+00:00",
            "theses": [item(invalid_status)],
        }
        assert any("unzulaessiger Status" in error for error in validate_thesis_register(payload))


def test_shared_register_validator_enforces_replaced_by_relationship():
    from trading_radar_neuauswertung import validate_thesis_register

    def item(thesis_id, status, replaced_by):
        return {
            "thesis_id": thesis_id,
            "version": 1,
            "updated_at": "2026-11-02T08:11:03+00:00",
            "data_cutoff": "2026-11-02T08:11:03+00:00",
            "thesis": "Belegte These",
            "horizon": "4 Wochen",
            "alternative": "Gegenhypothese",
            "evidence": ["Beleg"],
            "counter_evidence": ["Gegenbeleg"],
            "confidence": "mittel",
            "confirm_triggers": ["Trigger"],
            "invalidate_triggers": ["Invalidierung"],
            "event_dependencies": [],
            "asset_classes": ["Aktien"],
            "candidates": [],
            "status": status,
            "replaced_by": replaced_by,
        }

    old = item("T-OLD", "ERSETZT", "T-NEW")
    active = item("T-NEW", "BESTÄTIGT", None)
    payload = {
        "data_cutoff": "2026-11-02T08:11:03+00:00",
        "theses": [old, active],
    }
    assert validate_thesis_register(payload) == []

    active["status"] = "INVALIDIERT"
    errors = validate_thesis_register(payload)
    assert any("aktive Nachfolger-ID" in error for error in errors)


def test_shared_register_validator_migrates_legacy_missing_replaced_by_to_null():
    from trading_radar_neuauswertung import validate_thesis_register

    thesis = {
        "thesis_id": "T-LEGACY",
        "version": 1,
        "updated_at": "2026-11-02T08:11:03+00:00",
        "data_cutoff": "2026-11-02T08:11:03+00:00",
        "thesis": "Belegte These",
        "horizon": "4 Wochen",
        "alternative": "Gegenhypothese",
        "evidence": ["Beleg"],
        "counter_evidence": ["Gegenbeleg"],
        "confidence": "mittel",
        "confirm_triggers": ["Trigger"],
        "invalidate_triggers": ["Invalidierung"],
        "event_dependencies": [],
        "asset_classes": ["Aktien"],
        "candidates": [],
        "status": "BESTÄTIGT",
    }
    payload = {"data_cutoff": thesis["data_cutoff"], "theses": [thesis]}
    assert validate_thesis_register(payload) == []
    assert thesis["replaced_by"] is None


def test_production_and_normalizer_prompts_share_the_canonical_five_phase_contract():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    main_source = (root / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    radar_prompt_source = main_source.split('prompt = """', 1)[1].split('""".replace', 1)[0]
    for field in (
        "MAKROPHASE", "Status:", "Phase:", "Sonderzustand:", "Übergang nach:", "Kurzbegründung:",
        "Stützende Evidenz:", "Gegenbelege:", "Datenlücken und Revisionen:",
        "Makro-Datenpaket-Gate:", "Makrophasen-Gate:",
    ):
        assert field in FIVE_PHASE_REPORT_CONTRACT
        assert "__FIVE_PHASE_REPORT_CONTRACT__" in radar_prompt_source
        assert field in RADAR_INSTRUCTION
    assert "Basisszenario plus Alternativen" not in radar_prompt_source
    assert "Positives Alternativszenario:" not in radar_prompt_source
    assert "Negatives Alternativszenario:" not in radar_prompt_source
    assert "M-09-Eintrittsbedingungen" not in RADAR_INSTRUCTION
    assert "XLV/XLE" in RADAR_INSTRUCTION  # explicitly excluded as a phase-gate
    assert "keine operativen Gates" in RADAR_INSTRUCTION


def test_macro_phase_block_accepts_all_four_status_field_combinations():
    cases = (
        ("EINDEUTIG", "Aufschwung", "", True),
        ("ÜBERGANG", "Aufschwung", "Hochkonjunktur", True),
        ("GEMISCHT", "", "", True),
        ("NICHT EINDEUTIG", "", "", True),
    )
    for status, phase, target, valid in cases:
        block = f"""### MAKROPHASE
Status: {status}
Phase: {phase}
Sonderzustand: KEINER
Übergang nach: {target}
Kurzbegründung: Begründung aus aktuellen Daten.
Stützende Evidenz: Messwert A, Zeitraum B, Quelle C.
Gegenbelege: Gegenbeleg D oder keine belastbaren Gegenbelege.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
"""
        assert (validate_macro_phase_block(block) == []) is valid


def test_macro_phase_block_rejects_invalid_status_phase_pair_and_legacy_scenarios():
    invalid = """### MAKROPHASE
Status: ÜBERGANG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach: Aufschwung
Kurzbegründung: Begründung aus aktuellen Daten.
Stützende Evidenz: Messwert A, Zeitraum B, Quelle C.
Gegenbelege: Gegenbeleg D.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
Basisszenario: Wachstum.
"""
    errors = validate_macro_phase_block(invalid)
    assert any("ÜBERGANG" in error for error in errors)
    assert any("Basisszenario" in error for error in errors)
    invalid_status = invalid.replace("Status: ÜBERGANG", "Status: SCHWEBE")
    assert any("Status" in error for error in validate_macro_phase_block(invalid_status))


def test_new_macro_phase_report_does_not_receive_a_synthetic_baseline_scenario():
    from trading_radar_neuauswertung import normalize_market_first_report_structure

    report = """1. Trading-Radar
Hauptaussage: Der Markt zeigt divergierende Konjunktur- und Inflationssignale.
### MAKROPHASE
Status: GEMISCHT
Phase:
Übergang nach:
Kurzbegründung: Wachstum und Inflation liefern widersprüchliche Hinweise.
Stützende Evidenz: Quelle A mit Messwert B.
Gegenbelege: Quelle C widerspricht Quelle A.
Datenlücken und Revisionen: Eine Zeitreihe ist noch vorläufig.
Makro-Gate: FREIGEGEBEN
2. Thesen-Update
Keine neue These; Thesenregister geprüft.
3. Ereignisradar
Keine Ereignisse.
4. Assetklassenvergleich
Relative Stärke und Rotation divergieren.
5. Technische Kandidaten
Keine Kandidaten.
6. Portfolio & Risiko
Keine Änderung.
"""
    normalized = normalize_market_first_report_structure(report)
    assert "Basisszenario:" not in normalized


def test_shared_register_validator_normalizes_documented_ascii_status_aliases():
    from trading_radar_neuauswertung import validate_thesis_register

    thesis = {
        "thesis_id": "T-ALIAS",
        "version": 1,
        "updated_at": "2026-11-02T08:11:03+00:00",
        "data_cutoff": "2026-11-02T08:11:03+00:00",
        "thesis": "Belegte These",
        "horizon": "4 Wochen",
        "alternative": "Gegenhypothese",
        "evidence": ["Beleg"],
        "counter_evidence": ["Gegenbeleg"],
        "confidence": "mittel",
        "confirm_triggers": ["Trigger"],
        "invalidate_triggers": ["Invalidierung"],
        "event_dependencies": [],
        "asset_classes": ["Aktien"],
        "candidates": [],
        "status": "BESTAETIGT",
        "replaced_by": None,
    }
    payload = {"data_cutoff": thesis["data_cutoff"], "theses": [thesis]}
    assert validate_thesis_register(payload) == []
    assert thesis["status"] == "BESTÄTIGT"



def test_production_and_retry_prompts_forbid_archived_thesis_id_reactivation():
    import ast

    project_root = Path(__file__).resolve().parents[1]
    production_path = project_root / "Trading_Radar_Alleinauswertung.py"
    production = production_path.read_text(encoding="utf-8")
    normalization = (project_root / "trading_radar_neuauswertung.py").read_text(encoding="utf-8")
    for source in (production, normalization):
        assert "archivierte thesis_id" in source
        assert "niemals reaktiv" in source
        assert "deterministischen thesis_id" in source or "deterministische thesis_id" in source

    # Check the actual multi-stage final synthesis prompt assignment, not just
    # an unrelated prompt elsewhere in the same source file.
    tree = ast.parse(production)
    final_prompt_assignments = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "final_prompt" for target in node.targets)
    ]
    assert len(final_prompt_assignments) == 1
    final_prompt_source = ast.get_source_segment(production, final_prompt_assignments[0])
    assert "ARCHIVSPERRE" in final_prompt_source
    assert "führenden oder nachgestellten Leerzeichen" in final_prompt_source
    assert "Version 1" in final_prompt_source

    # Standalone prompt and structural retry retain the same permanent lock.
    assert "archivierte thesis_id sind endgültig gesperrt" in production
    assert "Eine bereits archivierte thesis_id ist endgültig gesperrt" in RADAR_INSTRUCTION



def test_text_only_thesis_fallback_fails_closed_for_replaced_without_same_payload_successor():
    from trading_radar_neuauswertung import ensure_structured_thesis_block

    report = """1. Trading-Radar
Hauptthese: Eine bestehende These wird ersetzt.
Zeithorizont: 4 Wochen
Konfidenz: mittel
Stärkste Belege:
- Quelle A belegt die These.
Wichtigste Gegenbelege:
- Quelle B spricht gegen die These.
Belegte Top-Profiteur-Kandidaten:
- Aktien
Positives Alternativszenario: Alternative A.
Negatives Alternativszenario: Alternative B.

2. Thesen-Update
Thesen-ID: T-ALT
Version: 2
Status: ERSETZT
Bestätigungstrigger: Nachfolger übernimmt die These.
Invalidierungstrigger: Nachfolger wird widerlegt.
Gegenbelege: Quelle B.

3. Ereignisradar
Keine relevanten Ereignisse.
"""
    recovered, changed = ensure_structured_thesis_block(report)
    assert changed is False
    assert "```TRADING_RADAR_THESEN_JSON" not in recovered
    assert "Status: ERSETZT" in recovered


def test_shared_thesis_register_validator_rejects_surrounding_id_whitespace():
    from trading_radar_neuauswertung import validate_thesis_register

    thesis = {
        "thesis_id": "T-1 ",
        "version": 1,
        "updated_at": "2026-11-02T08:11:03+00:00",
        "data_cutoff": "2026-11-02T08:11:03+00:00",
        "thesis": "Belegte These",
        "horizon": "4 Wochen",
        "alternative": "Gegenhypothese",
        "evidence": ["Beleg"],
        "counter_evidence": ["Gegenbeleg"],
        "confidence": "mittel",
        "confirm_triggers": ["Trigger"],
        "invalidate_triggers": ["Invalidierung"],
        "event_dependencies": [],
        "asset_classes": ["Aktien"],
        "candidates": [],
        "status": "NEU",
        "replaced_by": None,
    }
    errors = validate_thesis_register({
        "data_cutoff": "2026-11-02T08:11:03+00:00",
        "theses": [thesis],
    })
    assert any("umgebenden Leerzeichen" in error for error in errors)


def _compact_register_fallback_report(*, comparison_status="PASS", include_counter_evidence=True):
    counter = (
        "  - Gegenbelege: Steigende Realzinsen belasten die Bewertungen defensiver Versorger.\n"
        if include_counter_evidence else ""
    )
    return (
        "1. Trading-Radar\n"
        "Indizes/Marktbreite: S&P 500 +0.8%; Nasdaq -0.4%; Marktbreite 5/11.\n"
        "Zinsen/Renditen: US 10Y Treasury Rendite 4.92%; Realzins 2.88%.\n"
        "Dollar/Liquidität/Volatilität: VIX 26.62; Dollarproxy 28.50; Liquidität eng.\n"
        "Marktregime: Restriktives Zinsregime mit selektiver defensiver Rotation.\n"
        "MAKROPHASE\n"
        "Status: EINDEUTIG\n"
        "Phase: Aufschwung\nSonderzustand: KEINER\n"
        "Übergang nach: \n"
        "Kurzbegründung: Robustes Wachstum bei restriktiven Finanzierungsbedingungen.\n"
        "Stützende Evidenz: S&P 500 und Marktbreite 5/11 am gemeinsamen Datenstichtag.\n"
        "Gegenbelege: Schwache Marktbreite begrenzt die Sicherheit.\n"
        "Datenlücken und Revisionen: Keine bekannten Revisionen.\n"
        "Makro-Gate: FREIGEGEBEN\n"
        "2. Thesen-Update\n"
        "Thesenregister – kompakte Übersicht:\n"
        "- Thesen-ID: DEF_VERSORGER_2026 | Version 1 | Status NEU | Konfidenz mittel\n"
        "  - Datenstichtag: 2026-11-24T04:59:12+00:00\n"
        "  - Aktualisiert: 2026-11-24T04:59:12+00:00\n"
        "  - These: Versorger als defensiver Anker bei hoher Zinsunsicherheit\n"
        "  - Horizont: Mittelfristig\n"
        "  - Alternative: Sektor-Rotation in zyklische Werte setzt sich fort\n"
        "  - Belege: AEP und ED als KAUFKANDIDAT A identifiziert\n"
        + counter
        + "  - Bestätigungstrigger: AEP/ED Ausbruch über 52W-Hoch\n"
        "  - Invalidierungstrigger: Versorger-Sektor-RS fällt unter 0\n"
        "  - Ereignisabhängigkeiten: keine\n"
        "  - Assetklassen: Versorger\n"
        "  - Verknüpfte Kandidaten: AEP; ED\n"
        f"THESENREGISTER-VERGLEICH: {comparison_status}\n"
        "3. Ereignisradar\nKeine relevanten Ereignisse.\n"
        "4. Assetklassenvergleich\nRelative Stärke und Kapitalrotation zeigen defensive Gewinner und Tech-Verlierer.\n"
        "5. Technische Kandidaten\n"
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten\n"
        "AUF TRIGGER WARTEN: Keine Kandidaten\n"
        "EREIGNIS ABWARTEN: Keine Kandidaten\n"
        "NICHT HANDELBAR: Keine Kandidaten\n"
        "6. Portfolio & Risiko\nRisiko kontrolliert.\n"
        "7. MSCI-Vergleich\nBenchmark-Vergleich.\n"
        "8. Daten-/Prüfanhang\nDatenstatus dokumentiert.\n"
    )


def test_market_first_accepts_complete_compact_register_only_after_persisted_comparison_pass():
    report = _compact_register_fallback_report()
    assert audit_market_first_content(report) == []


def test_market_first_does_not_treat_compact_register_as_primary_without_comparison_pass():
    report = _compact_register_fallback_report(comparison_status="NICHT_NACHWEISBAR")
    errors = audit_market_first_content(report)
    assert any("keine einzeln abgrenzbaren Thesen-Datensätze" in item for item in errors)


def test_market_first_rejects_compact_register_fallback_with_missing_counter_evidence():
    report = _compact_register_fallback_report(include_counter_evidence=False)
    errors = audit_market_first_content(report)
    assert any("keine einzeln abgrenzbaren Thesen-Datensätze" in item for item in errors)


def test_thesis_id_match_accepts_single_character_id_in_compact_register():
    report = """2. Thesen-Update
Thesenregister – kompakte Übersicht:
T | Version: 2 | Status: BESTÄTIGT | Konfidenz: 70%
THESENREGISTER-VERGLEICH: PASS
3. Ereignisradar
CPI."""
    payload = {"theses": [{"thesis_id": "T"}]}
    assert validate_thesis_ids_match_report(report, payload) == []


def test_thesis_id_match_detects_mismatch_for_single_character_compact_id():
    report = """2. Thesen-Update
Thesenregister – kompakte Übersicht:
T | Version: 2 | Status: BESTÄTIGT | Konfidenz: 70%
THESENREGISTER-VERGLEICH: PASS
3. Ereignisradar
CPI."""
    payload = {"theses": [{"thesis_id": "OTHER"}]}
    findings = validate_thesis_ids_match_report(report, payload)
    assert findings and "fehlgeschlagen" in findings[0], findings


def test_thesis_id_match_still_requires_label_for_unlabelled_multi_character_compact_id():
    report = """2. Thesen-Update
Thesenregister – kompakte Übersicht:
OTHER | Version: 2 | Status: BESTÄTIGT | Konfidenz: 70%
THESENREGISTER-VERGLEICH: PASS
3. Ereignisradar
CPI."""
    payload = {"theses": [{"thesis_id": "OTHER"}]}
    findings = validate_thesis_ids_match_report(report, payload)
    assert findings and "keine eindeutigen These-IDs extrahierbar" in findings[0], findings


def test_market_first_audit_accepts_single_character_id_in_compact_fallback():
    report = """### 1. Trading-Radar
Indizes/Marktbreite: S&P 500 breadth 8/11.
Zinsen/Renditen: US 10Y Treasury yield 4.2%.
Dollar/Liquidität/Volatilität: DXY 102.3 and VIX 18.4.
Marktregime: risk-off.
Basisszenario: defensive market conditions.
### 2. Thesen-Update
Thesenregister – kompakte Übersicht:
T | Version: 2 | Status: BESTÄTIGT | Konfidenz: 70%
These: Defensive Marktthese mit bestätigtem Trend.
Horizont: 3 Monate.
Alternative: Seitwärtsbewegung bei nachlassender Volatilität.
Belege: Marktbreite bleibt schwach.
Gegenbelege: Unternehmensgewinne bleiben robust.
Bestätigungstrigger: Marktbreite fällt weiter.
Invalidierungstrigger: Marktbreite steigt über 9/11.
Assetklassen: Anleihen; Gold.
Ereignisabhängigkeiten: keine.
Verknüpfte Kandidaten: keine.
Datenstichtag: 2026-11-24T10:00:00Z
Aktualisiert: 2026-11-24T10:00:00Z
THESENREGISTER-VERGLEICH: PASS
### 3. Ereignisradar
CPI.
### 4. Assetklassenvergleich
Relative Stärke zeigt Rotation aus Growth in Energie; Gewinner und Verlierer divergieren.
### 5. Technische Kandidaten
### JETZT TECHNISCH PRÜFEN
Keine Kandidaten.
### AUF TRIGGER WARTEN
Keine Kandidaten.
### EREIGNIS ABWARTEN
Keine Kandidaten.
### NICHT HANDELBAR
Keine Kandidaten.
### 6. Portfolio & Risiko
Relevante Auswirkungen.
### 7. MSCI-Vergleich
Vergleich.
### 8. Daten-/Prüfanhang
Daten."""
    errors = audit_market_first_content(report)
    assert not any("keine einzeln abgrenzbaren Thesen-Datensätze" in error for error in errors), errors
    assert not any("Pflichtfeld" in error and "These 1" in error for error in errors), errors



def test_market_first_uses_matching_verified_compact_register_when_prose_fields_precede_id():
    report = _compact_register_fallback_report()
    report = report.replace(
        "2. Thesen-Update\\nThesenregister – kompakte Übersicht:\\n",
        "2. Thesen-Update\\n"
        "Gegenbelege: Steigende Realzinsen belasten die Bewertungen defensiver Versorger.\\n"
        "Alternative: Sektor-Rotation in zyklische Werte setzt sich fort.\\n"
        "Bestätigungstrigger: AEP/ED Ausbruch über 52W-Hoch.\\n"
        "Invalidierungstrigger: Versorger-Sektor-RS fällt unter 0.\\n"
        "These Name nicht aufgelöst (ID): DEF_VERSORGER_2026\\n"
        "Status: BESTÄTIGT\\n"
        "Begründung: Die These bleibt anhand der aktuellen Daten bestätigt.\\n"
        "Thesenregister – kompakte Übersicht:\\n",
        1,
    )

    assert audit_market_first_content(report) == []


def test_stagflation_is_an_overlapping_special_state_not_a_sixth_phase():
    valid = """### MAKROPHASE
Status: EINDEUTIG
Phase: Hochkonjunktur
Sonderzustand: STAGFLATION
Übergang nach:
Kurzbegründung: Hochkonjunktur bei zugleich stagnierendem Wachstum und anhaltendem Preisdruck.
Stützende Evidenz: PMI und Inflationsdaten mit Zeitraum und Quelle.
Gegenbelege: Keine belastbaren Gegenbelege.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
"""
    assert validate_macro_phase_block(valid) == []
    invalid = valid.replace("Phase: Hochkonjunktur", "Phase: Stagflation")
    assert any("zulässige Phase" in error for error in validate_macro_phase_block(invalid))
    invalid_overlay = valid.replace("Sonderzustand: STAGFLATION", "Sonderzustand: REZESSION")
    assert any("Sonderzustand" in error for error in validate_macro_phase_block(invalid_overlay))


def test_numeric_tips_evidence_requires_dfii10_source_and_observation_date():
    block = """Datenstand UTC: 2026-12-15T18:57:00+00:00
### MAKROPHASE
Status: EINDEUTIG
Phase: Hochkonjunktur
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Robustes Wachstum.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 % (Quelle: US Treasury, Datenstand: 2026-10-21).
Gegenbelege: Keine belastbaren Gegenbelege.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
"""
    errors = validate_macro_phase_block(block)
    assert any("DFII10" in error for error in errors), errors
    valid = block.replace(
        "Quelle: US Treasury, Datenstand: 2026-10-21",
        "Quelle: FRED DFII10, Datenstand: 2026-12-10",
    )
    assert validate_macro_phase_block(valid) == []
    stale = valid.replace("Datenstand: 2026-12-10", "Datenstand: 2026-12-01")
    assert any("älter als 7 Kalendertage" in error for error in validate_macro_phase_block(stale)), validate_macro_phase_block(stale)
    detached = valid.replace(
        "Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)",
        "Realzins 10Y TIPS bei 2.80 %; Quelle: FRED DFII10, Datenstand: 2026-12-10",
    ).replace("2.80 %; Quelle:", "2.80 %; Quelle:")
    assert any("unmittelbar angehängte Quelle" in error for error in validate_macro_phase_block(detached))
