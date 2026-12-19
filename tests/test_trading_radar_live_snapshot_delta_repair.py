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
    assert "[GEÄNDERT] S&P 500 Index (^GSPC) bei 7200.00 Punkten (Vorher: 6900.00 → Nachher: 7200.00)." in repaired
    assert "[GEÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten (Vorher: 105.50 → Nachher: 106.20)." in repaired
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
    assert "[UNVERÄNDERT] S&P 500 Index (^GSPC) bei 7200.00 Punkten." in repaired
    assert "[UNVERÄNDERT] US-Dollar-Index (DX-Y.NYB) bei 106.20 Punkten." in repaired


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
    assert "bei 7200.00 Punkten" in repaired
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
    assert "[GEÄNDERT] S&P 500 Index (^GSPC) bei 7200.00 Punkten" in repaired
    assert "[NEU] S&P 500 Index" not in repaired
