"""KAP current financial-statement template (2016Q2 onwards).

KAP bulk downloads name these files ``<CODES>_<notificationId>_<YYYY>_<Q>.xls`` but they are HTML
tables. Data rows look like ``['', label, note, current, previous, (current 3m, previous 3m)]``;
section titles are rows with two cells. The "Sunum Para Birimi" row gives the unit.
The established numeric columns retain their original conversion rules. The additional verified TL
columns require an explicit, unambiguous currency/scale declaration; see the topology in
:func:`parse_bytes`. The legacy numeric columns are not proof of TL units.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from .._text import tr_number
from ._units import EVIDENCE_COLUMNS, DeclaredUnits, add_evidence

SECTIONS = [
    ("balance", re.compile(r"^Finansal Durum Tablosu")),
    ("income", re.compile(r"^Kar veya Zarar")),
    ("comprehensive", re.compile(r"^Diğer Kapsamlı Gelir")),
    ("cashflow", re.compile(r"^Nakit Akış Tablosu")),
    ("equity_changes", re.compile(r"^Özkaynaklar Değişim")),
]
_SKIP = {None, "equity_changes", "comprehensive"}
FILE_NAME = re.compile(r"^(.+?)_(\d+)_(\d{4})_(\d)\.xls$")

#: Output columns of :func:`parse_bytes`.
COLUMNS = ["section", "row", "label", "note", "current", "previous", "current_3m", "previous_3m",
           "codes", "notification_id", "year", "quarter", "statement_type", "unit", *EVIDENCE_COLUMNS]


def _unit_multiplier(u: str) -> float:
    u = u.upper()
    if "1.000.000" in u:
        m = 1e6
    elif "1.000" in u:
        m = 1e3
    else:
        m = 1.0
    if "TL" not in u and "TRY" not in u:
        m = np.nan
    return m


def _enclosing_table(tr):
    parent = tr.getparent()
    while parent is not None and parent.tag != "table":
        parent = parent.getparent()
    return parent


def _cells(tr):
    return [re.sub(r"\s+", " ", x.text_content()).strip() for x in tr.xpath("./td|./th")]


def _adjacent_unit_preamble(table):
    """The only cross-table edge: an adjacent sibling containing just one unit row."""
    prev = table.getprevious()
    if prev is None or prev.tag != "table" or (prev.tail or "").strip():
        return None
    rows = prev.xpath(".//tr")
    if len(rows) != 1 or prev.xpath(".//table"):
        return None
    # A caption, note or other text outside the row also makes this a mixed table.
    content = [s.strip() for s in prev.itertext() if s.strip()]
    if content != [s.strip() for s in rows[0].itertext() if s.strip()]:
        return None
    c = _cells(rows[0])
    return tuple(c[1:]) if len(c) > 1 and c[0] == "Sunum Para Birimi" else None


def parse_bytes(b: bytes, file_name: str) -> pd.DataFrame:
    """Parse a bulk-named KAP HTML filing; strict TL evidence follows physical tables.

    A unit may precede a recognized title in the same table (no intervening data),
    or follow that title before numeric rows. The sole cross-table exception is a
    separate, unit-row-only, immediately preceding sibling table: its declaration
    belongs to the first title only, never past data, another section or table.
    A leading scope-0 default across sections is allowed only in a single-table
    filing. After numeric rows, a same-table declaration must lead to a new title;
    further numeric rows in that section instead make its unit ambiguous. Blank
    numeric placeholders are not data. Headingless tables cannot verify amounts.
    These rules govern the added TL evidence, not the historical numeric columns.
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
    sec = None
    mult = 1.0
    stype = None
    proof = DeclaredUnits()
    scope = 0  # 0 = before the first statement
    tables = doc.xpath("//table")
    allow_default = len(tables) == 1
    adjacent = {t: labels for t in tables if (labels := _adjacent_unit_preamble(t)) is not None}
    active_table = section_table = None
    section_has_numeric = False
    pending: list[tuple[str, ...]] = []
    raw = []
    rows = []
    for i, tr in enumerate(doc.xpath("//tr")):
        tbl = _enclosing_table(tr)
        if tbl is not active_table:
            # Drop evidence even when the new table has no title. The only permitted
            # external preamble is consumed once; revisiting a nested table cannot replay it.
            active_table, section_table = tbl, None
            section_has_numeric = False
            pending.clear()
            if tbl in adjacent:
                pending.append(adjacent.pop(tbl))
        c = _cells(tr)
        if not c:
            continue
        if c[0] == "Sunum Para Birimi" and len(c) > 1:
            mult = _unit_multiplier(c[1])
            if tbl is not None:
                labels = tuple(c[1:])
                if tbl is section_table and not section_has_numeric:
                    proof.declare(scope, *labels)
                else:
                    pending.append(labels)
                    if scope:
                        allow_default = False
            continue
        if c[0] == "Finansal Tablo Niteliği" and len(c) > 1:
            stype = c[1]
            continue
        if len(c) == 2 and c[0] == "":
            for nm, rx in SECTIONS:
                if rx.match(c[1]):
                    sec = nm
                    scope += 1
                    section_table = tbl
                    section_has_numeric = False
                    for labels in pending:
                        proof.declare(scope, *labels)
                        if scope == 1 and allow_default:
                            proof.declare(0, *labels)
                    pending.clear()
                    break
            continue
        if len(c) >= 5 and c[0] == "" and any(x.startswith("Cari Dönem") for x in c[1:]):
            continue
        if len(c) >= 5 and c[0] == "" and c[1]:
            vals = [tr_number(x) for x in c[3:7]]
            has_num = not all(np.isnan(v) for v in vals)
            local = tbl is not None and tbl is section_table
            if has_num:
                if local:
                    if pending:
                        # Two numeric runs with a declaration between them, but no new title.
                        proof.scales[scope] = None
                    section_has_numeric = True
                elif scope == 0:
                    allow_default = False
                # A pre-title numeric row is a barrier even when legacy parsing skips it.
                pending.clear()
            if sec in _SKIP or not has_num:
                continue
            vals += [np.nan] * (4 - len(vals))
            rows.append((sec, i, c[1], c[2], *vals))
            ref = proof.ref(scope, fallback=0 if allow_default else None) if local else None
            raw.append((vals[0], vals[1], ref, ref))
    d = pd.DataFrame(rows, columns=COLUMNS[:8])
    add_evidence(d, raw, proof)
    for col in ["current", "previous", "current_3m", "previous_3m"]:
        d[col] = d[col] * mult
    d["codes"] = m.group(1)
    d["notification_id"] = int(m.group(2))
    d["year"] = int(m.group(3))
    d["quarter"] = int(m.group(4))
    d["statement_type"] = stype
    d["unit"] = mult
    return d[COLUMNS]
