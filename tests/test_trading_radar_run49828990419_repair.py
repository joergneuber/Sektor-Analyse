"""Forensic replay of production run 49828990419 finality defects."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import Trading_Radar_Alleinauswertung as radar
import trading_radar_report_gate as report_gate
from trading_radar_neuauswertung import (
    audit_market_first_content,
    normalize_market_first_report_structure,
)
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPORT = FIXTURES / "trading_radar_run49828990419_original.txt"
MACRO = FIXTURES / "trading_radar_run49828990419_macro_source.txt"


def _repair_report() -> tuple[str, str]:
    original = REPORT.read_text(encoding="utf-8")
    macro = MACRO.read_text(encoding="utf-8")
    repaired = normalize_market_first_report_structure(original)
    repaired = radar._trading_radar_tips_real_yield_provenienz_synchronisieren(repaired, macro)
    repaired = radar._trading_radar_effr_provenienz_synchronisieren(repaired, macro)
    repaired = radar._trading_radar_makrophase_us10y_narrative_sperren(repaired)
    repaired = radar._trading_radar_kanonische_us10y_zeile_normalisieren(repaired)
    repaired = radar._trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren(repaired)
    repaired = radar._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(repaired)
    return original, repaired


def test_run49828990419_replay_keeps_undated_generic_candidates_blocked(tmp_path):
    original, repaired = _repair_report()

    assert audit_market_first_content(repaired) == []
    assert radar._trading_radar_validate_report_consistency(repaired) == []
    assert radar._trading_radar_validate_market_summary_snapshot_consistency(repaired) == []
    assert radar._trading_radar_validate_tips_real_yield_against_macro_source(
        repaired, MACRO.read_text(encoding="utf-8")
    ) == []

    # The predecessor delta is historical evidence and must remain byte-identical.
    old_delta = original.split("Wichtigste Veränderungen seit dem letzten Bericht:", 1)[1].split(
        "**Stärkste Belege**:", 1
    )[0]
    new_delta = repaired.split("Wichtigste Veränderungen seit dem letzten Bericht:", 1)[1].split(
        "**Stärkste Belege**:", 1
    )[0]
    assert old_delta == new_delta
    assert "7066.17" in new_delta and "6984.58" in new_delta

    index_line = next(line for line in repaired.splitlines() if line.startswith("Indizes/Marktbreite:"))
    for value in ("6893.46", "23106.43", "2585.55"):
        assert value in index_line
    assert "Schlusskurse 2026-12-15" in index_line
    assert "Cboe Volatility Index (^VIX) bei 25.40 Punkten" in repaired
    assert "US-Dollar-Index (DX-Y.NYB) bei 105.72 Punkten" in repaired
    assert "iShares 20+ Year Treasury Bond ETF (TLT) verzeichnete auf Monatssicht eine Gegenbewegung von +4.13%" in repaired
    assert "Referenzwert von 9/11 (81.8%) vor 10 Sitzungen einen Rückgang um 63.6 Prozentpunkte" in repaired
    assert "Datenstichtag 2026-12-15" in repaired
    assert "105.92 Punkten notiert" not in repaired
    assert "+3.70% 1M" not in repaired
    assert "4.86% (Quelle: Yahoo Finance, Schlusskurs 2026-12-14)" not in repaired
    assert "US-Staatsanleihen wird in der kanonischen Zinsen/Renditen-Zeile ausgewiesen" in repaired

    assert "Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)" in repaired
    assert "Fed Funds Effective Rate bei 4.14 % (Quelle: FRED DFF, Datenstand: 2026-12-10)" in repaired
    assert "3.8900 % (Quelle: Federal Reserve" not in repaired
    assert "über ihrem notieren über ihrem" not in repaired
    assert "Weitere Zins- und Renditeindikatoren:" not in repaired
    assert not re.search(r"(?m)^Marktregime:\s*\*\*", repaired)

    # Simulate the final persisted report gate after all audits have passed.
    persisted = re.sub(
        r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(?:FINAL|NICHT_FINAL)\s*$", "", repaired
    ).rstrip() + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    report_path = tmp_path / "Trading_Radar_repaired.txt"
    report_path.write_text(persisted, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "trading_radar_report_gate.py"), str(report_path)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    # The internal legacy validator must still detect the historical candidate
    # defects. The external CLI, however, is intentionally five-section-only
    # and must reject this eight-section legacy report before any legacy fallback.
    legacy_findings = report_gate.validate_report(persisted)
    assert any("M-09" in item for item in legacy_findings), legacy_findings
    assert any("M-06" in item for item in legacy_findings), legacy_findings
    assert result.returncode != 0, result.stdout + result.stderr
    assert "REPORT_CHECK=FAIL" in result.stdout
    assert "Legacy-Hauptüberschriften im öffentlichen Fünfteilbericht verblieben" in result.stdout
    assert "M-09:" not in result.stdout


def test_run49828990419_legal_suffix_names_are_resolved_from_source(tmp_path):
    original = REPORT.read_text(encoding="utf-8")
    # Reconstruct the raw Gemini names immediately before the faulty generic
    # ticker resolver wrapped NXP and NV as pseudo-tickers.
    raw = original.replace(
        "Name nicht aufgelöst (NXP) Semiconductors Name nicht aufgelöst (NV) (NXPI)",
        "NXP Semiconductors NV (NXPI)",
    ).replace(
        "STMicroelectronics Name nicht aufgelöst (NV) (STM)",
        "STMicroelectronics NV (STM)",
    )
    source = tmp_path / "issuer_names.csv"
    source.write_text(
        "Ticker,Name\nNXPI,NXP Semiconductors NV\nSTM,STMicroelectronics NV\n",
        encoding="utf-8",
    )

    normalized = radar._trading_radar_name_ticker_normalisieren(raw, {"issuer_names": str(source)})
    peer_line = next(line for line in normalized.splitlines() if "Technologie-Peer-Group" in line)
    assert "NXP Semiconductors NV (NXPI)" in peer_line
    assert "STMicroelectronics NV (STM)" in peer_line
    assert "Name nicht aufgelöst (NXP)" not in peer_line
    assert "Name nicht aufgelöst (NV)" not in peer_line
    assert radar._TRADING_RADAR_NAME_TICKER_FINDINGS == []


def test_effr_sync_is_source_driven_and_does_not_change_predecessor_delta():
    original = REPORT.read_text(encoding="utf-8")
    macro = MACRO.read_text(encoding="utf-8")
    repaired = radar._trading_radar_effr_provenienz_synchronisieren(original, macro)
    old_delta = original.split("Wichtigste Veränderungen seit dem letzten Bericht:", 1)[1].split(
        "**Stärkste Belege**:", 1
    )[0]
    new_delta = repaired.split("Wichtigste Veränderungen seit dem letzten Bericht:", 1)[1].split(
        "**Stärkste Belege**:", 1
    )[0]
    assert old_delta == new_delta
    assert "Fed Funds Effective Rate bei 4.14 % (Quelle: FRED DFF, Datenstand: 2026-12-10)" in repaired
    assert "3.8900 % (Quelle: Federal Reserve" not in repaired

    proxy_macro = macro.replace("STATUS=REAL", "STATUS=PROXY")
    assert radar._trading_radar_effr_provenienz_synchronisieren(original, proxy_macro) == original

    assert radar._trading_radar_validate_tips_real_yield_against_macro_source(
        repaired, macro
    ) == []
    wrong_value = repaired.replace("4.14 % (Quelle: FRED DFF", "5.14 % (Quelle: FRED DFF")
    assert any(
        "Fed-Funds-Beleg weicht" in finding
        for finding in radar._trading_radar_validate_tips_real_yield_against_macro_source(
            wrong_value, macro
        )
    )
    effr_only_report = (
        "Datenstand UTC: 2026-12-15\\n"
        "Fed Funds Effective Rate bei 9.99 % "
        "(Quelle: FRED DFF, Datenstand: 2026-12-10)\\n"
    )
    assert any(
        "Fed-Funds-Beleg weicht" in finding
        for finding in radar._trading_radar_validate_tips_real_yield_against_macro_source(
            effr_only_report, macro
        )
    )
    stale_macro = macro.replace("Datenstand=2026-12-10", "Datenstand=2026-11-30", 1)
    assert any(
        "FRED-DFF-Beobachtung ist älter" in finding
        for finding in radar._trading_radar_validate_tips_real_yield_against_macro_source(
            repaired, stale_macro
        )
    )
    implausible_macro = macro.replace(
        "Fed Funds Effective Rate: 4.14", "Fed Funds Effective Rate: 99.14"
    )
    assert any(
        "REAL-FRED-DFF-Quelle" in finding
        for finding in radar._trading_radar_validate_tips_real_yield_against_macro_source(
            repaired, implausible_macro
        )
    )


def test_snapshot_sync_uses_the_sign_of_the_10_session_breadth_delta():
    original = REPORT.read_text(encoding="utf-8")
    positive_snapshot = original.replace(
        "10S aktuell 2/11 (18.2%) vs. Referenz 9/11 (81.8%); Δ -7/11 (-63.6",
        "10S aktuell 2/11 (18.2%) vs. Referenz 1/11 (9.1%); Δ +1/11 (+9.1",
        1,
    )
    assert positive_snapshot != original
    repaired = radar._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(
        positive_snapshot
    )
    assert (
        "Referenzwert von 1/11 (9.1%) vor 10 Sitzungen einen Anstieg um 9.1 Prozentpunkte"
        in repaired
    )
    unchanged_snapshot = original.replace(
        "10S aktuell 2/11 (18.2%) vs. Referenz 9/11 (81.8%); Δ -7/11 (-63.6",
        "10S aktuell 2/11 (18.2%) vs. Referenz 2/11 (18.2%); Δ 0/11 (0.0",
        1,
    )
    unchanged = radar._trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren(
        unchanged_snapshot
    )
    assert (
        "Referenzwert von 2/11 (18.2%) vor 10 Sitzungen keine Veränderung (0.0 Prozentpunkte)"
        in unchanged
    )


def test_snapshot_sync_tolerates_missing_matrix_cutoff_without_crashing():
    original = REPORT.read_text(encoding="utf-8")
    without_cutoff = original.replace(
        "Gemeinsamer Datenstichtag: 2026-12-15T00:00:00+00:00 (XNYS)\n", ""
    )
    repaired = radar._trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren(without_cutoff)
    index_line = next(line for line in repaired.splitlines() if line.startswith("Indizes/Marktbreite:"))
    assert "6893.46" in index_line
    assert "23106.43" in index_line
    assert "2585.55" in index_line

def test_nv_nxp_are_not_globally_suppressed_as_ticker_candidates():
    # NV and NXP may occur in legal company names, but must not be globally
    # exempted: standalone ticker-shaped occurrences remain visible to the gate.
    normalized = radar._trading_radar_name_ticker_normalisieren(
        "Peer: NV; Peer: NXP", {}
    )
    assert "Name nicht aufgelöst (NV)" in normalized
    assert "Name nicht aufgelöst (NXP)" in normalized


def test_dual_use_tickers_are_not_globally_suppressed():
    # These are genuine listed symbols (or the project's recognized crypto
    # instruments), not safe global acronym exclusions.
    for ticker in ("AG", "SE", "DE", "SPY", "DAX", "VNA", "CME", "MSCI", "RS", "ADP", "BIP", "BLS"):
        result = radar._trading_radar_name_ticker_normalisieren(f"Peer: {ticker}", {})
        assert f"Name nicht aufgelöst ({ticker})" in result, (ticker, result)


def test_dual_use_acronyms_are_exempt_only_in_their_known_context():
    cases = (
        "Siemens Energy AG (ENR.DE)",
        "TotalEnergies SE (TTE)",
        "Acme Inc. (ACME)",
        "DAX Index bei 18.000 Punkten",
        "CME Futures handeln",
        "MSCI World Index",
        "ADP Employment Report",
        "BLS Employment Report",
        "Relative Strength RS",
        "Deutschland (DE)",
        "Land: DE",
        "Deutsches BIP-Wachstum",
    )
    for line in cases:
        result = radar._trading_radar_name_ticker_normalisieren(line, {})
        assert "Name nicht aufgelöst (" not in result, (line, result)


def test_crypto_symbols_are_canonicalized_and_sector_etfs_preserved():
    result = radar._trading_radar_name_ticker_normalisieren("BTC und ETH sowie XLB", {})
    assert "Bitcoin USD (BTC-USD)" in result
    assert "Ethereum USD (ETH-USD)" in result
    # Sector ETFs are intentionally retained as ticker tokens in technical text.
    assert "XLB" in result
    assert "Name nicht aufgelöst (" not in result


def test_source_backed_dual_use_tickers_resolve_without_suffix_expansion(tmp_path):
    source = tmp_path / "dual_use_symbols.csv"
    source.write_text(
        "Ticker,Name\n"
        "DE,Deere & Company\n"
        "AG,First Majestic Silver Corp.\n"
        "SE,Sea Limited\n"
        "SPY,SPDR S&P 500 ETF Trust\n"
        "VNA,Vonovia SE\n"
        "CME,CME Group Inc.\n"
        "ADP,Automatic Data Processing Inc.\n"
        "BIP,Brookfield Infrastructure Partners\n"
        "BLS,BLS International Services Ltd.\n"
        "DAX,Global X DAX Germany ETF\n"
        "MSCI,MSCI Inc.\n"
        "RS,Reliance Inc.\n",
        encoding="utf-8",
    )
    result = radar._trading_radar_name_ticker_normalisieren(
        " ; ".join(("DE", "AG", "SE", "SPY", "VNA", "CME", "ADP", "BIP", "BLS", "DAX", "MSCI", "RS", "XLB")),
        {"symbols": str(source)},
    )
    for expected in (
        "Deere & Company (DE)",
        "First Majestic Silver Corp. (AG)",
        "Sea Limited (SE)",
        "SPDR S&P 500 ETF Trust (SPY)",
        "Vonovia SE (VNA)",
        "CME Group Inc. (CME)",
        "Automatic Data Processing Inc. (ADP)",
        "Brookfield Infrastructure Partners (BIP)",
        "BLS International Services Ltd. (BLS)",
        "Global X DAX Germany ETF (DAX)",
        "MSCI Inc. (MSCI)",
        "Reliance Inc. (RS)",
    ):
        assert expected in result, (expected, result)


def test_excluded_ticker_universe_matches_historical_ohlcv_source():
    import historical_ohlcv

    expected = tuple(sorted(str(value).strip().upper() for value in historical_ohlcv.EXCLUDED_TICKERS))
    actual = radar._trading_radar_historical_excluded_tickers()
    assert actual == expected

    # These are present in the authoritative list but were missing from one or
    # more previously duplicated local lists.
    for ticker in ("ACT.DE", "AVB", "EA", "EQR", "KVUE", "PSKY", "QRVO", "WBS", "WBD", "SHA.DE"):
        assert ticker in actual
        normalized = radar._trading_radar_name_ticker_normalisieren(f"Peer: {ticker}", {})
        assert "Name nicht aufgelöst (" not in normalized, (ticker, normalized)

