"""Regression tests for the shared same-run live-market consistency gate."""

import trading_radar_five_part as five
from trading_radar_report_gate import validate_five_part_report


def _report(*, sp_delta="7196.60", dxy_delta="106.05", sp_summary="7196.60", dxy_summary="106.05", section2_dxy="106.05"):
    snapshot = "\n".join([
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "- Datenstand UTC: 2026-12-19T05:00:00+00:00",
        "- Index S&P 500 (^GSPC): letzter Schluss 7196.60; 1M +2.10%; 3M +5.40%.",
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.05",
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
        "- Anleihe-ETF TLT 1M: +1.25%.",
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
