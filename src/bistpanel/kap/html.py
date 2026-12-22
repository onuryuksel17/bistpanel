"""Parse the KAP HTML financial-statement bulk template (2016Q2 onwards).

Four normalized TL amounts and their common source scale are returned for each
supported line. Unproven amounts, including an unproven zero, are missing.
"""
from __future__ import annotations

import re
import unicodedata
import warnings
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from .._text import ascii_upper, tr_number
from .items import _EVIDENCE, _tl_observation

SECTIONS = [
    ("balance", re.compile(r"^Finansal Durum Tablosu")),
    ("income", re.compile(r"^Kar veya Zarar")),
    ("comprehensive", re.compile(r"^Diğer Kapsamlı Gelir")),
    ("cashflow", re.compile(r"^Nakit Akış Tablosu")),
    ("equity_changes", re.compile(r"^Özkaynaklar Değişim")),
]
_SKIP = {"equity_changes", "comprehensive"}
FILE_NAME = re.compile(r"^(.+?)_(\d+)_(\d{4})_(\d)\.xls$")

#: Output columns of :func:`parse_bytes`; optional local date evidence is appended.
COLUMNS = ["section", "row", "label", "note", "current", "previous", "current_3m", "previous_3m",
           "codes", "notification_id", "year", "quarter", "statement_type", "unit", "current_3m_start", "current_3m_end", *_EVIDENCE]

_TL = re.compile(r"(?:(1|BIN|1\.000|1000|MILYON|1\.000\.000|1000000) )?(?:TL|TRY|TURK LIRASI)")
_DATE = r"(\d{2}\.\d{2}\.\d{4})"
_CURRENT_RANGE = re.compile(rf"CARI DONEM {_DATE}\s*[-–—]\s*{_DATE}")
_CURRENT_LABEL = re.compile(rf"CARI DONEM(?: {_DATE}(?:\s*[-–—]\s*{_DATE})?)?")
_FLOW_PERIOD = re.compile(rf"(CARI|ONCEKI) DONEM(?: {_DATE}(?:\s*[-–—]\s*{_DATE})?)?")


def _stated_ytd(label, role, year, quarter):
    """An explicit interval in a YTD flow column must not contradict its calendar period."""
    match = _FLOW_PERIOD.fullmatch(label)
    if not match or match[1] != role or not 1 <= quarter <= 4 or not 1 <= year <= 9999:
        return False
    if not match[2]:
        return True  # the ordinary undated current/previous template
    end = f"{monthrange(year, 3 * quarter)[1]:02d}.{3 * quarter:02d}.{year:04d}"
    if match[3] is None:
        return match[2] == end
    return match[2] == f"01.01.{year:04d}" and match[3] == end


def _unit_multiplier(value: str) -> float:
    text = ascii_upper(unicodedata.normalize("NFC", value))
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    m = _TL.fullmatch(text)
    if not m:
        return np.nan
    if m[1] in {"BIN", "1.000", "1000"}:
        return 1e3
    if m[1] in {"MILYON", "1.000.000", "1000000"}:
        return 1e6
    return 1.0


def _unique(values, missing):
    """One agreed value; neither bad nor contradictory declarations are ignored."""
    return values[0] if values and all(v == values[0] for v in values[1:]) else missing


def _unit(cells):
    return _unique([_unit_multiplier(v) for v in cells[1:]], np.nan)


def _cells(td):
    # text_content() would also read a nested, physically different table.
    return [re.sub(r"\s+", " ", " ".join(x.itertext())).strip() if not x.xpath(".//table") else "" for x in td]


def _unread_unit(label):
    # The A0 reader recognizes its original spelling only. A variant is contrary
    # evidence, not proof that the preceding section's TL default still holds.
    return label != "Sunum Para Birimi" and ascii_upper(label) == "SUNUM PARA BIRIMI"


def _preamble(table):
    """Only an immediately adjacent, unit-row-only sibling can preface a title."""
    prev = table.getprevious()
    if prev is None or prev.tag != "table" or (prev.tail or "").strip() or prev.xpath(".//table"):
        return [], False
    rows = prev.xpath(".//tr")
    if len(rows) != 1 or [s.strip() for s in prev.itertext() if s.strip()] != [s.strip() for s in rows[0].itertext() if s.strip()]:
        return [], False
    c = _cells(rows[0].xpath("./td|./th"))
    return ([_unit(c)] if c and c[0] == "Sunum Para Birimi" else []), bool(c and _unread_unit(c[0]))


def _quarter_window(c, flat):
    """Read a current-column range, never dates guessed from file position or name."""
    if not flat or len(c) not in {6, 7}:
        return None
    labels = [ascii_upper(s) for s in c[3:]]
    ytd, quarter = _CURRENT_LABEL.fullmatch(labels[0]), _CURRENT_RANGE.fullmatch(labels[2])
    if not ytd or not quarter or not all(re.match(r"ONCEKI DONEM(?: |$)", s) for s in labels[1::2]):
        return None
    try:
        start, end = (datetime.strptime(s, "%d.%m.%Y").date() for s in quarter.groups())
        ytd_dates = [datetime.strptime(s, "%d.%m.%Y").date() for s in ytd.groups() if s]
    except ValueError:
        return None
    if ytd_dates and (ytd_dates[-1] != end or ytd_dates[0] > end):
        return None
    if start.day != 1 or end.day != monthrange(end.year, end.month)[1] or (end.year - start.year) * 12 + end.month - start.month != 2:
        return None
    return len(c), start.isoformat(), end.isoformat()


def _remaining_span(cells, nrows):
    """Number of subsequent rows whose columns may be shifted by a rowspan."""
    remaining = 0
    for cell in cells:
        raw = cell.get("rowspan", "1")
        if raw != "1":
            if not raw.isascii() or not raw.isdigit() or len(raw) > 6 or int(raw) == 0:
                return nrows  # zero extends to the end of the row group; no guessing on malformed spans
            remaining = max(remaining, int(raw) - 1)
    return remaining


@dataclass
class _Section:
    """Buffer just one section so a contradiction cannot leave half of it verified."""
    name: str | None = None
    fallback: float = np.nan
    fallback_proven: bool = False
    unit_veto: bool = False
    periods_proven: bool = True
    current_ytd: bool = True
    previous_ytd: bool = True
    declarations: list = field(default_factory=list)
    windows: list = field(default_factory=list)
    rows: list = field(default_factory=list)

    def amounts(self):
        if self.name in _SKIP:
            return
        scale = _unique(self.declarations, np.nan) if self.declarations else self.fallback
        window = _unique(self.windows, None)
        for i, label, note, values, flat, width in self.rows:
            # No local title, folded amount columns or a conflicting declaration: keep the line, not an invented TL value.
            unit = scale if self.name is not None and flat else np.nan
            amounts = [v * unit for v in values]
            dates = window[1:] if window and window[0] == width and np.isfinite(amounts[2]) else (None, None)
            # In multi-table filings the strict A1 totals require a local declaration.
            # A0 still reports the four ordinary amounts with the established table default.
            proven = np.isfinite(unit) and (bool(self.declarations) or self.fallback_proven) and not self.unit_veto
            cur = _tl_observation(values[0], amounts[0], proven)
            prev = _tl_observation(values[1], amounts[1], proven)
            # Never certify a contradictory explicit current/previous role or YTD interval.
            if not (self.periods_proven and self.current_ytd) and not np.isnan(values[0]):
                cur = (np.nan, "unverified_period")
            if not (self.periods_proven and self.previous_ytd) and not np.isnan(values[1]):
                prev = (np.nan, "unverified_period")
            yield self.name, i, label, note, *amounts, unit, *dates, *cur, *prev


def _table_rows(table, records, *, single_table, year, quarter):
    pending, pending_veto = _preamble(table)
    strict_default = single_table and not pending_veto
    can_default = not pending
    default = np.nan
    section = _Section()
    has_title = False
    spanning = 0
    for i, c, td in records:
        # A preceding rowspan changes the physical positions even on rows with no span attribute of their own.
        flat = not spanning and all(cell.get(a, "1") == "1" for cell in td for a in ("rowspan", "colspan"))
        spanning = max(0, spanning - 1, _remaining_span(td, len(records)))
        if _unread_unit(c[0]):
            strict_default = False
            if has_title and not section.rows:
                section.unit_veto = True
            else:
                pending_veto = True
            # This veto is solely for the new strict evidence; do not reinterpret old columns.
            continue
        if c[0] == "Sunum Para Birimi":
            scale = _unit(c)
            if has_title and not section.rows:
                section.declarations.append(scale)
                if scale != default:
                    default = np.nan
            else:
                pending.append(scale)
                if has_title:  # a section-specific change ends any leading table default for future sections
                    default = np.nan
            continue
        if len(c) == 2 and not c[0] and c[1]:
            yield from section.amounts()
            name = next((nm for nm, rx in SECTIONS if rx.match(c[1])), None)
            if not has_title and can_default and name:
                default = _unique(pending, np.nan)
            if name is None:  # an unfamiliar title is not proof of the old section
                default = np.nan
            section = _Section(name=name, fallback=default, fallback_proven=strict_default, unit_veto=pending_veto, declarations=pending)
            pending_veto = False
            pending = []
            has_title = True
            continue
        if len(c) < 5 or c[0]:
            continue
        if ascii_upper(c[1]) == "KALEM" or any(ascii_upper(x).startswith(("CARI DONEM", "ONCEKI DONEM")) for x in c[3:]):
            periods = [ascii_upper(x) for x in c[3:5]]
            if not (flat and re.match(r"CARI DONEM(?: |$)", periods[0]) and re.match(r"ONCEKI DONEM(?: |$)", periods[1])):
                section.periods_proven = False
            if section.name in {"income", "cashflow"}:
                section.current_ytd &= _stated_ytd(periods[0], "CARI", year, quarter)
                section.previous_ytd &= _stated_ytd(periods[1], "ONCEKI", year - 1, quarter)
            section.windows.append(_quarter_window(c, flat) if not section.rows else None)
            continue
        if not c[1]:
            continue
        values = [tr_number(x) for x in c[3:7]]
        if all(np.isnan(v) for v in values):
            continue  # a nonnumeric grouping row is not a data run or a unit boundary
        if pending_veto:
            section.unit_veto = True
            pending_veto = False
        if pending:
            if has_title:
                section.declarations.append(np.nan)  # unit between data runs without a new title: owner ambiguous
            pending = []
        if not has_title:
            can_default = False  # no preamble can jump over an intervening amount
        section.rows.append((i, c[1], c[2], values + [np.nan] * (4 - len(values)), flat and len(c) <= 7, len(c)))
    yield from section.amounts()


def parse_bytes(b: bytes, file_name: str) -> pd.DataFrame:
    """Parse one bulk-named HTML filing. Never share a last-seen multiplier across the document.

    A leading same-table declaration may govern that table's titled sections. A
    declaration before a new title or before its first amount belongs to that
    section, not the previous one's amounts. A headingless continuation, unknown
    currency/scale, or ambiguous section remains unverified. An isolated one-row
    unit preamble may also govern the *first* title of its adjacent sibling only.
    The optional ISO dates require an unmerged, local current-quarter column header;
    downstream users must still check its dates against the requested fiscal period.
    """
    import lxml.html

    m = FILE_NAME.match(file_name)
    if not m:
        raise ValueError(f"unexpected KAP file name: {file_name!r}")
    try:  # UTF-8 without a charset declaration would otherwise be read as Latin-1
        src: bytes | str = b.decode("utf-8")
    except UnicodeDecodeError:
        src = b  # let lxml use the declared charset (e.g. windows-1254)
    doc = lxml.html.fromstring(src)
    tables = defaultdict(list)
    statement_types = {}
    for i, tr in enumerate(doc.xpath("//tr")):
        table = next(tr.iterancestors("table"), None)
        td = tr.xpath("./td|./th")
        if table is None or not td:
            continue
        c = _cells(td)
        tables[table].append((i, c, td))
        if c[0] == "Finansal Tablo Niteliği":
            for value in c[1:]:
                if value:
                    statement_types.setdefault(ascii_upper(value), value)
    single_table = len(doc.xpath("descendant-or-self::table")) == 1
    year, quarter = int(m.group(3)), int(m.group(4))
    rows = [r for table, records in tables.items() for r in _table_rows(table, records, single_table=single_table, year=year, quarter=quarter)]
    d = pd.DataFrame(rows, columns=COLUMNS[:8] + ["unit", "current_3m_start", "current_3m_end", *_EVIDENCE]).sort_values("row", ignore_index=True)
    d["codes"] = m.group(1)
    d["notification_id"] = int(m.group(2))
    d["year"] = year
    d["quarter"] = quarter
    d["statement_type"] = next(iter(statement_types.values()), None)
    if len(statement_types) > 1:
        # The one-row-per-filing items API cannot represent these scopes as one statement.
        warnings.warn("conflicting statement types in HTML filing; amounts and units withheld", UserWarning, stacklevel=2)
        d["statement_type"] = None
        d[COLUMNS[4:8] + ["unit"]] = np.nan
        d[["current_3m_start", "current_3m_end"]] = None
        for amount, status in zip(_EVIDENCE[::2], _EVIDENCE[1::2]):
            d[amount] = np.nan
            d.loc[d[status].ne("missing"), status] = "unverified_unit"
    return d[COLUMNS]
