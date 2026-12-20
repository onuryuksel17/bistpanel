"""Offline, conservative extraction from a user's Turkish KAP action announcement.

No file is downloaded. A structurally complete row is not proof of market-wide
coverage, publication-time availability, source authenticity or redistribution rights.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
from lxml import html

from ..actions import CapitalEvent, DividendEvent

COLUMNS = ("code", "security_id", "kind", "ex_date", "cash_per_prior_share", "ratio",
           "subscription_price", "kap_id", "status", "source_url")
GROUP, PAYMENT = "pay grup bilgileri", "odeme"
GROSS = "1 tl nominal degerli paya odenecek nakit kar payi brut tl"
FINAL = "kesinlesen nakit kar payi hak kullanim tarihi"
RIGHTS = "ruchan hakki kullanim orani %"
BONUS = "toplam bedelsiz pay alma orani %"
BONUS_INTERNAL = "ic kaynaklardan bedelsiz pay alma orani %"
BONUS_DIVIDEND = "kar payindan bedelsiz pay alma orani %"
PRICE = "ruchan hakki kullandirma fiyati tl"
ISSUED = "verilecek menkul kiymet"
REVISED = "yapilan aciklama duzeltme mi"
CORRECTION_REASON = "duzeltme nedeni"
# Unmapped date-table columns may qualify the ex-date by another class.
DATE_FIELDS = {
    GROUP, PAYMENT, FINAL, "teklif edilen nakit kar payi hak kullanim tarihi", "odeme tarihi", "kayit tarihi",
}
PROHIBITED_CAPITAL = {"sermaye azaltimi", "bedelli sermaye artirimi diger"}
CODE = re.compile(r"[A-Z][A-Z0-9]{1,11}")
ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
ID = re.compile(r"[1-9][0-9]*")
DOC_LINK = re.compile(r"(?:https://(?:www\.)?kap\.org\.tr)?/tr/(?:api/BildirimPdf|Bildirim)/([1-9][0-9]*)/?", re.I)


def _key(s):
    s = unicodedata.normalize("NFKD", s.casefold().replace("ı", "i"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\(\s*[1-9][0-9]*\s*\)\s*$", "", s)
    return " ".join(re.findall(r"[a-z0-9]+|%", s))


def _cells(row):
    return [" ".join(" ".join(c.itertext()).split()) for c in row.xpath("./th|./td")]


def _source(doc, kap_id):
    if not isinstance(kap_id, str) or not ID.fullmatch(kap_id):
        raise ValueError("kap_id must be a positive integer string from the official announcement")
    # Ignore incidental links to earlier disclosures in the body; inspect only
    # the export link and document-level canonical URL, not the local filename.
    urls = doc.xpath("//link[@rel='canonical']/@href | //meta[@property='og:url']/@content")
    urls += [u for u in doc.xpath("//a/@href") if "/api/bildirimpdf/" in u.lower()]
    ids = {m[1] for u in urls if (m := DOC_LINK.fullmatch(u))}
    if ids != {kap_id}:
        raise ValueError("missing or conflicting embedded KAP notification ID")


def _tables(doc):
    tables = []
    for t in doc.xpath("//table"):
        rows = t.xpath("./thead/tr|./tbody/tr|./tfoot/tr|./tr")
        if rows and t.xpath(".//table"):
            # Some layouts place key/value metadata directly in a layout table;
            # never flatten its nested financial detail tables into the same row.
            tables.extend([_cells(row)] for row in rows if len(row.xpath("./td|./th")) == 2 and not row.xpath(".//table"))
        elif rows:
            table = []
            for row in rows:
                values = _cells(row)
                if row.xpath("./*[self::th or self::td][(@colspan and @colspan!='1') or (@rowspan and @rowspan!='1')]"):
                    values.append("ENCOUNTERED_MERGED_CELL")
                table.append(values)
            tables.append(table)
    return tables


def _fields(tables, key):
    return [r[1] for t in tables for r in t if len(r) == 2 and _key(r[0]) == key]


def _field(tables, key):
    values = _fields(tables, key)
    return values[0] if len(values) == 1 else ""


def _cell_label_fragments(element):
    """Visible text of a label, without any nested table's own content."""
    if element.text:
        yield element.text
    for child in element:
        if isinstance(child.tag, str) and child.tag not in {"table", "script", "style"}:
            yield from _cell_label_fragments(child)
        if child.tail:
            yield child.tail


def _revision_info(doc):
    """Scan original metadata cells: financial table shape checks must never erase a yes."""
    flags, reasons = [], {}
    for row in doc.xpath("//tr"):
        cells = row.xpath("./th|./td")
        for i, cell in enumerate(cells):
            parts = list(_cell_label_fragments(cell))
            keys = {_key(" ".join(parts)), _key("".join(parts))}
            nxt = cells[i + 1] if i + 1 < len(cells) else None
            if CORRECTION_REASON in keys and nxt is not None:
                reason = " ".join(" ".join(_cell_label_fragments(nxt)).split())
                if reason:
                    reasons[reason] = None
            if REVISED not in keys:
                # A compact label + yes on its own is sufficient to HOLD, never to pass.
                if any(k.startswith(REVISED + " ") for k in keys):
                    flags.append("evet" if REVISED + " evet" in keys else "")
                continue
            # Check for a visible yes even in a nonstandard value cell. A merged,
            # nested, or non-pair row can hold a record but cannot establish a no.
            values = [] if nxt is None else list(nxt.itertext())
            value_keys = {_key(" ".join(values)), _key("".join(values))}
            pair = len(cells) == 2 and i == 0 and not row.xpath(
                ".//table|./*[self::td or self::th][(@colspan and @colspan!='1') or (@rowspan and @rowspan!='1')]"
            )
            flags.append("evet" if "evet" in value_keys else "hayir" if pair and "hayir" in value_keys else "")
    # A single explicit no in standard markup is the only path past this gate;
    # a conflicting duplicate never overrides a yes. Reasons never release a hold.
    flag = "Evet" if "evet" in flags else "Hayır" if flags == ["hayir"] else ""
    return flag, "\n".join(reasons)


def _has_prohibited_capital_label(doc):
    # Inspect cell/heading text as displayed, not individual text nodes. A layout
    # cell can introduce a heading and then contain a separate nested data table.
    for element in doc.xpath("//td | //th | //h1 | //h2 | //h3 | //h4 | //h5 | //h6"):
        parts = list(_cell_label_fragments(element))
        if any(_key(text) in PROHIBITED_CAPITAL for text in ("".join(parts), " ".join(parts), *parts)):
            return True
    return False


def _records(table, *must):
    keys = [_key(c) for c in table[0]]
    if any("ENCOUNTERED_MERGED_CELL" in row for row in table):
        raise ValueError("unsupported merged or overlapping action cells")
    if any(keys.count(k) != 1 for k in must):
        raise ValueError("missing or repeated required column")
    out = []
    for row in table[1:]:
        if not any(row):
            continue
        if len(row) != len(keys):
            raise ValueError("unsupported merged or missing cells")
        out.append(dict(zip(keys, row)))
    if not out:
        raise ValueError("empty action table")
    return out


def _day(s):
    if not re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", s):
        raise ValueError("no unambiguous final ex-date")
    d, m, y = map(int, s.split("."))
    return date(y, m, d).isoformat()


def _nonneg_tr(s):
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?", s):
        raise ValueError("missing or invalid Turkish amount")
    n = Decimal(s.replace(".", "").replace(",", "."))
    if not n.is_finite() or n < 0:
        raise ValueError("expected non-negative amount")
    return n


def _positive_tr(s):
    n = _nonneg_tr(s)
    if n <= 0:
        raise ValueError("expected positive amount")
    return n


def _identity(s):
    parts = [p.strip() for p in s.split(",")]
    if len(parts) not in (2, 3) or not ISIN.fullmatch(parts[-1]):
        raise ValueError("unrecognized share group or ISIN")
    token = parts[-2]
    if _key(token) == "islem gormuyor":
        return None, parts[-1]
    if not CODE.fullmatch(token):
        raise ValueError("unrecognized listed share code")
    return token, parts[-1]


def _selected(records, code, isin):
    chosen = []
    for r in records:
        if _key(r[GROUP]) == "toplam":
            continue
        c, i = _identity(r[GROUP])
        if (c == code) != (i == isin):
            raise ValueError("ticker and ISIN do not identify the same group")
        if c == code and i == isin:
            chosen.append(r)
    if not chosen:
        raise ValueError("selected listed group not found")
    return chosen


def _check_class_labels(descriptions):
    """A different explicit group name is conflicting evidence even when IDs agree."""
    labels = {_key(text.split(",", 1)[0]) for text in descriptions if text.count(",") == 2}
    if len(labels) > 1:
        raise ValueError("contradictory explicit share class labels")


def _installment(s):
    if _key(s) == "pesin":
        return "pesin"
    match = re.fullmatch(r"([1-9][0-9]*) taksit", _key(s))
    if not match:
        raise ValueError("unsupported installment label")
    return match[1]


def _dividends(tables, table, code, isin):
    dates = [t for t in tables if FINAL in [_key(v) for v in t[0]]]
    if len(dates) != 1:
        raise ValueError("missing or duplicate final ex-date table")
    if _key(_field(tables, "para birimi")) != "try":
        raise ValueError("expected declared TRY currency")
    if _key(_field(tables, "pay biciminde odeme")) != "odenmeyecek":
        raise ValueError("unknown or simultaneous stock dividend; manual reconciliation required")
    date_keys = [_key(v) for v in dates[0][0]]
    if set(date_keys) - DATE_FIELDS or len(set(date_keys)) != len(date_keys):
        raise ValueError("unknown or repeated date-table column; verify the share class manually")
    date_rows = _records(dates[0], PAYMENT, FINAL)
    if GROUP in date_keys:
        date_rows = _selected(date_rows, code, isin)
    amount_rows = _records(table, GROUP, PAYMENT, GROSS)
    if any(_key(r[GROUP]) == "toplam" and r[GROSS] for r in amount_rows):
        raise ValueError("unallocated per-share gross total cannot be reconciled across classes")
    selected = _selected(amount_rows, code, isin)
    _check_class_labels([r[GROUP] for r in selected] + [r[GROUP] for r in date_rows if GROUP in r])
    schedule = {}
    for r in date_rows:
        tag = _installment(r[PAYMENT])
        if tag in schedule:
            raise ValueError("duplicate installment in ex-date table")
        schedule[tag] = _day(r[FINAL])
    seen = set()
    out = []
    declared_total = None
    for r in selected:
        if _key(r[PAYMENT]) == "toplam":
            if declared_total is not None:
                raise ValueError("duplicate declared gross dividend total for the selected share class")
            declared_total = _positive_tr(r[GROSS])
            continue
        tag = _installment(r[PAYMENT])
        if tag in seen or tag not in schedule:
            raise ValueError("missing or duplicate matching installment")
        seen.add(tag)
        out.append(dict(ex_date=schedule[tag], cash_per_prior_share=_positive_tr(r[GROSS]), installment=tag))
    if seen != set(schedule) or len(set(schedule.values())) != len(schedule):
        raise ValueError("unpaired or overlapping installment dates")
    if declared_total is not None and declared_total != sum((r["cash_per_prior_share"] for r in out), Decimal(0)):
        raise ValueError("gross dividend total conflicts with installments for the selected share class")
    return out


def _bonus_ratio(r, header_keys):
    known_rates = {BONUS, BONUS_INTERNAL, BONUS_DIVIDEND}
    if any(k not in known_rates and ("%" in k or any(w.startswith("oran") for w in k.split())) for k in header_keys):
        raise ValueError("unrecognized bonus rate column; manual reconciliation required")
    for col in (BONUS_INTERNAL, BONUS_DIVIDEND):
        if header_keys.count(col) > 1:
            raise ValueError("repeated bonus source column")
    total_text = r.get(BONUS, "")
    sources = []
    for col in (BONUS_INTERNAL, BONUS_DIVIDEND):
        raw = r.get(col, "")
        if raw:
            sources.append(_nonneg_tr(raw))
    if total_text:
        total = _positive_tr(total_text)
        if sources and abs(sum(sources, Decimal(0)) - total) > Decimal("0.0001"):
            raise ValueError("bonus source ratios conflict with total ratio")
        return total
    positive = [v for v in sources if v > 0]
    if len(positive) == 1:
        return positive[0]
    if len(positive) > 1:
        raise ValueError("missing total bonus ratio for multi-source bonus issue")
    raise ValueError("missing or invalid Turkish amount")


def _capital(tables, table, code, isin, kind):
    rights = kind == "rights"
    ratio = RIGHTS if rights else BONUS
    required = [GROUP, ratio, ISSUED] + ([PRICE] if rights else [])
    chosen = _selected(_records(table, *required), code, isin)
    if len(chosen) != 1 or _identity(chosen[0][ISSUED]) != (code, isin):
        raise ValueError("ambiguous or different issued share class")
    _check_class_labels([chosen[0][GROUP], chosen[0][ISSUED]])
    if rights and _key(_field(tables, "para birimi")) != "try":
        raise ValueError("expected declared TRY currency")
    r = chosen[0]
    k = "ruchan hakki kullanimi baslangic tarihi" if rights else "bedelsiz pay alma hakki kullanim baslangic tarihi"
    pct = _positive_tr(r[ratio]) if rights else _bonus_ratio(r, [_key(c) for c in table[0]])
    return [dict(ex_date=_day(_field(tables, k)), ratio=pct / 100,
                 subscription_price=_positive_tr(r[PRICE]) if rights else Decimal(0))]


def read_action_html(path, *, kap_id: str, code: str, isin: str, security_id: str | None = None) -> pd.DataFrame:
    """Read a UTF-8 HTML announcement for one explicitly chosen listed share.

    Check the KAP ID and the class/ISIN against the official record independently.
    Status 'ok' means the supported fields are structurally unambiguous, *not*
    that the caller has verified economic terms, nominal unit, revisions or rights.
    Unsupported documents/identity evidence raise; ambiguous/revised notices
    yield an explicit row with a reason and cannot be fed to the return engine.
    """
    if not isinstance(code, str) or not CODE.fullmatch(code) or not isinstance(isin, str) or not ISIN.fullmatch(isin):
        raise ValueError("pass an explicit listed code and share ISIN")
    if security_id is not None and (not isinstance(security_id, str) or not security_id.strip()):
        raise ValueError("security_id must be nonempty if supplied")
    p = Path(path)
    if p.suffix.lower() not in {".htm", ".html"}:
        raise ValueError("expected locally saved UTF-8 HTML, not a PDF")
    doc = html.fromstring(p.read_text(encoding="utf-8-sig"))
    _source(doc, kap_id)
    tables = _tables(doc)
    signatures = {GROSS: "dividend", RIGHTS: "rights", BONUS: "bonus"}
    matches = [(t, signatures[k]) for t in tables for k in signatures if k in [_key(c) for c in t[0]] and
               GROUP in [_key(c) for c in t[0]]]
    if len(matches) != 1:
        raise ValueError("expected exactly one supported cash/rights/bonus detail table")
    table, kind = matches[0]
    titles = {"kar payi dagitim islemlerine iliskin bildirim", "sermaye artirimi azaltimi islemlerine iliskin bildirim"}
    expected = "kar payi dagitim islemlerine iliskin bildirim" if kind == "dividend" else "sermaye artirimi azaltimi islemlerine iliskin bildirim"
    visible_titles = {_key(str(s)) for s in doc.xpath("//text()[not(ancestor::script) and not(ancestor::style)]")} & titles
    if visible_titles != {expected}:
        raise ValueError("notification type conflicts with extracted table or is missing")
    flag, correction_reason = _revision_info(doc)
    base = dict.fromkeys((*COLUMNS, "share_isin", "installment", "reason", "is_correction_flag", "correction_reason"))
    base.update(code=code, security_id=security_id, kind=kind, kap_id=kap_id, share_isin=isin,
                status="ok", source_url=f"https://www.kap.org.tr/tr/Bildirim/{kap_id}",
                is_correction_flag=flag, correction_reason=correction_reason)
    try:
        if flag != "Hayır":
            raise ValueError("correction requires reconciliation" if flag == "Evet" else "unknown or non-unique correction flag")
        if _has_prohibited_capital_label(doc):
            raise ValueError("unsupported combined capital action")
        rows = _dividends(tables, table, code, isin) if kind == "dividend" else _capital(tables, table, code, isin, kind)
    except ValueError as exc:
        rows = [dict(status="revised" if flag == "Evet" else "ambiguous", reason=str(exc))]
    return pd.DataFrame([base | r for r in rows], columns=base)


@dataclass(frozen=True)
class CapitalBasis:
    """Independently reconciled registration period and paid-in capital, not ex-date quarter."""

    year: int
    quarter: int
    previous: Decimal
    current: Decimal


def _number(v, *, zero=False):
    if isinstance(v, Decimal):
        n = v
    elif not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", str(v)):
        raise ValueError("expected a finite unsigned decimal, using a decimal point")
    else:
        n = Decimal(str(v))
    if not n.is_finite() or n < 0 or (not zero and n == 0):
        raise ValueError("amount must be positive")
    return n


def _cash_float(n):
    x = float(n)
    if not math.isfinite(x) or (n != 0 and x == 0):
        raise ValueError("amount outside float range")
    return x


def _blank(v):
    return pd.isna(v) or v == ""


def _check_item_identity(items, code, security_id, share_isin, verified_legacy_items):
    if not isinstance(items, pd.DataFrame) or not items.columns.is_unique:
        raise ValueError("pass exact one-security items with unique columns")
    expected_ids = {"code": code, "codes": code, "ticker": code, "security_id": security_id,
                    "isin": share_isin, "share_isin": share_isin}
    stable_match = False
    for key, expected in expected_ids.items():
        series = []
        if key in items:
            series.append(items[key])
        if key in items.index.names:
            series.append(pd.Series(items.index.get_level_values(key)))
        for values in series:
            if not expected or values.empty or not values.map(lambda v, expected=expected: isinstance(v, str) and v == expected).all():
                raise ValueError(f"missing, mixed or mismatched {key} in engine items")
            stable_match |= key in {"security_id", "isin", "share_isin"}
    if not stable_match and verified_legacy_items is not True:
        raise ValueError("unlabelled or ticker-only items need explicit independent verification of the security and history")


def _check_items(b, items):
    if not isinstance(items, pd.DataFrame) or not {"year", "quarter", "paid_in_capital"}.issubset(items.columns):
        raise ValueError("pass the exact one-security items used by adjust_firm")
    prior = (b.year - 1, 4) if b.quarter == 1 else (b.year, b.quarter - 1)
    for (year, quarter), expected in [(prior, b.previous), ((b.year, b.quarter), b.current)]:
        amounts = items.loc[items.year.eq(year) & items.quarter.eq(quarter), "paid_in_capital"]
        if len(amounts) != 1 or _number(amounts.iloc[0]) != _number(expected):
            raise ValueError("capital basis differs from the adjacent exact engine items")


def to_adjust_firm(rows: pd.DataFrame, *, code: str, security_id: str | None = None,
                   nominal_tl_per_share: Decimal, verified_complete_dividends: bool = False,
                   items: pd.DataFrame | None = None, verified_legacy_items: bool = False,
                   capital_bases: Mapping[tuple[str, str], CapitalBasis] | None = None,
                   prior_cash_on_stacked_dates: frozenset[tuple[str, str]] = frozenset()) -> dict:
    """Build kwargs for adjust_firm from one independently reviewed, one-share schedule.

    The engine assumes 1 TL nominal per priced share. Input must have *all* relevant
    announcements reconciled and a single security identity. No CSV output or
    completeness guarantee. Do not pass an empty verified-dividend schedule just
    because a selection missed an event. Each capital event must match a separately
    documented reporting period and capital amounts using the engine's share basis.
    Stacked cash requires explicit confirmation of the pre-event-share amount.
    """
    if _number(nominal_tl_per_share) != 1:
        raise ValueError("return engine requires a verified 1 TL nominal unit per priced share")
    if not isinstance(code, str) or not CODE.fullmatch(code) or (security_id is not None and
            (not isinstance(security_id, str) or not security_id.strip())):
        raise ValueError("invalid security selection")
    if rows.empty or not set(COLUMNS).issubset(rows.columns) or not rows.columns.is_unique:
        raise ValueError("expected nonempty event table with unique canonical columns")
    if rows.code.isna().any() or not rows.code.eq(code).all() or not rows.status.fillna("").eq("ok").all():
        raise ValueError("only one reviewed code with exclusively ok rows can be converted")
    if "is_correction_flag" in rows and not rows.is_correction_flag.fillna("").eq("Hayır").all():
        raise ValueError("private correction flag contradicts ok status")
    sec = rows.security_id.fillna("")
    if security_id is not None and not sec.eq(security_id).all():
        raise ValueError("security ID mismatch")
    if ("share_isin" in rows and (not rows.share_isin.fillna("").map(lambda v: isinstance(v, str) and bool(ISIN.fullmatch(v))).all() or rows.share_isin.nunique() != 1)
            or security_id is None and ("share_isin" not in rows or sec.nunique() != 1)):
        raise ValueError("select a verified security_id or supply exactly one share ISIN")
    if items is not None:
        _check_item_identity(items, code, sec.iloc[0], rows.share_isin.iloc[0] if "share_isin" in rows else None, verified_legacy_items)
    bases = {} if capital_bases is None else capital_bases
    cash, events, cash_dates, cap_dates, used = [], {}, {}, set(), set()
    for r in rows.itertuples(index=False):
        if not isinstance(r.kap_id, str) or not ID.fullmatch(r.kap_id) or r.source_url not in {
            f"https://www.kap.org.tr/tr/Bildirim/{r.kap_id}", f"https://kap.org.tr/tr/Bildirim/{r.kap_id}",
        }:
            raise ValueError("KAP ID and official source URL must match")
        if not isinstance(r.ex_date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", r.ex_date):
            raise ValueError("expected ISO ex-date")
        date.fromisoformat(r.ex_date)
        key = (r.kap_id, r.ex_date)
        if r.kind == "dividend":
            if verified_complete_dividends is not True:
                raise ValueError("independently verify the complete dividend schedule before overriding the engine default")
            if r.ex_date in cash_dates or not _blank(r.ratio) or not _blank(r.subscription_price):
                raise ValueError("duplicate or inconsistent dividend")
            cash_dates[r.ex_date] = key
            cash.append(DividendEvent(r.ex_date, _cash_float(_number(r.cash_per_prior_share)), r.source_url))
        elif r.kind in ("rights", "bonus"):
            if r.ex_date in cap_dates or key not in bases or not _blank(r.cash_per_prior_share):
                raise ValueError("duplicate capital date, missing capital basis or incompatible cash amount")
            cap_dates.add(r.ex_date)
            used.add(key)
            b = bases[key]
            if (not isinstance(b, CapitalBasis) or type(b.year) is not int or not 1 <= b.year <= 9999
                    or type(b.quarter) is not int or not 1 <= b.quarter <= 4 or (b.year, b.quarter) in events):
                raise ValueError("invalid or duplicate capital reporting period")
            _check_items(b, items)
            prev, current = _number(b.previous), _number(b.current)
            official_ratio = _number(r.ratio)
            # KAP percentages may be rounded to five places; tolerance is in new/old shares.
            if current <= prev or abs(current / prev - 1 - official_ratio) > Decimal("0.0000001"):
                raise ValueError("declared rights/bonus ratio disagrees with verified capital amounts")
            price = _number(r.subscription_price, zero=True)
            if (r.kind == "bonus") != (price == 0):
                raise ValueError("rights require a positive price; bonus requires zero")
            events[(b.year, b.quarter)] = CapitalEvent(r.ex_date, r.kind, _cash_float(price))
        else:
            raise ValueError("unsupported action kind")
    if set(bases) != used or {cash_dates[day] for day in cap_dates & cash_dates.keys()} != set(prior_cash_on_stacked_dates):
        raise ValueError("unused capital basis or missing/unmatched stacked pre-action dividend confirmation")
    # Returning None rather than [] preserves adjust_firm's positive-cash
    # detection safeguard when a capital-only file has no dividend coverage.
    return {"dividends": cash or None, "events": events or None}
