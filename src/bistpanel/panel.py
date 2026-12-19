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
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from numbers import Real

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
    if pd.isna(ts):
        raise ValueError("missing publication or cutoff timestamp")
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



def _finite_filing_amount(value: object) -> bool:
    if isinstance(value, (bool, np.bool_, np.timedelta64)):
        return False
    if isinstance(value, (int, np.integer)):
        return True
    if isinstance(value, Decimal):
        return value.is_finite()
    return isinstance(value, (float, np.floating)) and bool(np.isfinite(value))


def filing_field_provenance(
    filings: pd.DataFrame,
    published_at: Mapping[int, str | pd.Timestamp],
    cutoff: str | pd.Timestamp,
    *,
    fields: Sequence[str],
) -> pd.DataFrame:
    """Report raw field values and their visible notification-level origin at one cutoff.

    Supply unmerged whole filing rows for :func:`filings_as_of` and a nonempty
    sequence of standard item names (or ``q_revenue`` from ``reported_revenue``).
    Return one row per selected filing and requested field. The selected ID and
    Istanbul publication timestamp identify the filing examined. A missing cell
    has no value or origin even if an earlier filing contained it. Numeric zero
    is reported. Distinct statement scopes stay separate; unknown scope stays
    unknown. Source rows, timestamp requirements and inclusive cutoff are those
    of :func:`filings_as_of`; a selected conflict or nonfinite amount is an error.

    Optional currency and unit columns are copied from the selected filing,
    without certifying their accuracy or converting values. This is a trace of
    the supplied filing rows, not of already mixed or derived panel inputs.
    No fallback, quarterly computation or change to the regular panel occurs.
    """
    if not isinstance(fields, Sequence) or isinstance(fields, (str, bytes)):
        raise ValueError("fields must be an ordered sequence of standard financial item names")
    names = list(fields)
    if not names or any(not isinstance(field, str) for field in names):
        raise ValueError("fields must be a nonempty sequence of standard financial item names")
    unknown = set(names).difference(ITEMS, {"q_revenue"})
    if unknown or len(set(names)) != len(names):
        raise ValueError(f"fields must be unique standard financial items; unsupported fields: {sorted(unknown)}")
    if not filings.columns.is_unique:
        raise ValueError("duplicate input column names are ambiguous for filing field provenance")

    selected = filings_as_of(filings, published_at, cutoff)
    if "method" in selected:
        conflicting = selected.method.astype("string").str.strip().str.casefold().eq("conflict").fillna(False)
        if conflicting.any():
            ids = selected.loc[conflicting, "notification_id"].tolist()
            raise ValueError(f"conflicting reported values in selected notification(s) {ids}")

    company = "code" if "code" in selected else "codes"
    identity = [company, "year", "quarter", "statement_type"]
    selection = ["selected_notification_id", "selected_published_at"]
    metadata = ["selected_currency", "selected_unit_to_tl"]
    renamed = selected.reindex(columns=[*identity, "notification_id", "published_at", "currency", "unit_to_tl"]).rename(columns={
        "notification_id": selection[0], "published_at": selection[1], "currency": metadata[0], "unit_to_tl": metadata[1],
    })
    # Object-valued cells keep large integers and decimal amounts exact when
    # wide columns with different dtypes are placed in a single value column.
    values = selected.reindex(columns=names).astype(object)
    out = pd.concat([renamed, values], axis=1).melt(
        id_vars=[*identity, *selection, *metadata], value_vars=names, var_name="field", value_name="value",
    )
    reported = out.value.notna()
    valid = out.loc[reported, "value"].map(_finite_filing_amount)
    if not valid.all():
        row = out.loc[valid.index[~valid][0]]
        raise ValueError(f"field {row.field!r} must be a finite real amount in notification {row.selected_notification_id}")
    out["status"] = np.where(reported, "reported", "missing")
    out["origin_notification_id"] = out.selected_notification_id.astype(object).where(reported, pd.NA)
    out["origin_published_at"] = out.selected_published_at.where(reported)
    return out[[*identity, "field", "value", "status", *selection, "origin_notification_id", "origin_published_at", *metadata]]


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


def quarterly_panel_as_of(
    filings: pd.DataFrame, published_at: Mapping[int, str | pd.Timestamp], cutoff: str | pd.Timestamp,
) -> pd.DataFrame:
    """Build a quarterly snapshot from identifiable, explicitly scaled TL filings.

    Uses :func:`filings_as_of` first. Return one date-only quarterly panel
    for the inclusive cutoff, not a series of historical vintages. Every
    supplied notification needs a verified timestamp; naive times are
    Istanbul local time. A future filing cannot affect the chosen vintage.

    Supply standard item rows with ``code``, the filing identity columns and
    a positive finite ``unit_to_tl`` per selected row (1 for already-normalized
    TL, 1,000 for raw thousand-TL). Unit evidence for unselected rows is not
    used. Select one known, consistently labeled statement scope per company
    across periods. Missing units, unknown scopes, ambiguous ties and
    nonfinite monetary values are errors; missing financial cells stay
    missing under the ordinary quarterly/TTM conventions.

    This path never calls the cross-history unit heuristic or inherits an
    older filing's missing fields. No units, currency, or dates are inferred
    for selection. The ordinary :func:`quarterly_panel` remains unchanged.
    """
    if "code" not in filings:
        raise ValueError("quarterly_panel_as_of requires the standard item 'code' column")
    selected = filings_as_of(filings, published_at, cutoff)
    if selected.empty:
        return quarterly_panel(selected, fix_units=False)
    missing = {"unit_to_tl", "total_assets"}.difference(selected)
    if missing:
        raise ValueError(f"missing standard filing fields: {sorted(missing)}")

    known_scope = selected.statement_type.map(
        lambda value: isinstance(value, str) and bool(value.strip()) and value.strip().casefold() not in {"unknown", "pdf"}
    )
    if not known_scope.all():
        ids = selected.loc[~known_scope, "notification_id"].tolist()
        raise ValueError(f"unknown statement_type for notification(s) {ids}")
    scopes = selected.groupby("code", observed=True).statement_type.nunique()
    if scopes.gt(1).any():
        raise ValueError(f"select one statement_type across periods for: {scopes[scopes.gt(1)].index.tolist()}")
    for field, low, high in (("year", 1, 9999), ("quarter", 1, 4)):
        raw = selected[field]
        numeric_type = raw.map(lambda value: isinstance(value, Real) and not isinstance(value, (bool, np.bool_, np.timedelta64)))
        numeric = pd.to_numeric(raw.astype(object).where(numeric_type), errors="coerce")
        valid_period = numeric.between(low, high) & numeric.mod(1).eq(0)
        if not valid_period.all():
            raise ValueError(f"selected filing {field} must be an integer from {low} to {high}")
        selected[field] = numeric.astype(int)

    evidence = selected.unit_to_tl
    scalar_units = evidence.map(
        lambda value: isinstance(value, (str, Real, Decimal)) and not isinstance(value, (bool, np.bool_, np.timedelta64))
    )
    multipliers = pd.to_numeric(evidence.astype(object).where(scalar_units), errors="coerce")
    valid = multipliers.notna() & np.isfinite(multipliers) & multipliers.gt(0)
    if not valid.all():
        ids = selected.loc[~valid, "notification_id"].tolist()
        raise ValueError(f"unit_to_tl must be a finite positive multiplier for notification(s) {ids}")

    items = selected.reindex(columns=BALANCE + FLOWS).apply(pd.to_numeric, errors="raise")
    if any(pd.api.types.is_complex_dtype(dtype) for dtype in items.dtypes):
        raise ValueError("standard monetary items must be real numbers")
    with np.errstate(over="ignore", invalid="ignore"):
        normalized = items.astype(float).mul(multipliers, axis=0)
    invalid = (normalized.notna() & ~np.isfinite(normalized)).any(axis=1)
    if invalid.any():
        ids = selected.loc[invalid, "notification_id"].tolist()
        raise ValueError(f"nonfinite converted monetary items for notification(s) {ids}")

    identity = selected.reindex(columns=["code", "year", "quarter", "source"])
    identity["published"] = selected.published_at.dt.strftime("%d.%m.%Y %H:%M:%S")
    return quarterly_panel(pd.concat([identity, normalized], axis=1), fix_units=False)
