"""KAP current financial-statement template (2016Q2 onwards).

KAP bulk downloads name these files ``<CODES>_<notificationId>_<YYYY>_<Q>.xls`` but they are HTML
tables. Data rows look like ``['', label, note, current, previous, (current 3m, previous 3m)]``;
section titles are rows with two cells. The "Sunum Para Birimi" row gives the unit.
The established numeric columns retain their original conversion rules. The additional verified TL
columns require an explicit, unambiguous currency/scale declaration. A document-wide declaration
applies until a statement specifies its own; a statement declaration does not leak to the next one.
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


def parse_bytes(b: bytes, file_name: str) -> pd.DataFrame:
    """Parse one KAP HTML statement. ``file_name`` must follow the bulk-download naming scheme."""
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
    scope = 0  # before the first statement: document-level currency declaration
    section_has_rows = False
    pending_units: list[tuple[str, ...]] = []
    raw = []
    rows = []
    for i, tr in enumerate(doc.xpath("//tr")):
        c = [re.sub(r"\s+", " ", x.text_content()).strip() for x in tr.xpath("./td|./th")]
        if not c:
            continue
        if c[0] == "Sunum Para Birimi" and len(c) > 1:
            mult = _unit_multiplier(c[1])
            labels = tuple(c[1:])
            if scope == 0:
                proof.declare(0, *labels)
            # Real KAP HTML places each statement's "Sunum Para Birimi" before its
            # section title; buffer until either the next section starts or a row
            # arrives in the current section.
            pending_units.append(labels)
            continue
        if c[0] == "Finansal Tablo Niteliği" and len(c) > 1:
            stype = c[1]
            continue
        if len(c) == 2 and c[0] == "":
            for nm, rx in SECTIONS:
                if rx.match(c[1]):
                    sec = nm
                    scope += 1
                    section_has_rows = False
                    for labels in pending_units:
                        proof.declare(scope, *labels)
                    pending_units.clear()
                    break
            continue
        if sec in _SKIP:
            continue
        if len(c) >= 5 and c[0] == "" and any(x.startswith("Cari Dönem") for x in c[1:]):
            continue
        if len(c) >= 5 and c[0] == "" and c[1]:
            vals = [tr_number(x) for x in c[3:7]]
            if all(np.isnan(v) for v in vals):
                continue
            if pending_units:
                if section_has_rows:
                    # A unit declaration mid-section after data rows is ambiguous.
                    proof.scales[scope] = None
                else:
                    for labels in pending_units:
                        proof.declare(scope, *labels)
                pending_units.clear()
            section_has_rows = True
            vals += [np.nan] * (4 - len(vals))
            rows.append((sec, i, c[1], c[2], *vals))
            ref = proof.ref(scope, fallback=0)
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
