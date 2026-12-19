"""Total-return series from raw bulletin prices plus KAP paid-in capital and dividends.

Bulletin prices are raw. For delisted companies there is usually no adjusted price series anywhere,
so corporate actions are inferred:

* **Capital changes.** Let ``R = paid_in_capital_q / paid_in_capital_(q-1)``. If ``|R - 1| > 1%``,
  the event day is searched for between the previous quarter end and 75 days after the current
  one: the largest daily price drop when ``R > 1``, the largest rise when ``R < 1``.

  * If ``g * R`` is close to 1 (between 0.8 and 1.25), the event is a bonus issue or split:
    adjusted return = ``g * R - 1``.
  * Otherwise, when ``R > 1``, it is treated as a rights issue at the 1 TL nominal price:
    adjusted return = ``(P_t * R - (R - 1)) / P_(t-1) - 1``.
  * Several large drops whose product explains ``R`` are treated as a multi-step bonus issue.

* **Dividends.** The quarterly cash amount comes from the cash-flow statement ("dividends paid",
  YTD differences). The per-share yield on the previous close is added to the return of the day
  with the lowest raw price ratio in that quarter that is not already a capital event. Yields
  above 50% are dropped as suspicious.

* **Shares outstanding** equal paid-in capital, with a nominal value of 1 TL per share, changing
  on the event day. Market cap = raw close × shares.

The method was validated on surviving companies (ASELS, THYAO, BIMAS, DOAS, TUPRS) against
vendor-adjusted series: the median monthly return difference is 0 and the market-cap ratio is 1.000.
Every inferred event is logged, so check the log for your firms.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from .panel import quarter_end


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
        if not it.qe.iloc[j - 1] < day <= it.qe.iloc[j] + pd.Timedelta(days=75):
            raise ValueError(f"event outside the capital change window for {period}")
        confirmed[j] = (index[0], event)
        reserved.add(index[0])
    return confirmed, reserved


def adjust_firm(
    prices: pd.DataFrame, items: pd.DataFrame, label: str = "", *,
    events: Mapping[tuple[int, int], CapitalEvent] | None = None,
) -> tuple[pd.DataFrame, list[tuple]]:
    """Adjusted daily returns for one company.

    ``prices``: columns ``date``, ``close`` (raw, one company, any order).
    ``items``: columns ``year``, ``quarter``, ``paid_in_capital``, ``ytd_dividends_paid`` for the same company.
    ``events``: verified single increases keyed by (year, quarter) of the capital change.
    For other periods the original inference is retained.

    Returns ``(daily, events)``. ``daily`` has: ``date, close, ratio, ret, event, shares, mcap, logret,
    adj_close``. ``events`` is a list of ``(label, date, factor, raw_ratio, description)``.
    """
    px = prices[["date", "close"]].sort_values("date").drop_duplicates("date")
    px = px[px.close > 0].reset_index(drop=True)
    px["ratio"] = px.close / px.close.shift(1)
    px["ret"] = px.ratio - 1
    px["event"] = ""
    it = items.dropna(subset=["paid_in_capital"]).sort_values(["year", "quarter"])
    it = it.drop_duplicates(["year", "quarter"], keep="last").reset_index(drop=True)
    it["qe"] = [quarter_end(y, q) for y, q in zip(it.year, it.quarter)]
    shares = np.full(len(px), np.nan)
    confirmed, used = _confirmed_events(px, it, events or {})
    log: list[tuple] = []
    if len(it) and len(px):
        change_days: list[tuple] = []
        for j in range(1, len(it)):
            R = it.paid_in_capital.iloc[j] / it.paid_in_capital.iloc[j - 1]
            if j in confirmed:
                i, event = confirmed[j]
                adjusted = px.at[i, "close"] * R - (R - 1) * event.price
                if not np.isfinite(adjusted) or adjusted <= 0:
                    raise ValueError("check the subscription price and capital ratio")
                px.at[i, "ret"] = adjusted / px.at[i - 1, "close"] - 1
                px.at[i, "event"] = f"{event.kind} R={R:.3f} confirmed price={event.price:g}"
                change_days.append((px.at[i, "date"], it.paid_in_capital.iloc[j]))
                log.append((label, str(px.at[i, "date"].date()), round(R, 4), round(px.at[i, "ratio"], 4), px.at[i, "event"]))
                continue
            if not np.isfinite(R) or abs(R - 1) < 0.01:
                continue
            lo = it.qe.iloc[j - 1]
            hi = it.qe.iloc[j] + pd.Timedelta(days=75)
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
                        px.at[i, "event"] = f"bonus R={(fe / px.at[i, 'ratio']):.3f}"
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
                px.at[i, "event"] = f"bonus R={R:.3f}"
            elif R > 1:
                px.at[i, "ret"] = (p1 * R - (R - 1)) / p0 - 1
                px.at[i, "event"] = f"rights R={R:.3f}"
            else:
                px.at[i, "ret"] = g * R - 1
                px.at[i, "event"] = f"reduction R={R:.3f}"
            used.add(i)
            if not change_days or change_days[-1][1] != it.paid_in_capital.iloc[j]:
                change_days.append((px.at[i, "date"], it.paid_in_capital.iloc[j]))
            log.append((label, str(px.at[i, "date"].date()), round(R, 4), round(g, 4), px.at[i, "event"]))
        s = pd.Series(np.nan, index=px.date)
        s.iloc[0] = it.paid_in_capital.iloc[0]
        for d, v in change_days:
            if d in s.index:
                s.loc[d] = v
            else:
                nxt = s.index[s.index > d]
                if len(nxt):
                    s.loc[nxt[0]] = v
        shares = s.ffill().values
        # dividends
        div = it.ytd_dividends_paid if "ytd_dividends_paid" in it else pd.Series(np.nan, index=it.index)
        div_q = div.where(it.quarter == 1, div - div.shift(1))
        div_q[(it.quarter > 1) & (it.quarter.shift(1) != it.quarter - 1)] = np.nan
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
            px.at[i, "event"] = f"dividend {y:.4f}"
            log.append((label, str(px.at[i, "date"].date()), round(y, 4), round(px.at[i, "ratio"], 4), px.at[i, "event"]))
    px["shares"] = shares
    px["mcap"] = px.close * px.shares
    px["logret"] = np.log1p(px.ret)
    px["adj_close"] = np.exp(px.logret.fillna(0).cumsum()) * px.close.iloc[0] if len(px) else np.nan
    return px, log


def monthly(daily: pd.DataFrame) -> pd.DataFrame:
    """Summarize observed months in one firm's :func:`adjust_firm` output.

    With no observed daily log return, both return aggregates are missing
    (``n_days == 0``); a measured flat return is zero. No price month is added.
    """
    d = daily.copy()
    d["ym"] = d.date.dt.year * 100 + d.date.dt.month
    g = d.groupby("ym")
    out = pd.DataFrame({
        "n_days": g.logret.count(),
        "ret": np.expm1(g.logret.sum(min_count=1)),
        "logret_sq_sum": (d.logret ** 2).groupby(d.ym).sum(min_count=1),
        "adj_close": g.adj_close.last(),
        "close": g.close.last(),
        "shares": g.shares.last(),
        "mcap": g.mcap.last(),
        "last_date": g.date.last(),
    }).reset_index()
    return out
