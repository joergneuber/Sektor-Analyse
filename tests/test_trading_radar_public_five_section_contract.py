import re
from pathlib import Path

import trading_radar_five_part as five


def _report(section5=None):
    bodies = {
        1: "Marktregime: neutral.\n[[TRADING_RADAR_EVENTS_BEGIN]]\nKeine relevanten Ereignisse.\n[[TRADING_RADAR_EVENTS_END]]",
        2: "Relative-Stärke-Matrix: Sektor A stärker als SPY.",
        3: "Thesenregister geprüft.\n```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-18T05:00:00Z\",\"theses\":[]}\n```",
        4: "Technische Kandidaten: keine Kandidaten.",
        5: section5 or (
            "Portfolio-Auswirkung: Positionen werden nachgelagert bewertet.\n"
            "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
            "Datensätze: 0\n"
            "Geschlossene Positionen – letzte 10 tatsächliche Handelstage\n"
            "Datensätze: 0\nTECHNISCHE ANLAGE\nDatei: annex.zip\nSHA-256: " + "a" * 64
        ),
    }
    return "\n\n".join(
        f"{index}. {title}\n\n{bodies[index]}"
        for index, title in enumerate(five.FIVE_SECTION_NAMES, start=1)
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"


def _portfolio_payload(open_count=2, closed_count=1):
    lines = [
        "Portfolio-Auswirkung: Positionen und Risiken werden nachgelagert bewertet.",
        "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)",
        f"Datensätze: {open_count}",
    ]
    lines.extend(f"OFFEN #{i} | Ticker=OPEN{i}" for i in range(1, open_count + 1))
    lines.extend([
        "Geschlossene Positionen – letzte 10 tatsächliche Handelstage",
        f"Datensätze: {closed_count}",
    ])
    lines.extend(f"GESCHLOSSEN #{i} | Ticker=CLOSED{i}" for i in range(1, closed_count + 1))
    lines.extend([
        "TECHNISCHE ANLAGE",
        "Datei: annex.zip",
        "SHA-256: " + "a" * 64,
    ])
    return "\n".join(lines)


def test_single_contract_maps_all_five_public_sections():
    report = _report()
    sections = five.extract_public_sections(report)
    assert tuple(sections) == five.PUBLIC_SECTION_KEYS
    assert all(sections[key] for key in five.PUBLIC_SECTION_KEYS)
    assert five.validate_five_part_contract(report) == []


def test_contract_rejects_an_additional_sixth_main_section():
    report = _report() + "\n\n6. Zusätzlicher Hauptabschnitt\n\nUnzulässiger Inhalt.\n"
    findings = five.validate_five_part_contract(report)
    assert any("Zusätzliche nummerierte Hauptabschnitte" in item for item in findings)


def test_contract_rejects_wrongly_named_numbered_section_even_when_five_required_sections_exist():
    report = _report().replace(
        "2. Relative Stärke und Kapitalrotation",
        "2. Falscher zusätzlicher Kapitelname",
    )
    findings = five.validate_five_part_contract(report)
    assert any("Zusätzliche nummerierte Hauptabschnitte" in item for item in findings)
    assert any("Pflichtabschnitt 2" in item for item in findings)


def test_numbered_delta_list_entries_are_not_misclassified_as_main_sections():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n1. [GEÄNDERT] Indexstand aktualisiert.\n"
        "2. [UNVERÄNDERT] PMI unverändert.\n3. [NEU] Neuer Datenpunkt.",
    )
    assert five.validate_five_part_structure(report) == []


def test_numbered_lines_inside_fenced_examples_are_not_main_sections():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n```text\n6. Beispielzeile innerhalb eines Codeblocks\n```",
    )
    assert five.validate_five_part_structure(report) == []


def test_portfolio_section_requires_both_position_payloads_and_exact_row_counts():
    good = _report(_portfolio_payload())
    assert five.validate_five_part_portfolio_content(good) == []

    missing_closed = _report(
        "Portfolio-Auswirkung: Positionen werden bewertet.\n"
        "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
        "Datensätze: 0\nTECHNISCHE ANLAGE\nSHA-256: " + "a" * 64
    )
    assert any("offene und geschlossene Positionsblöcke" in item
               for item in five.validate_five_part_portfolio_content(missing_closed))

    missing_row = _report(_portfolio_payload().replace("OFFEN #2 | Ticker=OPEN2\n", ""))
    assert any("offene Positionsdaten unvollständig" in item
               for item in five.validate_five_part_portfolio_content(missing_row))


def test_report_gate_uses_central_contract_and_checks_portfolio_chapter():
    from trading_radar_report_gate import validate_five_part_report

    assert validate_five_part_report(_report(_portfolio_payload())) == []
    bad = _report("Keine Daten verfügbar.")
    assert any("Abschnitt 5 enthält keine erkennbare Portfolio-Auswirkung" in item
               for item in validate_five_part_report(bad))


def test_market_first_audit_uses_central_five_section_mapping_and_portfolio_check():
    from trading_radar_neuauswertung import audit_market_first_content

    report = _report(_portfolio_payload())
    findings = audit_market_first_content(report)
    assert not any("Abschnitt 5" in item for item in findings)
    assert "portfolio_auswirkung" in five.extract_public_sections(report)


def test_production_final_readback_validation_is_after_all_post_save_audits():
    source = Path("Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    consistency = source.rfind("_trading_radar_apply_report_consistency_gate(")
    final_contract = source.rfind("validate_trading_radar_five_part_report(report_text, annex=globals().get(\"_annex_result\"), require_macro=True, require_final_marker=True)")
    readback = source.rfind("validate_trading_radar_five_part_report(persisted_report_text, annex=globals().get(\"_annex_result\"), require_macro=True, require_final_marker=True)")
    assert consistency < final_contract < readback
    assert "Finales Market-First-Inhaltsaudit" in source
    assert "annex=globals().get(\"_annex_result\")" in source
    assert "Read-back-Prüfung des gespeicherten Berichts" in source


def test_numbered_sentence_with_blank_line_is_not_misclassified_as_extra_chapter():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n2. Der zehnjährige Treasury-Zins lag bei 4,2 %.\n\n"
        "Die Beobachtung gehört zur Markteinordnung.",
    )
    assert five.validate_five_part_structure(report) == []


def test_canonical_looking_headings_inside_fenced_example_are_ignored():
    example = "\n".join(
        f"{i}. {name}" for i, name in enumerate(five.FIVE_SECTION_NAMES, start=1)
    )
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n```text\n" + example + "\n```",
    )
    assert five.validate_five_part_structure(report) == []
    sections = five.extract_public_sections(report)
    assert len(sections) == 5
    assert "```text" in sections["gesamtmarkt_marktregime"]


def test_status_tagged_delta_item_followed_by_blank_line_is_not_a_chapter():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n3. [UNVERÄNDERT] Kern-CPI 340.7320\n\n"
        "Stärkste Belege bleiben unverändert.",
    )
    assert five.validate_five_part_structure(report) == []



def test_contract_rejects_plain_additional_heading_without_blank_separator():
    report = _report() + "\n6. Zusatzabschnitt\nInhalt folgt unmittelbar ohne Leerzeile.\n"
    findings = five.validate_five_part_contract(report)
    assert any("Zusätzliche nummerierte Hauptabschnitte" in item for item in findings)


def test_contract_accepts_crlf_report_and_ignores_fenced_crlf_heading():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n```text\n6. Nur ein Beispiel\n```",
    ).replace("\n", "\r\n")
    assert len(five.public_section_matches(report)) == 5
    assert five.validate_five_part_structure(report) == []


def test_legacy_intermediate_parser_also_accepts_crlf():
    legacy = "\r\n\r\n".join(
        f"{index}. {title}\r\n\r\nLegacy-Inhalt {index} mit ausreichender Länge."
        for index, title in enumerate(five.LEGACY_SECTION_NAMES, start=1)
    )
    sections, _ = five._legacy_sections(legacy)
    assert list(sections) == list(range(1, 9))


def test_inline_top_level_numbered_list_item_without_blank_is_not_a_new_chapter():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n1. VIX liegt über seinem 20-Tage-Mittel.\n"
        "Die Beobachtung wird im Markttext erläutert.",
    )
    assert five.validate_five_part_structure(report) == []


def test_fenced_examples_do_not_count_as_legacy_headings_or_duplicate_contract_markers():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n~~~text\n"
        "1. Trading-Radar\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
        "```TRADING_RADAR_THESEN_JSON\n{\"fake\": true}\n```\n"
        "~~~",
    )
    assert five.validate_five_part_structure(report) == []


def test_fenced_portfolio_examples_do_not_count_as_position_rows_or_payload_markers():
    portfolio = _portfolio_payload(open_count=0, closed_count=0)
    portfolio += (
        "\n~~~text\n"
        "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
        "Datensätze: 1\nOFFEN #1 | Ticker=FAKE\n"
        "Geschlossene Positionen – letzte 10 tatsächliche Handelstage\n"
        "Datensätze: 1\nGESCHLOSSEN #1 | Ticker=FAKE\n"
        "TECHNISCHE ANLAGE\nSHA-256: " + "b" * 64 + "\n"
        "~~~"
    )
    assert five.validate_five_part_portfolio_content(_report(portfolio)) == []


def test_contract_rejects_additional_noun_phrase_heading_with_terminal_period():
    report = _report().replace(
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
        "2. Zusätzlicher Hauptabschnitt.\n\nUnzulässiger Zusatzinhalt.\nTRADING_RADAR_FACHLICH_FINAL=FINAL",
    )
    findings = five.validate_five_part_contract(report)
    assert any("Zusätzliche nummerierte Hauptabschnitte" in item for item in findings)


def test_contract_ignores_four_space_indented_markdown_code_headings_and_markers():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n"
        "    6. Nur Codebeispiel\n"
        "    [[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "    [[TRADING_RADAR_EVENTS_END]]",
    )
    assert five.validate_five_part_structure(report) == []


def test_portfolio_contract_does_not_count_indented_code_payload_as_real_positions():
    fake = _portfolio_payload(open_count=0, closed_count=0) + (
        "\n    Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
        "    Datensätze: 1\n    OFFEN #1 | Ticker=FAKE\n"
        "    Geschlossene Positionen – letzte 10 tatsächliche Handelstage\n"
        "    Datensätze: 1\n    GESCHLOSSEN #1 | Ticker=FAKE"
    )
    assert five.validate_five_part_portfolio_content(_report(fake)) == []


def test_annex_metadata_must_be_inside_portfolio_section_not_other_sections_or_code(tmp_path):
    annex_path = tmp_path / "annex.zip"
    annex_path.write_bytes(b"placeholder")
    manifest = {
        "record_counts": {
            "open_positions": 2,
            "closed_positions_full_history": 3,
            "trade_story_candidates": 4,
            "raw_universe_csv_rows": 5,
        },
        "completeness_status": "COMPLETE",
    }
    annex = {"path": str(annex_path), "sha256": "a" * 64, "manifest": manifest}
    metadata = [
        "Datei: annex.zip", "Schema-Version: 1", "SHA-256: " + "a" * 64,
        "Offene Positionen: 2", "Geschlossene Positionen (vollständig): 3",
        "Kandidaten Trade-Story-JSON: 4", "Rohuniversum-CSV: 5", "Anlagenstatus: COMPLETE",
    ]
    report = _report(_portfolio_payload())
    report = report.replace("Marktregime: neutral.", "Marktregime: neutral.\n" + "\n".join(metadata))
    assert five.validate_report_annex_reference(report, annex)
    portfolio = five.extract_public_sections(report)["portfolio_auswirkung"]
    report = report.replace(portfolio, portfolio + "\n" + "\n".join(metadata))
    assert five.validate_report_annex_reference(report, annex) == []


def test_public_contract_maps_case_insensitive_canonical_titles_consistently():
    report = _report()
    for title in five.FIVE_SECTION_NAMES:
        report = report.replace(title, title.lower())
    assert five.validate_five_part_contract(report) == []
    sections = five.extract_public_sections(report)
    assert tuple(sections) == five.PUBLIC_SECTION_KEYS


def test_additional_numbered_heading_is_rejected_with_crlf_line_endings():
    report = _report() + "\r\n6. Zusätzlicher Hauptabschnitt\r\nInhalt folgt unmittelbar.\r\n"
    findings = five.validate_five_part_contract(report)
    assert any("Zusätzliche nummerierte Hauptabschnitte" in item for item in findings)


def test_longer_nested_fence_with_info_string_does_not_close_outer_code_block():
    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n`````text\n````python\n"
        "6. Fake additional section\n````\n`````",
    )
    assert five.validate_five_part_structure(report) == []




def test_inline_json_fence_after_prose_does_not_mask_following_public_sections():
    report = _report().replace(
        "Relative-Stärke-Matrix: Sektor A stärker als SPY.",
        'Relative-Stärke-Matrix: Sektor A stärker als SPY. Beispiel-```json\n'
        '{"example": true}\n```',
    )
    ranges = five._fenced_code_ranges(report)
    assert len(ranges) == 2  # malformed inline JSON plus the canonical thesis fence
    assert ranges[0][1] < len(report)
    assert len(five.public_section_matches(report)) == 5
    assert tuple(five.extract_public_sections(report)) == five.PUBLIC_SECTION_KEYS
    assert five.validate_five_part_structure(report) == []


def test_inline_unclosed_json_fence_fails_closed_to_end_of_report():
    report = _report().replace("```", "")
    report = report.replace(
        "Relative-Stärke-Matrix: Sektor A stärker als SPY.",
        'Relative-Stärke-Matrix: Sektor A stärker als SPY. Beispiel-```json\n'
        '{"example": true}',
    )
    ranges = five._fenced_code_ranges(report)
    assert len(ranges) == 1
    assert ranges[0][1] == len(report)
    assert len(five.public_section_matches(report)) < 5
    assert any("exakt fünf Hauptabschnitte" in error
               for error in five.validate_five_part_structure(report))


def test_inline_fence_recovery_supports_crlf_and_tilde_fences():
    report = _report().replace(
        "Relative-Stärke-Matrix: Sektor A stärker als SPY.",
        'Relative-Stärke-Matrix: Sektor A stärker als SPY. Beispiel-~~~json\n'
        '{"example": true}\n~~~',
    ).replace("\n", "\r\n")
    ranges = five._fenced_code_ranges(report)
    assert len(ranges) == 2
    assert ranges[0][1] < len(report)
    assert len(five.public_section_matches(report)) == 5
    assert five.validate_five_part_structure(report) == []


def test_contract_accepts_one_inline_generic_json_thesis_block_after_prose():
    report = _report().replace(
        '```TRADING_RADAR_THESEN_JSON\n{"data_cutoff":"2026-12-18T05:00:00Z","theses":[]}\n```',
        'Thesenregister geprüft-```json\n{"data_cutoff":"2026-12-18T05:00:00Z","theses":[]}\n```',
    )
    assert len(five.public_section_matches(report)) == 5
    assert five.validate_five_part_structure(report) == []


def test_contract_does_not_accept_arbitrary_json_as_thesis_block():
    report = _report().replace(
        '```TRADING_RADAR_THESEN_JSON\n{"data_cutoff":"2026-12-18T05:00:00Z","theses":[]}\n```',
        '```json\n{"example": true}\n```',
    )
    assert any("genau einen strukturierten" in error
               for error in five.validate_five_part_structure(report))
