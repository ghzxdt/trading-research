# Conversation notes — November 29, 2026

These are summary notes, not a verbatim transcript.

## Request and decisions

The user asked to finish improvements based on the earlier review and explicitly included an intraday dashboard of interesting trade observations given recent statistics. Work stayed in the authoritative research and companion backtester repositories under `C:/Claude/`; neither repository was relocated.

Implemented a SPY/QQQ/IWM attention watchlist, expiry and duplicate checks for daily plans, frozen registered-call scoring, evidence identity checks and an equal-account-volatility comparison. Preserved legacy scoring and the registered Lead definition. No order integration, new trading strategy, invented account limits, or retrospective paper decisions were introduced.

## Outputs and operation

- [Usage guide](USING_INTRADAY_AND_REVIEW.md)
- [Intraday dashboard](http://localhost:8766/today.html)
- [Review dashboard](http://localhost:8766/review.html)
- Companion implementation notes: `C:/Claude/trading-backtester/docs/INTEGRITY_UPDATE_2026-11-29.md`.

## Validation

- Research full suite: 346 tests passed, with two expected skips. The final added trade-list integrity test then passed with the complete eight-test decision-integrity module.
- Backtester full suite: 57 tests passed. After adding the CSV identity to the export, all ten provenance tests passed again.
- Complete offline research build passed its temporal, arithmetic and label checks and published the validated bundle.
- The local dashboard was restarted. Browser checks confirmed the three-row watchlist, QQQ chart drill-down, Review's six equal-volatility rows, and valid inline JavaScript. The watchlist API returned HTTP 200.
- Actual current coverage is 18 of 20 required same-time history windows. The closed-market view correctly withholds live candidates and unusualness statistics. Warm local API reads took about 19 seconds for the watchlist and 11 seconds for a detailed ticker snapshot on this machine; cold verification takes longer.
- Trade simulation and filter exports were regenerated from committed backtester code `d3196f1`; compatible evidence is visible in Research. Registered Lead verdicts did not change.
- Original holdout ledger bytes and research decision journals were checked unchanged. The normal backtester runners appended two legitimate trial records, taking the trial journal from 18 to 20 rows.

## Remaining evidence and user choices

This update does not establish a profitable intraday edge. The collector still needs enough complete live observations and liquidity history. Maximum loss limits and whether tactical positions supplement a held position remain user decisions. Historical indicator-study holdouts remain marked for boundary review; corrected new studies need their own registration.
