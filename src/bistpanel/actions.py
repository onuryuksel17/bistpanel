"""Total-return series from raw bulletin prices plus KAP paid-in capital and dividends.

Bulletin prices are raw. For delisted companies there is usually no adjusted price series anywhere,
so event terms matter. Unverified increases and material reductions produce missing results by default.
The old price heuristic is available by explicit opt-in only:

* **Capital changes.** Let ``R = paid_in_capital_q / paid_in_capital_(q-1)``. If ``|R - 1| > 1%``,
  the event day is searched for between the previous quarter end and 75 days after the current
  one: the largest daily price drop when ``R > 1``, the largest rise when ``R < 1``.

  * If ``g * R`` is close to 1 (between 0.8 and 1.25), the event is a bonus issue or split:
    adjusted return = ``g * R - 1``.
  * Otherwise, when ``R > 1``, it is treated as a rights issue at the 1 TL nominal price:
    adjusted return = ``(P_t * R - (R - 1)) / P_(t-1) - 1``.
  * Several large drops whose product explains ``R`` are treated as a multi-step bonus issue.

* **Dividends (legacy opt-in only).** The quarterly cash amount comes from the cash-flow statement ("dividends paid",
  YTD differences). The per-share yield on the previous close is added to the return of the day
  with the lowest raw price ratio in that quarter that is not already a capital event. Yields
  above 50% are dropped as suspicious.

* **Shares outstanding** equal paid-in capital, with a nominal value of 1 TL per share, changing
  on the event day. Market cap = raw close × shares.

The method was validated on surviving companies (ASELS, THYAO, BIMAS, DOAS, TUPRS) against
vendor-adjusted series: the median monthly return difference is 0 and the market-cap ratio is 1.000.
Every inferred event is logged, so check the log for your firms. Callers can also supply
a verified dividend schedule and a separately verified terminal cash settlement; a price
gap alone never creates a terminal return. A detected cash payment without verified dividend
ex-dates raises by default, rather than being assigned to an estimated date.
"""
from __future__ import annotations

import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date as calendar_date
from numbers import Real
from typing import Literal

import numpy as np
import pandas as pd

from .panel import quarter_end

_UNVERIFIED_INCREASE = "unverified capital increase"
_UNVERIFIED_REDUCTION = "unverified capital reduction"
_DISPUTED_CAPITAL = "conflicting paid-in capital"


@dataclass(frozen=True)
class CapitalEvent:
    """One verified ex-date and subscription price per new share in TL."""

    date: str | pd.Timestamp
    kind: Literal["rights", "bonus"]
    price: float = 0.0


def _confirmed_events(px, it, events):
    confirmed = {}
    reserved = set()
    for period, event in events.items():
        match = it.index[(it.year == period[0]) & (it.quarter == period[1])]
        if len(match) != 1 or match[0] == 0:
            raise ValueError(f"expected current and prior capital for {period}")
        j = match[0]
        previous, current = it.paid_in_capital.iloc[j - 1:j + 1]
        if not (np.isfinite(previous) and np.isfinite(current) and 0 < previous < current):
            raise ValueError(f"expected a capital increase for {period}")
        if event.kind not in ("rights", "bonus") or not np.isfinite(event.price):
            raise ValueError(f"invalid capital event for {period}")
        if (event.kind == "rights" and event.price <= 0) or (event.kind == "bonus" and event.price != 0):
            raise ValueError("rights require a positive subscription price and bonus shares require zero")
        day = pd.Timestamp(event.date)
        index = px.index[px.date == day]
        if len(index) != 1 or index[0] == 0 or index[0] in reserved:
            raise ValueError(f"expected a unique trading day with a prior close for {period}")
        # A rights ex-date can precede the quarter end before registration: the
        # subscription period and trade-registry entry can move the capital into
        # the next balance sheet. Bonus shares follow registration, so only rights
        # get one extra quarter before the previous report's quarter end.
        earliest = it.qe.iloc[j - 1]
        if event.kind == "rights":
            earliest -= pd.offsets.QuarterEnd(1)
        if not earliest < day <= it.qe.iloc[j] + pd.Timedelta(days=75):
            raise ValueError(f"event outside the capital change window for {period}")
        confirmed[j] = (index[0], event)
        reserved.add(index[0])
    days = [confirmed[j][0] for j in sorted(confirmed)]
    if days != sorted(days):
        raise ValueError("verified capital events must follow the order of their reporting quarters")
    return confirmed, reserved


@dataclass(frozen=True)
class DividendEvent:
    """Verified ex-date, gross TL per pre-event share, and a public evidence reference."""

    date: str | calendar_date | pd.Timestamp
    cash_per_prior_share: float
    source: str


@dataclass(frozen=True)
class TerminalCashEvent:
    """Verified single final cash settlement in TL per share held at the last close."""

    date: str | calendar_date | pd.Timestamp
    last_trade_date: str | calendar_date | pd.Timestamp
    cash_per_share: float
    source: str


def _cash_day(value: str | calendar_date | pd.Timestamp, field: str) -> pd.Timestamp:
    if isinstance(value, str):
        try:
            parsed = calendar_date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{field} must use YYYY-MM-DD") from exc
        if value != parsed.isoformat():
            raise ValueError(f"{field} must use YYYY-MM-DD")
        value = parsed
    if not isinstance(value, calendar_date):
        raise ValueError(f"{field} must be a calendar date")
    day = pd.Timestamp(value)
    if pd.isna(day) or day.tz is not None or day != day.normalize():
        raise ValueError(f"{field} must be a timezone-naive calendar date")
    return day


def _cash_amount(value: float, field: str, *, allow_zero: bool = False) -> float:
    minimum = "nonnegative" if allow_zero else "positive"
    message = f"{field} must be a finite {minimum} numeric amount in TL"
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(message)
    try:
        amount = float(value)
    except OverflowError as exc:
        raise ValueError(message) from exc
    if not np.isfinite(amount) or (amount < 0 if allow_zero else amount <= 0):
        raise ValueError(message)
    return amount


def _cash_source(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
        raise ValueError("cash event source must be a nonempty single-line reference")
    return value.strip()


def _reject_conflicting_values(table: pd.DataFrame, keys: list[str], field: str) -> None:
    duplicates = table[table.duplicated(keys, keep=False)]
    if duplicates.groupby(keys, dropna=False)[field].nunique(dropna=False).gt(1).any():
        raise ValueError(f"conflicting {field} for the same {'/'.join(keys)}; resolve the source rows first")


def _one_capital_per_quarter(items: pd.DataFrame) -> tuple[pd.DataFrame, list[list]]:
    """One row per quarter and every capital stated for it; a disputed quarter has none of its own."""
    keys = ["year", "quarter"]
    stated = [sorted(g.paid_in_capital.unique()) for _, g in items.groupby(keys)]
    one = items.drop_duplicates(keys, keep="last").reset_index(drop=True)
    disputed = np.array([len(amounts) > 1 for amounts in stated], dtype=bool)
    if disputed.any():
        one["paid_in_capital"] = one.paid_in_capital.astype(float).mask(disputed)
        if "ytd_dividends_paid" in one:
            one["ytd_dividends_paid"] = one.ytd_dividends_paid.mask(disputed)
    return one, stated


def _require_finite_close(px: pd.DataFrame, i: int) -> None:
    if not np.isfinite(px.at[i, "close"]):
        raise ValueError(f"cash event requires a finite positive raw close on {px.at[i, 'date']}")


def _confirmed_dividends(
    px: pd.DataFrame, dividends: Sequence[DividendEvent] | None,
) -> dict[int, tuple[float, str]]:
    confirmed = {}
    if dividends is None:
        return confirmed
    if not isinstance(dividends, Sequence) or isinstance(dividends, (str, bytes)):
        raise ValueError("dividends must be a sequence of DividendEvent records")
    for event in dividends:
        if not isinstance(event, DividendEvent):
            raise ValueError("dividends must be a sequence of DividendEvent records")
        day = _cash_day(event.date, "dividend ex-date")
        amount = _cash_amount(event.cash_per_prior_share, "dividend cash per prior share")
        source = _cash_source(event.source)
        index = px.index[px.date == day]
        if len(index) != 1 or index[0] == 0:
            raise ValueError(f"dividend ex-date {day.date()} needs a raw close and a prior close")
        i = index[0]
        if i in confirmed:
            raise ValueError(f"duplicate verified dividend date {day.date()}")
        _require_finite_close(px, i - 1)
        _require_finite_close(px, i)
        confirmed[i] = (amount, source)
    return confirmed


def _confirmed_terminal_cash(
    px: pd.DataFrame, event: TerminalCashEvent | None,
) -> tuple[pd.Timestamp, float, str] | None:
    if event is None:
        return None
    if not isinstance(event, TerminalCashEvent):
        raise ValueError("terminal_cash must be a TerminalCashEvent")
    day = _cash_day(event.date, "terminal cash date")
    anchor = _cash_day(event.last_trade_date, "terminal last trade date")
    amount = _cash_amount(event.cash_per_share, "terminal cash per share", allow_zero=True)
    source = _cash_source(event.source)
    if day <= anchor:
        raise ValueError("terminal cash date must be after the last trade date")
    if px.empty or px.date.iloc[-1] != anchor:
        raise ValueError("terminal last trade date must match the final observed raw close")
    _require_finite_close(px, len(px) - 1)
    gross = amount / float(px.close.iloc[-1])
    if not np.isfinite(gross):
        raise ValueError("terminal cash return is not finite")
    description = f"terminal cash confirmed TL/last share={amount!r} last_trade={anchor.date()} [{source}]"
    return day, gross, description


def _dividend_description(amount: float, source: str) -> str:
    return f"dividend confirmed TL/prior share={amount!r} [{source}]"


def _apply_verified_dividends(px, confirmed, dividends, label, log):
    stacked = {i for i, _ in confirmed.values()}
    for i, (amount, source) in sorted(dividends.items()):
        if i in stacked:
            continue  # The verified capital adjustment already includes this exact cash flow.
        day = px.at[i, "date"].date()
        if px.at[i, "event"]:
            raise ValueError(f"verified dividend on {day} overlaps an inferred capital action; supply its verified CapitalEvent")
        previous = float(px.at[i - 1, "close"])
        total_return = (float(px.at[i, "close"]) + amount) / previous - 1
        if not np.isfinite(total_return):
            raise ValueError("verified dividend return is not finite")
        px.at[i, "ret"] = total_return
        px.at[i, "event"] = _dividend_description(amount, source)
        log.append((label, str(day), round(amount / previous, 4), round(px.at[i, "ratio"], 4), px.at[i, "event"]))



def _latest_detected_dividend_payment(items: pd.DataFrame) -> pd.Timestamp | None:
    """Find a report-period signal of positive cash, not a dividend ex-date."""
    if items.empty or "ytd_dividends_paid" not in items:
        return None
    cash = pd.to_numeric(items.ytd_dividends_paid, errors="coerce")
    positive = cash.gt(0)
    if not positive.any():
        return None
    if (positive & ~np.isfinite(cash)).any():
        raise ValueError("positive reported dividend cash must be finite")
    if not {"year", "quarter"}.issubset(items.columns):
        raise ValueError("positive reported dividend cash requires a valid year and quarter")
    periods = items[["year", "quarter"]].apply(pd.to_numeric, errors="coerce")
    valid_period = periods.year.between(1, 9999) & periods.year.mod(1).eq(0) & periods.quarter.isin(range(1, 5))
    if (positive & ~valid_period.fillna(False)).any():
        raise ValueError("positive reported dividend cash requires a valid year and quarter")
    periods["cash"] = cash
    periods = periods[valid_period & np.isfinite(periods.cash)]
    # Disagreeing filing vintages can indicate uncertainty; use them as a
    # detection signal, never as a choice of amount or effective date.
    bounds = periods.groupby(["year", "quarter"], observed=True).cash.agg(["min", "max"]).reset_index()
    consecutive = bounds.year.eq(bounds.year.shift()) & bounds.quarter.eq(bounds.quarter.shift() + 1)
    # Positive YTD after a missing prior period signals a payment somewhere
    # through the current period, not necessarily in that period.
    prior_low = bounds["min"].shift().where(consecutive, 0).clip(lower=0)
    paid = bounds[bounds["max"].gt(prior_low)]
    if paid.empty:
        return None
    return quarter_end(paid.year.iloc[-1], paid.quarter.iloc[-1])


def adjust_firm(
    prices: pd.DataFrame, items: pd.DataFrame, label: str = "", *,
    unverified_increases: Literal["missing", "infer"] = "missing",
    unverified_reductions: Literal["missing", "infer"] | None = None,
    events: Mapping[tuple[int, int], CapitalEvent] | None = None,
    dividends: Sequence[DividendEvent] | None = None,
    terminal_cash: TerminalCashEvent | None = None,
    unverified_dividends: Literal["raise", "infer"] = "raise",
) -> tuple[pd.DataFrame, list[tuple]]:
    """Adjusted daily returns for one company.

    ``prices``: columns ``date``, ``close`` (raw, one company, any order).
    ``items``: columns ``year``, ``quarter``, ``paid_in_capital``, ``ytd_dividends_paid`` for the same company.
    ``events``: verified single increases keyed by (year, quarter) of the capital change.
    The ex-date must fall after the previous report's quarter end (one quarter earlier
    for rights, whose ex-date can precede registration) and no later than 75 days after
    the current quarter end. Events must follow the order of their reporting quarters.
    ``unverified_increases="missing"`` (default): an increase without verified
    terms invalidates returns within its candidate window (the same bounds as
    verified rights ex-dates) and across any
    price gap that spans the window. Affected months and the cumulative
    adjusted close are not calculated across the unknown return.
    ``unverified_reductions`` follows that mode when unset; it can override
    it for reductions of at least 1%. Verified reductions are not accepted
    by the current ``events`` API. Use ``"infer"`` for the old heuristic,
    not a verified return.
    Rows that state different ``paid_in_capital`` for the same quarter (a correction, or a
    consolidated and a solo filing) leave returns missing around that quarter in either mode,
    whatever the row order; pass one filing per quarter to avoid this.

    Returns ``(daily, events)``. ``daily`` has: ``date, close, ratio, ret, event, shares, mcap, logret,
    adj_close``. ``events`` is a list of ``(label, date, factor, raw_ratio, description)``.

    ``dividends``: complete verified ex-date schedule for these prices. Supply an empty
    sequence only if you independently verified no applicable ordinary cash payouts.
    A supplied schedule takes precedence over ``unverified_dividends``.
    If the inputs show positive dividend payments but there is no schedule, the
    default ``unverified_dividends="raise"`` requires verified dates. Explicitly use
    ``"infer"`` for the unverified legacy estimate, unless terminal cash was supplied.
    Same-day verified capital and cash are expressed per pre-event share, then combined once.
    ``terminal_cash``: optional verified all-cash final settlement dated after the last close.
    It adds one cash-only row (no raw close, ratio, shares, or market cap). If
    there is positive reported dividend cash, a verified ordinary schedule is
    required even when inference is requested; a statement can include settlement cash.
    """
    if unverified_increases not in ("missing", "infer"):
        raise ValueError("unverified_increases must be 'missing' or 'infer'")
    reduction_policy = unverified_increases if unverified_reductions is None else unverified_reductions
    if reduction_policy not in ("missing", "infer"):
        raise ValueError("unverified_reductions must be 'missing' or 'infer'")
    if unverified_dividends not in ("raise", "infer"):
        raise ValueError("unverified_dividends must be 'raise' or 'infer'")
    if dividends is None:
        paid_period = _latest_detected_dividend_payment(items)
        if paid_period is not None:
            context = f"The statements report positive dividend cash by {paid_period.date()} but do not identify the ex-dates."
            schedule = (
                " Pass the verified dividends=[DividendEvent(...), ...] schedule; use dividends=[] only if you independently"
                " verified there were no applicable ordinary cash dividends."
            )
            if terminal_cash is not None:
                raise ValueError(context + schedule + " Inference is not available with terminal_cash.")
            if unverified_dividends == "raise":
                raise ValueError(context + schedule + " Or opt in to the unverified legacy estimate with unverified_dividends='infer'.")
            warnings.warn(
                f"Estimating dividends from reported cash by {paid_period.date()}; dividend ex-dates are unverified.",
                stacklevel=2,
            )
    quotes = prices[["date", "close"]]
    if events or dividends is not None or terminal_cash is not None:
        _reject_conflicting_values(quotes, ["date"], "close")
    px = quotes.sort_values("date").drop_duplicates("date")
    px = px[px.close > 0].reset_index(drop=True)
    px["ratio"] = px.close / px.close.shift(1)
    px["ret"] = px.ratio - 1
    px["event"] = ""
    it = items.dropna(subset=["paid_in_capital"]).sort_values(["year", "quarter"])
    if events:
        _reject_conflicting_values(it, ["year", "quarter"], "paid_in_capital")
    it, stated_capital = _one_capital_per_quarter(it)
    it["qe"] = [quarter_end(y, q) for y, q in zip(it.year, it.quarter)]
    shares = np.full(len(px), np.nan)
    confirmed, used = _confirmed_events(px, it, events or {})
    dividend_days = _confirmed_dividends(px, dividends)
    ending = _confirmed_terminal_cash(px, terminal_cash)
    log: list[tuple] = []
    unresolved_increases = pd.Series(False, index=px.index)
    unresolved_reductions = unresolved_increases.copy()
    unresolved_disputes = unresolved_increases.copy()
    unknown_shares = unresolved_increases.copy()
    previous_quote = px.date.shift()
    warned_about_inference: set[str] = set()
    if len(it) and len(px):
        change_days: list[tuple] = []

        def dispute(j: int, lo: pd.Timestamp) -> None:
            # Any of the stated amounts may be the true one, so an increase and a reduction both may be.
            nonlocal unresolved_disputes, unknown_shares
            start, hi = lo - pd.offsets.QuarterEnd(1), it.qe.iloc[j] + pd.Timedelta(days=75)
            touched = px.date.gt(start) & (px.date.le(hi) | previous_quote.lt(hi))
            unresolved_disputes |= touched
            unknown_shares |= px.date.gt(start) & px.date.le(hi)
            note = (f"{_DISPUTED_CAPITAL}: candidate dates ({start.date()}, {hi.date()}]; "
                    f"{int(touched.sum())} observed price row(s) affected; pass one filing per quarter")
            log.append((label, str(it.qe.iloc[j].date()), np.nan, np.nan, note))

        if len(stated_capital[0]) > 1:
            dispute(0, it.qe.iloc[0] - pd.offsets.QuarterEnd(1))
        for j in range(1, len(it)):
            R = it.paid_in_capital.iloc[j] / it.paid_in_capital.iloc[j - 1]
            if j in confirmed:
                i, event = confirmed[j]
                adjusted = float(px.at[i, "close"]) * float(R) - (float(R) - 1) * event.price
                dividend = dividend_days.get(i)
                if dividend is not None:
                    adjusted += dividend[0]
                previous = px.at[i - 1, "close"]
                total_return = adjusted / float(previous) - 1
                if not np.isfinite(previous) or not np.isfinite(total_return) or adjusted <= 0:
                    raise ValueError("check the subscription price, capital ratio, and any same-day dividend")
                px.at[i, "ret"] = total_return
                px.at[i, "event"] = f"{event.kind} R={R:.3f} confirmed price={event.price:g}"
                if dividend is not None:
                    px.at[i, "event"] += f"; {_dividend_description(*dividend)}"
                change_days.append((px.at[i, "date"], it.paid_in_capital.iloc[j]))
                log.append((label, str(px.at[i, "date"].date()), round(R, 4), round(px.at[i, "ratio"], 4), px.at[i, "event"]))
                continue
            lo = it.qe.iloc[j - 1]
            hi = it.qe.iloc[j] + pd.Timedelta(days=75)
            if len(stated_capital[j - 1]) > 1 or len(stated_capital[j]) > 1:
                dispute(j, lo)
                change_days.append((it.qe.iloc[j], it.paid_in_capital.iloc[j]))
                continue
            if not np.isfinite(R):
                continue
            increase_unknown = R > 1 and unverified_increases == "missing"
            reduction_unknown = R <= 0.99 and reduction_policy == "missing"
            if increase_unknown or reduction_unknown:
                # An increase can be registered a quarter after its rights ex-date,
                # so its window starts one quarter earlier. Prices never select the day.
                start = lo - pd.offsets.QuarterEnd(1) if R > 1 else lo
                in_window = px.date.gt(start) & px.date.le(hi)
                touched = px.date.gt(start) & (px.date.le(hi) | previous_quote.lt(hi))
                if increase_unknown:
                    unresolved_increases |= touched
                    event_kind = _UNVERIFIED_INCREASE
                    resolution = "supply verified terms"
                else:
                    unresolved_reductions |= touched
                    event_kind = _UNVERIFIED_REDUCTION
                    resolution = "needs independent evidence; verified reductions are not supported"
                unknown_shares |= in_window
                change_days.append((it.qe.iloc[j], it.paid_in_capital.iloc[j]))
                note = (f"{event_kind}: candidate dates ({start.date()}, {hi.date()}]; "
                        f"{int(touched.sum())} observed price row(s) affected; {resolution}")
                log.append((label, str(it.qe.iloc[j].date()), round(R, 4), np.nan, note))
                continue
            if abs(R - 1) < 0.01:
                continue
            direction = "increases" if R > 1 else "reductions"
            if direction not in warned_about_inference:
                warnings.warn(
                    f"Unverified capital {direction} are inferred from prices; "
                    "the event kind, date and cash terms may be wrong.",
                    stacklevel=2,
                )
                warned_about_inference.add(direction)
            w = px[(px.date > lo) & (px.date <= hi) & px.ratio.notna()]
            w = w[~w.index.isin(used)]
            # registration can lag the balance-sheet date: also look one quarter back for large drops
            w2 = px[(px.date > lo - pd.offsets.QuarterEnd(1)) & (px.date <= hi) & px.ratio.notna()]
            w2 = w2[~w2.index.isin(used)]
            if R > 1.3:
                big = w2[w2.ratio < 0.78]
                if len(big) >= 1 and big.ratio.prod() * R >= 0.8:
                    if big.ratio.prod() * R <= 1.25:   # the drops explain the whole capital increase
                        fe = (R * big.ratio.prod()) ** (1 / len(big))
                        r_rest = 1.0
                    else:                               # drops = bonus part; the rest (rights issue) separately
                        fe = 1.0
                        r_rest = R * big.ratio.prod()
                    for i in big.index:
                        px.at[i, "ret"] = fe - 1
                        px.at[i, "event"] = f"bonus R={(fe / px.at[i, 'ratio']):.3f} inferred"
                        used.add(i)
                        log.append((label, str(px.at[i, "date"].date()), round(fe / px.at[i, "ratio"], 4),
                                    round(px.at[i, "ratio"], 4), px.at[i, "event"]))
                    change_days.append((big.date.iloc[0], it.paid_in_capital.iloc[j]))
                    if abs(r_rest - 1) < 0.05:
                        continue
                    R = r_rest
                    w = w[~w.index.isin(used)]
            if w.empty:
                change_days.append((it.qe.iloc[j], it.paid_in_capital.iloc[j]))
                continue
            i = w.ratio.idxmin() if R > 1 else w.ratio.idxmax()
            g = px.at[i, "ratio"]
            p0 = px.at[i - 1, "close"]
            p1 = px.at[i, "close"]
            if 0.8 <= g * R <= 1.25:
                px.at[i, "ret"] = g * R - 1
                px.at[i, "event"] = f"bonus R={R:.3f} inferred"
            elif R > 1:
                px.at[i, "ret"] = (p1 * R - (R - 1)) / p0 - 1
                px.at[i, "event"] = f"rights R={R:.3f} inferred"
            else:
                px.at[i, "ret"] = g * R - 1
                px.at[i, "event"] = f"reduction R={R:.3f} inferred"
            used.add(i)
            if not change_days or change_days[-1][1] != it.paid_in_capital.iloc[j]:
                change_days.append((px.at[i, "date"], it.paid_in_capital.iloc[j]))
            log.append((label, str(px.at[i, "date"].date()), round(R, 4), round(g, 4), px.at[i, "event"]))
        # Apply changes in reporting order: a later quarter's capital wins from its
        # own effective day, even when that day precedes an earlier placeholder.
        shares = np.full(len(px), float(it.paid_in_capital.iloc[0]))
        for d, v in change_days:
            shares[px.date.searchsorted(d):] = v
        # A cash-flow statement follows payment, not necessarily the ex-date. Never
        # allocate it again with a verified schedule or final cash settlement.
        if dividends is None and ending is None and unverified_dividends == "infer":
            div = (
                pd.to_numeric(it.ytd_dividends_paid, errors="coerce").astype(float)
                if "ytd_dividends_paid" in it
                else pd.Series(np.nan, index=it.index)
            )
            consecutive = it.year.eq(it.year.shift()) & it.quarter.eq(it.quarter.shift() + 1)
            div_q = div.where(it.quarter.eq(1), (div - div.shift()).where(consecutive))
            for j in range(len(it)):
                dq = div_q.iloc[j]
                if not (np.isfinite(dq) and dq > 0):
                    continue
                lo = it.qe.iloc[j] - pd.offsets.QuarterEnd(1)
                hi = it.qe.iloc[j]
                w = px[(px.date > lo) & (px.date <= hi) & px.ratio.notna() & (px.event == "")]
                if w.empty:
                    continue
                i = w.ratio.idxmin()
                sh = shares[i - 1] if i > 0 else shares[i]
                if not (np.isfinite(sh) and sh > 0):
                    continue
                y = dq / sh / px.at[i - 1, "close"]
                if y > 0.5:  # suspicious: minority dividends or unit error
                    continue
                px.at[i, "ret"] = px.at[i, "ret"] + y
                px.at[i, "event"] = f"dividend {y:.4f} inferred; ex-date unverified"
                log.append((label, str(px.at[i, "date"].date()), round(y, 4), round(px.at[i, "ratio"], 4), px.at[i, "event"]))
    _apply_verified_dividends(px, confirmed, dividend_days, label, log)
    unresolved = unresolved_increases | unresolved_reductions | unresolved_disputes
    if unresolved.any():
        px.loc[unresolved, "ret"] = np.nan
        for mask, marker in (
            (unresolved_increases, _UNVERIFIED_INCREASE), (unresolved_reductions, _UNVERIFIED_REDUCTION),
            (unresolved_disputes, _DISPUTED_CAPITAL),
        ):
            px.loc[mask, "event"] = px.loc[mask, "event"].map(
                lambda value, marker=marker: f"{value}; {marker}" if value else marker
            )
        shares[unknown_shares.to_numpy()] = np.nan
    px["shares"] = shares
    px["mcap"] = px.close * px.shares
    px["logret"] = np.log1p(px.ret)
    px["adj_close"] = np.exp(px.logret.fillna(0).cumsum()) * px.close.iloc[0] if len(px) else np.nan
    # A later quote cannot repair the unknown cumulative adjustment.
    px.loc[unresolved.cummax(), "adj_close"] = np.nan
    if ending is not None:
        day, gross, description = ending
        # This is a cash realization, never a fabricated raw price.
        px.loc[len(px)] = {
            "date": day, "close": np.nan, "ratio": np.nan, "ret": gross - 1,
            "event": description, "shares": np.nan, "mcap": np.nan,
            "logret": np.log(gross) if gross > 0 else -np.inf, "adj_close": px.adj_close.iloc[-1] * gross,
        }
        log.append((label, str(day.date()), round(gross, 4), np.nan, description))
    return px, log


def monthly(daily: pd.DataFrame, *, as_of: str | pd.Timestamp | None = None) -> pd.DataFrame:
    """Summarize one share's observed prices and any verified terminal cash settlement.

    A calendar-month total needs a close from the immediately preceding calendar
    month and an uninterrupted chain of valid observed return links. The first
    month, the first month back after a full missing month, and a month with an
    invalid link have missing return aggregates; a measured flat month is zero.
    A pause within a month does not invalidate the return between two quotes.
    Calendar months without an observation are not fabricated. ``n_days`` counts
    individually usable links, which does not guarantee a complete month.

    ``as_of`` is an optional inclusive, timezone-naive trading date. A cutoff
    before the month's last weekday retains observed prices but withholds that
    month's total; exchange holidays are not known here, so a cutoff on a last
    session followed by a weekday holiday also withholds it. The filter does not undo upstream use of later information:
    generate the daily series from sources known by the intended cutoff.
    """
    d = daily.copy()
    days = d.date.dt.normalize()
    if days.dt.tz is not None or days.isna().any():
        raise ValueError("missing or timezone-aware date; expected local exchange trading days")

    cutoff = None
    if as_of is not None:
        if isinstance(as_of, (int, float, np.number)):
            raise ValueError("as_of must be a timezone-naive trading date")
        cutoff = pd.Timestamp(pd.to_datetime(as_of, format="ISO8601") if isinstance(as_of, str) else as_of)
        if pd.isna(cutoff) or cutoff.tzinfo is not None:
            raise ValueError("as_of must be a timezone-naive trading date")
        cutoff = cutoff.normalize()
        d = d.loc[days.le(cutoff)].copy()
    d = d.sort_values("date").reset_index(drop=True)
    if d.date.dt.normalize().duplicated().any():
        raise ValueError("duplicate observation for a trading day in one share series")

    # A cash settlement closes the position but is not a quote or a later quote's anchor.
    terminal = pd.Series(False, index=d.index)
    if "event" in d:
        terminal = d.event.astype("string").str.startswith("terminal cash confirmed", na=False)
    quote = np.isfinite(d.close) & d.close.gt(0)
    if not (quote | (terminal & d.close.isna())).fillna(False).all():
        raise ValueError("monthly expects observed closes or a verified terminal cash settlement, not padded price rows")
    if terminal.any() and (terminal.sum() != 1 or not terminal.iloc[-1] or not pd.isna(d.close.iloc[-1])):
        raise ValueError("a verified terminal cash settlement must be the single final non-quote observation")

    d["ym"] = d.date.dt.year * 100 + d.date.dt.month
    month = d.date.dt.year * 12 + d.date.dt.month
    attached = month.diff().le(1) & quote.shift(fill_value=False)
    logs = pd.to_numeric(d.logret)
    finite = np.isfinite(logs)
    # An explicitly verified zero settlement can realize -100%. An unverified
    # -inf is missing; a realized -100% has no finite squared log return.
    total_loss = terminal & logs.eq(-np.inf)
    if "ret" in d:
        total_loss &= d.ret.eq(-1)
    else:
        total_loss &= False
    d["_usable"] = (attached & (finite | total_loss)).fillna(False)
    usable_logs = logs.where(d["_usable"] & finite)
    g = d.groupby("ym")
    complete = g["_usable"].all()
    # No weekday left in the month means the cutoff is at least the last possible
    # session (for example a Friday 29 March). A weekday holiday still withholds it.
    if cutoff is not None and cutoff < pd.offsets.BMonthEnd().rollback(cutoff + pd.offsets.MonthEnd(0)):
        complete &= complete.index != cutoff.year * 100 + cutoff.month
    loss_month = (d["_usable"] & total_loss).groupby(d.ym).any()
    with np.errstate(over="ignore", invalid="ignore"):
        returns = np.expm1(usable_logs.groupby(d.ym).sum(min_count=1))
        squared = usable_logs.pow(2).groupby(d.ym).sum(min_count=1)
    returns = returns.where(np.isfinite(returns)).mask(loss_month, -1.0)
    # Use the same last row for the date and its values, not each column's
    # last non-null value; a terminal settlement must not carry a stale quote.
    end = d.drop_duplicates("ym", keep="last").set_index("ym")
    return pd.DataFrame({
        "n_days": g["_usable"].sum(),
        "ret": returns.where(complete),
        "logret_sq_sum": squared.where(complete & ~loss_month & np.isfinite(squared)),
        "adj_close": end.adj_close,
        "close": end.close,
        "shares": end.shares,
        "mcap": end.mcap,
        "last_date": end.date,
    }).reset_index()
