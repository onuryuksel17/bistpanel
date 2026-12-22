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

from .._text import ascii_upper, number_status, tr_number
from .items import _DATE, _EVIDENCE, _flow_window, _header_key, _tl_observation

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
           "codes", "notification_id", "year", "quarter", "statement_type", "unit", "current_3m_start", "current_3m_end", "current_flow_interval",
           *_EVIDENCE, "distribution_region"]

_TL = re.compile(r"(?:(1|BIN|1\.000|1000|MILYON|1\.000\.000|1000000) )?(?:TL|TRY|TURK LIRASI)")
_CURRENT_RANGE = re.compile(rf"CARI DONEM {_DATE}\s*[-–—]\s*{_DATE}")
_CURRENT_LABEL = re.compile(rf"CARI DONEM(?: {_DATE}(?:\s*[-–—]\s*{_DATE})?)?")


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


def _metadata(cells, name):
    # Leading blank physical cells may indent a declaration. Never search arbitrary
    # text or accept a value after a different, nonempty leading label.
    first = next((i for i, v in enumerate(cells) if v), None)
    if first is None:
        return None
    raw = cells[first].strip()
    key, colon, inline = raw.partition(":")
    if _header_key(key) == name:
        return [name, *([inline.strip()] if colon and inline.strip() else []), *cells[first + 1:]]
    folded = _header_key(raw)
    if folded.startswith(name + " "):
        return [name, folded[len(name):].strip(), *cells[first + 1:]]
    return None


def _preamble(table):
    """Only an immediately adjacent, unit-row-only sibling can preface a title."""
    prev = table.getprevious()
    if prev is None or prev.tag != "table" or (prev.tail or "").strip() or prev.xpath(".//table"):
        return []
    rows = prev.xpath(".//tr")
    if len(rows) != 1 or [s.strip() for s in prev.itertext() if s.strip()] != [s.strip() for s in rows[0].itertext() if s.strip()]:
        return []
    c = _cells(rows[0].xpath("./td|./th"))
    decl = _metadata(c, "SUNUM PARA BIRIMI")
    return [_unit(decl)] if decl is not None else []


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
    region: int | None = None
    allocation_seen: bool = False
    fallback: float = np.nan
    fallback_proven: bool = False
    periods_proven: bool = True
    current_ytd: bool = True
    previous_ytd: bool = True
    current_flow_interval: str | None = None
    quarter_roles: bool = True
    declarations: list = field(default_factory=list)
    windows: list = field(default_factory=list)
    rows: list = field(default_factory=list)

    def grouping(self, i, label, note, flat):
        # Allocation headers are provenance, not data runs. Preserve intervening
        # blank group boundaries too, without consuming a pending unit or period.
        if self.name != "income":
            return
        self.allocation_seen |= "DAGILIM" in _header_key(label)
        if self.allocation_seen:
            yield (self.name, i, label, note, *([np.nan] * 5), None, None, None,
                   np.nan, "missing", np.nan, "missing", self.region if flat else None)

    def amounts(self):
        if self.name in _SKIP:
            return
        scale = _unique(self.declarations, np.nan) if self.declarations else self.fallback
        window = _unique(self.windows, None)
        for i, label, note, values, tokens, flat, width in self.rows:
            # No local title, folded amount columns or a conflicting declaration: keep the line, not an invented TL value.
            unit = scale if self.name is not None and flat and self.periods_proven else np.nan
            amounts = [v * unit for v in values]
            if not self.current_ytd:
                amounts[0] = np.nan
            if not self.previous_ytd:
                amounts[1] = np.nan
            if not self.quarter_roles:
                amounts[2:] = [np.nan, np.nan]
            dates = window[1:] if window and window[0] == width and np.isfinite(amounts[2]) else (None, None)
            # In multi-table filings the strict A1 totals require a local declaration.
            # A0 still reports the four ordinary amounts with the established table default.
            proven = np.isfinite(unit) and (bool(self.declarations) or self.fallback_proven)
            cur = _tl_observation(values[0], amounts[0], proven, token=tokens[0])
            prev = _tl_observation(values[1], amounts[1], proven, token=tokens[1])
            # Never certify a contradictory explicit current/previous role or YTD interval.
            if not (self.periods_proven and self.current_ytd) and not np.isnan(values[0]):
                cur = (np.nan, "unverified_period")
            if not (self.periods_proven and self.previous_ytd) and not np.isnan(values[1]):
                prev = (np.nan, "unverified_period")
            interval = self.current_flow_interval if self.current_ytd and np.isfinite(amounts[0]) else None
            yield self.name, i, label, note, *amounts, unit, *dates, interval, *cur, *prev, self.region


def _table_rows(table, records, *, single_table, year, quarter):
    pending = _preamble(table)
    can_default = not pending
    default = np.nan
    section = _Section()
    has_title = False
    spanning = 0
    for i, c, td in records:
        # A preceding rowspan changes the physical positions even on rows with no span attribute of their own.
        flat = not spanning and all(cell.get(a, "1") == "1" for cell in td for a in ("rowspan", "colspan"))
        spanning = max(0, spanning - 1, _remaining_span(td, len(records)))
        declaration = _metadata(c, "SUNUM PARA BIRIMI")
        if declaration is not None:
            scale = _unit(declaration)
            if has_title and not section.rows:
                section.declarations.append(scale)
                if scale != default:
                    default = np.nan
            else:
                pending.append(scale)
                if has_title and scale != default:  # a section-specific change ends any leading table default for future sections
                    default = np.nan
            continue
        if _metadata(c, "FINANSAL TABLO NITELIGI") is not None:
            continue  # scope is collected separately; a padded declaration is not an amount
        if len(c) == 2 and not c[0] and c[1]:
            if section.name == "income" and "DAGILIM" in _header_key(c[1]):
                yield from section.grouping(i, c[1], "", flat)
                continue
            yield from section.amounts()
            name = next((nm for nm, rx in SECTIONS if rx.match(c[1])), None)
            if not has_title and can_default and name:
                default = _unique(pending, np.nan)
            if name is None:  # an unfamiliar title is not proof of the old section
                default = np.nan
            section = _Section(name=name, region=i, fallback=default, fallback_proven=single_table, declarations=pending)
            pending = []
            has_title = True
            continue
        # Merged cells can shorten a period header below five physical cells.
        # Detect it before the shape filter so an explicitly reversed role never looks absent.
        keys = [_header_key(x) for x in c]
        header = "KALEM" in keys[:2] or any(x in {"CARI", "ONCEKI"} or re.match(r"(?:CARI|ONCEKI) DONEM(?: |:|$)", x) for x in keys[2:])
        if header:
            roles = keys[3:]
            ordered = (flat and not c[0] and 2 <= len(roles) <= 4 and re.match(r"CARI DONEM(?: |$)", roles[0])
                       and re.match(r"ONCEKI DONEM(?: |$)", roles[1]))
            if not ordered:
                section.periods_proven = False
            else:
                if len(roles) >= 3 and (not re.match(r"CARI DONEM(?: |$)", roles[2]) or
                                        (len(roles) == 4 and not re.match(r"ONCEKI DONEM(?: |$)", roles[3]))):
                    section.quarter_roles = False
                if section.name in {"income", "cashflow"}:
                    valid, explicit = _flow_window(roles[0], "CARI", year, quarter)
                    section.current_ytd &= valid
                    section.previous_ytd &= _flow_window(roles[1], "ONCEKI", year - 1, quarter)[0]
                    if explicit and not section.rows:
                        section.current_flow_interval = explicit
            section.windows.append(_quarter_window(c, flat) if not section.rows else None)
            continue
        if len(c) < 5 or c[0]:
            if 2 < len(c) < 5 and not c[0] and c[1]:
                # No quantitative roles are proved by this shape. A pure
                # heading may delimit an allocation without becoming a data run.
                yield from section.grouping(i, c[1], c[2], flat and not any(c[2:]))
            continue
        if not c[1]:
            continue
        # A nested physical table cannot establish a numeric cell in this table.
        tokens = ["<nested table>" if cell.xpath(".//table") else text for cell, text in zip(td[3:7], c[3:7])]
        values = [tr_number(x) for x in tokens]
        if all(number_status(token, value) == "missing" for token, value in zip(tokens, values)):
            yield from section.grouping(i, c[1], c[2], flat)
            continue
        if pending:
            if has_title:
                prior = _unique(section.declarations, np.nan) if section.declarations else section.fallback
                if not np.isfinite(prior) or any(x != prior for x in pending):
                    # A genuinely changed or unproved declaration between data runs has no unambiguous owner.
                    section.declarations.append(np.nan)
            pending = []
        if not has_title:
            can_default = False  # no preamble can jump over an intervening amount
        section.rows.append((i, c[1], c[2], values + [np.nan] * (4 - len(values)), tokens, flat and len(c) <= 7, len(c)))
    yield from section.amounts()


def parse_bytes(b: bytes, file_name: str) -> pd.DataFrame:
    """Parse one bulk-named HTML filing. Never share a last-seen multiplier across the document.

    A leading same-table declaration may govern that table's titled sections. A
    declaration before a new title or before its first amount belongs to that
    section, not the previous one's amounts. A headingless continuation, unknown
    currency/scale, or ambiguous section remains unverified. An isolated one-row
    unit preamble may also govern the *first* title of its adjacent sibling only.
    The optional YTD interval and ISO quarter dates require an unmerged, local column header;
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
        scope = _metadata(c, "FINANSAL TABLO NITELIGI")
        if scope is not None:
            for value in scope[1:]:
                if value:
                    statement_types.setdefault(_header_key(value), value)
    single_table = len(doc.xpath("descendant-or-self::table")) == 1
    year, quarter = int(m.group(3)), int(m.group(4))
    rows = [r for table, records in tables.items() for r in _table_rows(table, records, single_table=single_table, year=year, quarter=quarter)]
    local = ["unit", "current_3m_start", "current_3m_end", "current_flow_interval",
           *_EVIDENCE, "distribution_region"]
    d = pd.DataFrame(rows, columns=COLUMNS[:8] + local).sort_values("row", ignore_index=True)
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
        d[["current_3m_start", "current_3m_end", "current_flow_interval"]] = None
        for amount, status in zip(_EVIDENCE[::2], _EVIDENCE[1::2]):
            d[amount] = np.nan
            d.loc[d[status].ne("missing"), status] = "unverified_unit"
    return d[COLUMNS]
