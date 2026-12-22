"""Turn standard KAP items (YTD flows, period-end stocks) into a clean quarterly panel.

For every company and quarter the panel holds balance-sheet stocks, quarterly flows and
trailing-twelve-month (TTM) flows, plus a point-in-time publication date.

* **Duplicates.** Count identical whole copies once, then select one identifiable filing.
  Unresolved time, identity or scope conflicts fail closed rather than filling fields from another filing.
* **Quarterly flows** use direct reported amounts or a YTD difference only across verified
  calendar periods, identical scope and common measurement basis.
* **TTM.** TTM is the sum of the last four quarterly flows. When a quarter is missing (semi-annual
  reporters, missing files) the YTD identity is permitted on the same evidence:
  ``TTM_t = YTD_t + FY_(y-1) - YTD_(t-4)``, and ``TTM = FY`` in Q4.
* **Publication date.** The real timestamp when the filing carries one (legacy template),
  a reported local calendar day without a verified time (date_only), or a statutory estimate
  after period end: Q1 and Q3 +60 days, Q2 +70, Q4 +75.
  Estimated dates cannot establish what was public at a given instant.
  Use ``filings_as_of`` before building the panel when actual release times are available.
"""
from __future__ import annotations

import re
import warnings
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from numbers import Real

import numpy as np
import pandas as pd

from ._text import statement_scope
from .kap.items import ITEMS, _source_number

BALANCE = [k for k in ITEMS if not k.startswith("ytd_")]
FLOWS = [k for k in ITEMS if k.startswith("ytd_")]
_CASHFLOW_ITEMS = {"ytd_cfo", "ytd_depreciation", "ytd_wc_change", "ytd_capex", "ytd_dividends_paid"}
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
    filings: pd.DataFrame, published_at: Mapping[int, str | pd.Timestamp] | None = None, cutoff: str | pd.Timestamp | None = None,
    *, allow_estimated_publication: bool = False,
) -> pd.DataFrame:
    """Select the latest complete filing row per company, period and statement type.

    Supply the output of kap.items.from_html or reported_revenue and a mapping
    from notification ID to actual publication time, or use precise times embedded
    in the filing. Naive times are Istanbul local time. The cutoff is inclusive.
    Missing actual times fail by default. Explicit allow_estimated_publication=True
    opts into an approximation at midnight *after* the stated/estimated local day;
    estimates cannot order competing revisions. Supply all revisions, including the original.

    A time on an untagged filing is an independent lower bound on availability. A
    datetime in the display field published may be a timezone-converted calendar day;
    it cannot prove a release on its own. Supply published_at, an ID mapping or a
    source string with explicit seconds for a verified instant.
    The result retains notification_id and adds published_at. When the source
    supplied a lower bound rather than an exact time, publication_not_before
    preserves that constraint without promoting it to an observed release.
    Select one statement type per firm before passing rows to quarterly_panel.
    Copies with identical whole contents and publication evidence, differing
    only in file locations, do not compete as separate revisions.
    """
    return _vintages_as_of(filings, published_at, cutoff, allow_estimated_publication)[0]


def _vintages_as_of(filings, published_at, cutoff, allow_estimated_publication):
    """Return the selected whole rows and eligible visible history; the latter is not a financial fill source."""
    if type(allow_estimated_publication) is not bool:
        raise ValueError("allow_estimated_publication must be True or False")
    mapping = _publication_map(published_at)
    company = "code" if "code" in filings else "codes"
    keys = [company, "year", "quarter", "statement_type"]
    missing = set([*keys, "notification_id"]).difference(filings)
    if missing:
        raise ValueError(f"missing filing fields: {sorted(missing)}")
    cutoff_time = _istanbul_time(cutoff)
    raw = filings.reset_index(drop=True)
    data = raw.copy()
    if data[[company, "year", "quarter", "notification_id"]].isna().any().any():
        raise ValueError("missing company, period or notification ID")
    effective, sources, rendered, days, floors = [], [], [], [], []
    publications = []
    for _, row in data.iterrows():
        p = _publication(row, mapping)
        publications.append(p)
        release, day, precision, floor = p
        days.append(day)
        floors.append(floor)
        if release is None:
            if not allow_estimated_publication or pd.isna(day) or (isinstance(row.get("source"), str) and row.source == "kap_legacy_previous"):
                raise ValueError(f"missing actual publication timestamp for notification {row.notification_id}; "
                                 "supply its verified time or explicitly allow a supported estimate")
            # Move one civil day before localizing, including around historical DST changes.
            effective.append((day + pd.DateOffset(days=1)).tz_localize("Europe/Istanbul"))
            sources.append(precision)
            # Keep a date-only source's original clock representation: it may carry
            # a lower bound that must still veto an earlier mapping on a second pass.
            rendered.append(row.get("published") if precision == "date_only" else day.strftime("%d.%m.%Y"))
        else:
            effective.append(release)
            sources.append("actual")
            rendered.append(release.strftime("%d.%m.%Y %H:%M:%S"))
    data["published_at"] = pd.DatetimeIndex(effective, tz="Europe/Istanbul")
    data["publication_date_source"] = pd.Series(sources, index=data.index, dtype="object")
    data["published"] = pd.Series(rendered, index=data.index, dtype="object")
    if any(floor is not None for floor in floors):
        data["publication_not_before"] = pd.DatetimeIndex(floors, tz="Europe/Istanbul")
    data["statement_type"] = data.statement_type.map(statement_scope)
    if data.empty:
        return data, data
    visible = data.loc[data.published_at <= cutoff_time].copy()
    _check_periods(visible)
    if any(days[i] < quarter_end(row.year, row.quarter) for i, row in visible.iterrows()):
        raise ValueError("publication precedes the end of the reported period")
    # Use the original evidence before rendering dates/mapping release instants.
    visible = visible.drop(index=_filing_copies(raw.loc[visible.index], company, publications))
    if visible.notification_id.map(_source_number).duplicated().any():
        raise ValueError("ambiguous repeat of a visible notification ID")
    normalized = visible[keys]
    if (visible.statement_type.isna() & normalized.duplicated(keys[:-1], keep=False)).any():
        raise ValueError("ambiguous statement_type for competing visible filings")
    groups = [normalized[k] for k in keys]
    if "comparison_scope" in visible:
        repeated = visible.loc[normalized.duplicated(keep=False)]
        for _, group in repeated.groupby([k.loc[repeated.index] for k in groups], dropna=False, observed=True):
            if _conflicting_perimeters(group):
                raise ValueError("ambiguous comparison_scope among visible filings")
    if (visible.publication_date_source.ne("actual") & normalized.duplicated(keep=False)).any():
        raise ValueError("ambiguous revision order: actual publication timestamps required for competing filings")
    latest = visible.groupby(groups, dropna=False, observed=True).published_at.transform("max")
    result = visible.loc[visible.published_at == latest].copy()
    if normalized.loc[result.index].duplicated().any():
        raise ValueError("ambiguous filings at the latest publication timestamp")
    # The next local midnight is an availability boundary for selection, not an observed release.
    result.loc[result.publication_date_source.eq("date_only"), "published_at"] = pd.NaT
    return result.reset_index(drop=True), visible


def quarter_end(year: int, quarter: int) -> pd.Timestamp:
    return pd.Timestamp(year=int(year), month=int(quarter) * 3, day=1) + pd.offsets.MonthEnd(0)


def publication_date(published: object, year: int, quarter: int) -> pd.Timestamp:
    """Descriptive calendar date, **not** an actual PIT timestamp; absent dates use the statutory lag."""
    day = _calendar_day(published)
    if day is not None:
        return day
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
    for c in BALANCE + FLOWS + ["reported_q_revenue"]:
        if c in r:
            r[c] = r[c] * f
    r["scale_fix"] = f
    return r


# A reporting scale (TL vs thousand TL) is not a purchasing-power basis.
_PLACEHOLDERS = {"", "?", "-", "none", "null", "unknown", "n/a", "na", "nan", "true", "false", "verified", "tl", "try", "nominal"}


def _reference(value):
    return isinstance(value, str) and value.strip().casefold() not in _PLACEHOLDERS and not value.strip().isdigit()


def _conflicting_perimeters(group):
    if "comparison_scope" not in group or not group.comparison_scope.notna().any():
        return False
    return not group.comparison_scope.map(_reference).all() or group.comparison_scope.nunique() != 1


def _source_clock(value):
    """Return (known instant, conservative time bound) from the display field."""
    if isinstance(value, str):
        value = value.strip()
        legacy = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})\s+(.+)", value)
        if legacy:
            day, month, year, clock = legacy.groups()
            value = f"{year}-{month}-{day}T{clock}"
        minute = re.fullmatch(r"(\d{4}-\d\d-\d\d[T ]\d\d:\d\d)(Z|[+-]\d\d:\d\d)?", value)
        if minute:
            return None, _istanbul_time(minute[1] + ":00" + (minute[2] or ""))
        if re.match(r"^\d{4}-\d\d-\d\d[T ]", value):
            # A recognizable but malformed dated clock is not permission to guess a statutory day.
            return _istanbul_time(value), None
    elif isinstance(value, (datetime, np.datetime64)) and pd.notna(value):
        # A timezone-converted date and a true clock can have identical in-memory
        # values. Never promote this display value to evidence; nor backdate past it.
        return None, _istanbul_time(pd.Timestamp(value))
    return None, None


def _actual_release(row, legacy):
    """A declared timestamp, never a statutory date or a filename/ID ordering."""
    explicit = row.get("published_at")
    if pd.notna(explicit):
        release = _istanbul_time(explicit)
        # Exact timezone-equivalent instants can include fractional seconds. A
        # legacy rendered second is also consistent with a finer instant inside it.
        if legacy is not None and release != legacy and release.floor("s") != legacy:
            raise ValueError("contradictory filing publication timestamps")
        return release
    return legacy


def _calendar_day(value):
    """A reported Istanbul day; a timezone representation cannot change the result."""
    if isinstance(value, str):
        value = value.strip()
        for pattern, fmt in ((r"\d{2}\.\d{2}\.\d{4}", "%d.%m.%Y"), (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d")):
            if re.fullmatch(pattern, value):
                return pd.Timestamp(datetime.strptime(value, fmt))
    if isinstance(value, (date, np.datetime64)) and not pd.isna(value):
        ts = pd.Timestamp(value)
        if ts.tzinfo is not None:
            ts = ts.tz_convert("Europe/Istanbul").tz_localize(None)
        return ts.normalize()
    return None


def _publication_map(values):
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise ValueError("published_at must map notification IDs to actual publication timestamps")
    out = {}
    for nid, timestamp in values.items():
        key = _source_number(nid)
        if key in out:
            raise ValueError("ambiguous duplicate notification ID in publication timestamp mapping")
        out[key] = timestamp
    return out


def _before_period_end(instant, row):
    try:
        return instant.tz_localize(None).normalize() < quarter_end(row.year, row.quarter)
    except (TypeError, ValueError, OverflowError):
        return False  # An invalid period has its own error; do not blame the clock for it.


def _publication(row, mapping):
    """(actual instant or None, local day, provenance, independently reported lower bound)."""
    mark = row.get("publication_date_source")
    if pd.notna(mark) and mark not in ("actual", "date_only", "estimate"):
        raise ValueError("publication_date_source must be 'actual', 'date_only' or 'estimate'")
    tag = mark if isinstance(mark, str) else None
    raw = row.get("published")
    day = _calendar_day(raw)
    approximate = tag in {"estimate", "date_only"}
    clock, source_floor = (None, None) if tag == "estimate" else _source_clock(raw)
    if tag == "date_only" and clock is not None:
        source_floor = clock
    # An opt-in snapshot may carry an independently observed minute from its
    # source. It remains a bound on any later mapping, never proof of release.
    preserved = row.get("publication_not_before")
    if pd.notna(preserved):
        preserved = _istanbul_time(preserved)
        source_floor = preserved if source_floor is None else max(source_floor, preserved)
    if source_floor is not None:
        local_floor = source_floor.tz_localize(None).normalize()
        day = local_floor if day is None else max(day, local_floor)
    exact = None if approximate else _actual_release(row, clock)
    nid = row.get("notification_id")
    if mapping and pd.notna(nid) and (key := _source_number(nid)) in mapping:
        mapped = _istanbul_time(mapping[key])
        if _before_period_end(mapped, row):
            # A disclosure list holds typing errors. No report precedes the end of its period,
            # so such an entry is no evidence at all: neither a release nor an estimate.
            warnings.warn(f"published_at for notification {key} precedes the end of its period; entry ignored", UserWarning, stacklevel=4)
        else:
            # A real source timestamp on the filing is an independent lower bound.
            exact = mapped if exact is None else max(mapped, exact)
    if exact is not None:
        if source_floor is not None and exact < source_floor:
            raise ValueError("actual publication timestamp contradicts the reported publication time bound")
        observed_day = exact.tz_localize(None).normalize()
        if tag != "estimate" and day is not None and observed_day < day:
            raise ValueError("actual publication timestamp contradicts the reported publication day")
        return exact, observed_day, "actual", source_floor
    if day is not None:
        # A calendar day was reported, not inferred from the statutory filing deadline.
        # A minute-only source clock retains the established conservative estimate policy.
        minute_bound = tag != "date_only" and isinstance(raw, str) and source_floor is not None
        return None, day, "estimate" if tag == "estimate" or minute_bound else "date_only", source_floor
    if tag == "date_only":
        raise ValueError("date_only publication_date_source requires an observed calendar date")
    # A retrospective comparative was only made available by its later supplying filing.
    # Never date one from the year/quarter of the earlier comparative itself.
    if isinstance(row.get("source"), str) and row.source == "kap_legacy_previous":
        return None, pd.NaT, "estimate", None
    return None, publication_date(None, row.year, row.quarter), "estimate", None


# Explicitly transport-only names. Do not ignore other source metadata, evidence,
# notification IDs, declared units, interval fields or any monetary columns.
_LOCATIONS = ("source_file", "source_path", "file_name", "filename", "archive_file", "archive_path", "zip_file", "zip_path", "member_path")
_MONEY = frozenset((*BALANCE, *FLOWS))
_OPTIONAL_MONEY = _MONEY | {"reported_q_revenue"}


def _filing_scalar(value):
    """A conservative, exact scalar identity; no approx comparisons or object coercion."""
    if not pd.api.types.is_scalar(value):
        raise ValueError("non-scalar filing content")
    if pd.isna(value):
        return ("missing",)
    # NumPy's item() may turn a nanosecond datetime or duration into an integer.
    if isinstance(value, (np.datetime64, np.timedelta64)):
        return type(value), value
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return "bool", value
    if isinstance(value, (Real, Decimal)):
        if not np.isfinite(float(value)):
            raise ValueError("nonfinite filing content")
        return "number", value
    if isinstance(value, (str, bytes, date, timedelta, np.datetime64, np.timedelta64)):
        return type(value), value
    raise ValueError("unsupported filing content")


def _blank(value):
    return pd.api.types.is_scalar(value) and (pd.isna(value) or (isinstance(value, str) and not value.strip()))


def _filing_clock(value, *, display):
    if display:
        instant, lower_bound = _source_clock(value)
        if instant is not None or lower_bound is not None:
            return ("instant", instant) if instant is not None else ("bound", lower_bound)
        day = _calendar_day(value)
        if day is not None:
            return "civil_day", day
    elif pd.api.types.is_scalar(value) and pd.notna(value):
        return "instant", _istanbul_time(value)
    return _filing_scalar(value)


def _filing_copies(data, company, publications):
    """Find redundant proven copies only, leaving all conflicting rows to the normal selector."""
    keys = [company, "year", "quarter"]
    candidates = data.loc[data.duplicated(keys, keep=False)]
    if candidates.empty:
        return []
    complete_schema = _MONEY.issubset(data.columns)
    evidence = [c for c in data if c not in _LOCATIONS]
    paths = [c for c in _LOCATIONS if c in data]
    winners, copies = {}, []
    for idx, row in candidates.iterrows():
        # Unknown issuer, scope or source never becomes evidence by repetition.
        scope, source = statement_scope(row.get("statement_type")), row.get("source")
        if not isinstance(row[company], str) or not row[company].strip() or not isinstance(source, str) or source not in SOURCE_PRIORITY:
            continue
        raw_sha = row.get("source_sha256")
        digest = raw_sha.lower() if isinstance(raw_sha, str) and re.fullmatch(r"[a-fA-F0-9]{64}", raw_sha) else None
        if digest is None and (not pd.api.types.is_scalar(raw_sha) or pd.notna(raw_sha)):
            continue  # Declared but malformed proof is not permission to fall back.
        if scope is None and (digest is None or not _blank(row.get("statement_type"))):
            continue  # Only identical bytes can stand in for a scope that was never stated.
        release, day, precision, floor = publications[idx]
        if digest is None and (release is None or not complete_schema):
            continue
        try:
            amounts, fingerprint = {}, []
            for name in evidence:
                value = row[name]
                if name == "statement_type":
                    value = ("scope", scope)
                elif name == "source_sha256":
                    value = ("sha256", digest)
                elif name == "notification_id" and pd.api.types.is_scalar(value) and pd.notna(value):
                    value = ("notification_id", _source_number(value))
                elif name in {"published", "published_at", "publication_not_before"}:
                    value = _filing_clock(value, display=name == "published")
                else:
                    value = _filing_scalar(value)
                if name in _OPTIONAL_MONEY:
                    if value[0] not in {"number", "missing"}:
                        raise ValueError("non-numeric filing amount")
                    if value[0] == "number":
                        amounts[name] = value[1]
                fingerprint.append(value)
            if digest is None and (amounts.get("total_assets", 0) <= 0 or len(amounts) < 2):
                continue  # A nominal placeholder balance row is not a whole financial filing.
            identity = (tuple(fingerprint), release, day, precision, floor)
            # Pick an existing row deterministically. Never combine cells or manufacture provenance.
            location = tuple((not isinstance(row[c], str), row[c] if isinstance(row[c], str) else "") for c in paths)
            prev = winners.get(identity)
        except (TypeError, ValueError, OverflowError):
            continue
        if prev is None:
            winners[identity] = idx, location
        elif location < prev[1]:
            copies.append(prev[0])
            winners[identity] = idx, location
        else:
            copies.append(idx)
    return copies


def _check_periods(data):
    for field, low, high in (("year", 1, 9999), ("quarter", 1, 4)):
        raw = data[field]
        scalar = raw.map(lambda x: isinstance(x, Real) and not isinstance(x, (bool, np.bool_, np.timedelta64)))
        numeric = pd.to_numeric(raw.astype(object).where(scalar), errors="coerce")
        if not (numeric.between(low, high) & numeric.mod(1).eq(0)).all():
            raise ValueError(f"selected filing {field} must be an integer from {low} to {high}")
        data[field] = numeric.astype(int)


def _whole_filings(d, mapping=None, *, with_history=False):
    """Select one whole filing per period, optionally retaining vintage context for the unit screen."""
    d = d.copy().reset_index(drop=True)
    _check_periods(d)
    publications = [_publication(r, mapping) for _, r in d.iterrows()]
    d = d.drop(index=_filing_copies(d, "code", publications))
    retained = [publications[i] for i in d.index]
    d["_release"] = pd.to_datetime([p[0] for p in retained], utc=True)
    d["pub"] = pd.to_datetime([p[1] for p in retained])
    d["publication_date_source"] = [p[2] for p in retained]
    d["_scope"] = d.get("statement_type", pd.Series(index=d.index, dtype=object)).map(statement_scope)
    keys = ["year", "quarter"]
    duplicates = d.duplicated(keys, keep=False)
    winners = d.index[~duplicates].tolist()
    for (year, quarter), group in d.loc[duplicates].groupby(keys, sort=False):
        why = f"ambiguous filings for {group.code.iloc[0]} {year}Q{quarter}"
        if group._scope.isna().any() or group._scope.nunique() != 1 or _conflicting_perimeters(group):
            raise ValueError(f"{why}: select one known statement_type")
        priority = group.source.map(SOURCE_PRIORITY)
        if priority.isna().any():
            raise ValueError(f"{why}: unknown source priority")
        candidates = group.loc[priority.eq(priority.min())]
        if len(candidates) > 1:
            filenames = candidates.get("source_file", pd.Series(index=candidates.index, dtype=object)).dropna()
            if filenames[filenames.map(lambda name: isinstance(name, str) and bool(name.strip()))].duplicated().any():
                raise ValueError(f"{why}: repeated physical filing")
            identities = []
            for _, r in candidates.iterrows():
                nid, filename = r.get("notification_id"), r.get("source_file")
                if pd.notna(nid):
                    identities.append(("notification", _source_number(nid)))
                elif isinstance(filename, str) and filename.strip():
                    identities.append(("file", filename))
                else:
                    raise ValueError(f"{why}: missing filing identity")
            if len(set(identities)) != len(identities) or candidates._release.isna().any():
                raise ValueError(f"{why}: repeated identity or missing actual publication time")
            candidates = candidates.loc[candidates._release.eq(candidates._release.max())]
        if len(candidates) != 1:
            raise ValueError(f"{why}: tied actual publication times")
        winners.append(candidates.index[0])
    selected = d.loc[winners].sort_values(keys)
    for r in selected.itertuples():
        if pd.notna(r.pub) and r.pub < quarter_end(r.year, r.quarter):
            raise ValueError("publication precedes the end of the reported period")
    return (selected, d) if with_history else selected


def _iso_day(value):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _comparison_key(row):
    ref, scope, basis = row.get("comparison_ref"), row.get("comparison_scope"), row.get("measurement_basis")
    ts = row["_release"]
    if not (_reference(ref) and "#" in ref and all(part.strip().casefold() not in _PLACEHOLDERS for part in ref.split("#", 1))):
        return None
    if not (_reference(scope) and ":" in scope and all(_reference(part) for part in scope.split(":", 1))
            and statement_scope(scope.split(":", 1)[1]) is None):
        return None
    if pd.isna(row["_scope"]) or not isinstance(basis, str) or pd.isna(ts):
        return None
    known_at = ts.tz_convert("Europe/Istanbul").date()
    if (basis != "TRY:nominal" and not (basis.startswith("TRY:") and (day := _iso_day(basis[4:])) and day <= known_at)):
        return None
    end = quarter_end(row.year, row.quarter).date()
    if (_iso_day(row.get("period_start")) != date(row.year, 1, 1) or _iso_day(row.get("period_end")) != end or end > known_at):
        return None
    return row["_scope"], scope.strip(), basis


def _standard_money(raw):
    """Standardized amounts may be missing; boolean, temporal or nonfinite inputs are not money."""
    for c in raw:
        values = raw[c].astype(object)
        if values.map(lambda v: isinstance(v, (bool, np.bool_))).any():
            raise ValueError("standard monetary items must not be boolean")
        if values.map(lambda v: isinstance(v, (date, timedelta, np.datetime64, np.timedelta64)) and pd.notna(v)).any():
            raise ValueError("standard monetary items must not be dates or durations")
    # Strip temporal dtypes (including all-NaT columns) before numeric conversion:
    # an integer epoch or iNaT sentinel must never be interpreted as an amount.
    numeric = raw.astype(object).where(raw.notna(), np.nan).apply(pd.to_numeric, errors="raise")
    if any(pd.api.types.is_complex_dtype(dtype) for dtype in numeric.dtypes):
        raise ValueError("standard monetary items must be real numbers")
    numeric = numeric.astype(float)
    if np.isinf(numeric.to_numpy()).any():
        raise ValueError("nonfinite standard monetary item")
    return numeric


def _positive_amount(raw):
    if not isinstance(raw, (str, Real, Decimal)) or isinstance(raw, (bool, np.bool_, np.timedelta64)):
        return None
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        return None
    return value if np.isfinite(value) and value > 0 else None


_LEVEL_BREAK = 100      # neighbours this far apart are not ordinary growth within one level
_LIKELY_LEVEL = 30      # nearer to one level than to another 1,000x away: enough to raise doubt
_SAME_LEVEL = 3         # a third filing this close settles a level


def _contrast(a, b):
    return max(a, b) / min(a, b)


def _outliers(values, earlier, low, high):
    """Positions of filings on the wrong or unprovable side of a ~1,000x step.

    ``values`` are the visible amounts in period order; ``earlier`` holds superseded amounts
    per position. Neither direction is presumed wrong: a filing is an outlier when the level
    on its other side returns to that of its neighbour. Without a deciding filing both sides go.
    """
    n = len(values)
    if n < 2:
        return set()
    steps = [_contrast(values[i], values[i + 1]) for i in range(n - 1)]
    runs, start = [], 0
    for i, step in enumerate(steps):
        if step >= _LEVEL_BREAK:
            runs.append(range(start, i + 1))
            start = i + 1
    runs.append(range(start, n))

    def around(k, limit):
        """The runs on both sides of run k report one level."""
        return 0 < k < len(runs) - 1 and _contrast(values[runs[k - 1][-1]], values[runs[k + 1][0]]) <= limit

    def majority(k):
        """Filings behind the level around run k minus those behind run k itself."""
        # Two levels may alternate. Count each one over the whole alternation, so that a
        # correct filing between two inflated ones is not outvoted by them.
        first, last = k - 1, k + 1
        while around(first, _LIKELY_LEVEL):
            first -= 1
        while around(last, _LIKELY_LEVEL):
            last += 1
        return sum(len(runs[m]) * (1 if (m - k) % 2 else -1) for m in range(first, last + 1))

    def returns(k):
        return around(k, _SAME_LEVEL) and majority(k) > 0

    def doubted(k):
        """Surrounded by another level, but too loosely or too evenly to be settled."""
        return around(k, _LIKELY_LEVEL) and majority(k) >= 0

    flagged = set()
    for k in range(len(runs) - 1):
        left, right = runs[k], runs[k + 1]
        a, b = left[-1], right[0]
        if not low <= steps[a] <= high:
            continue
        wrong_left, wrong_right = returns(k), returns(k + 1)
        if not (wrong_left or wrong_right):
            # A superseded vintage of either period is a filing too, and may side with the other.
            wrong_left = any(_contrast(v, values[b]) <= _SAME_LEVEL for v in earlier[a])
            wrong_right = any(_contrast(v, values[a]) <= _SAME_LEVEL for v in earlier[b])
            if wrong_left != wrong_right:
                flagged.add(a if wrong_left else b)
                continue
            wrong_left = wrong_right = False
        if wrong_left or wrong_right:
            flagged.update(left if wrong_left else (), right if wrong_right else ())
        elif doubted(k) or doubted(k + 1):
            flagged.update((a, b))
            flagged.update(left if doubted(k) else (), right if doubted(k + 1) else ())
        elif k + 1 == len(runs) - 1 and len(right) == 1:
            flagged.update((a, b))   # newest filing: the next one decides
        elif k == 0 and len(left) == 1:
            flagged.add(a)           # the filings after it already agree with each other
        else:
            # A lasting change of level. The shorter run is the unproven one, or both.
            flagged.update((a, b))
            flagged.update(left if len(left) <= len(right) else (), right if len(right) <= len(left) else ())
    return flagged


def _visible_series(history, *, pit):
    """Per company and scope: the filing in force for every period, with its superseded vintages."""
    events = []
    for idx, row in history.iterrows():
        scope = row.statement_type if pit else row["_scope"]
        if not isinstance(scope, str):
            continue
        known = row.published_at if pit else row["_release"]
        if pd.isna(known):
            if pit or pd.isna(row.pub):
                continue  # No known availability for an undated retrospective comparative.
            known = (row.pub + pd.DateOffset(days=1)).tz_localize("Europe/Istanbul")
        scale = _positive_amount(row.get("unit_to_tl")) if pit else 1.
        amounts = []
        for item in ("total_assets", "paid_in_capital"):
            raw = _positive_amount(row.get(item))
            amount = raw * scale if raw is not None and scale is not None else None
            amounts.append(amount if amount is not None and np.isfinite(amount) else None)
        rank = 0 if pit else SOURCE_PRIORITY.get(row.get("source"), 0)
        events.append((known, row.code, scope, (int(row.year), int(row.quarter)), rank, idx, amounts))
    events.sort(key=lambda e: e[:4])
    series = {}
    for (_, code, scope, period), batch in groupby(events, key=lambda e: e[:4]):
        active = series.setdefault((code, scope), {})
        group = list(batch)
        priority = min(e[4] for e in group)
        if period in active and priority > active[period][0]:
            continue  # A lower-priority retrospective cannot displace the plain panel's primary.
        top = [e for e in group if e[4] == priority]
        older = [*active[period][3], active[period][2]] if period in active else []
        # A tied leading disclosure is not a numeric baseline.
        active[period] = (priority, top[0][5], top[0][6] if len(top) == 1 else [None, None], older)
    return series


def _unit_suspects(history, *, pit):
    """Rows whose whole filing, and rows whose paid-in capital alone, sit ~1,000x off their neighbours.

    Only filings visible in ``history`` take part, so a later one can resolve an open case
    but never reaches back into an earlier snapshot.
    """
    filings, capital = set(), set()
    for active in _visible_series(history, pit=pit).values():
        periods = sorted(active)

        def screen(item, low, high, skip=(), active=active, periods=periods):
            use = [p for p in periods if active[p][2][item] is not None and active[p][1] not in skip]
            earlier = [[v[item] for v in active[p][3] if v[item] is not None] for p in use]
            return {active[use[i]][1] for i in _outliers([active[p][2][item] for p in use], earlier, low, high)}

        found = screen(0, 500, 2000)
        filings |= found
        # The filing's scale is sound here, so only an exact thousandfold change is a typing
        # error; an increase of, say, 401 times may be a real capital increase.
        capital |= screen(1, 995, 1005, skip=found)
    return filings, capital


def _firm(d, fix_units=False, mapping=None, pit_suspects=None):
    a, history = _whole_filings(d, mapping, with_history=True)
    # Never borrow cells from superseded filings. Only the unit-screen baseline
    # considers the vintage of assets that actually existed on each release date.
    a["_with_assets"] = a.total_assets.notna()
    if pit_suspects is None:
        filings, capital = _unit_suspects(history, pit=False)
        a["unit_suspect_1000"], a["capital_suspect_1000"] = a.index.isin(filings), a.index.isin(capital)
    else:
        for name, ids in zip(("unit_suspect_1000", "capital_suspect_1000"), pit_suspects):
            a[name] = a.notification_id.map(_source_number).isin(ids)
    for _, row in a.loc[a.unit_suspect_1000].iterrows():
        warnings.warn(f"unit_suspect_1000: {row.code} {int(row.year)}Q{int(row.quarter)} ({row['_scope']}); "
                      "monetary fields left missing, not rescaled", UserWarning, stacklevel=3)
    for _, row in a.loc[a.capital_suspect_1000].iterrows():
        warnings.warn(f"capital_suspect_1000: {row.code} {int(row.year)}Q{int(row.quarter)} ({row['_scope']}); "
                      "paid_in_capital left missing, not rescaled", UserWarning, stacklevel=3)
    raw_money = a.columns.intersection([*BALANCE, *FLOWS, "reported_q_revenue"])
    # Object-backed inputs can retain pd.NA even after selecting an equivalent
    # copy. Canonicalize only missing amounts before float arithmetic, never a
    # nonmissing value or a monetary zero.
    for c in raw_money:
        if pd.api.types.is_object_dtype(a[c]):
            a[c] = a[c].where(a[c].notna(), np.nan)
    if a.unit_suspect_1000.any():
        a.loc[a.unit_suspect_1000, raw_money] = np.nan
    if a.capital_suspect_1000.any():
        a.loc[a.capital_suspect_1000, "paid_in_capital"] = np.nan
    if fix_units and a.paid_in_capital.notna().any():
        a = fix_scale(a)
    a["_basis"] = pd.Series([_comparison_key(r) for _, r in a.iterrows()], index=a.index, dtype=object)
    if "scale_fix" in a:
        a["_basis"] = a._basis.where(a.scale_fix.eq(1))   # a heuristic is not evidence
    # Untimed Q1 still identifies the ordinary first-quarter YTD; a Q4 label alone
    # is not a twelve-month interval. External period evidence applies filing-wide;
    # parser evidence from one dated financial statement does not certify another.
    a["_direct_ytd"] = [(pd.isna(r.get("period_start")) or _iso_day(r.get("period_start")) == date(r.year, 1, 1))
                         and (pd.isna(r.get("period_end")) or _iso_day(r.get("period_end")) == quarter_end(r.year, r.quarter).date())
                         for _, r in a.iterrows()]
    ends = a.year.map(lambda y: f"{y:04d}-12-31")
    starts = a.year.map(lambda y: f"{y:04d}-01-01")
    full = a.get("period_start", pd.Series(index=a.index, dtype=object)).eq(starts) & a.get("period_end", pd.Series(index=a.index, dtype=object)).eq(ends)
    intervals = {sec: a.get(f"fy_{sec}_interval", pd.Series(index=a.index, dtype=object)) for sec in ("income", "cashflow")}
    # Old legacy item exports inferred generic dates from the workbook title. They
    # are never evidence of either underlying statement's duration. For other
    # inputs, a supplied per-statement interval narrows an otherwise external
    # global interval. Base the decision per row, not on another row's schema.
    legacy = a.get("source", pd.Series(index=a.index, dtype=object)).isin(["kap_legacy", "kap_legacy_previous"])
    global_fy = full & ~legacy & intervals["income"].isna() & intervals["cashflow"].isna()
    for sec, interval in intervals.items():
        a[f"_fy_{sec}"] = a._direct_ytd & (global_fy | interval.eq(starts + "/" + ends))
    methods = a.get("reported_revenue_method", pd.Series(index=a.index, dtype=object))
    raw = a.get("reported_q_revenue", pd.Series(np.nan, index=a.index))
    numeric = raw.map(lambda v: isinstance(v, (Real, Decimal)) and not isinstance(v, (bool, np.bool_, np.timedelta64)))
    direct = pd.to_numeric(raw.where(numeric), errors="coerce").astype(float)
    interval = pd.Series([_iso_day(r.get("current_3m_start")) == date(r.year, 3 * r.quarter - 2, 1)
                          and _iso_day(r.get("current_3m_end")) == quarter_end(r.year, r.quarter).date() for _, r in a.iterrows()], index=a.index)
    direct = direct.where(methods.eq("reported_3m") & interval & np.isfinite(direct))
    conflict = methods.eq("conflict") | (a.quarter.eq(1) & a.ytd_revenue.notna() & direct.notna() & direct.ne(a.ytd_revenue))
    a["_direct_revenue"] = direct.mask(conflict)
    a["ytd_revenue"] = a.ytd_revenue.mask(conflict)
    # Guard every arithmetic route, including a prior FY used by YTD + FY - YTD,
    # and a Q4 constructed as a difference rather than read as a direct annual TTM.
    optional = ["ytd_operating_profit", "ytd_cfo"]
    a[optional] = _standard_money(a.reindex(columns=optional))   # older standard tables lack these columns
    # An annual workbook without a single date still reports its own YTD amounts. They are
    # shown as reported, but nothing else (a quarter, a TTM, a difference) may rest on them.
    header_only = a.get("period_evidence", pd.Series(index=a.index, dtype=object)).eq("file_header_only") & a.quarter.eq(4) & a._direct_ytd
    for c in optional:
        a[f"_shown_{c}"] = a[c].where(header_only)
    for c in FLOWS:
        if c in a:
            section = "cashflow" if c in _CASHFLOW_ITEMS else "income"
            a[c] = a[c].where(a._direct_ytd & (a.quarter.ne(4) | a[f"_fy_{section}"]))
    a["qi"] = a.year * 4 + a.quarter - 1
    a = a.set_index("qi").reindex(range(int(a.qi.min()), int(a.qi.max()) + 1))
    a["year"] = a.index // 4
    a["quarter"] = a.index % 4 + 1

    def prev_fy(s):
        # Exact previous fiscal year-end, never forward-fill a two-year-old FY.
        return s.reindex(a.index - a.quarter.to_numpy()).set_axis(a.index)

    def compatible(keys, releases):
        return a._basis.notna() & a._basis.eq(keys) & a._release.ge(releases)

    prev_ok = compatible(a._basis.shift(1), a._release.shift(1))
    fy_ok = compatible(prev_fy(a._basis), prev_fy(a._release))
    roll_ok = prev_ok & compatible(a._basis.shift(2), a._release.shift(2)) & compatible(a._basis.shift(3), a._release.shift(3))
    alt_ok = fy_ok & compatible(a._basis.shift(4), a._release.shift(4))

    def quarter_flow(ytd):
        ytd = ytd.astype(float).where(a._direct_ytd.eq(1))
        return ytd.where(a.quarter.eq(1), ytd.diff().where(prev_ok))

    def ttm(ytd, quarter, section="income"):
        ytd = ytd.where(a._direct_ytd.eq(1))
        rolling = quarter.rolling(4, min_periods=4).sum().where(roll_ok)
        alternate = (ytd + prev_fy(ytd) - ytd.shift(4)).where(alt_ok)
        # Prioritise the current filing's FY; no other filing is needed.
        return ytd.where(a.quarter.eq(4) & a[f"_fy_{section}"].eq(True)).combine_first(rolling).combine_first(alternate.where(a.quarter.ne(4)))

    q = {c: quarter_flow(a[c]) for c in FLOWS if c in a}
    q["ytd_revenue"] = a._direct_revenue.combine_first(q["ytd_revenue"])
    # An absent financial field is not a verified zero in cross-filing arithmetic.
    ebit = a.ytd_pretax_income - a.ytd_fin_income - a.ytd_fin_expense
    wc = (a.current_assets - a.cash) - (a.current_liabilities - a.st_debt - a.tax_payable)
    q_dpwc = q["ytd_depreciation"] + q["ytd_wc_change"]
    with_bs = (q["ytd_depreciation"] - wc.diff()).where(prev_ok)
    ytd_dpwc = (a.ytd_depreciation + a.ytd_wc_change).combine_first((a.ytd_depreciation - (wc - prev_fy(wc))).where(fy_ok))

    o = pd.DataFrame({"year": a.year, "quarter": a.quarter, "published": a.pub, "statement_type": a._scope,
                      "publication_date_source": a.publication_date_source, "published_at": a._release.dt.tz_convert("Europe/Istanbul")})
    for c in BALANCE:
        o[c] = a[c]
    o["q_revenue"] = q["ytd_revenue"]
    for name, section in (("operating_profit", "income"), ("cfo", "cashflow")):
        col = f"ytd_{name}"
        o[col] = a[col].combine_first(a[f"_shown_{col}"])
        o[f"q_{name}"] = q[col]
        o[f"ttm_{name}"] = ttm(a[col], q[col], section)
    o["q_net_income"] = q["ytd_net_income_parent"].combine_first(q["ytd_net_income"])
    o["q_dividends_paid"] = q["ytd_dividends_paid"]
    for name in ["revenue", "gross_profit", "pretax_income"]:
        o[f"ttm_{name}"] = ttm(a[f"ytd_{name}"], q[f"ytd_{name}"])
    # Never switch parent and total income for different terms of a single sum.
    o["ttm_net_income"] = ttm(a.ytd_net_income_parent, q["ytd_net_income_parent"]).combine_first(ttm(a.ytd_net_income, q["ytd_net_income"]))
    o["ttm_ebit"] = ttm(ebit, quarter_flow(ebit))
    o["ttm_dep_plus_wc"] = ttm(ytd_dpwc, q_dpwc.combine_first(with_bs), "cashflow")
    o["ttm_capex"] = ttm(a.ytd_capex, q["ytd_capex"], "cashflow")
    o["wc_from_balance_sheet"] = q_dpwc.isna() & with_bs.notna()
    if "period_evidence" in a:
        o["period_evidence"] = a.period_evidence
    o["unit_suspect_1000"] = a.unit_suspect_1000.eq(True)
    o["capital_suspect_1000"] = a.capital_suspect_1000.eq(True)
    # Derived metrics must remain missing even if a formula could otherwise
    # recover one from neighbouring periods. Metadata and the reason survive.
    if o.unit_suspect_1000.any():
        monetary = [c for c in o if c in BALANCE or c.startswith(("q_", "ytd_", "ttm_"))]
        o.loc[o.unit_suspect_1000, monetary] = np.nan
    return o.loc[a._with_assets.eq(True)]


def quarterly_panel(items: pd.DataFrame, fix_units: bool = False, *, published_at: Mapping[int, str | pd.Timestamp] | None = None) -> pd.DataFrame:
    """Build one whole-filing row per (code, year, quarter) with reported assets, in TL.

    Every returned row labels the descriptive ``published`` day actual, date_only or estimate;
    ``published_at`` contains only an evidenced actual instant. An optional notification-ID
    mapping replaces estimates, not later verified evidence. Use quarterly_panel_as_of for PIT.
    Cross-filing arithmetic needs the explicit evidence described in docs/AS_OF_UNITS.md.
    A direct FY needs a documented twelve-month filing or statement interval; a legacy
    workbook title is not proof of a full income or cash-flow statement. Operating
    profit and operating cash flow each have distinct YTD, quarterly and TTM columns.
    Inputs without comparison evidence cannot substantiate cross-report TTM.
    File and archive locations never distinguish copies. A valid optional
    source_sha256 byte digest or a complete, precisely timed canonical record
    can identify a copy, only when all other content and evidence agree.
    A 500–2,000× asset step between neighbouring filings of one scope quarantines the
    outlier: all its money is missing and unit_suspect_1000=True. Neither direction is
    presumed wrong; the visible filings on either side decide, and both sides stay missing
    until one of them can. An exact 1,000× step in paid_in_capital alone blanks only that
    field (capital_suspect_1000=True). Nothing is rescaled or used as a baseline. The optional
    legacy cross-history scale estimate for other filings is not point-in-time.
    """
    return _quarterly_build(items, fix_units, published_at)


def _quarterly_build(items, fix_units, published_at, pit_suspects=None):
    mapping = _publication_map(published_at)
    if mapping and not items.empty and "notification_id" not in items:
        raise ValueError("notification_id is required to apply a publication timestamp mapping")
    if items.empty:
        return pd.DataFrame()
    if "code" not in items or not items.code.map(lambda v: isinstance(v, str) and bool(v.strip())).all():
        raise ValueError("missing company identity in standard items")
    if "notification_id" in items:
        tagged = items.loc[items.notification_id.notna(), ["notification_id", "code", "year", "quarter"]].copy()
        tagged["notification_id"] = tagged.notification_id.map(_source_number)
        if tagged.drop_duplicates().notification_id.duplicated().any():
            raise ValueError("one notification has conflicting company or period")
    parts = []
    for code, d in items.groupby("code", sort=True):
        p = _firm(d, fix_units, mapping, pit_suspects)
        p.insert(0, "code", code)
        parts.append(p)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)


def quarterly_panel_as_of(
    filings: pd.DataFrame, published_at: Mapping[int, str | pd.Timestamp] | None = None, cutoff: str | pd.Timestamp | None = None,
    *, allow_estimated_publication: bool = False,
) -> pd.DataFrame:
    """Build a quarterly snapshot from identifiable, explicitly scaled TL filings.

    Uses :func:`filings_as_of` first. Return one date-only quarterly panel
    for the inclusive cutoff, not a series of historical vintages. Every
    supplied notification needs a verified timestamp unless estimates are explicitly allowed; naive times are
    Istanbul local time. A future filing cannot affect the chosen vintage.

    Supply standard item rows with ``code``, the filing identity columns and
    a positive finite ``unit_to_tl`` per selected row (1 for already-normalized
    TL, 1,000 for raw thousand-TL). Only the selected row's unit scales its
    returned amounts. An earlier visible vintage's unit can substantiate the
    asset-unit quarantine, never a financial fill. No future unit is consulted.
    Select one known, consistently labeled statement scope per company
    across periods. Missing units, unknown scopes, ambiguous ties and
    nonfinite monetary values are errors; missing financial cells stay
    missing under the ordinary quarterly/TTM conventions.

    This path never calls the cross-history unit heuristic or inherits an
    older filing's missing fields. No units or currency are inferred. Estimated
    times do not substantiate cross-filing quarterly differences or TTM.
    """
    if "code" not in filings:
        raise ValueError("quarterly_panel_as_of requires the standard item 'code' column")
    selected, history = _vintages_as_of(filings, published_at, cutoff, allow_estimated_publication)
    if selected.empty:
        return quarterly_panel(selected, fix_units=False)
    missing = {"unit_to_tl", "total_assets"}.difference(selected)
    if missing:
        raise ValueError(f"missing standard filing fields: {sorted(missing)}")

    known_scope = selected.statement_type.notna()   # canonicalized by filings_as_of
    if not known_scope.all():
        ids = selected.loc[~known_scope, "notification_id"].tolist()
        raise ValueError(f"unknown statement_type for notification(s) {ids}")
    scopes = selected.statement_type.groupby(selected.code, observed=True).nunique()
    if scopes.gt(1).any():
        raise ValueError(f"select one statement_type across periods for: {scopes[scopes.gt(1)].index.tolist()}")
    _check_periods(selected)

    evidence = selected.unit_to_tl
    scalar_units = evidence.map(
        lambda value: isinstance(value, (str, Real, Decimal)) and not isinstance(value, (bool, np.bool_, np.timedelta64))
    )
    multipliers = pd.to_numeric(evidence.astype(object).where(scalar_units), errors="coerce")
    valid = multipliers.notna() & np.isfinite(multipliers) & multipliers.gt(0)
    if not valid.all():
        ids = selected.loc[~valid, "notification_id"].tolist()
        raise ValueError(f"unit_to_tl must be a finite positive multiplier for notification(s) {ids}")

    amounts = BALANCE + FLOWS + (["reported_q_revenue"] if "reported_q_revenue" in selected else [])
    items = _standard_money(selected.reindex(columns=amounts))
    with np.errstate(over="ignore", invalid="ignore"):
        normalized = items.mul(multipliers, axis=0)
    invalid = (normalized.notna() & ~np.isfinite(normalized)).any(axis=1)
    if invalid.any():
        ids = selected.loc[invalid, "notification_id"].tolist()
        raise ValueError(f"nonfinite converted monetary items for notification(s) {ids}")

    meta = ["code", "year", "quarter", "source", "statement_type", "notification_id", "published", "published_at", "publication_date_source", "publication_not_before",
            "period_start", "period_end", "fy_income_interval", "fy_cashflow_interval", "period_evidence", "measurement_basis", "comparison_scope", "comparison_ref",
            "current_3m_start", "current_3m_end", "reported_revenue_method"]
    identity = selected.reindex(columns=meta)
    if "period_evidence" not in selected:
        identity = identity.drop(columns="period_evidence")
    suspect_ids = [set(history.loc[history.index.isin(rows), "notification_id"].map(_source_number)) for rows in _unit_suspects(history, pit=True)]
    return _quarterly_build(pd.concat([identity, normalized], axis=1), False, None, suspect_ids)
