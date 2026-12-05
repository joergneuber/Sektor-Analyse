# LSUG Consumer-Safety Patch – 2026-12-05

## Scope

This patch is limited to the LSUG market-cache contract and portfolio-export session coverage. It does not modify the central OHLCV quality-gate rules, production data, GitHub, trading signals, stops, or the release database.

## Changes

1. `market_cache.py`: for `LSUG.MI` only, the central gate is invoked with `require_structure=True`. The latest three expected sessions must therefore all be valid. Other tickers retain the existing default behavior. An LSUG frame failing this condition is returned empty with `INCOMPLETE` quality metadata; it is not silently accepted as `PASS_WITH_EXCLUSIONS`.
2. `export_portfolio_price_history.py`: coverage now compares SQLite dates with expected exchange-calendar sessions. Missing expected dates are listed explicitly. Unknown calendars fail closed as `CALENDAR_UNVERIFIED`. Export coverage labels no longer imply that the mere presence of one or more bars proves completeness. The exporter still does not claim to run the OHLCV quality gate.
3. Regression tests cover the LSUG last-three-session guard, unchanged default behavior for non-LSUG tickers, missing exchange sessions, and unknown calendars.

## Explicit limits

- No LSUG production database was opened or changed.
- No market data was downloaded, repaired, inferred, or synthesized.
- No GitHub operation was performed.
- `positionen_tracker.py` uses a separate direct-Yahoo path and is not changed or protected by the `market_cache.py` guard in this patch.
- This patch does not establish primary-source evidence for the 2026-12-02 LSUG no-trade session.
- This patch alone does not make the main Trading Radar run `FINAL`.
