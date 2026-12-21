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
from .items import _EVIDENCE, _flow_window, _header_key, _tl_observation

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
           "published", "statement_type", "source_file", *_EVIDENCE, "current_flow_interval", "previous_flow_interval"]


_TL_UNIT = re.compile(r"(?:(BIN|MILYON|1\.000\.000|1\.000|1000000|1000|1) )?(?:TL|TRY|TURK LIRASI)")


def _unit_multiplier(u: str) -> float:
    """Scale only a complete, unambiguous TL declaration; never convert FX."""
    unit = _header_key(u)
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
        v = pd.read_excel(io.BytesIO(b), header=None, dtype=object, keep_default_na=False)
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
    allocation = 0
    rows = []
    sec = None
    ccur = cprev = None
    stype = None
    scopes: set[str] = set()
    if h and (key := _SCOPE_NAMES.get(ascii_upper(h["scope"]))):
        scopes.add(key)
    # Track only contradictions in the *same physical period column*. Scales and
    # conversion still come exclusively from A0's mult/prev_mult, never a second parser.
    declarations = {}
    conflicts = set()
    observations = []
    cur_scope = prev_scope = None
    pending = None
    preheader_clear = True
    invalid_periods = set()
    # Never infer a duration from the document title or another statement/physical column.
    explicit_windows = {}
    filed_year = meta["year"]
    filed_quarter = PERIOD_TO_QUARTER.get(meta["period"])
    mult = prev_mult = np.nan
    for i in range(1, len(v)):
        previous_unit, pending = pending, None  # exactly adjacent rows, never across a blank or a section
        label = lab.iloc[i]
        for nm, rx in SECTIONS:
            if rx.match(label) and all(pd.isna(x) or str(x).strip() == "" for x in v.iloc[i, 1:4]):
                sec = nm
                allocation = 0
                ccur = cprev = None
                cur_scope = prev_scope = None
                previous_unit = None
                preheader_clear = True
                mult = prev_mult = np.nan
                break
        if sec in _SKIP:
            continue
        cells = [str(x).strip() if pd.notna(x) else "" for x in v.iloc[i].tolist()]
        key = _header_key(label).removesuffix(":").rstrip()
        role = [_header_key(x) for x in cells]
        if role.count("CARI DONEM") > 1 or role.count("ONCEKI DONEM") > 1:
            raise ValueError("ambiguous legacy period header: repeated current or previous period columns")
        if "CARI DONEM" not in role and "ONCEKI DONEM" in role[1:]:
            raise ValueError("unsupported legacy period header without current column")
        if "CARI DONEM" in role:
            new_cur = role.index("CARI DONEM")
            new_prev = role.index("ONCEKI DONEM") if "ONCEKI DONEM" in role else None
            # A declaration belongs to this period at this physical column.
            if new_cur != ccur:
                cur_scope = (i, "current")
                mult = np.nan
            if new_prev != cprev:
                prev_scope = (i, "previous")
                prev_mult = np.nan
            ccur, cprev = new_cur, new_prev
            preheader_clear = False
            if previous_unit is None:
                continue
            # This first period header names the physical cells of the immediately preceding declaration.
            # A declaration in an already active layout may never be rebound on a moved header.
            key, cells = "RAPORLAMA BIRIMI", previous_unit

        if key == "FINANSAL TABLO TURU" and ccur is not None:
            for col in (ccur, cprev):
                if col is not None and (declared := ascii_upper(cells[col])):
                    scopes.add(_SCOPE_NAMES.get(declared, declared))
            if len(scopes) > 1:
                raise ValueError("conflicting legacy statement scopes; one extract cannot represent multiple scopes")
            stype = stype or cells[ccur]
            continue
        if key == "RAPORLAMA BIRIMI" and ccur is None:
            if previous_unit is not None:
                preheader_clear = False  # competing pre-header rows are not one unambiguous declaration
            if preheader_clear:
                pending = cells
            continue
        if key == "RAPORLAMA BIRIMI" and ccur is not None:
            mult = _unit_multiplier(cells[ccur])
            prev_mult = _unit_multiplier(cells[cprev]) if cprev is not None else np.nan
            for scope, scale in ((cur_scope, mult), (prev_scope, prev_mult)):
                if scope is not None:
                    if scope in declarations and declarations[scope] != scale:
                        conflicts.add(scope)
                    declarations[scope] = scale
            continue
        if key == "DONEM" and ccur is not None and sec in {"income", "cashflow", "comprehensive"}:
            for col, scope, prefix, year in ((ccur, cur_scope, "CARI", filed_year), (cprev, prev_scope, "ONCEKI", (filed_year or 0) - 1)):
                if col is not None and cells[col]:
                    period_label = f"{prefix} DONEM {_header_key(cells[col])}"
                    if not _flow_window(period_label, prefix, year, filed_quarter)[0]:
                        invalid_periods.add(scope)
                    elif window := _flow_window(period_label, prefix, year, filed_quarter)[1]:
                        explicit_windows[scope] = window
            continue
        if key in ("DONEM", "") or ccur is None:
            if ccur is None and any(not np.isnan(tr_number(x)) for x in cells[1:]):
                preheader_clear = False
            continue
        # A P&L distribution and an OCI distribution can contain exactly the
        # same parent label and amounts without being the same source row.
        if sec in {"income", "comprehensive"} and "DAGILIM" in key:
            allocation = i
        tokens = (v.iat[i, ccur], v.iat[i, cprev] if cprev is not None else None)
        raw = tuple(tr_number(token) for token in tokens)
        normalized = (raw[0] * mult, raw[1] * prev_mult)
        rows.append((sec, allocation, i, label, *normalized))
        observations.append(((raw[0], normalized[0], mult, cur_scope, tokens[0]), (raw[1], normalized[1], prev_mult, prev_scope, tokens[1])))
    d = pd.DataFrame(rows, columns=["section", "_allocation", "row", "label", "current", "previous"])
    for j, (amount, status) in enumerate(zip(_EVIDENCE[::2], _EVIDENCE[1::2])):
        invalid = [r[j][3] in invalid_periods for r in observations]
        side = ("current", "previous")[j]
        d.loc[invalid, side] = np.nan
        d[f"{side}_flow_interval"] = [None if bad else explicit_windows.get(record[j][3]) for record, bad in zip(observations, invalid)]
        checked = [(np.nan, "unverified_period") if scope in invalid_periods and not np.isnan(raw) else
                   _tl_observation(raw, value, np.isfinite(scale) and scope not in conflicts, token=token)
                   for record in observations for raw, value, scale, scope, token in (record[j],)]
        d[amount] = [value for value, _ in checked]
        d[status] = pd.Series([state for _, state in checked], index=d.index, dtype="object")
        if len(d):
            # Mark all ambiguous copies before the historical template dedup drops empty rows.
            by = [d.section, d["_allocation"], d.label]
            counts = d[amount].groupby(by).transform("nunique")
            uncertain = (~d[status].isin(["ok", "missing"])).groupby(by).transform("any")
            bad_period = d[status].eq("unverified_period").groupby(by).transform("any")
            malformed = d[status].eq("unparseable").groupby(by).transform("any")
            conflict = counts.gt(1) | (counts.gt(0) & uncertain)
            d.loc[conflict, [amount, status]] = [np.nan, "conflict"]
            d.loc[uncertain & counts.eq(0), status] = "unverified_unit"
            d.loc[malformed & counts.eq(0), status] = "unparseable"
            d.loc[bad_period & counts.eq(0), status] = "unverified_period"
    # the same line can appear in repeated empty template blocks: keep the filled one
    filled_mask = d[["current", "previous"]].notna().any(axis=1)
    # Once a distribution opens, even a blank nonmember row can end it.
    # Deduping across those rows could attach an OCI amount to P&L.
    d["_dedup_group"] = d["_allocation"].where(d["_allocation"].eq(0), d.row)
    identity = ["section", "_dedup_group", "label"]
    has_filled = filled_mask.groupby([d[col] for col in identity]).transform("any")
    d = d.loc[filled_mask | ~has_filled].drop_duplicates([*identity, "current", "previous"]).sort_values(["section", "row"])
    for k, x in meta.items():
        d[k] = x
    d["quarter"] = PERIOD_TO_QUARTER.get(meta["period"]) if meta["period"] else None
    d["statement_type"] = stype
    d["source_file"] = file_name
    return d[COLUMNS].reset_index(drop=True)
