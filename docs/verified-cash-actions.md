# Verified dividends and terminal cash

**Scope:** One stable equity line, raw closing prices in TL, and caller-verified cash terms.
No KAP notices are downloaded or interpreted by this API. A source reference is recorded
as supplied; it does not certify the input. Keep verified records with a primary KAP or
Borsa İstanbul notice ID/link, the security/share class, and a check of the applicable dates and units.

## Cash on the effective day, including a same-day capital increase

Use a complete set of `DividendEvent(date, cash_per_prior_share, source)` records for
the prices being adjusted. `date` is the **ex-date**, not the board, announcement,
or payment date; use an ISO date string or a timezone-naive calendar date/Timestamp.
`cash_per_prior_share` is the verified **gross TL attributable to one share held at
the previous close**, not the company total and not an amount per newly issued share.
Do not substitute an amount for a different class or one whose entitlement basis is unclear.
Split installments with distinct ex-dates into separate records. Resolve competing or duplicate
notices before passing one record per effective date.

A verified capital increase for the same date can be supplied through the existing
`CapitalEvent` mapping. If one pre-event share becomes `R = capital_after / capital_before`
shares and the investor pays the verified subscription price `K` on each additional share
(`K = 0` for a bonus issue), one-period total return is

```text
(P_ex * R - (R - 1) * K + cash_per_prior_share) / P_previous - 1
```

The cash is included **once**, in the same row as the capital event. For a standalone
dividend, use the same formula with `R = 1`. Raw close stays raw, and market cap is
still `P_ex * shares_after`, not the investor's cash-adjusted value.

```python
from bistpanel import actions

daily, event_log = actions.adjust_firm(
    prices,
    items,
    events={(2019, 1): actions.CapitalEvent("2019-02-11", "bonus")},
    dividends=[actions.DividendEvent("2019-02-11", 2.0, "fixture:D1")],
)
```

For a synthetic 100 TL close, one free additional share, a 49 TL ex-close, and a
2 TL dividend per original share, two shares plus cash are worth 100 TL: the return
is **0%**, not −2%. The rights test independently exercises 50% new shares for 6 TL each,
a 20 TL previous close, a 14.40 TL ex-close and a 2 TL dividend. Ending net value is 20.60 TL: **+3%**.

Passing a verified schedule, including `[]` only if you independently verified
there are no applicable ordinary cash dividends, **disables cash-flow-based
estimates for this call**, even if `unverified_dividends="infer"` was requested.
A cash-flow statement can recognize payment in a different quarter from the ex-date;
combining both sources could count the same cash twice.

**No verified dates.** The default `unverified_dividends="raise"` refuses to compute
this firm's return series when the supplied statements indicate a positive payment
and the verified schedule is absent. A positive YTD rise is evidence of cash, not
the ex-date. After missing prior-quarter data, a positive YTD amount can flag cash
somewhere through the report period; unchanged or decreasing cumulative cash is
not evidence of an additional payment. The error names a report-period end,
not an ex-date. Blank or absent amounts are not evidence that no dividends occurred.

With no terminal cash, explicitly pass `unverified_dividends="infer"` to request
the historical estimate. It warns and tags estimated events **inferred; ex-date
unverified**. A price drop can be unrelated and fall in a different month than
the actual dividend. Do not treat any estimated result as independently verified.

The verified schedule rejects missing or first-row ex-dates, nonpositive or nonfinite
cash, absent source references, and duplicate effective dates. An inferred capital
adjustment is never silently stacked with confirmed cash; supply verified capital terms.
Conflicting closes are rejected before deduplication when explicitly verified inputs are
supplied; verified capital terms also reject conflicting same-quarter capital versions.
Identical repeated values may be deduplicated. Determine which filing was available at
your research cutoff before calling the function.

The implementation covers **one verified capital increase plus cash** on a date, not
multiple capital events, mixed bonus/rights ratios, capital reductions with payouts,
rights sale, non-exercise, placement, or securities received in a merger. In particular,
this assumes the fully subscribed rights scenario; it is not a general exchange-price
replication. Borsa İstanbul's [theoretical/reference price procedure, §§4–7](https://www.borsaistanbul.com/files/theoretical-price-calculations-03-04-2026.pdf#page=6)
distinguishes the terms and cases.

## Final cash settlement after trading stops

Use `TerminalCashEvent(date, last_trade_date, cash_per_share, source)` only for a
**verified, single, full cash settlement** of the position, attributable to each share
held at the last raw close. `date` is the effective payment or cash-realization date,
strictly later than the asserted `last_trade_date`. The latter must equal the final
observed raw close in the supplied prices. Provide any ordinary dividends independently
through `dividends`. If the statements indicate positive cash, the ordinary
dividend schedule is required with terminal cash even when the caller requests
legacy inference, to avoid both concealing ordinary payouts and counting settlement
cash as a dividend. Supply `[]` only if you verified there are no applicable ordinary
payouts; the verified terminal payment is still a separate record.

```python
daily, event_log = actions.adjust_firm(
    prices,
    items,
    terminal_cash=actions.TerminalCashEvent(
        "2019-02-01", "2019-01-31", 2.0, "fixture:T1"
    ),
)
```

A final 2 TL settlement after a 10 TL last close yields **−80%** on the settlement
date. It is a separate event from the last observed trade; the new row has no
raw `close`, `ratio`, `shares`, or `mcap`. Its return may enter the month covering
the settlement subject to the selected monthly coverage policy. `event` starts
with `terminal cash confirmed`; its event-log factor is `cash / last_close` and
raw ratio is missing. Supply zero **only** when the extinguished position is
known to pay no cash and has no remaining value; this records −100%, with log
return −∞. An unknown amount is not zero.

A price gap, a ticker disappearing, a suspension, or a price history that ends
are **not** proof of delisting or of its financial terms; none creates an event.
This API does not cover a same-day terminal payment, future installment risk,
in-kind or mixed consideration, later off-exchange quotes, or synthetic recovery
imputations. The [CRSP stock data guide](https://www.crsp.org/wp-content/uploads/2023/08/CRSP10-User-Guide.pdf#page=5)
uses the last trading price and independently sourced end value in its broader
delisting return definition; the contract here is only the caller-confirmed
cash-only case and is not a CRSP or BIST delisting-return database.
