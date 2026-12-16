"""Turn standard KAP items (YTD flows, period-end stocks) into a clean quarterly panel.

For every company and quarter the panel holds balance-sheet stocks, quarterly flows and
trailing-twelve-month (TTM) flows, plus a point-in-time publication date.

* **Duplicates.** When several filings exist for one quarter (restatements, PDF fill-ins), the
  primary source wins, then the latest publication.
* **Quarterly flows** are YTD differences within a fiscal year.
* **TTM.** TTM is the sum of the last four quarterly flows. When a quarter is missing (semi-annual
  reporters, missing files) the YTD identity is used instead:
  ``TTM_t = YTD_t + FY_(y-1) - YTD_(t-4)``, and ``TTM = FY`` in Q4.
* **Publication date.** The real timestamp when the filing carries one (legacy template),
  otherwise a conservative statutory lag after period end: Q1 and Q3 +60 days, Q2 +70, Q4 +75.
  Estimated dates cannot establish what was public at a given instant.
  Use ``filings_as_of`` before building the panel when actual release times are available.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime

import numpy as np
import pandas as pd

from .kap.items import ITEMS

BALANCE = [k for k in ITEMS if not k.startswith("ytd_")]
FLOWS = [k for k in ITEMS if k.startswith("ytd_")]
SOURCE_PRIORITY = {"kap_legacy": 0, "kap_html": 0, "kap_pdf": 0, "kap_legacy_previous": 1}
STATUTORY_LAG_DAYS = {1: 60, 2: 70, 3: 60, 4: 75}


def _istanbul_time(value: object) -> pd.Timestamp:
    """Normalize an explicit time of day to Turkey local time."""
    if not isinstance(value, datetime) and not (
        isinstance(value, str) and re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d", value)
    ):
        raise ValueError("expected publication timestamp with seconds (ISO format)")
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize("Europe/Istanbul")
    return ts.tz_convert("Europe/Istanbul")


def filings_as_of(
    filings: pd.DataFrame, published_at: Mapping[int, str | pd.Timestamp], cutoff: str | pd.Timestamp,
) -> pd.DataFrame:
    """Select the latest complete filing row per company, period and statement type.

    Supply the output of kap.items.from_html or reported_revenue and a mapping
    from each notification ID to its actual publication timestamp. Naive times
    are Istanbul local time. The cutoff is inclusive. Missing times and ties
    are errors. Provide all revisions, including the original filing.

    The result retains notification_id and adds published_at. When the input
    contains published, update it for the date-only quarterly_panel interface.
    Select one statement type per firm before passing rows to quarterly_panel.
    """
    company = "code" if "code" in filings else "codes"
    keys = [company, "year", "quarter", "statement_type"]
    missing = set([*keys, "notification_id"]).difference(filings)
    if missing:
        raise ValueError(f"missing filing fields: {sorted(missing)}")
    cutoff_time = _istanbul_time(cutoff)
    data = filings.copy()
    if data[[company, "year", "quarter", "notification_id"]].isna().any().any():
        raise ValueError("missing company, period or notification ID")
    times = {}
    for nid in data.notification_id.unique():
        if nid not in published_at:
            raise ValueError(f"missing publication timestamp for notification {nid}")
        times[nid] = _istanbul_time(published_at[nid])
    data["published_at"] = data.notification_id.map(times)
    if data.empty:
        return data
    visible = data.loc[data.published_at <= cutoff_time].copy()
    latest = visible.groupby(keys, dropna=False, observed=True).published_at.transform("max")
    result = visible.loc[visible.published_at == latest].copy()
    if result.duplicated(keys).any():
        raise ValueError("ambiguous filings at the latest publication timestamp")
    if "published" in result:
        result["published"] = result.published_at.dt.strftime("%d.%m.%Y %H:%M:%S")
    return result.reset_index(drop=True)


def quarter_end(year: int, quarter: int) -> pd.Timestamp:
    return pd.Timestamp(year=int(year), month=int(quarter) * 3, day=1) + pd.offsets.MonthEnd(0)


def publication_date(published: object, year: int, quarter: int) -> pd.Timestamp:
    """Real publication date if ``published`` starts with ``DD.MM.YYYY``, else period end + statutory lag."""
    if isinstance(published, str) and re.match(r"\d{2}\.\d{2}\.\d{4}", published.strip()):
        return pd.to_datetime(published.strip()[:10], format="%d.%m.%Y")
    return quarter_end(year, quarter) + pd.Timedelta(days=STATUTORY_LAG_DAYS[int(quarter)])


def fix_scale(items: pd.DataFrame) -> pd.DataFrame:
    """Repair filings whose unit label is wrong (values off by 1e3 / 1e6) for ONE company.

    Paid-in capital barely moves over time, so a filing whose paid-in capital deviates from the
    company median by exactly 3 or 6 orders of magnitude is rescaled. Adds a ``scale_fix`` column.
    """
    r = items.copy()
    lg = np.log10(r.paid_in_capital.where(r.paid_in_capital > 0))
    dev = (lg.median() - lg).round(0)
    f = np.where(dev.abs().isin([3, 6]), 10 ** dev, 1.0)
    for c in BALANCE + FLOWS:
        if c in r:
            r[c] = r[c] * f
    r["scale_fix"] = f
    return r


def _firm(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["priority"] = d.source.map(SOURCE_PRIORITY).fillna(0)
    d["pub"] = [publication_date(p, y, q) for p, y, q in zip(d.published, d.year, d.quarter)]
    d = d.sort_values(["year", "quarter", "priority", "pub"], ascending=[True, True, True, False])
    g = d.groupby(["year", "quarter"])
    a = g.first()                               # first non-null value per column, in priority order
    a["pub"] = g.pub.first()
    a = a.reset_index()
    a["qi"] = a.year * 4 + a.quarter - 1
    a = a.set_index("qi").reindex(range(int(a.qi.min()), int(a.qi.max()) + 1))
    a["year"] = a.index // 4
    a["quarter"] = a.index % 4 + 1
    # a cash-flow statement without a dividend line means no dividend was paid
    a["ytd_dividends_paid"] = a.ytd_dividends_paid.where(a.ytd_dividends_paid.notna() | a.ytd_depreciation.isna(), 0)
    q = {c: a[c] - a[c].shift(1).where(a.quarter > 1, 0.0) for c in FLOWS}

    # working capital from the balance sheet: fallback when the cash-flow statement lacks the line
    wc_bs = (a.current_assets - a.cash.fillna(0)) - (a.current_liabilities - a.st_debt.fillna(0) - a.tax_payable.fillna(0))
    q_dpwc = q["ytd_depreciation"] + q["ytd_wc_change"]
    q_dpwc = q_dpwc.fillna(q["ytd_depreciation"] - wc_bs.diff())
    wc_prev_fy = wc_bs.where(a.quarter == 4).shift(1).ffill()
    ytd_dpwc = (a.ytd_depreciation + a.ytd_wc_change).fillna(a.ytd_depreciation - (wc_bs - wc_prev_fy))
    ytd_ni = a.ytd_net_income_parent.fillna(a.ytd_net_income)
    q_ni = q["ytd_net_income_parent"].fillna(q["ytd_net_income"])
    ytd_ebit = a.ytd_pretax_income - a.ytd_fin_income.fillna(0) - a.ytd_fin_expense.fillna(0)
    q_ebit = q["ytd_pretax_income"] - q["ytd_fin_income"].fillna(0) - q["ytd_fin_expense"].fillna(0)

    qq = a.quarter.values

    def ttm(ytd: pd.Series, qf: pd.Series) -> pd.Series:
        base = qf.rolling(4, min_periods=4).sum()
        fy_prev = pd.Series([ytd.shift(int(k)).iloc[i] for i, k in enumerate(qq)], index=ytd.index)
        alt = np.where(qq == 4, ytd, ytd + fy_prev - ytd.shift(4))
        return base.fillna(pd.Series(alt, index=ytd.index))

    o = pd.DataFrame({"year": a.year, "quarter": a.quarter, "published": a.pub})
    for c in BALANCE:
        o[c] = a[c]
    o["q_revenue"] = q["ytd_revenue"]
    o["q_net_income"] = q_ni
    o["q_dividends_paid"] = q["ytd_dividends_paid"]
    o["ttm_revenue"] = ttm(a.ytd_revenue, q["ytd_revenue"])
    o["ttm_gross_profit"] = ttm(a.ytd_gross_profit, q["ytd_gross_profit"])
    o["ttm_pretax_income"] = ttm(a.ytd_pretax_income, q["ytd_pretax_income"])
    o["ttm_net_income"] = ttm(ytd_ni, q_ni)
    o["ttm_ebit"] = ttm(ytd_ebit, q_ebit)
    o["ttm_dep_plus_wc"] = ttm(ytd_dpwc, q_dpwc)
    o["ttm_capex"] = ttm(a.ytd_capex, q["ytd_capex"])
    o["wc_from_balance_sheet"] = (q["ytd_depreciation"] + q["ytd_wc_change"]).isna() & q_dpwc.notna()
    return o[a.total_assets.notna().values]


def quarterly_panel(items: pd.DataFrame, fix_units: bool = True) -> pd.DataFrame:
    """Build the quarterly panel for all companies in ``items`` (output of :mod:`bistpanel.kap.items`).

    Returns one row per (code, year, quarter) with a reported balance sheet, in TL.
    """
    parts = []
    for code, d in items.groupby("code", sort=True):
        if fix_units and d.paid_in_capital.notna().any():
            d = fix_scale(d)
        p = _firm(d)
        p.insert(0, "code", code)
        parts.append(p)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)
