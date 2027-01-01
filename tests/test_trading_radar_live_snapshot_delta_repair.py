from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import Trading_Radar_Alleinauswertung as radar


def _report(snapshot_sp, snapshot_dxy, delta_rows):
    return f"""1. Trading-Radar

EXECUTIVE ENTSCHEIDUNG
Haupthese: Beispiel.
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
{delta_rows}
Stärkste Belege: Marktdaten.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): letzter Schluss {snapshot_sp}; 1M +1.00%; 3M +2.00%
- Dollar-Proxy DXY (DX-Y.NYB): {snapshot_dxy}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Thesen-Update
These: Beispiel.
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Beispiel.
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Beispiel.
7. MSCI-Vergleich
Beispiel.
8. Daten-/Prüfanhang
Beispiel.

TRADING_RADAR_FACHLICH_FINAL=FINAL
"""


def test_stale_sp500_and_dxy_delta_rows_are_repaired_from_current_snapshot():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.\n"
        "2. [UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.50 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.\n"
        "2. [UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.50 Punkten."
    )

    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7200.00 Punkte (Vorher: 6900.00 → Nachher: 7200.00)" in repaired
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) 1M-Performance +1.00% (Vorher: +1.00% → Nachher: +1.00%)" in repaired
    assert "[GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten (Vorher: 105.50 → Nachher: 106.20)" in repaired
    assert radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        repaired, previous
    ) == repaired


def test_predecessor_values_are_not_overwritten_when_snapshot_values_are_equal():
    previous = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 7100.00 Punkten.\n"
        "2. [UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.90 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 7100.00 Punkten.\n"
        "2. [UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.90 Punkten."
    )

    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7200.00 Punkte" in repaired
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) 1M-Performance +1.00%" in repaired
    assert "[UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten" in repaired


def test_missing_or_duplicate_snapshot_is_not_silently_repaired():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    no_snapshot = current.replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", "<!-- removed -->"
    )
    assert radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        no_snapshot, previous
    ) == no_snapshot

    duplicate = current.replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Index S&P 500 (^GSPC): letzter Schluss 7200.00; 1M +1.00%; 3M +2.00%\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    )
    assert radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        duplicate, previous
    ) == duplicate



def test_narrative_only_sp500_delta_is_left_to_the_existing_narrative_comparator():
    previous = _report(
        "7297.07", "104.90",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) verbleibt in einer selektiven Rotation."
    )
    current = _report(
        "7297.07", "104.90",
        "1. [GEÄNDERT] Der S&P 500 Index (^GSPC) verzeichnet eine Anpassung der Trendstruktur."
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert repaired == current


def test_delta_repair_preserves_non_metric_evidence_on_the_same_line():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten; """
        "Trendstruktur bleibt konstruktiv; Quelle: Yahoo Finance."""
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "Schlusskurs 7200.00 Punkte" in repaired
    assert "Trendstruktur bleibt konstruktiv" in repaired
    assert "Quelle: Yahoo Finance" in repaired


def test_delta_category_is_derived_from_both_snapshots_not_stale_neu_label():
    previous = _report(
        "6900.00", "105.50",
        "1. [NEU] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [NEU] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7200.00 Punkte" in repaired
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) 1M-Performance +1.00%" in repaired
    assert "[NEU] S&P 500 Index" not in repaired


def test_nested_production_snapshot_label_is_parsed_and_current_delta_is_rebound():
    previous = _report(
        "6974.08", "105.50",
        "1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 6974.08 Punkten.\n"
        "2. [NEU] US-Dollar-Index DXY (DX-Y.NYB) bei 106.62 Punkten."
    ).replace(
        "Index S&P 500 (^GSPC):",
        "Index S&P 500 (S&P 500 Index (^GSPC)):",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 105.50",
        "- Dollar-Proxy DXY (DX-Y.NYB): 105.50 | Datenstichtag: 2026-12-17",
    )
    current = _report(
        "7301.33", "106.29",
        "1. [GEÄNDERT] Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs "
        "von 6974.08 bei einer 1M-Performance von -5.97%.\n"
        "2. [NEU] Der US-Dollar-Index DXY (DX-Y.NYB) verzeichnet einen Schlusskurs "
        "von 106.62 Indikatorenpunkten."
    ).replace(
        "Index S&P 500 (^GSPC):",
        "Index S&P 500 (S&P 500 Index (^GSPC)):",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29",
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-18",
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 8/11 gültige ETFs; Coverage 11/11; SMA50: 8/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-18 (XNYS).\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(current, previous)
    assert "[GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7301.33 Punkte" in repaired
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) 1M-Performance +1.00%" in repaired
    assert "[GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.29 Punkten" in repaired
    assert "Datenstichtag: NICHT VERFÜGBAR" not in repaired


def test_missing_predecessor_snapshot_does_not_invent_new_delta_status():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "<!-- removed snapshot start -->",
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    assert radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(current, previous) == current


def test_previous_narrative_dxy_evidence_prevents_false_neu_when_legacy_snapshot_is_absent():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    )
    previous = previous.replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "<!-- removed snapshot start -->",
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "<!-- removed snapshot end -->",
    ).replace(
        "4. Assetklassenvergleich\nBeispiel.",
        "4. Assetklassenvergleich\n"
        "Zinsen / Dollar: Restriktiv. Belege: DXY bei 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).",
    )
    current = _report(
        "7200.00", "106.20",
        "1. [NEU] US-Dollar-Index (DX-Y.NYB) bei 106.62 Punkten."
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten" in repaired
    assert "Vorher: 106.62 → Nachher: 106.20" in repaired
    assert "[NEU] US-Dollar-Index" not in repaired


def test_absent_predecessor_snapshot_and_narrative_do_not_create_a_false_neu_comparison():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten."
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "<!-- removed snapshot start -->",
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "<!-- removed snapshot end -->",
    )
    current = _report(
        "7200.00", "106.20",
        "1. [NEU] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten."
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[NEU] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten." in repaired


def test_sp500_and_dxy_delta_provenance_use_their_own_session_cutoffs():
    previous = _report(
        "6900.00", "105.50",
        "1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.\n"
        "2. [GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.50 Punkten.",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 6900.00; 1M +1.00%; 3M +2.00%",
        "- Index S&P 500 (^GSPC): letzter Schluss 6900.00; 1M +1.00%; 3M +2.00%; Datenstichtag: 2026-12-17",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 105.50",
        "- Dollar-Proxy DXY (DX-Y.NYB): 105.50 | Datenstichtag: 2026-12-17",
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 8/11 gültige ETFs; Coverage 11/11; SMA50: 8/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-17 (XNYS).\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )
    current = _report(
        "7200.00", "106.20",
        "1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.\n"
        "2. [GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.50 Punkten.",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7200.00; 1M +1.00%; 3M +2.00%",
        "- Index S&P 500 (^GSPC): letzter Schluss 7200.00; 1M +1.00%; 3M +2.00%; Datenstichtag: 2026-12-18",
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.20",
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.20 | Datenstichtag: 2026-12-17",
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 8/11 gültige ETFs; Coverage 11/11; SMA50: 8/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-18 (XNYS).\n<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
    )

    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(current, previous)
    sp_line = next(line for line in repaired.splitlines() if "S&P 500 Index (^GSPC) Schlusskurs 7200.00" in line)
    dxy_line = next(line for line in repaired.splitlines() if "US-Dollar-Index (DX-Y.NYB) bei 106.20" in line)
    assert "Datenstichtag: 2026-12-18" in sp_line
    assert "Datenstichtag: 2026-12-17" in dxy_line


def test_unprovenanced_previous_dxy_narrative_is_not_used_as_delta_baseline():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.",
    ).replace(
        "< !-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", "<!-- removed -->"
    )
    previous = previous.replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", "<!-- removed snapshot start -->"
    ).replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->", "<!-- removed snapshot end -->"
    ).replace(
        "4. Assetklassenvergleich\nBeispiel.",
        "4. Assetklassenvergleich\n"
        "DXY bei 105.50 (Quelle: unbekannt, Datenstichtag: 2026-12-17).",
    )
    current = _report(
        "7200.00", "106.20",
        "1. [NEU] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten.",
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(current, previous)
    assert "[NEU] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten." in repaired
    assert "Vorher: 105.50 → Nachher: 106.20" not in repaired


def test_tlt_zero_return_is_valid_and_uses_xnys_date_not_risk_date():
    report = (
        "1. Trading-Radar\n"
        "Cboe Volatility Index (^VIX) bei 18.00 Punkten.\n"
        "US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten notiert.\n"
        "Der Anleihe-ETF iShares 20+ Year Treasury Bond ETF (TLT) verzeichnete auf Monatssicht eine Gegenbewegung von +1.00%.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Volatilität VIX: 17.39 | Datenstichtag: 2026-12-17\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-17\n"
        "- Anleihe-ETF TLT 1M: +0.00%\n"
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 8/11 gültige ETFs; Coverage 11/11; SMA50: 8/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-18 (XNYS).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n\n"
        "2. Thesen-Update\nThesenregister geprüft.\n\n"
        "3. Ereignisradar\nKeine Ereignisse.\n\n"
        "4. Assetklassenvergleich\n"
        "*Gegenargumente:* Leichte Erholung bei US-Anleihen: iShares 20+ Year Treasury Bond ETF (TLT) mit +1.00% 1M.\n\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n\n"
        "6. Portfolio & Risiko\nKeine Änderung.\n\n"
        "7. MSCI-Vergleich\nKeine Daten.\n\n"
        "8. Daten-/Prüfanhang\nKeine weiteren Angaben.\n"
    )
    updated = radar._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(report)
    executive = radar._trading_radar_report_sections(updated)[1]
    asset = radar._trading_radar_report_sections(updated)[4]

    assert "Cboe Volatility Index (^VIX) bei 17.39 Punkten (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-17)" in executive
    assert "US-Dollar-Index (DX-Y.NYB) bei 106.29 Punkten notiert" in executive
    assert "0.00% (Quelle: Yahoo Finance, Datenstichtag: 2026-12-18)" in executive
    assert "iShares 20+ Year Treasury Bond ETF (TLT) mit +0.00% 1M (Quelle: Yahoo Finance, Datenstichtag: 2026-12-18)" in asset
    assert "Datenstichtag: 2026-12-17" not in asset


def test_compact_current_dxy_summary_is_synchronized_to_same_run_snapshot():
    report = (
        "1. Trading-Radar\n"
        "Dollar, Liquidität und Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        "1. [GEÄNDERT] DXY bei 106.29. (Vorher: 106.62 → Nachher: 106.29)\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Volatilität VIX: 17.39 | Datenstichtag: 2026-12-18\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-18\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n\n"
        "2. Thesen-Update\nThesenregister geprüft.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
        "4. Assetklassenvergleich\nRelative-Stärke-Matrix: neutral.\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
        "6. Portfolio & Risiko\nKeine Positionen.\n"
        "7. MSCI-Vergleich\nKeine Daten.\n"
        "8. Daten-/Prüfanhang\nKeine weiteren Angaben.\n"
    )
    updated = radar._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(report)
    executive = radar._trading_radar_report_sections(updated)[1]
    assert "US-Dollar-Index DXY (DX-Y.NYB): 106.29" in executive
    assert "Datenstichtag: 2026-12-18" in executive
    # The predecessor delta remains historical and is not rewritten.
    assert "Vorher: 106.62 → Nachher: 106.29" in executive


def test_final_five_part_dxy_summary_is_rebound_after_renderer_without_touching_delta():
    report = (
        "1. Trading-Radar\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] DXY bei 106.29. (Vorher: 106.62 → Nachher: 106.29)\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "Dollar, Liquidität und Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16); M2-Geldmenge bleibt unverändert.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-18\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen-Update\nThesen.\n"
        "4. Ereignisradar\nKeine.\n"
        "5. Assetklassenvergleich und Portfolio\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == []
    assert "US-Dollar-Index DXY (DX-Y.NYB): 106.29" in updated
    assert "Datenstichtag: 2026-12-18" in updated
    assert "Vorher: 106.62 → Nachher: 106.29" in updated
    assert "US-Dollar-Index DXY (DX-Y.NYB): 106.62" not in updated


def test_final_five_part_portfolio_dxy_is_rebound_to_same_run_snapshot():
    import trading_radar_report_gate as report_gate

    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] DXY bei 106.2900 (Vorher: 106.62 → Nachher: 106.2900).\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.2900 | Quelle: Yahoo Finance (DX-Y.NYB); "
        "Datenstichtag: 2026-12-18\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine.\n"
        "5. Portfolio-Auswirkung\n"
        "Das Portfolio steht wegen erhöhter Realzinsen (10Y TIPS bei 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)) und des starken US-Dollars "
        "(DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16)) unter Druck.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "DXY bei 106.2900 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-18)" in updated
    assert "DXY bei 106.62" not in updated
    assert "FRED DFII10, Datenstand: 2026-12-16" in updated
    assert report_gate._validate_five_part_additional_snapshot_metrics(updated) == []


def test_final_five_part_us10y_summary_is_rebound_to_same_run_tnx_snapshot():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] US-10J-Rendite 4.98% (Vorher: 4.97% → Nachher: 4.98%).\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.97% "
        "(Quelle: Yahoo Finance (^TNX), Datenstichtag: 2026-12-17).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): 4.98% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-18\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == []
    assert "US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98%" in updated
    assert "Datenstichtag: 2026-12-18" in updated
    assert "Vorher: 4.97% → Nachher: 4.98%" in updated


def test_final_five_part_us10y_summary_is_not_silently_kept_when_snapshot_is_unavailable():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] DXY bei 106.29. (Vorher: 106.62 → Nachher: 106.29)\n"
        "2. [GEÄNDERT] US-10J-Rendite 4.98% (Vorher: 4.97% → Nachher: 4.98%)\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "Dollar, Liquidität und Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n"
        "Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98% "
        "(Quelle: Yahoo Finance (^TNX), Datenstichtag: 2026-12-18).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-18\n"
        "- US-10J-Rendite (^TNX): NICHT VERFÜGBAR.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert "US-Dollar-Index DXY (DX-Y.NYB): 106.29" in updated
    assert "Datenstichtag: 2026-12-18" in updated
    assert "US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98%" in updated
    assert any("US10Y" in item for item in findings), findings


def test_run1439_nested_dxy_and_nominal_us10y_claims_are_all_rebound_to_snapshot():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [UNVERÄNDERT] Realzins 10Y TIPS 2.80 %.\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "Stärkste Belege: stabiler USD-Proxy (DXY (DX-Y.NYB)) bei 106.62 "
        "(Quelle: Yahoo Finance, Datenstichtag: 2026-12-16).\n"
        "Gesamtmarkt und Marktregime: Nominalrenditen der US-10J-Staatsanleihen "
        "(US 10Y Treasury Yield (^TNX)) liegen bei 4.89% "
        "(Quelle: Yahoo Finance, Datenstichtag: 2026-12-18).\n"
        "Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98% "
        "(Quelle: Yahoo Finance (^TNX), Datenstichtag: 2026-12-18).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-18\n"
        "- US-10J-Rendite (^TNX): 4.98% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-18\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)

    assert findings == [], findings
    assert "stabiler USD-Proxy (DXY (DX-Y.NYB)) bei 106.29" in updated
    assert "Nominalrenditen der US-10J-Staatsanleihen (US 10Y Treasury Yield (^TNX)) liegen bei 4.98%" in updated
    assert "Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98%" in updated
    assert "bei 106.62" not in updated
    assert "liegen bei 4.89%" not in updated
    assert "Vorher: 106.62" not in updated
    assert "Vorher: 4.89%" not in updated



def test_final_five_part_market_breadth_percentage_is_recomputed_from_snapshot_ratio():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [UNVERÄNDERT] Marktbreite 2/11.\n"
        "Stärkste Belege: ISM PMI.\n"
        "Wichtigste Gegenbelege: Eingeschränkte Marktbreite mit lediglich 3/11 Sektor-ETFs "
        "über dem eigenen SMA50 (18.2%, Kohorte 11/11, Datenstichtag: 2026-12-18).\n"
        "Quantitative Marktbreite: 3 von 11 Sektor-ETFs über ihrem SMA50.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 3/11 gültige ETFs (27.3%); "
        "Coverage 11/11; SMA50: 3/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-18.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "3/11 Sektor-ETFs über dem eigenen SMA50 (27.3%" in updated
    assert "18.2%" not in updated
    assert "1. [UNVERÄNDERT] Marktbreite 2/11." in updated


def test_dxy_delta_parser_accepts_present_and_past_reached_forms():
    previous = _report(
        "6900.00", "105.50",
        "1. [UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 105.50 Punkten."
    )
    current = _report(
        "7200.00", "106.20",
        "1. [UNVERÄNDERT] Der US-Dollar-Index (DX-Y.NYB) erreicht 105.50 Indexpunkte."
    )
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    assert "[GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten" in repaired
    assert "Vorher: 105.50 → Nachher: 106.20" in repaired


def test_final_five_part_summary_sync_handles_vix_narrative_variants_and_dxy_verbs():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [NEU] Der US-Dollar-Index (DX-Y.NYB) erreicht 106.62 Indexpunkte "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n"
        "Stärkste Belege: ISM Manufacturing PMI.\n"
        "Haupthese: VIX bei 23.77 Punkten "
        "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).\n"
        "Gegenbelege: VIX-Erhöhung auf 23.77 Punkte "
        "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).\n"
        "Der DXY erreichte 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Volatilität VIX: 17.00 | Datenstichtag: 2026-12-21\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.16 | Datenstichtag: 2026-12-21\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "VIX bei 17.00 Punkten" in updated
    assert "VIX-Erhöhung auf 17.00 Punkte" in updated
    assert "Der DXY erreichte 106.16" in updated
    # The predecessor delta remains a historical observation, not a live claim.
    assert "[NEU] Der US-Dollar-Index (DX-Y.NYB) erreicht 106.62" in updated
    assert "Datenstichtag: 2026-12-16" in updated


def test_final_sync_binds_vix_and_dxy_dates_independently_on_one_sentence():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] DXY bei 106.62 (Vorher: 105.92 → Nachher: 106.62).\n"
        "Stärkste Belege: ISM PMI.\n"
        "Haupthese: VIX bei 23.77, Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16; "
        "DXY bei 106.62, Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Volatilität VIX: 17.00 | Datenstichtag: 2026-12-21\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.16 | Datenstichtag: 2026-12-21\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    summary = next(line for line in updated.splitlines() if line.startswith("Haupthese:"))
    assert "VIX bei 17.00, Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-21" in summary
    assert "DXY bei 106.16, Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-21" in summary
    assert "Datenstichtag: 2026-12-16" not in summary


def test_final_sync_updates_flattened_current_claims_but_preserves_embedded_predecessor_values():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Stärkste Belege: ISM PMI.\n"
        "Haupthese: VIX bei 23.77, Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16; "
        "DXY bei 106.62, Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16; "
        "[GEÄNDERT] VIX steht bei 23.77 Punkten (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16) "
        "(Vorher: VIX bei 24.61 → Nachher: VIX bei 23.77); "
        "[GEÄNDERT] DXY erreicht 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16) "
        "(Vorher: DXY bei 105.92 → Nachher: DXY bei 106.62).\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Volatilität VIX: 17.00 | Datenstichtag: 2026-12-21\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.16 | Datenstichtag: 2026-12-21\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nPortfolio.\n"
    )
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    summary = next(line for line in updated.splitlines() if line.startswith("Haupthese:"))
    assert "VIX bei 17.00" in summary
    assert "DXY bei 106.16" in summary
    assert "[GEÄNDERT] VIX steht bei 17.00 Punkten" in summary
    assert "[GEÄNDERT] DXY erreicht 106.16" in summary
    assert "(Vorher: VIX bei 24.61 → Nachher: VIX bei 23.77)" in summary
    assert "(Vorher: DXY bei 105.92 → Nachher: DXY bei 106.62)" in summary



def test_dated_sp500_delta_is_preserved_as_history_when_current_snapshot_has_source_conflict():
    report = """1. Trading-Radar
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte (Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-16) (Vorher: 6984.58 → Nachher: 6974.08).
2. [GEÄNDERT] S&P 500 Index (^GSPC) 1M-Performance -5.97% (Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-16) (Vorher: -8.01% → Nachher: -5.97%).

Indizes/Marktbreite: S&P 500 aktuell nicht verfügbar.
Zinsen/Renditen: US-10J-Rendite: 5.03%.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Datenstichtag: 2026-12-24
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
Thesen.
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Beispiel.
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Keine.
7. MSCI-Vergleich
Keine.
8. Daten-/Prüfanhang
Keine.
"""
    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        report, None
    )
    assert "S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte" in repaired
    assert "S&P 500 Index (^GSPC) 1M-Performance -5.97%" in repaired
    assert "Datenstichtag: 2026-12-16" in repaired
    assert "Datenstichtag: 2026-12-24" in repaired



def test_final_five_part_sync_uses_explicit_history_markers_without_legacy_evidence_heading():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte (Datenstichtag: 2026-12-16) (Vorher: 6984.58 → Nachher: 6974.08).

Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.98% (Quelle: Yahoo Finance (^TNX), Datenstichtag: 2026-12-17).
Dollar/Liquidität/Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16); VIX: 15.0 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 14.82 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-24
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-24
- US-10J-Rendite (^TNX): 5.03% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-24
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Portfolio.
"""
    marked, marker_findings = radar._trading_radar_historische_delta_grenzen_markieren(report)
    assert marker_findings == []
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(marked)

    assert findings == []
    assert "S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte" in updated
    assert "DXY (DX-Y.NYB) 106.06" in updated
    assert "VIX: 14.82" in updated
    assert "US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 5.03%" in updated
    assert updated.count("TRADING_RADAR_HISTORICAL_DELTA_START") == 1
    assert updated.count("TRADING_RADAR_HISTORICAL_DELTA_END") == 1



def test_public_renderer_marks_historical_delta_before_final_live_market_sync():
    with open(radar.__file__, encoding="utf-8") as source_file:
        source = source_file.read()
    render_start = source.index(
        "text, _five_part_findings = _render_trading_radar_five_part_report("
    )
    marker_call = source.index(
        "text, historical_delta_findings = _trading_radar_historische_delta_grenzen_markieren(text)",
        render_start,
    )
    sync_call = source.index(
        "text, final_dxy_findings = _trading_radar_five_part_live_market_summary_synchronisieren(text)",
        render_start,
    )
    assert marker_call < sync_call


def _public_report(status="NICHT VERIFIZIERBAR", delta_rows="Keine verifizierbaren Delta-Aussagen."):
    return f"""1. Gesamtmarkt und Marktregime

Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: {status}
{delta_rows}

2. Relative Stärke und Kapitalrotation
Sektorrotation.

3. Thesen, Szenarien und Vorschau
Szenario.

4. Technische Kandidaten und Trading
Keine bestätigten Setups.

5. Portfolio-Auswirkung
Keine neue Portfolioauswirkung.

TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL
"""


def test_legacy_eight_section_predecessor_can_supply_the_verified_executive_delta_baseline():
    previous = _report(
        "6900.00",
        "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.",
    )
    current = _public_report(
        status="VERIFIZIERT",
        delta_rows=(
            "1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 7000.00 Punkten "
            "(Vorher: 6900.00 → Nachher: 7000.00)."
        ),
    )

    reason = radar._trading_radar_vorbericht_vergleichsgrund(current, previous)

    assert reason is None
    assert radar._trading_radar_vorbericht_vergleich_kompatibel(current, previous)
    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert len(comparison["geaendert"]) == 1
    assert comparison["neu"] == []
    assert comparison["unveraendert"] == []


def test_public_five_section_predecessor_requires_a_unique_final_marker():
    previous = _public_report(
        status="VERIFIZIERT",
        delta_rows="1. [UNVERÄNDERT] ISM Manufacturing PMI 55.4",
    ).replace("TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL", "TRADING_RADAR_FACHLICH_FINAL=FINAL")
    current = _public_report()

    assert radar._trading_radar_vorbericht_vergleich_kompatibel(current, previous)

    non_final = previous.replace(
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
        "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL",
    )
    assert not radar._trading_radar_vorbericht_vergleich_kompatibel(current, non_final)


def test_public_report_with_valid_legacy_predecessor_requires_verified_status_before_delta_rows():
    previous = _report(
        "6900.00",
        "105.50",
        "1. [UNVERÄNDERT] S&P 500 Index (^GSPC) bei 6900.00 Punkten.",
    )
    current = _public_report(
        status="NICHT VERIFIZIERBAR",
        delta_rows="1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7200.00 Punkte",
    )

    findings = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)

    assert any("NICHT VERIFIZIERBAR darf keine NEU-, GEÄNDERT-" in item for item in findings)


def test_fail_closed_delta_cleanup_reaudit_clears_only_findings_for_removed_delta_claims():
    previous = """1. Trading-Radar
Wichtigste Veränderungen seit dem letzten Bericht:
1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 6974.08 Punkten.
2. Thesen-Update
3. Ereignisradar
4. Assetklassenvergleich
5. Technische Kandidaten
6. Portfolio & Risiko
7. MSCI-Vergleich
8. Daten-/Prüfanhang
TRADING_RADAR_FACHLICH_FINAL=FINAL
"""
    current = """1. Gesamtmarkt und Marktregime
EXECUTIVE ENTSCHEIDUNG
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 6974.08 Punkten.
<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->
Stärkste Belege: aktuelle Evidenz.
2. Relative Stärke und Kapitalrotation
3. Thesen, Szenarien und Vorschau
4. Technische Kandidaten und Trading
5. Portfolio-Auswirkung
"""
    initial_findings = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert initial_findings
    repaired, clear_findings = radar._trading_radar_vorbericht_delta_nicht_verifizierbar(current)
    assert clear_findings == []
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, previous) == []
    stale = {"Post-Render Vorbericht-Gate: " + finding for finding in initial_findings}
    errors = ["unrelated production error", *stale]
    reconciled = [error for error in errors if error not in stale]
    assert reconciled == ["unrelated production error"]


def test_orphan_historical_delta_marker_is_repaired_into_one_complete_pair():
    report = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] DXY bei 107.44 (Vorher: 107.00 → Nachher: 107.44).
Indizes/Marktbreite: Nasdaq Composite stabil.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 107.44 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-31
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    marked, findings = radar._trading_radar_historische_delta_grenzen_markieren(report)
    assert findings == []
    assert marked.count("TRADING_RADAR_HISTORICAL_DELTA_START") == 1
    assert marked.count("TRADING_RADAR_HISTORICAL_DELTA_END") == 1
    assert marked.index("TRADING_RADAR_HISTORICAL_DELTA_START") < marked.index(
        "Wichtigste Veränderungen seit dem letzten Bericht"
    )
    assert marked.index("TRADING_RADAR_HISTORICAL_DELTA_END") < marked.index(
        "Indizes/Marktbreite"
    )


def test_final_five_part_sync_rebinds_bare_and_adjective_dxy_claims_in_portfolio():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
Keine Delta-Aussagen.
Stärkste Belege: Snapshotgebundene Marktbeobachtung.
Dollar/Liquidität/Volatilität: DXY 107.00; DXY stark bei 107.00.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 107.44 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-31
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
US-Dollar-Stärke (DXY 107.00) belastet das Portfolio; DXY stark bei 107.00.
"""
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "DXY 107.44" in updated
    assert "DXY stark bei 107.44" in updated
    assert "DXY 107.00" not in updated
    assert "Datenstichtag: 2026-12-31" in updated


def test_final_five_part_sync_accepts_bare_vix_value_and_rebinds_it_to_snapshot():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
Keine Delta-Aussagen.
Stärkste Belege: Snapshotgebundene Marktbeobachtung.
Dollar/Liquidität/Volatilität: VIX 18.00; DXY 107.00.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.69 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-31
- Dollar-Proxy DXY (DX-Y.NYB): 107.44 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-31
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "VIX 17.69" in updated
    assert "DXY (DX-Y.NYB) 107.44" in updated
    assert "VIX 18.00" not in updated
    assert "DXY 107.00" not in updated


def test_final_five_part_sync_does_not_treat_dxy_period_returns_as_spot_level():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
Keine Delta-Aussagen.
Stärkste Belege: Snapshotgebundene Marktbeobachtung.
DXY 1M +5.25%; 3M +17.60%.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 107.44 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-31
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == [], findings
    assert "DXY 1M +5.25%; 3M +17.60%." in updated


def test_reversed_historical_delta_marker_pair_is_rebuilt_in_canonical_order():
    report = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte.
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Indizes/Marktbreite: S&P 500 (^GSPC) NICHT VERFÜGBAR.
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    repaired, findings = radar._trading_radar_historische_delta_grenzen_markieren(
        report
    )
    assert findings == []
    assert repaired.count("TRADING_RADAR_HISTORICAL_DELTA_START") == 1
    assert repaired.count("TRADING_RADAR_HISTORICAL_DELTA_END") == 1
    assert repaired.index("TRADING_RADAR_HISTORICAL_DELTA_START") < repaired.index(
        "Wichtigste Veränderungen seit dem letzten Bericht"
    )
    assert repaired.index("Wichtigste Veränderungen seit dem letzten Bericht") < repaired.index(
        "TRADING_RADAR_HISTORICAL_DELTA_END"
    )
    assert repaired.index("TRADING_RADAR_HISTORICAL_DELTA_END") < repaired.index(
        "Indizes/Marktbreite"
    )


def test_duplicate_historical_delta_markers_remain_a_hard_error():
    report = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
Stärkste Belege: Daten.
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    unchanged, findings = radar._trading_radar_historische_delta_grenzen_markieren(report)
    assert unchanged == report
    assert findings == ["Marker sind mehrfach vorhanden."]
