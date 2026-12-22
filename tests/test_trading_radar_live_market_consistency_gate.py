"""Regression tests for the shared same-run live-market consistency gate."""

import trading_radar_five_part as five
from trading_radar_report_gate import validate_five_part_report


def _report(*, sp_delta="7196.60", dxy_delta="106.05", sp_summary="7196.60", dxy_summary="106.05", section2_dxy="106.05"):
    snapshot = "\n".join([
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "- Datenstand UTC: 2026-12-19T05:00:00+00:00",
        "- Index S&P 500 (^GSPC): letzter Schluss 7196.60; 1M +2.10%; 3M +5.40%.",
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: 2026-12-18",
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    ])
    section1 = (
        "Marktregime: neutral.\n[[TRADING_RADAR_EVENTS_BEGIN]]\nKeine relevanten Ereignisse.\n[[TRADING_RADAR_EVENTS_END]]\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        f"1. [GEÄNDERT] S&P 500 (^GSPC) schließt bei {sp_delta} Punkten "
        "(Vorher: „6984.58“ → Nachher: „" + sp_delta + "“).\n"
        f"2. [GEÄNDERT] US-Dollar-Index (DX-Y.NYB) notiert bei {dxy_delta} "
        "(Vorher: „106.62“ → Nachher: „" + dxy_delta + "“).\n"
        "Stärkste Belege: Datenlage bestätigt.\n"
        f"S&P 500 Index (^GSPC) bei {sp_summary} Punkten.\n"
        f"DXY: {dxy_summary}.\n"
        + snapshot
    )
    section2 = f"Zinsen/Dollar: DXY (DX-Y.NYB) bei {section2_dxy}."
    bodies = {
        1: section1,
        2: section2,
        3: "Thesenregister geprüft.\n```TRADING_RADAR_THESEN_JSON\n{\"data_cutoff\":\"2026-12-18T05:00:00Z\",\"theses\":[]}\n```",
        4: "Technische Kandidaten: keine Kandidaten.",
        5: (
            "Portfolio-Auswirkung: Positionen werden nachgelagert bewertet.\n"
            "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)\n"
            "Datensätze: 0\n"
            "Geschlossene Positionen – letzte 10 tatsächliche Handelstage\n"
            "Datensätze: 0\nTECHNISCHE ANLAGE\nDatei: annex.zip\nSHA-256: " + "a" * 64
        ),
    }
    return "\n\n".join(
        f"{i}. {title}\n\n{bodies[i]}"
        for i, title in enumerate(five.FIVE_SECTION_NAMES, 1)
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"


def test_shared_gate_accepts_identical_snapshot_delta_and_current_summaries():
    assert validate_five_part_report(_report()) == []


def test_shared_gate_rejects_stale_sp500_delta_even_if_snapshot_is_current():
    findings = validate_five_part_report(_report(sp_delta="6974.08"))
    assert any("S&P 500" in item and "Delta-Liste" in item for item in findings), findings


def test_shared_gate_rejects_stale_dxy_delta_and_section_two_value():
    findings = validate_five_part_report(_report(dxy_delta="106.62", section2_dxy="106.62"))
    assert any("DXY" in item and "Delta-Liste" in item for item in findings), findings
    assert any("DXY in Abschnitt 2" in item for item in findings), findings


def test_shared_gate_rejects_stale_executive_summary_values():
    findings = validate_five_part_report(_report(sp_summary="6974.08", dxy_summary="106.62"))
    assert any("S&P-500-Zusammenfassung" in item for item in findings), findings
    assert any("DXY-Zusammenfassung" in item for item in findings), findings


def test_shared_gate_requires_exactly_one_snapshot():
    report = _report()
    marker = "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->"
    report = report.replace(marker, marker + "\n" + marker, 1)
    findings = validate_five_part_report(report)
    assert any("genau ein vollständiger Live-Snapshot" in item for item in findings), findings


def test_shared_gate_rejects_changed_delta_without_one_after_value():
    report = _report().replace("Nachher: „7196.60“", "Nachher: „7196.60“ und Nachher: „7197.00“", 1)
    findings = validate_five_part_report(report)
    assert any("genau einen Nachher-Wert" in item for item in findings), findings


def test_shared_gate_rejects_market_claims_without_snapshot():
    report = _report()
    report = report.replace("<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", "", 1)
    report = report.replace("<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->", "", 1)
    findings = validate_five_part_report(report)
    assert any("genau ein vollständiger Live-Snapshot" in item for item in findings), findings


def test_shared_gate_rejects_ambiguous_duplicate_snapshot_metric():
    report = _report()
    report = report.replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05",
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05\n- Dollar-Proxy DXY (DX-Y.NYB): 106.62",
        1,
    )
    findings = validate_five_part_report(report)
    assert any("Dollar-Proxy-Wert muss genau einmal" in item for item in findings), findings


def test_historical_before_values_are_not_compared_to_current_snapshot():
    # The historical predecessor values intentionally differ from the live
    # snapshot. Only the current claim and Nachher value are authoritative.
    assert validate_five_part_report(_report()) == []


def _with_additional_metrics(report):
    marker = "- Dollar-Proxy DXY (DX-Y.NYB): 106.05"
    additions = "\n".join([
        "- Index Nasdaq Composite (^IXIC): letzter Schluss 24100.00; 1M +1.10%; 3M +3.20%.",
        "- Index Russell 2000 (^RUT): letzter Schluss 2500.00; 1M +0.80%; 3M +2.10%.",
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18; Einheit: Indexpunkte.",
        "- US-10J-Rendite (^TNX): 4.25% | Datenstichtag: 2026-12-18; Einheit: %.",
        "- Anleihe-ETF TLT 1M: +1.25% | Datenstichtag: 2026-12-18.",
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 7/11 gültige ETFs; SMA50: 7/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-18.",
    ])
    report = report.replace(marker, marker + "\n" + additions, 1)
    summary_marker = "DXY: 106.05.\n"
    summaries = "".join([
        "Nasdaq Composite (^IXIC) bei 24100.00 Punkten.\n",
        "Russell 2000 (^RUT) bei 2500.00 Punkten.\n",
        "VIX: 17.50.\n",
        "US-10J-Rendite (^TNX): 4.25%.\n",
        "Anleihe-ETF TLT 1M +1.25%.\n",
        "Marktbreite Sektor-ETFs: SMA50: 7/11.\n",
    ])
    return report.replace(summary_marker, summary_marker + summaries, 1)


def test_producer_canonical_sp500_delta_wording_passes_the_independent_gate():
    report = _report().replace(
        "S&P 500 (^GSPC) schließt bei 7196.60 Punkten",
        "S&P 500 Index (^GSPC) bei 7196.60 Punkten",
    )
    assert validate_five_part_report(report) == []


def test_additional_core_snapshot_metrics_are_checked_across_the_public_report():
    report = _with_additional_metrics(_report())
    assert validate_five_part_report(report) == []
    stale = report.replace("Nasdaq Composite (^IXIC) bei 24100.00", "Nasdaq Composite (^IXIC) bei 24000.00")
    stale = stale.replace("Russell 2000 (^RUT) bei 2500.00", "Russell 2000 (^RUT) bei 2450.00")
    stale = stale.replace("VIX: 17.50.", "VIX: 19.50.")
    stale = stale.replace("US-10J-Rendite (^TNX): 4.25%.", "US-10J-Rendite (^TNX): 4.50%.")
    stale = stale.replace("TLT 1M +1.25%.", "TLT 1M -0.25%.")
    stale = stale.replace("SMA50: 7/11.", "SMA50: 5/11.")
    findings = validate_five_part_report(stale)
    assert any("Nasdaq Composite" in item for item in findings), findings
    assert any("Russell 2000" in item for item in findings), findings
    assert any("VIX" in item for item in findings), findings
    assert any("US-10J-Rendite" in item for item in findings), findings
    assert any("TLT-1M" in item for item in findings), findings
    assert any("SMA50-Marktbreite" in item for item in findings), findings


def test_dollar_future_fallback_is_not_mislabeled_as_spot_dxy():
    report = _report()
    report = report.replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05",
        "- Dollar-Proxy DX-Future (DX=F): 106.05 | Quelle: Yahoo Finance (DX=F); Datenstichtag: 2026-12-18; Einheit: Indexpunkte.",
    )
    report = report.replace(
        "US-Dollar-Index (DX-Y.NYB) notiert bei 106.05",
        "DX-Future (DX=F) bei 106.05",
    )
    report = report.replace(
        "DXY (DX-Y.NYB) bei 106.05",
        "DX-Future (DX=F) bei 106.05",
    )
    assert validate_five_part_report(report) == []

    mislabeled = report.replace("DX-Future (DX=F) bei 106.05", "DXY (DX-Y.NYB) bei 106.05", 1)
    findings = validate_five_part_report(mislabeled)
    assert any("nicht als Spot-DXY" in item for item in findings), findings


def test_stale_snapshot_metric_in_thesis_section_is_not_ignored():
    report = _with_additional_metrics(_report())
    report = report.replace(
        "Thesenregister geprüft.",
        "Thesenregister geprüft. Aktueller Nasdaq Composite (^IXIC) bei 23900.00 Punkten; Datenstichtag 2026-12-18.",
        1,
    )
    findings = validate_five_part_report(report)
    assert any("Nasdaq Composite" in item and "thesen_szenarien_vorschau" in item for item in findings), findings


def test_dated_historical_metric_in_thesis_section_is_not_compared_to_current_snapshot():
    report = _with_additional_metrics(_report())
    report = report.replace(
        "Thesenregister geprüft.",
        "Thesenregister geprüft. Historischer Nasdaq Composite (^IXIC) bei 23900.00 Punkten; Datenstichtag 2026-12-17.",
        1,
    )
    findings = validate_five_part_report(report)
    assert not any("Nasdaq Composite" in item and "thesen_szenarien_vorschau" in item for item in findings), findings


def test_current_vix_claim_is_blocked_when_snapshot_marks_vix_unavailable():
    report = _with_additional_metrics(_report())
    report = report.replace("- Volatilität VIX: 17.50", "- Volatilität VIX: NICHT VERFÜGBAR", 1)
    findings = validate_five_part_report(report)
    assert any("VIX-Wert" in item and "gültigen Snapshotwert" in item for item in findings), findings


def test_duplicate_snapshot_row_is_rejected_even_if_second_copy_is_unavailable():
    report = _with_additional_metrics(_report())
    report = report.replace(
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18; Einheit: Indexpunkte.",
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18; Einheit: Indexpunkte.\n"
        "- Volatilität VIX: NICHT VERFÜGBAR.",
        1,
    )
    findings = validate_five_part_report(report)
    assert any("VIX mehrfach im Snapshot" in item for item in findings), findings


def test_duplicate_sp500_snapshot_row_is_rejected_even_if_second_copy_is_unavailable():
    report = _report()
    report = report.replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7196.60; 1M +2.10%; 3M +5.40%.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7196.60; 1M +2.10%; 3M +5.40%.\n"
        "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR.",
        1,
    )
    findings = validate_five_part_report(report)
    assert any("S&P-500-Snapshotzeile muss genau einmal" in item for item in findings), findings


def test_indeterminate_phase_is_separated_from_approved_macro_data_package_gate():
    from trading_radar_five_part import normalize_public_report_tokens

    report = _report().replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n\n"
        "MAKROPHASE\n"
        "Status: NICHT EINDEUTIG\n"
        "Phase:\n"
        "Sonderzustand: KEINER\n"
        "Übergang nach:\n"
        "Kurzbegründung: Evidenz ist widersprüchlich.\n"
        "Stützende Evidenz: PMI über 50.\n"
        "Gegenbelege: Marktbreite eingeschränkt.\n"
        "Datenlücken und Revisionen: Quellenbindung nicht eindeutig.\n"
        "Makro-Gate: FREIGEGEBEN\n"
    )
    public_report = normalize_public_report_tokens(report)
    assert "Makro-Datenpaket-Gate: FREIGEGEBEN" in public_report
    assert "Makrophasen-Gate: GESPERRT" in public_report
    assert "Makro-Gate: FREIGEGEBEN" not in public_report
    findings = validate_five_part_report(public_report, require_macro=True)
    assert not any("Makro-Gate-Konsistenz" in item for item in findings), findings


def test_strict_public_gate_requires_macro_phase_block():
    findings = validate_five_part_report(_report(), require_macro=True)
    assert any("MAKROPHASE-Block erforderlich" in item for item in findings), findings


def test_strict_external_gate_rejects_nicht_final_marker():
    report = _report().replace(
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
        "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL",
    )
    findings = validate_five_part_report(report, require_final_marker=True)
    assert any("trägt NICHT_FINAL" in item for item in findings), findings


def test_strict_external_gate_requires_exactly_one_final_marker():
    report = _report().replace("TRADING_RADAR_FACHLICH_FINAL=FINAL\n", "")
    findings = validate_five_part_report(report, require_final_marker=True)
    assert any("Statusmarker" in item for item in findings), findings


def test_standalone_uup_etf_return_is_not_misclassified_as_spot_dxy():
    report = _report().replace(
        "Relative-Stärke-Matrix",
        "- US-Dollar (UUP) 1M: +2.94% (ETF-Performance, kein Spot-DXY-Wert).\n"
        "Relative-Stärke-Matrix",
        1,
    )
    findings = validate_five_part_report(report)
    assert not any("nicht als Spot-DXY gleichgesetzt" in item for item in findings), findings


def test_macro_gate_coherence_blocks_mixed_status_but_allows_a_defined_transition():
    import trading_radar_report_gate as gate

    def with_macro(status, phase, target, phase_gate):
        block = (
            "MAKROPHASE\n"
            f"Status: {status}\n"
            f"Phase: {phase}\n"
            "Sonderzustand: KEINER\n"
            f"Übergang nach: {target}\n"
            "Kurzbegründung: Quellgebundene Evidenz.\n"
            "Stützende Evidenz: PMI 51.2.\n"
            "Gegenbelege: Schwache Marktbreite.\n"
            "Datenlücken und Revisionen: Keine bekannten Revisionen.\n"
            "Makro-Datenpaket-Gate: FREIGEGEBEN\n"
            f"Makrophasen-Gate: {phase_gate}\n"
        )
        return _report().replace("Marktregime: neutral.", "Marktregime: neutral.\n\n" + block, 1)

    mixed = with_macro("GEMISCHT", "", "", "FREIGEGEBEN")
    findings = gate._validate_five_part_macro_gate_coherence(mixed, require_macro=True)
    assert any("Makrophasen-Gate muss GESPERRT" in item for item in findings), findings

    transition = with_macro("ÜBERGANG", "Erholung", "Aufschwung", "FREIGEGEBEN")
    findings = gate._validate_five_part_macro_gate_coherence(transition, require_macro=True)
    assert findings == []


def _additional_snapshot_report(*, vix_date, dxy_date, tnx_date, tlt_date, xnys_date):
    snapshot = "\n".join([
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        f"- Volatilität VIX: 17.50 | Datenstichtag: {vix_date}",
        f"- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: {dxy_date}",
        f"- US-10J-Rendite (^TNX): 4.25% | Datenstichtag: {tnx_date}",
        f"- Anleihe-ETF TLT 1M: +1.25% | Datenstichtag: {tlt_date}",
        f"- Marktbreite Sektor-ETFs über eigenem SMA50: 7/11 gültige ETFs; SMA50: 7/11; gemeinsamer abgeschlossener Datenstichtag {xnys_date} (XNYS).",
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    ])
    bodies = [
        "Marktregime: neutral.\n" + snapshot,
        "Relative-Stärke-Matrix: keine weiteren aktuellen Risikowerte.",
        "Thesenregister geprüft.",
        "Technische Kandidaten: keine.",
        "Portfolio-Auswirkung: keine Positionen.",
    ]
    return "\n\n".join(
        f"{number}. {title}\n{body}"
        for number, (title, body) in enumerate(zip(five.FIVE_SECTION_NAMES, bodies), start=1)
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"


def test_risk_instruments_must_share_one_common_risk_session_date():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-17",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("denselben gemeinsamen Risikostichtag" in item for item in findings), findings


def test_tlt_snapshot_date_must_match_the_xnys_session_date():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-17", xnys_date="2026-12-18",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("TLT-1M-Snapshotstichtag widerspricht" in item for item in findings), findings


def test_matching_risk_and_xnys_snapshot_dates_pass_the_additional_metric_gate():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    )
    assert gate._validate_five_part_additional_snapshot_metrics(report) == []


def test_numeric_risk_snapshot_without_any_explicit_common_date_is_rejected():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="", dxy_date="", tnx_date="",
        tlt_date="2026-12-18", xnys_date="2026-12-18",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("benötigen einen expliziten gemeinsamen Risikostichtag" in item for item in findings), findings


def test_numeric_tlt_snapshot_without_explicit_date_is_rejected():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="", xnys_date="2026-12-18",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("numerischer TLT-1M-Snapshotwert benötigt" in item for item in findings), findings


def test_numeric_tlt_snapshot_without_xnys_reference_date_is_rejected():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("benötigt den gemeinsamen XNYS-Datenstichtag" in item for item in findings), findings


def test_snapshot_parser_accepts_entity_expanded_provider_labels_without_losing_ticker_binding():
    """The provider may expand an index name, but the canonical ticker/value remain binding."""
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    )
    report = report.replace(
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18",
        "- Index Nasdaq Composite (NASDAQ Composite Index (^IXIC)): letzter Schluss 24888.18; 1M +1.88%; 3M -8.24%.\n"
        "- Index Russell 2000 (Russell 2000 Index (^RUT)): letzter Schluss 2687.17; 1M -1.00%; 3M -6.54%.\n"
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18",
        1,
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral. Nasdaq Composite Index (^IXIC) bei 24888.18 Punkten. "
        "Russell 2000 Index (^RUT) bei 2687.17 Punkten.",
        1,
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert not any("Nasdaq Composite" in item or "Russell 2000" in item for item in findings), findings


def test_snapshot_parser_does_not_accept_a_provider_alias_with_the_wrong_ticker():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    )
    report = report.replace(
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18",
        "- Index Nasdaq Composite (NASDAQ Composite Index (^RUT)): letzter Schluss 24888.18; 1M +1.88%; 3M -8.24%.\n"
        "- Volatilität VIX: 17.50 | Datenstichtag: 2026-12-18",
        1,
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral. Nasdaq Composite Index (^IXIC) bei 24888.18 Punkten.",
        1,
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("Nasdaq Composite" in item for item in findings), findings


def test_delta_parser_distinguishes_sp500_close_from_signed_performance():
    report = _report().replace(
        "1. [GEÄNDERT] S&P 500 (^GSPC) schließt bei 7196.60 Punkten "
        "(Vorher: „6984.58“ → Nachher: „7196.60“).",
        "1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7196.60 Punkte "
        "(Vorher: 6984.58 → Nachher: 7196.60).\n"
        "2. [GEÄNDERT] S&P 500 Index (^GSPC) 1M-Performance +2.10% "
        "(Vorher: -1.00% → Nachher: +2.10%).",
    ).replace(
        "2. [GEÄNDERT] US-Dollar-Index",
        "3. [GEÄNDERT] US-Dollar-Index",
    )
    assert validate_five_part_report(report) == []


def test_new_dxy_delta_claim_is_compared_to_same_run_snapshot():
    report = _report().replace(
        "2. [GEÄNDERT] US-Dollar-Index (DX-Y.NYB) notiert bei 106.05 "
        "(Vorher: „106.62“ → Nachher: „106.05“).",
        "2. [NEU] Der US-Dollar-Index (DX-Y.NYB) stieg auf 106.62.",
    )
    findings = validate_five_part_report(report)
    assert any("DXY/Dollar-Proxy" in item and "106.62" in item for item in findings), findings



def test_market_breadth_percentage_after_natural_language_ratio_is_arithmetically_checked():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    ).replace(
        "Marktregime: neutral.",
        "Marktregime: neutral. Eingeschränkte Marktbreite mit lediglich 3 von 11 Sektor-ETFs "
        "über dem eigenen SMA50 (18.2%, Kohorte 11/11, Datenstichtag: 2026-12-18).",
        1,
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("Marktbreitenquote" in item and "18.2" in item for item in findings), findings



def test_current_vix_narrative_with_ticker_parentheses_is_compared_to_snapshot():
    import trading_radar_report_gate as gate

    report = _additional_snapshot_report(
        vix_date="2026-12-18", dxy_date="2026-12-18",
        tnx_date="2026-12-18", tlt_date="2026-12-18", xnys_date="2026-12-18",
    ).replace(
        "Marktregime: neutral.",
        "Marktregime: neutral. Cboe Volatility Index (^VIX) notiert bei 23.77 Punkten "
        "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-18).",
        1,
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("VIX in gesamtmarkt_marktregime (23.77) widerspricht Snapshot (17.5000)" in item for item in findings), findings


def test_stale_dated_current_vix_and_dxy_claims_are_not_treated_as_historical():
    report = _report().replace(
        "Stärkste Belege: Datenlage bestätigt.\n",
        "Stärkste Belege: Datenlage bestätigt.\n"
        "Gegenbelege: VIX-Erhöhung auf 23.77 Punkte "
        "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).\n"
        "Der DXY erreichte 106.05 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: 2026-12-18",
        "- Volatilität VIX: 17.00 | Datenstichtag: 2026-12-18\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: 2026-12-18",
    )
    findings = validate_five_part_report(report)
    assert any("VIX" in item and "2026-12-16" in item for item in findings), findings
    assert any("DXY" in item and "2026-12-16" in item for item in findings), findings


def test_explicitly_historical_dated_vix_claim_remains_exempt_from_live_snapshot():
    report = _report().replace(
        "Stärkste Belege: Datenlage bestätigt.\n",
        "Stärkste Belege: Datenlage bestätigt.\n"
        "Historischer VIX bei 23.77 Punkte "
        "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).\n",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: 2026-12-18",
        "- Volatilität VIX: 17.00 | Datenstichtag: 2026-12-18\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05 | Datenstichtag: 2026-12-18",
    )
    findings = validate_five_part_report(report)
    assert not any("VIX" in item and "2026-12-16" in item for item in findings), findings


def test_historical_dxy_delta_with_older_cutoff_is_not_rewritten_or_compared_as_live():
    report = _report().replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n",
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [NEU] Der US-Dollar-Index DXY erreichte 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n",
    )
    findings = validate_five_part_report(report)
    assert not any(
        "DXY-Datenstichtag in Delta-Liste" in item
        or ("DXY" in item and "2026-12-16" in item)
        or ("VIX" in item and "Delta-Liste" in item)
        for item in findings
    ), findings


def test_unquoted_nachher_value_does_not_hide_following_live_claim():
    import re
    import trading_radar_report_gate as gate

    cases = (
        ("Vorher: DXY 106,62 → Nachher: DXY bei 106,16, DXY notiert aktuell bei 105,90", "DXY"),
        ("Vorher: VIX 23,77 → Nachher: VIX bei 17,00, VIX steht aktuell bei 18,00", "VIX"),
    )
    for line, metric in cases:
        positions = [match.start() for match in re.finditer(rf"\b{metric}\b", line)]
        assert len(positions) == 3
        assert gate._is_explicit_predecessor_value(line, positions[0])
        assert gate._is_explicit_predecessor_value(line, positions[1])
        assert not gate._is_explicit_predecessor_value(line, positions[2])
