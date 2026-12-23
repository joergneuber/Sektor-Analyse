from __future__ import annotations

import Trading_Radar_Alleinauswertung as radar


def _name_source(tmp_path):
    import csv
    source = tmp_path / "names.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["Name", "Ticker"], delimiter=";")
        writer.writeheader()
        writer.writerows([
            {"Name": "Fresenius SE & Co. KGaA", "Ticker": "FRE.DE"},
            {"Name": "Sea Limited", "Ticker": "SE"},
            {"Name": "TotalEnergies SE", "Ticker": "TTE"},
        ])
    return {"candidate_universe.csv": str(source)}


def test_fresenius_se_corporate_suffix_is_not_expanded_as_sea_limited(tmp_path):
    report = "1. Gesamtmarkt und Marktregime\nFresenius SE & Co. KGaA (FRE.DE) bleibt im Fokus.\n"
    result = radar._trading_radar_name_ticker_normalisieren(report, _name_source(tmp_path))
    assert "Fresenius SE & Co. KGaA (FRE.DE)" in result
    assert "Fresenius Sea Limited" not in result


def test_sea_limited_ticker_remains_a_valid_security_reference(tmp_path):
    report = "1. Gesamtmarkt und Marktregime\nSea Limited (SE) bleibt im Fokus.\n"
    result = radar._trading_radar_name_ticker_normalisieren(report, _name_source(tmp_path))
    assert "Sea Limited (SE)" in result


def test_totalenergies_se_ticker_pair_is_not_changed(tmp_path):
    report = "1. Gesamtmarkt und Marktregime\nTotalEnergies SE (TTE) bleibt im Fokus.\n"
    result = radar._trading_radar_name_ticker_normalisieren(report, _name_source(tmp_path))
    assert "TotalEnergies SE (TTE)" in result
    assert "TotalEnergies Sea Limited" not in result


def test_tips_generic_real_yield_is_bound_only_in_explicit_zinsen_dollar_slot():
    macro = ("Realzins 10Y TIPS: 2.81 % | Datenstand=2026-12-16 | STATUS=REAL | "
             "SOURCE=https://fred.stlouisfed.org/fred/series/observations?series_id=DFII10")
    in_slot = "- Zinsen / Dollar: Realzins bei 2.81 %."
    repaired = radar._trading_radar_tips_real_yield_provenienz_synchronisieren(in_slot, macro)
    assert "Realzins (10Y TIPS)" in repaired
    assert "DFII10" in repaired
    outside = "- Marktbeobachtung: Realzins bei 2.81 %."
    unchanged = radar._trading_radar_tips_real_yield_provenienz_synchronisieren(outside, macro)
    assert unchanged == outside


def test_run1454_fresenius_malformed_sea_limited_echo_is_repaired_to_source_name(tmp_path):
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Belegte Top-Profiteur-Kandidaten: Fresenius Sea Limited (SE) & Co. KGaA "
        "(Fresenius , Fresenius Sea Limited (SE) & Co. KGaA (FRE.DE)).\n"
    )
    result = radar._trading_radar_name_ticker_normalisieren(report, _name_source(tmp_path))
    assert "Fresenius SE & Co. KGaA (FRE.DE)" in result
    assert "Fresenius Sea Limited" not in result
    assert "Fresenius ," not in result
    assert "Fresenius SE & Co. KGaA (Fresenius" not in result
    assert radar._TRADING_RADAR_NAME_TICKER_FINDINGS == []
