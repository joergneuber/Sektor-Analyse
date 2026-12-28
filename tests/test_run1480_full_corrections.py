"""Run-1480 replay checks for the combined correction package."""
from pathlib import Path

import Trading_Radar_Alleinauswertung as radar
from trading_radar_report_gate import _validate_five_part_live_market_delta_consistency


REPORT_PATH = (
    Path(__file__).parent / "fixtures" / "run1480"
    / "Trading_Radar_2026-12-28_NICHT_FINAL.txt"
)


def _report():
    return REPORT_PATH.read_text(encoding="utf-8")


def test_run1480_unverifiable_delta_removes_entfallen_list_and_preserves_live_snapshot():
    report = _report()
    cleaned, findings = radar._trading_radar_vorbericht_delta_nicht_verifizierbar(report)
    assert findings == []
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in cleaned
    assert "Keine verifizierbaren Delta-Aussagen." in cleaned
    assert "ENTFALLEN AUS DER DELTA-LISTE" not in cleaned
    assert "[ENTFALLEN]" not in cleaned
    assert "Dollar/Liquidität" in cleaned
    assert "Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in cleaned


def test_run1480_sp500_source_conflict_stays_explicit_without_synthetic_close():
    report = _report()
    lines = [line for line in report.splitlines() if "S&P 500" in line or "^GSPC" in line]
    assert len(lines) >= 2
    assert all("SOURCE_CONFLICT" in line for line in lines)
    assert all("NICHT VERFÜGBAR" in line for line in lines)
    assert not any("5," in line or "6," in line for line in lines)
    assert _validate_five_part_live_market_delta_consistency(report) == []
