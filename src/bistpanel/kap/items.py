"""Map parsed KAP statement lines to a fixed set of standard items.

Balance-sheet items are period-end stocks. Income-statement and cash-flow items are
year-to-date (YTD) flows, as reported; :mod:`bistpanel.panel` turns them into quarterly and TTM figures.
All values are in TL.

Line labels changed across templates and companies, so each item is matched with a small set of
regular expressions. Improving these rules (and adding sector-specific templates) is one of the
easiest ways to contribute: see CONTRIBUTING.md.
"""
from __future__ import annotations

import re
import unicodedata
import warnings
from calendar import monthrange
from datetime import date
from numbers import Integral, Real

import numpy as np
import pandas as pd

from .._text import ascii_upper, norm_label, number_status


def _header_key(value):
    """Compare supported Turkish template labels without case/composition artifacts."""
    return ascii_upper(unicodedata.normalize("NFC", str(value)))


_DATE = r"(\d{2}\.\d{2}\.\d{4})"
_FLOW_LABEL = re.compile(r"(CARI|ONCEKI) DONEM(?: (.*))?")
_FLOW_MONTHS = {
    "OCAK": 1, "SUBAT": 2, "MART": 3, "NISAN": 4, "MAYIS": 5, "HAZIRAN": 6,
    "TEMMUZ": 7, "AGUSTOS": 8, "EYLUL": 9, "EKIM": 10, "KASIM": 11, "ARALIK": 12,
}
_FLOW_MONTH_NAME = "|".join(_FLOW_MONTHS)
_NUMERIC_FLOW_DATE = r"(?:\d{8}|\d{1,2}\s*[./]\s*\d{1,2}(?:\s*[./]\s*\d{4})?)"
_TEXT_FLOW_DATE = rf"\d{{1,2}}\s+(?:{_FLOW_MONTH_NAME})\s+\d{{4}}"
_FLOW_DATE_TOKEN = rf"(?:{_NUMERIC_FLOW_DATE}|{_TEXT_FLOW_DATE})"
_FLOW_RANGE = re.compile(rf"(?P<start>{_FLOW_DATE_TOKEN})\s*[-–—/]\s*(?P<end>{_FLOW_DATE_TOKEN})")


def _flow_date(value, default_year=None):
    """Parse one complete date token; only a range start may inherit its end's year."""
    text = _header_key(value)
    match = re.fullmatch(r"(\d{2})(\d{2})(\d{4})", text)
    if match:
        day, month, year = (int(part) for part in match.groups())
    else:
        match = re.fullmatch(r"(\d{1,2})\s*[./]\s*(\d{1,2})(?:\s*[./]\s*(\d{4}))?", text)
        if match:
            day, month = int(match[1]), int(match[2])
            if match[3] is None and default_year is None:
                return None
            year = int(match[3] or default_year)
        else:
            match = re.fullmatch(rf"(\d{{1,2}})\s+({_FLOW_MONTH_NAME})\s+(\d{{4}})", text)
            if not match:
                return None
            day, month, year = int(match[1]), _FLOW_MONTHS[match[2]], int(match[3])
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _flow_window(label, role, year, quarter):
    """Return (not contradictory, explicit interval) for one calendar YTD column.

    Numeric separators, compact dates and Turkish month names are presentation variants,
    not permission to ignore a contradictory start/end or an incomplete two-digit year.
    """
    match = _FLOW_LABEL.fullmatch(_header_key(label))
    if not match or match[1] != role or not year or not quarter or not 1 <= quarter <= 4 or not 1 <= year <= 9999:
        return False, None
    if not match[2]:
        return True, None  # ordinal template header: no evidence of a twelve-month span
    year, quarter = int(year), int(quarter)
    expected_end = date(year, 3 * quarter, monthrange(year, 3 * quarter)[1])
    # Some workbooks retain the date separator after a yearless start: 01.01.-30.06.2009.
    period = re.sub(r"(?<=\d)[./](?=\s*[-–—])", "", match[2])
    interval = _FLOW_RANGE.fullmatch(period)
    if interval:
        end = _flow_date(interval["end"])
        start = _flow_date(interval["start"], end.year) if end else None
        ok = start == date(year, 1, 1) and end == expected_end
        return ok, f"{start.isoformat()}/{end.isoformat()}" if ok else None
    return _flow_date(period) == expected_end, None


# Additional evidence for strict reported totals, not a second currency converter.
_EVIDENCE = ["verified_current_tl", "current_tl_status", "verified_previous_tl", "previous_tl_status"]


def _tl_observation(raw, normalized, proven, *, token=None):
    """Describe an A0 parser amount; a zero is not exempt from the proof requirement."""
    if np.isnan(raw):
        return np.nan, number_status(token, raw)
    if not proven:
        return np.nan, "unverified_unit"
    if not np.isfinite(normalized):
        return np.nan, "nonfinite"
    return normalized, "ok"


#: Standard items and their meaning. Keys starting with ``ytd_`` are year-to-date flows.
ITEMS: dict[str, str] = {
    "total_assets": "Toplam varlıklar / total assets",
    "current_assets": "Dönen varlıklar / current assets",
    "current_liabilities": "Kısa vadeli yükümlülükler / current liabilities",
    "cash": "Nakit ve nakit benzerleri / cash and equivalents",
    "st_debt": "Short-term financial debt (incl. current portion of long-term debt)",
    "lt_debt": "Long-term financial debt",
    "tax_payable": "Dönem karı vergi yükümlülüğü / current tax payable",
    "parent_equity": "Ana ortaklığa ait özkaynaklar / equity attributable to parent",
    "total_equity": "Toplam özkaynaklar / total equity",
    "minority_interest": "Kontrol gücü olmayan paylar / non-controlling interests",
    "retained_earnings": "Geçmiş yıllar karları / retained earnings (prior years)",
    "net_income_bs": "Net dönem karı (balance-sheet line)",
    "paid_in_capital": (
        "Ödenmiş sermaye / paid-in capital (nominal TL, not a legal share count; "
        "BIST quotes share prices per 1 TL of nominal value)"
    ),
    "ppe": "Maddi duran varlıklar / property, plant and equipment",
    "intangibles": "Maddi olmayan duran varlıklar / intangible assets",
    "ytd_revenue": "Hasılat / revenue",
    "ytd_operating_profit": "Esas faaliyet karı (zararı) / operating profit or loss",
    "ytd_cfo": "İşletme faaliyetlerinden nakit akışları / cash flow from operating activities",
    "ytd_gross_profit": "Brüt kar / gross profit",
    "ytd_pretax_income": "Sürdürülen faaliyetler vergi öncesi karı / pre-tax income",
    "ytd_net_income_parent": "Ana ortaklık payları / net income attributable to parent",
    "ytd_net_income": "Dönem karı / net income",
    "ytd_fin_income": "Finansman gelirleri / financial income",
    "ytd_fin_expense": "Finansman giderleri / financial expense",
    "ytd_depreciation": "Amortisman / depreciation and amortisation (cash-flow statement)",
    "ytd_wc_change": "İşletme sermayesindeki değişim / working-capital change (cash-flow statement)",
    "ytd_capex": "Maddi ve maddi olmayan duran varlık alımları / capex (negative)",
    "ytd_dividends_paid": "Ödenen temettüler / dividends paid to parent shareholders (positive)",
}

_SHORT = {  # internal short names used by the matching rules -> public names
    "ta": "total_assets", "ac": "current_assets", "lc": "current_liabilities", "cash": "cash",
    "stdebt": "st_debt", "ltdebt": "lt_debt", "taxp": "tax_payable", "oz": "parent_equity",
    "toz": "total_equity", "mi": "minority_interest", "re1": "retained_earnings", "re2": "net_income_bs",
    "ps": "paid_in_capital", "ppe": "ppe", "intg": "intangibles", "c_sat": "ytd_revenue",
    "c_op": "ytd_operating_profit", "c_cfo": "ytd_cfo",
    "c_bk": "ytd_gross_profit", "c_pt": "ytd_pretax_income", "c_nk": "ytd_net_income_parent",
    "c_nkt": "ytd_net_income", "c_fi": "ytd_fin_income", "c_fe": "ytd_fin_expense",
    "c_dp": "ytd_depreciation", "c_wc": "ytd_wc_change", "c_capex": "ytd_capex", "c_div": "ytd_dividends_paid",
}


_REVENUE = r"^(?:Satış Gelirleri|Hasılat|Satışlar|Net Satışlar)$"


def check_balance(lines: pd.DataFrame, tol: float = 0.01, *, include_ok: bool = False) -> pd.DataFrame:
    """Audit current balance sheets on raw parsed HTML or legacy statement lines.

    Return exceptions per filing. A mismatch exceeds tol times absolute assets.
    Missing components are unknown, never zero. Use include_ok for coverage counts.
    Split mixed template batches before calling.
    """
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("tol must be finite and non-negative")
    keys = ["codes", "notification_id"] if "notification_id" in lines else ["code", "source_file"]
    keys += ["year", "quarter", "statement_type"]
    columns = [*keys, "total_assets", "total_liabilities", "total_equity", "difference", "status"]
    if lines.empty:
        return pd.DataFrame(columns=columns)
    if lines[keys[:2]].isna().any().any():
        raise ValueError("missing filing identity, check for mixed templates")
    out = []
    for identity, group in lines.groupby(keys, sort=False, dropna=False, observed=True):
        balance = group.loc[group.section == "balance"]
        labels = balance.label.map(lambda s: ascii_upper(norm_label(s)).replace(" ", ""))
        conflict = False

        def amount(*names, balance=balance, labels=labels):
            nonlocal conflict
            entries = balance.loc[labels.isin(names), "current"].dropna().unique()
            if len(entries) > 1:
                conflict = True
            return float(entries[0]) if len(entries) == 1 else np.nan

        assets = amount("TOPLAMVARLIKLAR", "AKTIFTOPLAMI", "VARLIKLARTOPLAMI")
        equity = amount("TOPLAMOZKAYNAKLAR", "OZKAYNAKLAR")
        total = amount("TOPLAMYUKUMLULUKLER", "YUKUMLULUKLER")
        short = amount("TOPLAMKISAVADELIYUKUMLULUKLER", "KISAVADELIYUKUMLULUKLER")
        long = amount("TOPLAMUZUNVADELIYUKUMLULUKLER", "UZUNVADELIYUKUMLULUKLER")
        limit = tol * abs(assets)
        if np.isnan(total):
            total = short + long
        elif abs(total - (short + long)) > limit:
            conflict = True
        difference = assets - total - equity
        if conflict:
            status = "conflict"
        elif not np.isfinite(difference):
            status = "missing"
        else:
            status = "mismatch" if abs(difference) > limit else "ok"
        if include_ok or status != "ok":
            out.append([*identity, assets, total, equity, difference, status])
    return pd.DataFrame(out, columns=columns)


def reported_revenue(long: pd.DataFrame) -> pd.DataFrame:
    """Return reported TL revenue per HTML filing without mixing report vintages.

    Pass parsed HTML lines. Q1 YTD is itself one quarter. Never infer a missing
    quarter by subtracting amounts reported in different purchasing power.
    A filing with conflicting revenue rows keeps empty values and method "conflict";
    the other filings are still returned.
    """
    keys = ["codes", "notification_id", "year", "quarter", "statement_type"]
    filings = long[keys].drop_duplicates()
    income = long.loc[long.section == "income"]
    records = []
    for identity, group in income.groupby(keys, sort=False, dropna=False):
        rows = group.loc[group.label.map(norm_label).str.fullmatch(_REVENUE, na=False)]
        columns = _candidate_columns(group, "current")
        rows = _without_zero_templates(rows, columns)
        conflict = len(rows[columns].drop_duplicates()) > 1
        if conflict:
            warnings.warn("ytd_revenue: conflicting financial candidate rows; left missing", UserWarning, stacklevel=2)
        amounts = [np.nan, np.nan] if conflict or rows.empty else list(rows[["current", "current_3m"]].iloc[0])
        records.append([*identity, *amounts, conflict])
    values = pd.DataFrame(records, columns=[*keys, "current", "current_3m", "_candidate_conflict"])
    result = filings.merge(values, how="left", on=keys, validate="one_to_one")
    first = result.quarter.eq(1) & result.current_3m.isna() & result.current.notna()
    result["method"] = np.where(result.current_3m.notna(), "reported_3m", "missing")
    result.loc[first, "current_3m"] = result.loc[first, "current"]
    result.loc[first, "method"] = "q1_ytd"
    result.loc[result.pop("_candidate_conflict").eq(True), "method"] = "conflict"
    return result.rename(columns={"current": "ytd_revenue", "current_3m": "q_revenue"})


_MONEY_COLUMNS = ("current", "previous", "current_3m", "previous_3m")


def _candidate_columns(source, col):
    # The parsed HTML schema includes optional 3m columns even in two-column
    # tables. Only an observed amount or its stated physical dates activate one.
    return [k for k in dict.fromkeys((*_MONEY_COLUMNS, col)) if k in source and (
        not k.endswith("_3m") or k == col or source[k].notna().any()
        or any(t in source and source[t].notna().any() for t in (k + "_start", k + "_end"))
    )]


def _without_zero_templates(rows, columns):
    if len(rows) < 2:
        return rows
    values = rows[columns]
    # A missing value is not zero; nor is a boolean. Never count a note, row
    # number, scale, accession or unit-status flag as a financial value.
    def literal_zero(v):
        return isinstance(v, Real) and not isinstance(v, (bool, np.bool_)) and v == 0

    zero = values.eq(0).fillna(False).all(axis=1)
    for idx in np.flatnonzero(zero.to_numpy()):
        zero.iloc[idx] = all(literal_zero(v) for v in values.iloc[idx])
    return rows.loc[~zero]


def _unread(rows, col):
    """Cells that hold something the parser refused. They are not blank, so they still compete."""
    status = f"{col}_tl_status"
    if status not in rows:
        return pd.Series(False, index=rows.index)
    # A row outside the known layouts is a possible boundary, not an amount of its label.
    return rows[col].isna() & ~rows[status].isin(["missing", "unrecognized_layout"]).astype(bool)


def _candidate_value(source, rows, col, item):
    # A blank cell offers no amount for this column, whatever its neighbour holds. Only
    # the column being read can contradict it; the comparative column is judged on its own.
    unread = _unread(rows, col)
    rows = rows.loc[rows[col].notna() | unread]
    if len(rows) > 1:
        rows = _without_zero_templates(rows, _candidate_columns(source, col))
        if unread.loc[rows.index].any() or rows[col].nunique() > 1:
            warnings.warn(f"{item}: conflicting financial candidate rows ({col}); left missing", UserWarning, stacklevel=3)
            return np.nan
    return rows[col].iloc[0] if len(rows) and pd.notna(rows[col].iloc[0]) else np.nan


def _states_amount(rows, col):
    """A nonzero or refused amount, as opposed to a blank or zero template line."""
    return bool((rows[col].notna() & rows[col].ne(0)).any() or _unread(rows, col).any())


def _gross_profit(gel, keys, col):
    gross = r"BRUT KAR(?:I)?(?: *\( *ZARAR(?:I)? *\)| */ *ZARAR(?:I)?| VEYA ZARAR(?:I)?)?"
    total = gel.loc[keys.str.fullmatch(gross)]
    trading = gel.loc[keys.str.fullmatch(r"TICARI FAALIYETLERDEN " + gross)]
    finance = gel.loc[keys.str.fullmatch(r"FINANS SEKTORU FAALIYETLERINDEN " + gross)]
    if total.empty or not (_states_amount(total, col) or _states_amount(trading, col)):
        # Without a total line the trading subtotal stands for it only if there is no other part;
        # nor is a zero template the total beside a financial-sector amount.
        value = _candidate_value(gel, trading if total.empty else total, col, "ytd_gross_profit")
        if pd.notna(value) and _states_amount(finance, col):
            warnings.warn(f"ytd_gross_profit: financial-sector subtotal without a total ({col}); left missing", UserWarning, stacklevel=3)
            return np.nan
        return value
    if _states_amount(total, col):
        return _candidate_value(gel, total, col, "ytd_gross_profit")
    # The full total is an unfilled template line. The trading subtotal equals it only
    # when the financial-sector line adds nothing of its own.
    value = _candidate_value(gel, trading, col, "ytd_gross_profit")
    if pd.notna(value) and _states_amount(finance, col) and _candidate_value(gel, finance, col, "ytd_gross_profit") != value:
        warnings.warn(f"ytd_gross_profit: blank total beside trading and financial-sector subtotals ({col}); left missing",
                      UserWarning, stacklevel=3)
        return np.nan
    return value


def _revenue(gel, col):
    # The 2009-2013 workbook puts the whole P&L under "Kapsamlı Gelir Tablosu". HTML
    # filings keep separate statements, as does reported_revenue.
    html = any(k in gel and gel[k].notna().any() for k in ("codes", "notification_id"))
    source = gel.loc[gel.section.eq("income")] if html else gel
    return _candidate_value(source, source.loc[source.k.str.fullmatch(_REVENUE)], col, "ytd_revenue")


def _first(d, rx, col, after=None, before=None):
    x = d
    if after is not None:
        x = x[x.row > after]
    if before is not None:
        x = x[x.row < before]
    m = x[x.k.str.contains(rx, regex=True)]
    return _candidate_value(x, m, col, "standard item")


# Full-label matches, not "contains": finance-before-tax, operating cash before
# interest/tax, notes and investing subtotals are different financial measures.
_BIPOLAR = r" *(?:\( *ZARARI *\)|/ *ZARARI)"
# One numeric note, not an arbitrary parenthesis, year or qualifying subtitle.
_NOTE_DIGITS = r"[1-9][0-9]{0,2}"
_NOTE_NO = rf"(?:(?:DIPNOT|NOT) *:? *)?{_NOTE_DIGITS}"
_SUP_NOTE = r"[¹²³⁴⁵⁶⁷⁸⁹][⁰¹²³⁴⁵⁶⁷⁸⁹]{0,2}"
_OP_NOTE = rf"(?: +{_NOTE_NO}| *\[ *{_NOTE_NO} *\]| *\( *{_NOTE_NO} *\)| *{_SUP_NOTE})"
# HTML flattens <sup>3</sup> to a separate token; a workbook may retain ³.
# Match only one 1–3 digit marker after a colon, never a year or a qualifier.
_OP_END = rf"(?:{_OP_NOTE}? *:?| *:{_OP_NOTE})"
_OPERATING_PROFIT = re.compile(
    rf"ESAS FAALIYET (?:KARI(?:{_BIPOLAR})?|(?P<loss_only>ZARARI)){_OP_END}"
    rf"|FAALIYET KARI{_BIPOLAR}{_OP_END}"
)
_CFO = re.compile(r"(?:A[.)] *)?ISLETME FAALIYETLERINDEN (?:NAKIT AKISLARI|(?:KAYNAKLANAN|SAGLANAN) NET NAKIT)")

# New equivalents are intentionally legacy-Excel-only. In HTML an empty
# operating/investing heading can disappear from long output; even an "A."
# on a newly spelled amount must not silently change the historical matcher.
_CFO_ACTIVITY = r"(?:ISLETME FAALIYETLERINDEN|ESAS FAALIYETLERDEN)"
_CFO_AMOUNT = r"(?:NET )?NAKIT(?: AKISLARI)?"
_CFO_USED = r" *(?:/ *)?\( *KULLANILAN *\)"
_CFO_SOURCE = rf"(?:KAYNAKLANAN|SAGLANAN)(?:{_CFO_USED} {_CFO_AMOUNT}| {_CFO_AMOUNT}(?:{_CFO_USED})?)"
_LEGACY_CFO = re.compile(rf"(?:A[.)] *)?{_CFO_ACTIVITY} (?:(?:NET )?NAKIT AKISLARI|{_CFO_SOURCE}) *:?")
_OTHER_CASH_BLOCK = re.compile(rf"(?P<ordinal>[BC][.)] *)?(?:YATIRIM|FINANSMAN) FAALIYETLERI(?:NDEN (?:(?:NET )?NAKIT AKISLARI|{_CFO_SOURCE}))? *:?")
_OPERATING_CASH_BLOCK = re.compile(r"(?P<ordinal>A[.)] *)?(?:ISLETME FAALIYETLERI|ESAS FAALIYETLERI?) *:?")


def _legacy_cash_origin(section):
    """Positive original-workbook identity; absent HTML columns are not proof."""
    from .legacy import PERIOD_TO_QUARTER

    keys = ["source_file", "code", "year", "quarter", "period"]
    if not set(keys).issubset(section):
        return False
    if any(k in section and section[k].notna().any() for k in ("codes", "notification_id", "distribution_region", "current_3m", "previous_3m")):
        return False
    identities = section[keys].drop_duplicates()
    if len(identities) != 1:
        return False
    path, code, raw_year, raw_quarter, period = identities.iloc[0]
    if not all(isinstance(x, str) and x.strip() for x in (path, code, period)):
        return False
    name = path.replace("\\", "/").rsplit("::", 1)[-1].rsplit("/", 1)[-1].upper()
    # Both KAP formats may be named .xls. Legacy archive members carry MT_<code>
    # plus the old title's period, year and issuer, not an HTML notification ID.
    if not re.fullmatch(r"MT_" + re.escape(code.strip().upper()) + r"\.XLSX?", name):
        return False
    try:
        return _source_number(raw_year) <= 9999 and PERIOD_TO_QUARTER.get(period) == _source_number(raw_quarter)
    except ValueError:
        return False


# Deliberately wider than _LEGACY_CFO: any other operating total is recognized to
# question the first one, even when its spelling alone would not earn a value.
_ACTIVITY_CASH = re.compile(r"\bFAA?L\w*.*NAKIT|NAKIT.*\bFAA?L")
_OPERATING_NAME = re.compile(r"\b(?:ISLETME|ESAS|ANA)\b")
# Steps and parts of the operating section. "... oluşan nakit" is the 2009 template's own step
# before payments; receipts and payments belong to the direct method.
_CASH_COMPONENT = re.compile(
    r"DURDURUL|SINIF|DIGER|ONCE|SATILMAK|DUZELT|MUTABAKAT|SERMAYE|OLUSAN|ODE(?:NEN|ME)|TAHSIL|(?<!NET )NAKIT (?:GIRISLERI|CIKISLARI)\b"
)
# Wording of a result, even where a component word stands beside it.
_CASH_RESULT = re.compile(r"GIRISLERI ?/? ?\( ?CIKISLARI|NET NAKIT|SAGLANAN|KAYNAKLANAN|KULLANILAN|ELDE EDILEN|OLUSAN")
_CASH_PART = re.compile(r"DURDURUL|SINIF|DIGER|ONCE\b|ONCESI|SERMAYE")
_CASH_HEADING_TOTAL = re.compile(rf"(?:A *[.)] *)?{_CFO_ACTIVITY} (?:NET )?NAKIT AKISLARI *:?")
_NEXT_CASH_BLOCK = re.compile(r"(?P<ordinal>\(?(?:[BC]|II|III|2|3) *[-.)]+ *)?(?:YATIRIM|FINANSMAN) FAA?L")
_PAYMENT = re.compile(r"ODE(?:NEN|ME|NMIS)|FAIZ|VERGI|TEMETTU|KAR PAYI|ALINAN|TAHSIL|KIDEM")


def _final_operating_cash(section, labels, col, seed):
    """Settle several operating cash totals of one statement by arithmetic, not by wording.

    Workbooks print "cash from operations, interest/tax/severance paid, actual total", or the
    actual total above its components. A total is final if the printed rows lead from one to
    the other. Returns None when nothing questions the ordinary reading, NaN when totals
    differ and no sequence of rows explains them.
    """
    verified, status = f"verified_{col}_tl", f"{col}_tl_status"
    other = "verified_previous_tl" if col == "current" else "verified_current_tl"
    if verified not in section or status not in section or not labels.str.fullmatch(seed, na=False).any():
        return None
    comparative = section[other] if other in section else pd.Series(np.nan, index=section.index)
    totals, items = [], []  # (position, amount or None, strong, heading on top, step), (position, amount or None)
    for at, (label, amount, state, beside) in enumerate(zip(labels, section[verified], section[status], comparative)):
        blank = state == "missing"
        usable = state == "ok" and pd.notna(amount)
        if (block := _NEXT_CASH_BLOCK.match(label)) and (block["ordinal"] or not _PAYMENT.search(label)) and (blank or "NAKIT" in label):
            if totals:
                break
            continue
        absent = blank and (pd.isna(beside) or beside == 0)
        if absent or (usable and amount == 0 and (pd.isna(beside) or beside == 0)):
            continue  # a heading or an unfilled template line
        if _ACTIVITY_CASH.search(label) and not re.search(r"\b(?:YATIRIM|FINANSMAN) FAA?L", label):
            part = bool(_CASH_COMPONENT.search(label))
            named = bool(_OPERATING_NAME.search(label))
            # Only a heading with nothing above it is the total of what follows.
            on_top = not items and not totals and bool(_CASH_HEADING_TOTAL.fullmatch(label))
            step = part and bool(_CASH_PART.search(label) or not _CASH_RESULT.search(label))
            totals.append((at, amount if usable else None, named and not part, on_top, step))
        elif not blank:
            items.append((at, amount if usable else None))
    def between(low, high):
        amounts = [v for at, v in items if low < at < high]
        return None if any(v is None for v in amounts) else sum(amounts)

    def leads(start, stop, goal):
        """The rows after total ``start`` (up to ``stop``) turn it into ``goal``."""
        moved = between(start[0], stop) if start[1] else None
        if not moved or goal is None:
            return False
        # Printed figures are rounded to the reporting unit.
        unit = 1000.0 if all(v % 1000 == 0 for v in (start[1], moved, goal)) else 1.0
        return abs(start[1] + moved - goal) <= min(2 * unit, max(2.0, 0.01 * max(abs(start[1]), abs(goal))))

    # Below a total, a payment or partial step moves it, unless the rows already lead to that line.
    kept = []
    for total in totals:
        if total[4] and any(t[2] for t in kept):
            base = next((t for t in reversed(kept) if t[1] is not None), None)
            if base is None or not leads(base, total[0], total[1]):
                items.append(total[:2])
                continue
        kept.append(total)
    totals = kept
    strong = [t for t in totals if t[2]]
    if not strong or (len(totals) == 1 and strong[0][1] is None):
        return None  # a single refused total has its own, more precise reason

    first, end = strong[0], len(labels)
    later = [t for t in totals if t[0] > first[0]]
    # The actual total printed on top: a later subtotal plus the remaining rows confirms it.
    if first[1] is not None and any(t[1] is not None and t[1] != first[1] and leads(t, end, first[1]) for t in later):
        return first[1]
    # Otherwise walk down. An unnamed or component line takes part only if the rows lead to it.
    here, proven, moved_on = first, first[1] is not None, False
    for total in later:
        if total[1] is not None and total[1] == here[1]:
            here = total
        elif leads(here, total[0], total[1]):
            here, moved_on = total, True
        elif total[2] or not first[3]:
            here, proven = total, False
    if first[3] and first[1] is not None and proven and not moved_on:
        return None  # nothing below disputes the stated total
    if first[3] and first[1] is not None or not proven:
        why = "several operating cash totals do not reconcile"
        if any(t[1] is None for t in strong):
            why = "an operating cash total is blank, unparseable or unverified in this column"
        warnings.warn(f"ytd_cfo: conflicting reported total; {why} ({col}); left missing", UserWarning, stacklevel=4)
        return np.nan
    return here[1] if moved_on else None


def _reported_cfo(section, col):
    if section.empty:
        return np.nan
    labels = section.label.map(_header_key)
    original = labels.str.fullmatch(_CFO, na=False)
    new = labels.str.fullmatch(_LEGACY_CFO, na=False) & ~original
    legacy = _legacy_cash_origin(section)
    if any(k in section and section[k].notna().any() for k in ("codes", "notification_id", "distribution_region")):
        return _reported_total(section, _CFO, col, "ytd_cfo")
    if not legacy or not new.any():
        # The file name decides which spellings earn a value, never whether totals must agree.
        final = _final_operating_cash(section, labels, col, _LEGACY_CFO if legacy else _CFO)
        return _reported_total(section, _CFO, col, "ytd_cfo") if final is None else final
    if labels.str.fullmatch(_OTHER_CASH_BLOCK, na=False).any():
        # A blank unnumbered investing/financing total is a heading; a filled
        # unnumbered line is not proof of a block change. Malformed is not blank.
        amounts = [k for k in _MONEY_COLUMNS if k in section]
        blank = section[amounts].isna().all(axis=1)
        for role in ("current", "previous"):
            status = f"{role}_tl_status"
            if status in section:
                blank &= section[status].eq("missing").fillna(False)
        keep = []
        blocked = False
        for label, empty, is_new in zip(labels, blank, new):
            other = _OTHER_CASH_BLOCK.fullmatch(label)
            operating = _OPERATING_CASH_BLOCK.fullmatch(label)
            if other and (other["ordinal"] or empty):
                blocked = True
            elif (operating and (operating["ordinal"] or empty)) or (re.match(r"A[.)]", label) and _LEGACY_CFO.fullmatch(label)):
                blocked = False
            keep.append(not (blocked and is_new))
        section, labels = section.loc[keep], labels.loc[keep]
    final = _final_operating_cash(section, labels, col, _LEGACY_CFO)
    if final is not None:
        return final
    # Keep the reported sign; "(Kullanılan)" is not a second numeric minus.
    return _reported_total(section, _LEGACY_CFO, col, "ytd_cfo")



def _reported_total(section, pattern, col, item):
    if section.empty:
        return np.nan
    # Do not strip leading sub-item markers. Remember which exact total was a
    # loss-only label: an unsigned positive magnitude cannot establish a sign.
    def label_kind(label):
        m = pattern.fullmatch(_header_key(label).replace("Â", "A"))
        return None if m is None else (m.lastgroup or "signed")

    kinds = section.label.map(label_kind)
    selected = kinds.notna()
    matched = section.loc[selected].assign(total_kind=kinds[selected])
    if matched.empty:
        return np.nan
    verified, status = f"verified_{col}_tl", f"{col}_tl_status"
    if verified not in matched or status not in matched:
        reason = "no explicit TL-unit evidence; reparse original statement"
    else:
        if matched[status].eq("unparseable").any():
            reason = "unparseable nonempty reported total; cannot exclude conflicting evidence"
        elif not matched[status].isin(["ok", "missing"]).all():
            reason = "unverified unit or period, or conflicting/nonfinite reported total"
        else:
            ok_rows = matched[matched[status].eq("ok")]
            non_ok_values = matched.loc[matched[status].ne("ok"), verified].dropna()
            if not non_ok_values.empty:
                reason = "inconsistent unit status for reported total"
            elif ok_rows.empty:
                return np.nan
            elif not ok_rows[verified].map(lambda v: isinstance(v, Real) and not isinstance(v, (bool, np.bool_)) and np.isfinite(v)).all():
                reason = "inconsistent ok status with missing or nonfinite value"
            else:
                # Eligibility and signed-value/status coherence above must be checked
                # before dropping any candidate, including a broken ok+NaN template.
                cols = _candidate_columns(section, col)
                # Even inconsistent precomputed long tables cannot suppress a nonzero
                # verified amount by presenting raw zeroes in every period.
                cols += [k for k in ("verified_current_tl", "verified_previous_tl") if k in ok_rows]
                ok_rows = _without_zero_templates(ok_rows, cols)
                if ok_rows.empty:
                    return np.nan
                values = ok_rows[verified].unique()
                if len(values) != 1:
                    reason = "conflicting reported total"
                elif values[0] > 0 and ok_rows.total_kind.eq("loss_only").any():
                    reason = "ambiguous sign for positive amount on loss-only label"
                else:
                    return values[0]
    # A batch user needs to find the filing, without logging its values or local file paths.
    keys = ("codes", "notification_id") if "notification_id" in section else ("code", "year", "quarter")
    origin = ", ".join(f"{key}={section[key].iloc[0]}" for key in keys if key in section)
    where = f" ({origin})" if origin else ""
    warnings.warn(f"{item}{where}: {reason} ({col}); left missing", UserWarning, stacklevel=3)
    return np.nan


def _rowpos(d, rx):
    m = d[d.k.str.contains(rx, regex=True)]
    return m.row.iloc[0] if len(m) else None


# Work with the physical sequence: the same ownership labels occur again under OCI.
# An unrelated item/header ends the allocation block; a statement's name alone proves nothing.
_PARENT_BLOCK = re.compile(
    r"DONEM (?:NET )?KAR(?:I|ININ)(?: *\( *ZARAR(?:I|ININ) *\)| */ *ZARAR(?:I|ININ)| VEYA ZARAR(?:I|ININ))? DAGILIMI"
)
_OCI_BLOCK = re.compile(r"TOPLAM KAPSAMLI (?:GELIR|KAR)(?:IN|ININ|I)?(?: *\( *(?:GIDER|ZARAR)(?:IN|ININ|I)? *\)| */ *(?:GIDER|ZARAR)(?:IN|ININ|I)?)? DAGILIMI")
_REFUSED = object()  # a filled cell without a usable amount
_NET_TOTAL = re.compile(r"(?:NET DONEM|DONEM(?: NET)?) KARI(?: *\( *ZARARI *\)| */ *ZARARI| VEYA ZARARI)?")
_PARENT_MEMBER = "ANA ORTAKLIK PAYLARI"
_MINORITY_MEMBERS = {"AZINLIK PAYLARI", "KONTROL GUCU OLMAYAN PAYLAR", "ANA ORTAKLIK DISI PAYLAR"}


def _allocation_key(label):
    return _header_key(norm_label(label)).replace("Â", "A").rstrip(":").rstrip()


def _distributions(gel, col, opening):
    """Amounts (parents, minorities) of each allocation block opened by a matching heading.

    ``None`` is a blank cell; an amount the parser refused stays visible as ``_REFUSED``.
    The second result tells whether an unrecognized physical row took part as a boundary.
    """
    blocks = []
    unclear = orphan = False
    foreign = gel[f"{col}_tl_status"].eq("unrecognized_layout") if f"{col}_tl_status" in gel else [False] * len(gel)
    active = prev_scope = None
    has_region = "distribution_region" in gel
    regions = gel["distribution_region"] if has_region else [0] * len(gel)
    for section, region, label, amount, refused, strange in zip(gel.section, regions, gel.k, gel[col], _unread(gel, col), foreign):
        key = _allocation_key(label)
        if has_region and pd.isna(region):
            # A broken physical layout cannot open or supply a block. Where it ends or
            # replaces one, the block itself has no proven extent (K44).
            unclear |= (active is not None and strange) or bool(opening.search(key))
            orphan |= strange
            active = prev_scope = None
            continue
        scope = section, region
        if scope != prev_scope:
            active = None
        prev_scope = scope
        if opening.fullmatch(key):
            active = ([], [])
            blocks.append(active)
        elif active is not None and (key == _PARENT_MEMBER or key in _MINORITY_MEMBERS):
            active[key != _PARENT_MEMBER].append(_REFUSED if refused else _amount(amount))
        else:
            active = None
    # A wholly blank block is an unused template copy, not a competing distribution.
    # Without any recognized opening, members below a strange row may well belong to one.
    unclear |= orphan and not blocks and gel.k.map(_allocation_key).eq(_PARENT_MEMBER).any()
    return [b for b in blocks if any(v is not None for members in b for v in members)], unclear


def _amount(value):
    ok = isinstance(value, Real) and not isinstance(value, (bool, np.bool_)) and np.isfinite(value)
    return float(value) if ok else None


def _parent_income(gel, col, balance_minority=np.nan):
    """Select parent income inside a P&L distribution only, separately for each value column."""
    blocks, unclear = _distributions(gel, col, _PARENT_BLOCK)
    if unclear:
        warnings.warn(f"ytd_net_income_parent: unrecognized boundary of the profit distribution ({col}); left missing", UserWarning, stacklevel=3)
        return np.nan
    candidates = {v for parents, _ in blocks for v in parents}
    if not candidates or candidates <= {None, _REFUSED}:
        return np.nan
    if len(candidates) != 1:
        warnings.warn(f"ytd_net_income_parent: ambiguous parent distributions ({col}); left missing", UserWarning, stacklevel=3)
        return np.nan
    value = candidates.pop()
    if value != 0:
        return value
    # A reported zero is possible, e.g. 100% of a nonzero result attributed to NCI.
    # Evidence for that explanation must come from the very same allocation block.
    net_rows = gel[gel.k.map(_allocation_key).str.fullmatch(_NET_TOTAL)]
    if "distribution_region" in gel:
        net_rows = net_rows[net_rows.distribution_region.notna()]
    if net_rows[col].eq(0).any() and not _states_amount(net_rows, col):
        return value
    # A template is not a second net total. Parent ownership evidence itself
    # remains specific to its original physical allocation block.
    net = _candidate_value(gel, net_rows, col, "ytd_net_income")
    if pd.isna(net) or any(set(minority) != {net} for parents, minority in blocks if parents):
        warnings.warn(f"ytd_net_income_parent: unexplained zero in profit allocation ({col}); left missing", UserWarning, stacklevel=3)
        return np.nan
    # Attributing a whole result to minorities is also what a transposed pair of cells
    # looks like. The OCI allocation and the balance sheet have to tell the same story.
    oci, unclear = _distributions(gel, col, _OCI_BLOCK)
    agrees = bool(oci) and not unclear and all(
        set(parents) == {0.0} and minority and all(isinstance(v, float) and v * net > 0 for v in minority) for parents, minority in oci
    )
    if not agrees or pd.isna(balance_minority) or balance_minority == 0:
        warnings.warn(f"ytd_net_income_parent: result attributed wholly to minorities without corroboration ({col}); left missing",
                      UserWarning, stacklevel=3)
        return np.nan
    return value


def _extract_short(bil: pd.DataFrame, gel: pd.DataFrame, nak: pd.DataFrame, col: str) -> dict:
    o: dict[str, float] = {}
    o["ta"] = _first(bil, r"^TOPLAM VARLIKLAR$|^AKTİF TOPLAMI$|^VARLIKLAR TOPLAMI$", col)
    o["ac"] = _first(bil, r"^(TOPLAM )?DÖNEN VARLIKLAR$", col)
    o["lc"] = _first(bil, r"^(TOPLAM )?KISA VADELİ YÜKÜMLÜLÜKLER$", col)
    o["cash"] = _first(bil, r"^Nakit ve (Nakit )?Benzerleri$", col)
    pk = _rowpos(bil, r"^(TOPLAM )?KISA VADELİ YÜKÜMLÜLÜKLER$|^KISA VADELİ YÜKÜMLÜLÜKLER$")
    pu = _rowpos(bil, r"^(TOPLAM )?UZUN VADELİ YÜKÜMLÜLÜKLER$")
    po = _rowpos(bil, r"^Ö ?Z ?K ?A ?Y ?N ?A ?K ?L ?A ?R$|^TOPLAM ÖZKAYNAKLAR$|^ÖZKAYNAKLAR$")

    def debt(lo, hi):
        x = bil
        if lo is not None:
            x = x[x.row > lo]
        if hi is not None:
            x = x[x.row < hi]
        top = x[x.k.str.match(
            r"^(Kısa Vadeli |Uzun Vadeli )?(Borçlanmalar|Finansal Borçlar)$"
            r"|^Uzun Vadeli (Borçlanmaların|Finansal Borçların) Kısa Vadeli Kısımları( \(net\))?$"
            r"|^Diğer Finansal Yükümlülükler$")]
        return top[col].sum(min_count=1)

    if "TOPLAM KISA VADELİ YÜKÜMLÜLÜKLER" in set(bil.k):
        # current template: section totals come at the END of each block
        tk = _rowpos(bil, r"^TOPLAM KISA VADELİ YÜKÜMLÜLÜKLER$")
        tu = _rowpos(bil, r"^TOPLAM UZUN VADELİ YÜKÜMLÜLÜKLER$")
        o["stdebt"] = debt(_rowpos(bil, r"^TOPLAM VARLIKLAR$"), tk)
        o["ltdebt"] = debt(tk, tu)
        o["taxp"] = _first(bil, r"^Dönem Karı Vergi Yükümlülüğü$", col, after=_rowpos(bil, r"^TOPLAM VARLIKLAR$"), before=tk)
    else:
        o["stdebt"] = debt(pk, pu)
        o["ltdebt"] = debt(pu, po)
        o["taxp"] = _first(bil, r"^Dönem Karı Vergi Yükümlülüğü$", col, after=pk, before=pu)
    o["oz"] = _first(bil, r"^ANA ORTAKLIĞA AİT ÖZKAYNAKLAR$|^Ana Ortaklığa Ait Özkaynaklar$", col)
    o["toz"] = _first(bil, r"^Ö ?Z ?K ?A ?Y ?N ?A ?K ?L ?A ?R$|^TOPLAM ÖZKAYNAKLAR$", col)
    pana = _rowpos(bil, r"^ANA ORTAKLIĞA AİT ÖZKAYNAKLAR$|^Ana Ortaklığa Ait Özkaynaklar$")
    # in the current template non-controlling interests come right after the parent-equity line
    o["mi"] = _first(bil, r"^AZINLIK PAYLARI$|^KONTROL GÜCÜ OLMAYAN PAYLAR$|^Kontrol Gücü Olmayan Paylar$|^Azınlık Payları$",
                     col, after=pana if pana is not None else po)
    o["re1"] = _first(bil, r"^Geçmiş Yıllar (Kar|Karları)", col)
    o["re2"] = _first(bil, r"^Net Dönem (Karı|Kar)", col)
    o["ps"] = _first(bil, r"^Ödenmiş Sermaye$|^Sermaye$", col)
    o["ppe"] = _first(bil, r"^Maddi Duran Varlıklar$", col)
    o["intg"] = _first(bil, r"^Maddi Olmayan Duran Varlıklar$", col)
    # A separate OCI statement is not a second P&L; some legacy filings have
    # only one combined comprehensive-income statement.
    pnl = gel[gel.section == "income"]
    o["c_op"] = _reported_total(pnl if not pnl.empty else gel, _OPERATING_PROFIT, col, "ytd_operating_profit")
    o["c_cfo"] = _reported_cfo(nak, col)
    # income statement (YTD)
    o["c_sat"] = _revenue(gel, col)
    keys = gel.k.map(_allocation_key)
    o["c_bk"] = _gross_profit(gel, keys, col)
    o["c_pt"] = _first(gel, r"^SÜRDÜRÜLEN FAALİYETLER VERGİ ÖNCESİ", col)
    o["c_nkt"] = _candidate_value(gel, gel.loc[keys.str.fullmatch(_NET_TOTAL)], col, "ytd_net_income")
    o["c_nk"] = _parent_income(gel, col, o["mi"])
    o["c_fi"] = _first(gel, r"^(Esas Faaliyet Dışı Finansal Gelirler|Finansman Gelirleri|Finansal Gelirler|Finansman Geliri)( \(\+\))?$", col)
    o["c_fe"] = _first(gel, r"^(Esas Faaliyet Dışı Finansal Giderler|Finansman Giderleri|Finansal Giderler)( \(-\))?$", col)
    # cash flow (YTD)
    o["c_dp"] = _first(nak, r"(?i)amortisman", col)
    o["c_wc"] = _first(nak, r"^İşletme Sermayesinde Gerçekleşen Değişimler$|^İşletme sermayesinde gerçekleşen değişimler$"
                            r"|^İşletme sermayesindeki net değişim$", col)
    par = nak[nak.k.str.match(r"(?i)^maddi ve maddi olmayan duran varlık(ların)? (alım|satın)")]
    par = par[par[col].notna()]
    if len(par) and par[col].iloc[0] != 0:
        cap = par[col].iloc[0]
    else:
        sub = nak[nak.k.str.contains(r"(?i)(maddi|varlık).*(alım|satın al)|satın alınan (maddi|maddi olmayan)", regex=True)
                  & ~nak.k.str.contains(r"(?i)satış|diğer uzun vadeli|bağlı ortaklık|iştirak|finansal|yatırım amaçlı|uçak|avans|ön ödeme|maddi ve maddi", regex=True)]
        cap = sub[col].sum(min_count=1)
    o["c_capex"] = -abs(cap) if pd.notna(cap) else np.nan
    dv = nak[nak.k.str.contains(r"(?i)(temettü|kar payı|kâr payı)", regex=True)
             & nak.k.str.contains(r"(?i)ödenen|ödeme|dağıtılan|ödenmiş", regex=True)
             & ~nak.k.str.contains(r"(?i)kontrol dışı|kontrol gücü olmayan|azınlık|ana ortaklık dışı|alınan|tahsil|gelir", regex=True)]
    o["c_div"] = dv[col].abs().sum(min_count=1)
    return o


def extract(lines: pd.DataFrame, value_col: str = "current") -> dict[str, float]:
    """Extract standard items from the parsed lines of ONE statement.

    ``lines`` needs the columns ``section``, ``row``, ``label`` and ``value_col``
    (as produced by :func:`bistpanel.kap.legacy.parse_bytes` or :func:`bistpanel.kap.html.parse_bytes`).
    Operating profit and operating cash flow also require the explicit TL-unit
    evidence produced by the parsers; reparse older long tables for those items.
    The operating total retains the reported sign. A positive number on a loss-only
    label or conflicting signed totals gives a warning and a missing value.
    """
    d = lines.sort_values("row").assign(k=lines["label"].map(norm_label).astype(str))
    bil = d[d.section == "balance"]
    gel = d[d.section.isin(["income", "comprehensive"])]
    nak = d[d.section == "cashflow"]
    with warnings.catch_warnings():  # the rules use capture groups only for alternation
        warnings.filterwarnings("ignore", "This pattern is interpreted as a regular expression", UserWarning)
        o = _extract_short(bil, gel, nak, value_col)
    return {_SHORT[k]: v for k, v in o.items()}


def _source_number(value, minimum=1):
    """Exact physical row/filing ID. Integral floats occur after parquet joins."""
    if isinstance(value, (bool, np.bool_, np.timedelta64)):
        raise ValueError("invalid source row or notification ID")
    if isinstance(value, Integral):
        n = int(value)
    elif isinstance(value, Real) and np.isfinite(value) and abs(value) < 2**53 and float(value).is_integer():
        n = int(value)
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        n = int(value)
    else:
        raise ValueError("invalid source row or notification ID")
    if n < minimum:
        raise ValueError("invalid source row or notification ID")
    return n


def _unique_rows(d):
    if d.row.map(lambda n: _source_number(n, 0)).duplicated().any():
        raise ValueError("ambiguous or repeated source row in filing")


def _annual_claim(d):
    """What an annual workbook as a whole says about its period, or None when that is not established.

    Older long tables lack the parser's evidence column and therefore cannot lend it to a statement.
    """
    claims = d.get("filing_period_evidence", pd.Series(dtype=object)).drop_duplicates().tolist()
    return claims[0] if len(claims) == 1 and claims[0] in ("dated", "title_only") else None


def from_legacy(long: pd.DataFrame, include_2008: bool = True) -> pd.DataFrame:
    """Standard items for every statement in a legacy long table (output of the legacy parser).

    With ``include_2008=True`` the "previous period" column of 2009Q1 filings is used to add the
    2008 year-end balance sheet (``year=2008, quarter=4``) and the 2008Q1 YTD flows
    (``year=2008, quarter=1``), marked by ``source='kap_legacy_previous'``.
    """
    out = []
    if long.source_file.isna().any():
        raise ValueError("missing legacy filing identity")
    for f, d in long.groupby("source_file", sort=False):
        if not isinstance(f, str) or not f.strip():
            raise ValueError("missing legacy filing identity")
        _unique_rows(d)
        if any(d[k].nunique(dropna=False) != 1 for k in ("code", "year", "quarter", "published", "statement_type")):
            raise ValueError(f"conflicting identity, period or statement_type in legacy filing {f}")
        r = d.iloc[0]
        if pd.isna(r.quarter) or pd.isna(r.year):
            continue
        year, q = _source_number(r.year), _source_number(r.quarter)
        if year > 9999 or q > 4:
            raise ValueError(f"invalid legacy filing period for {f}")
        base = dict(code=r.code, year=year, quarter=q, source="kap_legacy",
                    published=r.published, statement_type=r.statement_type, source_file=f)
        current = d
        if q == 4:
            # An explicit interval certifies its own statement. A statement without one keeps the
            # workbook's annual period only when no section of the filing contradicts it. A year-end
            # date somewhere in the file is needed on top before other quarters may be derived.
            expected = f"{year:04d}-01-01/{year:04d}-12-31"
            base.update(fy_income_interval=None, fy_cashflow_interval=None, period_evidence=None)
            current = d.copy()
            intervals = d.get("current_flow_interval", pd.Series(index=d.index, dtype=object))
            claim = _annual_claim(d)
            for section in ("income", "comprehensive", "cashflow"):
                use = d.section.eq(section) & d.current.notna()
                if not use.any():
                    continue
                explicit = intervals[use].fillna("").eq(expected).all()
                if explicit or claim == "dated":
                    target = "cashflow" if section == "cashflow" else "income"
                    base[f"fy_{target}_interval"] = expected
                    if not explicit:
                        base["period_evidence"] = "file_annual"
                elif claim == "title_only":
                    base["period_evidence"] = "file_header_only"
                else:
                    # Never blend unsupported amounts with a proved table or promote old long
                    # extracts (no interval column). Stocks and comparative columns are unchanged.
                    current.loc[use, "current"] = np.nan
                    if "verified_current_tl" in current:
                        current.loc[use, "verified_current_tl"] = np.nan
                    if "current_tl_status" in current:
                        current.loc[use, "current_tl_status"] = "unverified_period"
        out.append({**base, **extract(current, "current")})
        if include_2008 and int(r.year) == 2009 and int(r.quarter) == 1:
            prev = extract(d, "previous")
            bal = {k: v for k, v in prev.items() if not k.startswith("ytd_")}
            flow = {k: v for k, v in prev.items() if k.startswith("ytd_")}
            out.append({**base, "year": 2008, "quarter": 4, "source": "kap_legacy_previous", **bal})
            out.append({**base, "year": 2008, "quarter": 1, "source": "kap_legacy_previous", **flow})
    return pd.DataFrame(out)


def from_html(long: pd.DataFrame) -> pd.DataFrame:
    """Standard items for every statement in a current-template long table (output of the HTML parser).

    ``code`` is the KAP code string of the file name; it may list several share classes (e.g. ``KRDMA_KRDMB_KRDMD``
    is written as ``KRDMA, KRDMB, KRDMD`` in some downloads). Publication time is not in the file:
    ``published`` is empty and :func:`bistpanel.panel.publication_date` falls back to statutory deadlines.
    """
    out = []
    keys = ["codes", "notification_id", "year", "quarter"]
    if long[keys].isna().any().any():
        raise ValueError("missing HTML filing identity or period")
    long = long.assign(notification_id=long.notification_id.map(_source_number))
    for field, maximum in [("year", 9999), ("quarter", 4)]:
        normalized = long[field].map(_source_number)
        if normalized.gt(maximum).any():
            raise ValueError(f"invalid HTML filing {field}")
        long[field] = normalized
    if long[keys].drop_duplicates().duplicated("notification_id").any():
        raise ValueError("one HTML notification has conflicting company or period")
    for (codes, nid, y, q), d in long.groupby(keys, sort=False):
        if d.statement_type.map(lambda v: _header_key(v) if isinstance(v, str) else v).nunique(dropna=False) != 1:
            raise ValueError(f"mixed statement_type within HTML notification {nid}")
        _unique_rows(d)
        base = dict(code=codes, year=int(y), quarter=int(q), source="kap_html", published="",
                    statement_type=d.statement_type.iloc[0], source_file=f"{codes}_{nid}", notification_id=int(nid))
        fields = extract(d.reset_index(drop=True), "current")
        if q == 4 and "current_flow_interval" in d:
            # A dated income statement cannot certify an undated cash-flow statement or vice versa.
            for section in ("income", "cashflow"):
                used = d.loc[d.section.eq(section) & d.current.notna(), "current_flow_interval"]
                expected = f"{y:04d}-01-01/{y:04d}-12-31"
                base[f"fy_{section}_interval"] = expected if len(used) and used.fillna("").eq(expected).all() else None
        # current_3m without its actual table/section header dates is not a verified
        # interval. Pass the two dates together with a unique, directly reported amount.
        income = d.loc[d.section.eq("income")]
        rows = income.loc[income.label.map(norm_label).str.fullmatch(_REVENUE, na=False)] if len(income) else income
        monetary = _candidate_columns(income, "current")
        rows = _without_zero_templates(rows, monetary)
        cols = list(dict.fromkeys([*monetary, "current", "current_3m", "current_3m_start", "current_3m_end", "unit"]))
        amounts = rows.reindex(columns=cols).drop_duplicates()
        if len(amounts) > 1:
            fields.update(ytd_revenue=np.nan, reported_revenue_method="conflict")
        elif len(amounts):
            amount = amounts.iloc[0]
            start, end = amount.current_3m_start, amount.current_3m_end
            expected_end = (pd.Timestamp(int(y), int(q) * 3, 1) + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")
            if (isinstance(start, str) and start == f"{int(y):04}-{int(q) * 3 - 2:02}-01"
                    and isinstance(end, str) and end == expected_end
                    and isinstance(amount.unit, Real) and not isinstance(amount.unit, (bool, np.bool_)) and amount.unit in (1, 1000, 1_000_000)
                    and isinstance(amount.current_3m, Real) and not isinstance(amount.current_3m, (bool, np.bool_)) and np.isfinite(amount.current_3m)):
                fields.update(reported_q_revenue=amount.current_3m, reported_revenue_method="reported_3m",
                              current_3m_start=start, current_3m_end=end)
        out.append({**base, **fields})
    return pd.DataFrame(out)
