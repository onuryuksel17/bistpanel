# Monthly return coverage

This describes the calendar-gap guard in `actions.monthly` (0.4.0 and later).
Pass the ordered daily history of one share class from `actions.adjust_firm`, using
a verified identity where the ticker changed. Do not use a continuous-looking
ticker as evidence of continuous share ownership.

## An observed price is not necessarily an observed monthly return

- A full month needs the last observed close in the **immediately preceding
  calendar month** and all usable links through this month's last observation.
  The first observed month and the first month back after an entirely missing
  month therefore have missing `ret` and `logret_sq_sum`, even if some valid
  return links occurred later within them.
- A missing or invalid observed link, for example a return withheld for an
  unresolved corporate action, makes the month's aggregates missing. This is a
  deliberate behavior change: earlier versions could summarize the valid part
  of an incomplete month. `n_days` counts usable links, not price rows, and is
  not an indicator that a full month is available. A fully measured flat month
  still has a numeric zero.
- No quote or verified settlement in a month means no output row. Do not pad the
  input with forward-filled or missing close rows; reindex the **output** to a
  complete calendar if needed, leaving missing returns missing. A multi-day
  suspension **within** a month is not itself a reason to discard an observed
  return between two real closes. The guard does not verify the exchange
  calendar or infer whether missing prices reflect a suspension or a data gap.
- Consider January close 40, no quotes from February through May, June reopen
  at 42 and later June close 46.20. June total is missing, not the 15.5% observed
  across both links and not the 10% observed within June alone. If the next
  observed close is in July, June's 46.20 can anchor July.
- An independently supplied, verified terminal cash payment is an observed
  settlement, not a quote. It can be the last observation in a month with no
  trade; the close, shares and market-cap fields remain missing on that row.
  If the payment spans a multi-month absence, keep its verified holding-period
  return in the daily event output, not as a monthly return. A verified zero
  settlement with a complete month can report a −100% return; it has no finite
  squared log return.

The input and output column names and the `actions.monthly(daily)` call are
unchanged. End-of-month fields now describe the same last observation rather
than separately borrowing an earlier nonmissing field. End-of-month adjusted
prices are not interchangeable with monthly returns: computing a ratio of
adjacent rows can reintroduce the very gap this guard detects.

## What the as-of date does and does not do

`actions.monthly(daily, as_of="2024-06-30")` uses only observations on or before
the specified timezone-naive exchange date. For a cutoff before the last
**weekday** of its month, month-to-date observations remain available but
`ret` and `logret_sq_sum` stay missing for that calendar month. A cutoff on the
last weekday or on a later weekend day keeps the month. Exchange holidays are
not known here, so a last session followed by a weekday holiday still withholds it. With no cutoff, the caller is
responsible for supplying a finished observation window if a complete final
calendar month is needed.

This is an aggregation guard, not a validation of the data that produced
`daily`. It cannot undo later corrections, payout announcements or inferred
corporate actions already used to calculate earlier daily returns. For a
historical simulation, construct daily returns and reference data from a
version that was available at the intended cutoff.
