import json
import re

import pandas as pd


def _market_data(index):
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(
        {
            column: [100.0 + i * (0.12 + j * 0.001) for i in range(len(index))]
            for j, column in enumerate(columns)
        },
        index=index,
    )
    for symbol, values in (("^VIX", [20.0 + i * 0.01 for i in range(len(index))]),
                           ("DX-Y.NYB", [104.0 + i * 0.01 for i in range(len(index))]),
                           ("^TNX", [40.0 + i * 0.01 for i in range(len(index))])):
        data[(symbol, "Close")] = values
    data.attrs.update({
        "trading_radar_market_source": "Yahoo Finance + Alpaca Adjustment.ALL",
        "trading_radar_market_symbols_requested": symbols,
        "trading_radar_market_symbols_accepted": symbols,
        "trading_radar_market_symbols_rejected": [],
        "trading_radar_adjusted_panel_provider": "Alpaca",
        "trading_radar_adjusted_panel_adjustment": "ALL",
        "trading_radar_adjusted_panel_feed": "IEX",
        "trading_radar_adjusted_panel_symbols": [
            "SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        ],
    })
    return data


def test_run1464_snapshot_inserts_matrix_in_section_two_not_before_numbered_delta_line(monkeypatch):
    import trading_radar_market_first as market_first
    import trading_radar_report_gate as report_gate

    index = pd.bdate_range("2026-09-01", "2026-12-24", tz="UTC")
    data = _market_data(index)
    report = """1. Gesamtmarkt und Marktregime
Marktregime: Konstruktiv.
[[TRADING_RADAR_EVENTS_BEGIN]]
Keine relevanten Ereignisse.
[[TRADING_RADAR_EVENTS_END]]
3. [UNVERÄNDERT] VIX liegt bei 23.77.

2. Relative Stärke und Kapitalrotation
Bisherige Rotation.

3. Thesen, Szenarien und Vorschau
Thesen und Szenarien.

4. Technische Kandidaten und Trading
Technische Kandidaten werden anhand bestätigter Trigger, Stopps und CRV geprüft.
Keine Kandidaten erfüllen aktuell sämtliche Pflichtbedingungen.

5. Portfolio-Auswirkung
Portfolioauswirkung.
"""
    monkeypatch.setattr(market_first, "_completed_nyse_session_cutoff", lambda _clock: pd.Timestamp("2026-12-24").date())
    monkeypatch.setattr(report_gate, "_m02_expected_common_session_date", lambda _dt: pd.Timestamp("2026-12-24").date())

    result, findings = market_first.append_live_market_snapshot(
        report,
        fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )

    assert findings == []
    section_two = result.index("2. Relative Stärke und Kapitalrotation")
    matrix = result.index("Relative-Stärke-Matrix (Adj Close;")
    section_three = result.index("3. Thesen, Szenarien und Vorschau")
    delta_line = result.index("3. [UNVERÄNDERT] VIX")
    assert section_two < matrix < section_three
    assert delta_line < section_two < matrix
    assert result.index("<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->") < section_two
    snapshot = result.split("<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", 1)[1].split(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->", 1
    )[0]
    assert "Gemeinsamer abgeschlossener Datenstichtag 2026-12-24" in snapshot
    assert "Marktbreite Sektor-ETFs SMA50: " in snapshot
    assert "US-10J-Rendite (^TNX):" in next(
        line for line in result.splitlines() if line.startswith("Zinsen/Renditen:")
    )
    assert "Dollar/Liquidität/Volatilität:" in result
    assert "Indizes/Marktbreite:" in result


def _five_part_thesis_report():
    payload = {
        "data_cutoff": "2026-12-24T21:00:00+00:00",
        "theses": [{
            "thesis_id": "macro-usd-001", "version": 1,
            "data_cutoff": "2026-12-24T21:00:00+00:00",
            "updated_at": "2026-12-24T21:00:00+00:00",
            "thesis": "Dollarthese mit belegter Zins- und Marktstruktur.",
            "horizon": "2-4 Wochen",
            "alternative": "DXY stabilisiert sich trotz Renditedifferenz.",
            "evidence": ["Renditedifferenz"], "counter_evidence": ["Risiko"],
            "confidence": "mittel", "confirm_triggers": ["DXY bestaetigt"],
            "invalidate_triggers": ["DXY bricht"], "event_dependencies": [],
            "asset_classes": ["Gold"], "candidates": [], "status": "BESTÄTIGT",
            "replaced_by": None,
            "metric_snapshot": {"DXY": {"value": None, "unit": "Indexpunkte", "source": "FRED:DXY", "data_cutoff": "2026-12-24T21:00:00+00:00"}},
        }],
    }
    return """1. Gesamtmarkt und Marktregime
Marktregime: Konstruktiv.
[[TRADING_RADAR_EVENTS_BEGIN]]
Keine relevanten Ereignisse.
[[TRADING_RADAR_EVENTS_END]]

2. Relative Stärke und Kapitalrotation
Relative Stärke und Rotation sind quellengebunden.

3. Thesen, Szenarien und Vorschau
Thesen-ID: macro-usd-001
Version: 1
Status: BESTÄTIGT
Alternative: DXY stabilisiert sich trotz Renditedifferenz.

```TRADING_RADAR_THESEN_JSON
""" + json.dumps(payload, ensure_ascii=False) + """
```

4. Technische Kandidaten und Trading
Technische Kandidaten werden anhand bestätigter Trigger, Stopps und CRV geprüft.
Keine Kandidaten erfüllen aktuell sämtliche Pflichtbedingungen.

5. Portfolio-Auswirkung
Keine offenen Positionen; Auswirkungen ausdrücklich dokumentiert.
"""


def test_run1464_five_part_strict_thesis_gate_uses_public_thesis_section():
    from trading_radar_neuauswertung import (
        ensure_structured_thesis_block,
        validate_radar_report_strict,
        validate_thesis_ids_match_report,
    )

    report = _five_part_thesis_report()
    assert validate_thesis_ids_match_report(report) == []
    assert validate_radar_report_strict(report) == []
    unchanged, synthesized = ensure_structured_thesis_block(report)
    assert unchanged == report
    assert synthesized is False


def test_run1464_thesis_register_version_sync_supports_public_section_three():
    from trading_radar_thesen import synchronize_report_versions

    report = _five_part_thesis_report()
    synced = synchronize_report_versions(report, {
        "thesis_versions": [{"thesis_id": "macro-usd-001", "version": 7, "active": True}],
    })
    assert '"version": 7' in synced
    assert "Version: 7" in synced
    assert synced.index("3. Thesen, Szenarien und Vorschau") < synced.index("Version: 7")
    assert synced.index("Version: 7") < synced.index("4. Technische Kandidaten und Trading")



def test_run1464_live_tnx_snapshot_preserves_curve_and_tips_evidence_idempotently(monkeypatch):
    import trading_radar_market_first as market_first
    import trading_radar_report_gate as report_gate

    index = pd.bdate_range("2026-09-01", "2026-12-24", tz="UTC")
    data = _market_data(index)
    original_rate_line = (
        "Zinsen/Renditen: US 2Y Treasury: 3.91% (Quelle: FRED DGS2); "
        "Realzins 10Y TIPS: 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16); "
        "US 10Y Treasury: 4.25% (Quelle: FRED DGS10, Datenstand: 2026-12-24); "
        "US 30Y Treasury: 4.72% (Quelle: FRED DGS30)."
    )
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Marktregime: neutral.\n"
        + original_rate_line + "\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "Rotation.\n"
        "3. Thesen, Szenarien und Vorschau\n"
        "Thesen.\n"
        "4. Technische Kandidaten und Trading\n"
        "Keine Kandidaten.\n"
        "5. Portfolio-Auswirkung\n"
        "Keine Positionen.\n"
    )
    monkeypatch.setattr(
        market_first, "_completed_nyse_session_cutoff",
        lambda _clock: pd.Timestamp("2026-12-24").date(),
    )
    monkeypatch.setattr(
        report_gate, "_m02_expected_common_session_date",
        lambda _dt: pd.Timestamp("2026-12-24").date(),
    )

    first, first_findings = market_first.append_live_market_snapshot(
        report, fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )
    assert first_findings == []
    rate_line = next(
        line for line in first.splitlines()
        if line.startswith("Zinsen/Renditen:")
    )
    for evidence in (
        "US 2Y Treasury: 3.91% (Quelle: FRED DGS2)",
        "Realzins 10Y TIPS: 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16)",
        "US 10Y Treasury: 4.25% (Quelle: FRED DGS10, Datenstand: 2026-12-24)",
        "US 30Y Treasury: 4.72% (Quelle: FRED DGS30)",
    ):
        assert evidence in rate_line
    from decimal import Decimal
    from trading_radar_report_gate import extract_us10y_observations
    assert "Live-Snapshot (^TNX): US-10J-Rendite (^TNX): 4.08%" in rate_line
    assert extract_us10y_observations(rate_line) == [Decimal("4.25"), Decimal("4.08")]
    snapshot_block = first.split(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->", 1
    )[1].split("<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->", 1)[0]
    assert "US-10J-Rendite (^TNX): 4.08%" in snapshot_block

    second, second_findings = market_first.append_live_market_snapshot(
        first, fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )
    assert second_findings == []
    second_rate_line = next(
        line for line in second.splitlines()
        if line.startswith("Zinsen/Renditen:")
    )
    assert second_rate_line == rate_line



def test_run1464_live_tnx_is_added_only_when_nominal_us10y_is_missing(monkeypatch):
    import trading_radar_market_first as market_first
    import trading_radar_report_gate as report_gate
    from decimal import Decimal

    index = pd.bdate_range("2026-09-01", "2026-12-24", tz="UTC")
    data = _market_data(index)
    original_rate_line = (
        "Zinsen/Renditen: US 2Y Treasury: 3.91% (Quelle: FRED DGS2); "
        "Realzins 10Y TIPS: 2.81% (Quelle: FRED DFII10, Datenstand: 2026-12-16); "
        "US 30Y Treasury: 4.72% (Quelle: FRED DGS30)."
    )
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Marktregime: neutral.\n"
        + original_rate_line + "\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "Rotation.\n"
        "3. Thesen, Szenarien und Vorschau\n"
        "Thesen.\n"
        "4. Technische Kandidaten und Trading\n"
        "Keine Kandidaten.\n"
        "5. Portfolio-Auswirkung\n"
        "Keine Positionen.\n"
    )
    monkeypatch.setattr(
        market_first, "_completed_nyse_session_cutoff",
        lambda _clock: pd.Timestamp("2026-12-24").date(),
    )
    monkeypatch.setattr(
        report_gate, "_m02_expected_common_session_date",
        lambda _dt: pd.Timestamp("2026-12-24").date(),
    )

    first, findings = market_first.append_live_market_snapshot(
        report, fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )
    assert findings == []
    rate_line = next(line for line in first.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "US 2Y Treasury: 3.91%" in rate_line
    assert "Realzins 10Y TIPS: 2.81%" in rate_line
    assert "US 30Y Treasury: 4.72%" in rate_line
    assert "Live-Snapshot (^TNX): US-10J-Rendite (^TNX): 4.08%" in rate_line
    assert report_gate.extract_us10y_observations(rate_line) == [Decimal("4.08")]

    second, second_findings = market_first.append_live_market_snapshot(
        first, fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )
    assert second_findings == []
    second_rate_line = next(line for line in second.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert second_rate_line == rate_line


def test_run1464_live_tnx_snapshot_preserves_multiple_nominal_inputs_for_downstream_source_reducer(monkeypatch):
    import trading_radar_market_first as market_first
    import trading_radar_report_gate as report_gate

    index = pd.bdate_range("2026-09-01", "2026-12-24", tz="UTC")
    data = _market_data(index)
    rate_line = (
        "Zinsen/Renditen: US 10Y Treasury: 4.25% (Quelle: FRED DGS10); "
        "US 10Y Treasury: 4.08% (Quelle: Yahoo Finance (^TNX)); "
        "US 2Y Treasury: 3.91% (Quelle: FRED DGS2); "
        "Realzins 10Y TIPS: 2.81% (Quelle: FRED DFII10); "
        "US 30Y Treasury: 4.72% (Quelle: FRED DGS30)."
    )
    report = (
        "1. Gesamtmarkt und Marktregime\nMarktregime: neutral.\n"
        + rate_line + "\n"
        "2. Relative Stärke und Kapitalrotation\nRotation.\n"
        "3. Thesen, Szenarien und Vorschau\nThesen.\n"
        "4. Technische Kandidaten und Trading\nKeine Kandidaten.\n"
        "5. Portfolio-Auswirkung\nKeine Positionen.\n"
    )
    monkeypatch.setattr(
        market_first, "_completed_nyse_session_cutoff",
        lambda _clock: pd.Timestamp("2026-12-24").date(),
    )
    monkeypatch.setattr(
        report_gate, "_m02_expected_common_session_date",
        lambda _dt: pd.Timestamp("2026-12-24").date(),
    )

    result, findings = market_first.append_live_market_snapshot(
        report, fetcher=lambda _symbols: data,
        as_of_time="2026-12-25T10:00:00Z",
    )
    assert findings == []
    result_line = next(line for line in result.splitlines() if line.startswith("Zinsen/Renditen:"))
    for evidence in (
        "US 10Y Treasury: 4.25% (Quelle: FRED DGS10)",
        "US 10Y Treasury: 4.08% (Quelle: Yahoo Finance (^TNX))",
        "US 2Y Treasury: 3.91% (Quelle: FRED DGS2)",
        "Realzins 10Y TIPS: 2.81% (Quelle: FRED DFII10)",
        "US 30Y Treasury: 4.72% (Quelle: FRED DGS30)",
        "Live-Snapshot (^TNX): US-10J-Rendite (^TNX): 4.08%",
    ):
        assert evidence in result_line



def test_run1464_tips_sync_does_not_rewrite_live_tnx_snapshot_date():
    from trading_radar_quality_repairs import synchronize_authoritative_tips_claims

    report = (
        "Marktregime-Datenstichtag: 2026-12-24\n"
        "Zinsen/Renditen: Realzins 10Y TIPS: 2.86% "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-22). "
        "| Live-Snapshot (^TNX): US-10J-Rendite (^TNX): 4.20% "
        "| Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-25T10:00:00+00:00; "
        "Datenstichtag: 2026-12-24; Einheit: %; Verzögerung: Tages-Schlusskurs.\n"
    )
    macro = (
        "Realzins 10Y TIPS: 2.87 | Datenstand=2026-12-23 | STATUS=REAL | "
        "SOURCE=https://stlouisfed.org/fred/series/observations?series_id=DFII10"
    )
    updated, findings = synchronize_authoritative_tips_claims(report, macro)
    assert findings == []
    line = next(line for line in updated.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "Realzins 10Y TIPS: 2.87 %" in line
    assert "FRED DFII10, Datenstand: 2026-12-23" in line
    assert "Live-Snapshot (^TNX):" in line
    assert "US-10J-Rendite (^TNX): 4.20%" in line
    assert "Datenstichtag: 2026-12-24" in line
