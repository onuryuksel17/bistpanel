"""KAP legacy financial-statement template (``MT_<CODE>.xls``, roughly 2009Q1 – 2016Q1).

Each workbook starts with a header line such as::

    ŞİRKET ÜNVANI / KOD , 2012/9 Aylık [...] 08.11.2012 17:45:12

which carries the period and the real publication timestamp. Sections (balance sheet, income
statement, cash flow, ...) follow, each with "Cari Dönem" (current) and "Önceki Dönem" (previous)
columns and a "Raporlama Birimi" (reporting unit) row. The original numeric columns retain their
historical conversion rules. The additional verified TL columns use the explicit unit of each
period column in each statement; ambiguous/absent currency declarations do not establish TL.
"""
from __future__ import annotations

import io
import os
import re
import warnings

import numpy as np
import pandas as pd

from .._text import tr_number
from ._units import EVIDENCE_COLUMNS, DeclaredUnits, add_evidence

SECTIONS = [
    ("balance", re.compile(r"^(Bilanço|Finansal Durum Tablosu)", re.I)),
    ("income", re.compile(r"^(Gelir Tablosu|Kar veya Zarar Tablosu|Kar veya Zarar ve Diğer)", re.I)),
    ("comprehensive", re.compile(r"^(Kapsamlı Gelir Tablosu|Diğer Kapsamlı Gelir Tablosu)", re.I)),
    ("cashflow", re.compile(r"^Nakit Ak", re.I)),
    ("equity_changes", re.compile(r"^(Özsermaye|Özkaynak) Değişim", re.I)),
    ("notes", re.compile(r"^Finansal Tablo Dipnot", re.I)),
]
_SKIP = {None, "equity_changes", "notes"}
HEADER = re.compile(r"^(.*?)/\s*([A-Z0-9\-]+)\s*,\s*(\d{4})/(\d+ Aylık|Yıllık)\s*\[.*?\]\s*([\d\.]+)?\s*([\d:]+)?")
PERIOD_TO_QUARTER = {"3 Aylık": 1, "6 Aylık": 2, "9 Aylık": 3, "Yıllık": 4}

#: Output columns of :func:`parse_bytes`.
COLUMNS = ["section", "row", "label", "current", "previous", "name", "code", "year", "period", "quarter",
           "published", "statement_type", "source_file", *EVIDENCE_COLUMNS]


def _unit_multiplier(u: str) -> float:
    u = u.upper()
    if "MİLYON" in u or "MILYON" in u:
        return 1e6
    if "BİN" in u or "BIN" in u:
        return 1e3
    if "TL" in u or u == "":
        return 1.0
    return np.nan  # foreign-currency report: flag with NaN


def parse_bytes(b: bytes, file_name: str = "") -> pd.DataFrame:
    """Parse one legacy ``MT_*.xls`` workbook into a long table (one row per statement line)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        v = pd.read_excel(io.BytesIO(b), header=None, dtype=object)
    lab = v[0].map(lambda x: str(x).strip() if pd.notna(x) else "")
    h = HEADER.match(lab.iloc[0]) if len(lab) else None
    base = os.path.basename(file_name.split("::")[-1])
    meta = dict(
        name=h.group(1).strip() if h else "",
        code=h.group(2) if h else base[3:-4],
        year=int(h.group(3)) if h else None,
        period=h.group(4) if h else None,
        published=((h.group(5) or "") + " " + (h.group(6) or "")).strip() if h else "",
    )
    rows = []
    sec = None
    ccur = cprev = None
    stype = None
    proof = DeclaredUnits()
    scope = 0  # legacy Raporlama Birimi belongs to each table and period column
    raw = []
    mult = 1.0
    for i in range(1, len(v)):
        label = lab.iloc[i]
        for nm, rx in SECTIONS:
            if rx.match(label) and all(pd.isna(x) or str(x).strip() == "" for x in v.iloc[i, 1:4]):
                sec = nm
                ccur = cprev = None
                scope += 1
                break
        if sec in _SKIP:
            continue
        cells = [str(x).strip() if pd.notna(x) else "" for x in v.iloc[i].tolist()]
        if "Cari Dönem" in cells:
            ccur = cells.index("Cari Dönem")
            cprev = cells.index("Önceki Dönem") if "Önceki Dönem" in cells else None
            continue
        if label == "Finansal Tablo Türü" and ccur is not None:
            stype = stype or cells[ccur]
            continue
        if label == "Raporlama Birimi" and ccur is not None:
            mult = _unit_multiplier(cells[ccur])
            proof.declare((scope, "current"), cells[ccur])
            proof.declare((scope, "previous"), cells[cprev] if cprev is not None else "")
            continue
        if label in ("Dönem", "") or ccur is None:
            continue
        raw_cur = tr_number(v.iat[i, ccur])
        raw_prev = tr_number(v.iat[i, cprev]) if cprev is not None else np.nan
        cur, prv = raw_cur * mult, raw_prev * mult
        raw.append((raw_cur, raw_prev, proof.ref((scope, "current")), proof.ref((scope, "previous"))))
        rows.append((sec, i, label, cur, prv))
    d = pd.DataFrame(rows, columns=["section", "row", "label", "current", "previous"])
    add_evidence(d, raw, proof, deduplicated=True)
    # the same line can appear in repeated empty template blocks: keep the filled one
    filled_mask = d[["current", "previous"]].notna().any(axis=1)
    filled = set(zip(d.section[filled_mask], d.label[filled_mask]))
    keep = filled_mask | ~pd.Series([(s, k) in filled for s, k in zip(d.section, d.label)], index=d.index)
    d = d[keep].drop_duplicates(["section", "label", "current", "previous"]).sort_values(["section", "row"])
    for k, x in meta.items():
        d[k] = x
    d["quarter"] = PERIOD_TO_QUARTER.get(meta["period"]) if meta["period"] else None
    d["statement_type"] = stype
    d["source_file"] = file_name
    return d[COLUMNS].reset_index(drop=True)
