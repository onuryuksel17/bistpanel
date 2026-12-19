# Unverified capital changes: missing, not zero

In bistpanel 0.4, `actions.adjust_firm(prices, items)` does **not** guess an increase's kind, ex-date or subscription price by default. Compare:

- Same quotes in both cases: prior close 2 TL, next close 1.80 TL; paid-in capital rises from 100 to 125.
- A **verified** rights issue at 1 TL per new share gives `(1.80 * 1.25 - 0.25 * 1)/2 - 1 = 0` under full subscription.
- A **verified** bonus issue gives `1.80 * 1.25/2 - 1 = 0.125`.
- Neither result follows from those quotes and balances alone. The default makes the affected return missing and logs why.

Supply the verified terms for the same company, including the ex-date and subscription price when applicable:

```python
from bistpanel.actions import CapitalEvent, adjust_firm

# Synthetic example. Do not use prices alone to infer this date, kind or price.
verified = {(2019, 1): CapitalEvent("2019-02-12", "rights", 1.0)}
daily, events = adjust_firm(prices, items, events=verified)
```

## Reductions

A detected unverified reduction of **at least 1%** is also unresolved by default. Suppose paid-in capital falls from 100 to 80 while both observed closes are 10 TL. The old ratio formula produces −20%. A verified cancellation of treasury stock could instead leave an outside owner's share count, quote and return unchanged. Other reductions may involve differing payouts or share entitlements. The ledger and quotes do not distinguish those cases, so missing is not a guess of 0% either.

The verified `events` interface handles increases, not reductions. Do not send a reduction as a bonus. Retain the diagnostic and check independent terms; no exact reduction adjustment is inferred by default.

## Missing windows and output

For a detected, positive, unverified paid-in-capital increase, the candidate interval starts **after** the date one quarter before the previous report's quarter end and runs **through** the current quarter end plus 75 days. A rights ex-date can precede the quarter end before registration, because the subscription period and the trade-registry entry move the capital into the next balance sheet; the kind of an unverified increase is unknown, so every increase gets the wider window. Verified rights dates are accepted within the same bounds; verified bonus dates must fall after the previous report's quarter end. The wider window also masks returns, including verified dividends and capital events, that fall inside it: expect more missing months for firms with frequent unverified increases. For a material unverified reduction, the interval starts after the prior quarter end. These are screening boundaries inherited from the event search, not declared ex-dates. In default mode even detected positive increases smaller than the old inference threshold are flagged. Reporting errors, incomplete capital records, off-window events, share-class mapping and actual release timestamps still require separate validation. A later filing can revise history; this is not a point-in-time filing API.

- The engine sets `ret` and `logret` missing on observed rows in the interval. The first return after a trading gap is also missing when the underlying quote-to-quote interval could span part or all of this window. Other independently usable daily returns remain usable.
- `event` includes **unverified capital increase** or **unverified capital reduction**; it does not overwrite other event evidence. The log has one warning entry for each unresolved balance change, with the report quarter end, candidate bounds and affected-row count. An unresolved event can overlap a separately verified payout; knowing one component does not identify the total.
- Raw close and raw quote ratio stay visible as raw prices. Exact intra-window shares and market cap are missing. The cumulative adjusted close does not bridge the unknown component, so it remains missing from the first affected row onward; raw prices and otherwise usable daily returns still exist.
- A monthly total or realized squared log-return sum cannot be obtained from a subset when an unknown corporate return affects that month. Do not fill such returns with zero, compound only the remaining days as if complete, or strip the uncertainty markers before aggregation.

To reproduce earlier **unverified** estimates, opt in to `unverified_increases="infer"`. The reduction policy follows that mode unless explicitly set via `unverified_reductions="missing"` or `unverified_reductions="infer"`. The old heuristic, including its small-rights limitation, warns on use. Inferred changes are tagged in the event output. The return layout and log tuple shape are unchanged. A downstream job may have fewer finite returns by default; report coverage instead of silently substituting the old heuristic. This policy does not identify corporate action terms that are absent from the input, infer delisting payouts, or change the legacy dividend heuristic.
