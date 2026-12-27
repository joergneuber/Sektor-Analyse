"""Focused regressions for Run #1477 and the open Run #1480 predecessor cases."""

import Trading_Radar_Alleinauswertung as radar


def _legacy_report(delta_lines, *, final=True):
    deltas = "\n".join(f"{i}. {line}" for i, line in enumerate(delta_lines, 1))
    marker = "\nTRADING_RADAR_FACHLICH_FINAL=FINAL" if final else ""
    return f"""### 1. Trading-Radar
EXECUTIVE ENTSCHEIDUNG
Wichtigste Veränderungen seit dem letzten Bericht:
{deltas}
Stärkste Belege: ISM Manufacturing PMI.
### 2. Thesen-Update
These geprüft.
### 3. Ereignisradar
Ereignisse geprüft.
### 4. Assetklassenvergleich
Rotation geprüft.
### 5. Technische Kandidaten
Kandidaten geprüft.
### 6. Portfolio & Risiko
Risiko geprüft.
### 7. MSCI-Vergleich
Benchmark geprüft.
### 8. Daten-/Prüfanhang
Daten geprüft.{marker}
"""


def _public_report(delta_lines, *, final=True):
    deltas = "\n".join(f"{i}. {line}" for i, line in enumerate(delta_lines, 1))
    marker = "\nTRADING_RADAR_FACHLICH_FINAL=FINAL" if final else ""
    return f"""### 1. Gesamtmarkt und Marktregime
Executive.
Wichtigste Veränderungen seit dem letzten Bericht:
{deltas}
Stärkste Belege: ISM Manufacturing PMI.
### 2. Relative Stärke und Kapitalrotation
Rotation geprüft.
### 3. Thesen, Szenarien und Vorschau
Szenarien geprüft.
### 4. Technische Kandidaten und Trading
Kandidaten geprüft.
### 5. Portfolio-Auswirkung
Portfolio geprüft.{marker}
"""


def test_legacy_to_public_delta_bridge_matches_tips_alias_by_metric_identity():
    previous = _legacy_report([
        "Realzins 10Y TIPS 2.80 %",
        "VIX bei 23.81",
    ])
    current = _public_report([
        "10Y-TIPS-Realrendite 2.81 %",
    ])

    assert radar._trading_radar_vorbericht_vergleichsgrund(
        current, previous, public_output_expected=True
    ) is None

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert len(comparison["geaendert"]) == 1
    assert comparison["neu"] == []
    assert comparison["unveraendert"] == []
    assert comparison["entfallen"] == ["VIX bei 23.81"]

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous, public_output_expected=True
    )
    assert "[GEÄNDERT] Realzins 10Y TIPS 2.81 %" in normalized
    assert "Vorher: 2.80 % → Nachher: 2.81 %" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in normalized
    assert "- VIX bei 23.81" in normalized
    assert "Vorberichtvergleich: VERIFIZIERT" in normalized


def test_tips_alias_with_same_value_is_unchanged_not_new():
    previous = _legacy_report(["Realzins 10Y TIPS 2.80 %"])
    current = _public_report(["10Y-TIPS-Realrendite 2.80 %"])

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == []
    assert comparison["geaendert"] == []
    assert len(comparison["unveraendert"]) == 1


def test_legacy_predecessor_without_final_marker_remains_unverifiable():
    previous = _legacy_report(["Realzins 10Y TIPS 2.80 %"], final=False)
    current = _public_report(["10Y-TIPS-Realrendite 2.81 %"])

    reason = radar._trading_radar_vorbericht_vergleichsgrund(
        current, previous, public_output_expected=True
    )
    assert reason == "Der Vorgängerbericht ist nicht eindeutig als FINAL gekennzeichnet."
    assert radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous, public_output_expected=True
    ) == current


def test_conflicting_values_for_same_tips_metric_fail_closed():
    previous = _legacy_report([
        "Realzins 10Y TIPS 2.80 %",
        "10Y-TIPS-Realrendite 2.90 %",
    ])
    current = _public_report(["Realzins 10Y TIPS 2.81 %"])

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "NICHT_VERIFIZIERBAR"
    assert comparison["geaendert"] == []
    assert comparison["neu"] == []
    assert comparison["unveraendert"] == []
