# Using the Intraday watchlist and Review

Updated November 29, 2026. These changes help identify observations worth investigating and keep the resulting decisions measurable. They do not establish a profitable strategy or place orders.

## During the trading day

1. Open **Research**, then **Intraday**, or visit <http://localhost:8766/today.html>.
2. Start with **Intraday attention watchlist**. It shows SPY, QQQ and IWM together. Leveraged and inverse ETFs remain available below as ways to express the same underlying view; they do not count as extra independent opportunities.
3. Inspect a row marked **Review observation**. Reasons can include an unusually large move from the open, unusually high volume, a move beyond the previous complete session's range, or the existing opening-range/VWAP research condition.
4. Click the ticker in the row to load its chart, candidate plan, news, evidence and data-quality checks. A standout observation is a reason to investigate, not an entry instruction.
5. Use **Record observation** to preserve the research observation or abstention. This button does not simulate an executed trade. Use the Daily thesis call form for an explicit directional paper decision.

The watchlist refreshes every 60 seconds while the browser tab is visible. **Refresh watchlist** requests an update immediately. Refreshing reads stored observations; it does not request new market data. The existing live-minute collector must be running to supply new bars. **Collect intraday** remains the manual collection control. Click a row again or reload the selected ticker's observations to update its detailed chart. Reading the verified history can take several seconds, especially after restarting the app; the saved snapshot stays visible while it loads.

Watchlist columns:

| Column | Meaning |
| --- | --- |
| State | Whether the observation is live, indicative, stale, unavailable, or from a closed market. |
| Price / bar time | Last completed regular-session bar and its timestamp. Free bar prices are indicative. |
| From open / gap | Change from this session's first regular open; opening gap from the previous complete session's close, when available. |
| Vs VWAP | Distance from the observed session's volume-weighted average. |
| Relative volume | Cumulative volume divided by the median of the previous 20 complete comparison windows at the same time of day. |
| Key levels | Previous complete session high/low/close; observed pre-market high/low (4:00-9:30 AM ET, coverage unverified, one-minute bad prints excluded); gap; session VWAP; the 15-minute opening range once complete ("forming" before 9:45 AM ET); session volume, with relative volume when 20 same-time sessions exist. Reference prices only, not entries. The same values are in the watchlist API under `levels`. |
| Same-time history | Number of usable comparison windows, out of the required 20. The move percentile describes absolute move size, not the probability of a future gain. |
| Why inspect | The conditions present and any data limitations. |

Move and volume unusualness are withheld below 20 comparison windows. Missing minutes disqualify a comparison window. Future receipts are excluded. Only fresh current-session observations with live provenance can receive **Review observation**; historical archive downloads are not relabelled as live evidence. The market-closed view remains useful context, but creates no current candidate. Leave the computer on or asleep, signed in, for the existing collection tasks; shutdown prevents collection.

## After the close and before the next open

Open **Review** at <http://localhost:8766/review.html>. A daily next-open plan expires at 9:30 AM Eastern on its scheduled entry session. The backend rejects expired plans, and an already-open browser page disables its expired form. A later entry requires a new discretionary view.

When an eligible plan appears, the Thesis form offers two scoring choices:

- **Registered rule model:** freezes the ETF, signal date, next-open entry, exact exit rule, maximum holding period, evidence identity and 2 bp cost assumption. A five-day-average exit is recomputed each day and scored when it triggers, rather than held automatically for ten sessions. Multiple overlapping signals on the same ETF are one position; duplicate recordings are rejected.
- **My discretionary view:** lets you change the ETF, direction, horizon or fixed invalidation level. It is labelled as an override or own view, not a take of the unchanged plan. These calls retain the existing before-cost scoring convention and are reported separately from registered model returns.

Add a short reason and what would change your judgment. A free-text invalidation is a note, not an automatic stop; a discretionary fixed exit price uses the documented next-open-after-close-break rule. Old calls remain under their original scoring conventions and are not rewritten.

Registered results are **model prices**, not brokerage fills. In particular, a rule decided using the final close and priced at that close still requires a validated auction/order policy before treating it as executable performance. No position size has been approved by these changes.

## Weekly evidence review

Use Review's **Weekly review** view, especially **What to expect over a year**, **Edge health** and **Your record**.

- The new **At equal total account volatility** table compares the strategy's full daily account returns, including cash days, with an ETF allocation scaled to the same historical volatility. It shows both CAGRs, both volatilities and the ETF fraction. The fraction is fitted retrospectively; cash earns zero and financing/rebalancing costs are not modelled. It is not a recommended allocation.
- Existing Lead labels retain their registered definition. Their older exposure-scaled benchmark is explicitly labelled separately. Neither label constitutes independent validation.
- Evidence cards must match the simulation's run, code, data, rule versions and development window. Incompatible filter results are withheld with a reason. Run the trade simulation and filter tests using the same committed code and input snapshot, then refresh Research to restore compatible views.
- Saved holdout statistics cannot be reused under changed costs, windows, seeds, draws or methods. Historical indicator-study holdouts are marked for boundary review and new looks are blocked until a corrected method is separately registered. Existing journals are preserved.
- Compare like-for-like records; registered model net returns, discretionary gross returns and legacy calls are kept in separate groups. There is still too little prospective evidence to conclude the app improves profitability.

## Files and operation

The existing launchers and local server remain the entry points. API code changes require restarting the dashboard through its existing controller; this is done during installation of this update. An offline rebuild publishes the updated pages without collecting data or adding paper decisions.

The unchanged account decisions remain yours: maximum loss per trade and per day, and whether tactical ETF positions supplement a held position or stand alone. Enter limits only after choosing that policy. Unset limits stay unset; this update does not invent them.

For implementation scope and validation, see the November 29 entry in [LOG.md](../LOG.md). The comprehensive audit remains at `C:/ChatGPT/General/Trading-Ecosystem-Review/2026-11-29/`.
