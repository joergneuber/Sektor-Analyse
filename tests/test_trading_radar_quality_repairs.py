from trading_radar_quality_repairs import (
    reconcile_stale_tips_claims,
    remove_executive_duplicate_fragments,
    suppress_market_index_quality_conflicts,
)

MACRO = """Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations
Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
Russell 2000: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^RUT | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
"""

PREVIOUS = """Datenstand UTC: 2026-12-16
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
Zinsen und Renditen: Realzins 10Y TIPS: 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)
"""


def test_tips_stale_carryforward_is_corrected_only_with_prior_and_current_fred_evidence():
    report = """Datenstand UTC: 2026-12-21
Wichtigste Veränderungen seit dem letzten Bericht:
1. [UNVERÄNDERT] Realzins 10Y TIPS 2.80 %
Stärkste Belege: Realzins (10Y TIPS) von 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
Kurzbegründung: Realzins 10Y TIPS bei 2.80 %.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
Zinsen und Renditen: Realzins 10Y TIPS: 2.80 %.
- Zinsen / Dollar: Realzins bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
"""
    repaired = reconcile_stale_tips_claims(report, MACRO, PREVIOUS)
    assert "[GEÄNDERT] Realzins 10Y TIPS 2.81 % (Vorher: 2.80 % → Nachher: 2.81 %)" in repaired
    assert "Realzins (10Y TIPS) von 2.81 %" in repaired
    assert "Realzins 10Y TIPS bei 2.81 %" in repaired
    assert "Realzins 10Y TIPS: 2.81 %" in repaired
    assert "Realzins bei 2.81 %" in repaired
    assert "Quelle: FRED DFII10, Datenstand: 2026-12-16" in repaired
    assert "Quelle: FRED DFII10, Datenstand: 2026-12-10" not in repaired
    assert repaired.count("2.80") == 1  # only the explicit historical Vorher value remains


def test_tips_does_not_overwrite_arbitrary_mismatch_or_run_without_prior_provenance():
    report = """Datenstand UTC: 2026-12-21
Stützende Evidenz: Realzins 10Y TIPS bei 1.62 %.
"""
    assert reconcile_stale_tips_claims(report, MACRO, PREVIOUS) == report
    stale = """Datenstand UTC: 2026-12-21
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
"""
    assert reconcile_stale_tips_claims(stale, MACRO, "") == stale
    assert reconcile_stale_tips_claims(stale, MACRO.replace("STATUS=REAL", "STATUS=PROXY"), PREVIOUS) == stale


def test_tips_does_not_repair_ambiguous_prior_or_missing_cutoff():
    report = "Datenstand UTC: 2026-12-21\nStützende Evidenz: Realzins 10Y TIPS bei 2.80 %.\n"
    ambiguous = PREVIOUS + "\nZinsen und Renditen: Realzins 10Y TIPS: 2.75 % (Quelle: FRED DFII10, Datenstand: 2026-12-09)\n"
    assert reconcile_stale_tips_claims(report, MACRO, ambiguous) == report
    no_cutoff = report.replace("Datenstand UTC: 2026-12-21\n", "")
    assert reconcile_stale_tips_claims(no_cutoff, MACRO, PREVIOUS) == no_cutoff


def test_executive_duplicate_fragments_are_removed_but_canonical_fields_remain():
    report = """Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 7349.16.
Zinsen und Renditen: Realzins 10Y TIPS: 2.81 %.
Dollar, Liquidität und Volatilität: VIX 17.00.
Indizes/Marktbreite: Haupthese: duplicate; Kurzbegründung: duplicate; Stützende Evidenz: duplicate.
Dollar/Liquidität/Volatilität: Haupthese: duplicate; Kurzbegründung: duplicate; Dollar, Liquidität und Volatilität: duplicate.
"""
    cleaned = remove_executive_duplicate_fragments(report)
    assert "Indizes/Marktbreite: Haupthese" not in cleaned
    assert "Dollar/Liquidität/Volatilität: Haupthese" not in cleaned
    assert "Indizes und Marktbreite:" in cleaned
    assert "Zinsen und Renditen:" in cleaned
    assert "Dollar, Liquidität und Volatilität:" in cleaned
    assert remove_executive_duplicate_fragments(cleaned) == cleaned


def test_conflicted_nasdaq_and_russell_are_suppressed_from_summary_snapshot_and_rs_matrix():
    report = """Datenstand UTC: 2026-12-22T06:19:06+00:00
Marktregime-Datenstichtag: 2026-12-21
Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 7349.16; Nasdaq Composite Index (^IXIC) bei 25017.28 (1M 4.77%, 3M -8.17%); Russell 2000 Index (^RUT) bei 2695.66 (1M 1.53%, 3M -6.72%).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (NASDAQ Composite Index (^IXIC)): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%.
- Index Russell 2000 (Russell 2000 Index (^RUT)): letzter Schluss 2695.66; 1M +1.53%; 3M -6.72%.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Relative-Stärke-Matrix (Adj Close):
Indizes (absolute Adj-Close-Performance):
- Nasdaq (^IXIC) 1M +4.77%; 3M -8.17%
- Russell 2000 (Russell 2000 Index (^RUT)) 1M +1.53%; 3M -6.72%
"""
    result, findings = suppress_market_index_quality_conflicts(report, MACRO)
    assert findings == []
    assert "Nasdaq Composite (^IXIC): NICHT VERFÜGBAR" in result
    assert "Russell 2000 (^RUT): NICHT VERFÜGBAR" in result
    assert "letzter Schluss 25017.28" not in result
    assert "letzter Schluss 2695.66" not in result
    assert "- Nasdaq (^IXIC) 1M" not in result
    assert "- Russell 2000 (Russell 2000 Index (^RUT)) 1M" not in result
    assert "25017.28 (1M" not in result
    assert "2695.66 (1M" not in result
    assert suppress_market_index_quality_conflicts(result, MACRO) == (result, [])


def test_conflict_on_different_date_does_not_suppress_newer_valid_snapshot():
    report = """Marktregime-Datenstichtag: 2026-12-16
- Index Nasdaq Composite (^IXIC): letzter Schluss 23448.50; 1M -4.33%; 3M -11.24%.
"""
    old_conflict = "Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-15"
    assert suppress_market_index_quality_conflicts(report, old_conflict) == (report, [])


def test_no_macro_quality_conflict_leaves_index_evidence_unchanged():
    report = "Marktregime-Datenstichtag: 2026-12-21\n- Index Nasdaq Composite (^IXIC): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%.\n"
    assert suppress_market_index_quality_conflicts(report, "Nasdaq Composite: 25017.28 | STATUS=REAL") == (report, [])


def test_tips_preserves_explicitly_dated_historical_claims():
    report = """Datenstand UTC: 2026-12-21
Historischer Vergleich am 10.12.2026: Realzins 10Y TIPS bei 2.80 %.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
"""
    repaired = reconcile_stale_tips_claims(report, MACRO, PREVIOUS)
    assert "Historischer Vergleich am 10.12.2026: Realzins 10Y TIPS bei 2.80 %." in repaired
    assert "Stützende Evidenz: Realzins 10Y TIPS bei 2.81 %." in repaired


def test_conflict_after_stale_claim_date_suppresses_older_index_summary():
    report = """Marktregime-Datenstichtag: 2026-12-22
Indizes und Marktbreite: Nasdaq Composite Index (^IXIC) bei 23448.50 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16); Russell 2000 Index (^RUT) bei 2606.77 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (^IXIC): NICHT VERFÜGBAR.
- Index Russell 2000 (^RUT): NICHT VERFÜGBAR.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = """Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
Russell 2000: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^RUT | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
"""
    result, findings = suppress_market_index_quality_conflicts(report, macro)
    assert findings == []
    assert "23448.50" not in result
    assert "2606.77" not in result
    assert "Nasdaq Composite (^IXIC): NICHT VERFÜGBAR" in result
    assert "Russell 2000 (^RUT): NICHT VERFÜGBAR" in result


def test_fresh_numeric_snapshot_after_conflict_preserves_new_observation():
    report = """Marktregime-Datenstichtag: 2026-12-22
Indizes und Marktbreite: Nasdaq Composite Index (^IXIC) bei 25017.28 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (^IXIC): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%; Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = "Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21"
    assert suppress_market_index_quality_conflicts(report, macro) == (report, [])
