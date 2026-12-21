"""KAP legacy financial-statement template (``MT_<CODE>.xls``, roughly 2009Q1 – 2016Q1).

Each workbook starts with a header line such as::

    ŞİRKET ÜNVANI / KOD , 2012/9 Aylık [...] 08.11.2012 17:45:12

which carries the period and the real publication timestamp. Sections (balance sheet, income
statement, cash flow, ...) follow, each with "Cari Dönem" (current) and "Önceki Dönem" (previous)
columns and a "Raporlama Birimi" (reporting unit) row. Values are scaled to TL only for explicitly recognized TL declarations;
foreign, missing or unclear units stay missing. Current and previous columns
use their own reporting-unit cell, not each other's currency or scale.
"""
from __future__ import annotations

import io
import os
import re
import warnings

import numpy as np
import pandas as pd

from .._text import ascii_upper, tr_number

SECTIONS = [
    ("balance", re.compile(r"^(Bilanço|Finansal Durum Tablosu)", re.I)),
    ("income", re.compile(r"^(Gelir Tablosu|Kar veya Zarar Tablosu|Kar veya Zarar ve Diğer)", re.I)),
    ("comprehensive", re.compile(r"^(Kapsamlı Gelir Tablosu|Diğer Kapsamlı Gelir Tablosu)", re.I)),
    ("cashflow", re.compile(r"^Nakit Ak", re.I)),
    ("equity_changes", re.compile(r"^(Özsermaye|Özkaynak) Değişim", re.I)),
    ("notes", re.compile(r"^Finansal Tablo Dipnot", re.I)),
]
_SKIP = {None, "equity_changes", "notes"}
HEADER = re.compile(
    r"^(.*?)/\s*([A-Z0-9\-]+)\s*,\s*(\d{4})/(\d+ Aylık|Yıllık)\s*"
    r"\[(?P<scope>[^\]]*)\]\s*(?P<date>[\d.]+)?\s*(?P<time>[\d:]+)?"
)
# Only established scope names in the free-form bracket are evidence. In a
# designated scope cell even an unfamiliar nonempty label must agree.
_SCOPE_NAMES = {
    "KONSOLIDE": "CONSOLIDATED", "CONSOLIDATED": "CONSOLIDATED",
    "KONSOLIDE OLMAYAN": "STANDALONE", "SOLO": "STANDALONE",
    "STANDALONE": "STANDALONE", "NON-CONSOLIDATED": "STANDALONE",
}
PERIOD_TO_QUARTER = {"3 Aylık": 1, "6 Aylık": 2, "9 Aylık": 3, "Yıllık": 4}

#: Output columns of :func:`parse_bytes`.
COLUMNS = ["section", "row", "label", "current", "previous", "name", "code", "year", "period", "quarter",
           "published", "statement_type", "source_file"]


_TL_UNIT = re.compile(r"(?:(BIN|MILYON|1\.000\.000|1\.000|1000000|1000|1) )?(?:TL|TRY|TURK LIRASI)")


def _unit_multiplier(u: str) -> float:
    """Scale only a complete, unambiguous TL declaration; never convert FX."""
    unit = ascii_upper(u)
    if unit.startswith("(") and unit.endswith(")"):
        unit = unit[1:-1].strip()
    match = _TL_UNIT.fullmatch(unit)
    if not match:
        return np.nan
    scale = match[1]
    if scale in {"MILYON", "1.000.000", "1000000"}:
        return 1e6
    if scale in {"BIN", "1.000", "1000"}:
        return 1e3
    return 1.0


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
        published=((h["date"] or "") + " " + (h["time"] or "")).strip() if h else "",
    )
    rows = []
    sec = None
    ccur = cprev = None
    stype = None
    scopes: set[str] = set()
    if h and (key := _SCOPE_NAMES.get(ascii_upper(h["scope"]))):
        scopes.add(key)
    seen: set = set()
    mult = prev_mult = np.nan
    for i in range(1, len(v)):
        label = lab.iloc[i]
        for nm, rx in SECTIONS:
            if rx.match(label) and all(pd.isna(x) or str(x).strip() == "" for x in v.iloc[i, 1:4]):
                sec = nm
                ccur = cprev = None
                mult = prev_mult = np.nan
                break
        if sec in _SKIP:
            continue
        cells = [str(x).strip() if pd.notna(x) else "" for x in v.iloc[i].tolist()]
        if cells.count("Cari Dönem") > 1 or cells.count("Önceki Dönem") > 1:
            raise ValueError("ambiguous legacy period header: repeated current or previous period columns")
        if "Cari Dönem" not in cells and "Önceki Dönem" in cells[1:]:
            raise ValueError("unsupported legacy period header without current column")
        if "Cari Dönem" in cells:
            new_cur = cells.index("Cari Dönem")
            new_prev = cells.index("Önceki Dönem") if "Önceki Dönem" in cells else None
            # A declaration belongs to this period at this physical column.
            if new_cur != ccur:
                mult = np.nan
            if new_prev != cprev:
                prev_mult = np.nan
            ccur, cprev = new_cur, new_prev
            continue
        if label == "Finansal Tablo Türü" and ccur is not None:
            for col in (ccur, cprev):
                if col is not None and (declared := ascii_upper(cells[col])):
                    scopes.add(_SCOPE_NAMES.get(declared, declared))
            if len(scopes) > 1:
                raise ValueError("conflicting legacy statement scopes; one extract cannot represent multiple scopes")
            stype = stype or cells[ccur]
            continue
        if label == "Raporlama Birimi" and ccur is not None:
            mult = _unit_multiplier(cells[ccur])
            prev_mult = _unit_multiplier(cells[cprev]) if cprev is not None else np.nan
            continue
        if label in ("Dönem", "") or ccur is None:
            continue
        cur = tr_number(v.iat[i, ccur]) * mult
        prv = (tr_number(v.iat[i, cprev]) if cprev is not None else np.nan) * prev_mult
        key = (sec, label)
        if np.isnan(cur) and np.isnan(prv) and key in seen:
            continue
        rows.append((sec, i, label, cur, prv))
        seen.add(key)
    d = pd.DataFrame(rows, columns=["section", "row", "label", "current", "previous"])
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
