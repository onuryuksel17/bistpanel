"""Read a user-supplied, rights-cleared table of single-class share exchanges.

Rows express acquirer shares per target share, at the exchange distribution date.
This module validates the CSV locally. It does not contact its sources, verify the
facts in them, resolve historical securities, or change any return calculation.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import TextIO

_HEADER = ["target", "acquirer", "ratio", "effective_date", "source_url"]
_CODE = re.compile(r"[A-Z][A-Z0-9]*")
_RATIO = re.compile(r"[0-9]+(?:\.[0-9]+)?")
# Only direct KAP disclosures, not a homepage or search. A well-formed URL is not evidence.
_SOURCE = re.compile(r"https://(?:www\.)?kap\.org\.tr/(?:tr|en)/Bildirim/[1-9][0-9]*/?")


@dataclass(frozen=True)
class Merger:
    target: str
    acquirer: str
    ratio: Decimal
    effective_date: date
    source_url: str


class NoMergerRowsError(ValueError):
    """No dataset is supplied; this does not mean no mergers occurred."""


def _read(stream: TextIO) -> tuple[Merger, ...]:
    csv_rows = csv.reader(stream, strict=True)
    rows: list[Merger] = []
    seen: set[tuple[str, date]] = set()
    try:
        if next(csv_rows, None) != _HEADER:
            raise ValueError(f"expected header: {','.join(_HEADER)}")
        for cells in csv_rows:
            line = csv_rows.line_num
            if len(cells) != len(_HEADER):
                raise ValueError(f"line {line}: expected five columns")
            target, acquirer, ratio_text, day, source = cells
            if not _CODE.fullmatch(target) or not _CODE.fullmatch(acquirer) or target == acquirer:
                raise ValueError(f"line {line}: expected two distinct uppercase exchange codes")
            if not _RATIO.fullmatch(ratio_text) or (ratio := Decimal(ratio_text)) <= 0:
                raise ValueError(f"line {line}: ratio must be a positive decimal")
            try:
                effective_date = date.fromisoformat(day)
            except ValueError:
                raise ValueError(f"line {line}: expected valid YYYY-MM-DD effective_date") from None
            if effective_date.isoformat() != day:
                raise ValueError(f"line {line}: expected YYYY-MM-DD effective_date")
            if not _SOURCE.fullmatch(source):
                raise ValueError(f"line {line}: expected direct HTTPS KAP disclosure URL")
            if (target, effective_date) in seen:
                raise ValueError(f"line {line}: duplicate or conflicting target and effective_date")
            seen.add((target, effective_date))
            rows.append(Merger(target, acquirer, ratio, effective_date, source))
    except csv.Error as exc:
        raise ValueError(f"line {csv_rows.line_num}: invalid CSV") from exc
    if not rows:
        raise NoMergerRowsError("no merger rows; supply a rights-cleared CSV (a header is not coverage)")
    return tuple(rows)


def load_mergers(path: str | Path | None = None) -> tuple[Merger, ...]:
    """Load all rows or raise ValueError; never skip a row or infer a missing ratio.

    With no argument, reads the packaged template. Until rights-cleared records
    are available the template is header-only, so this raises NoMergerRowsError.
    A caller's UTF-8 CSV may include a byte-order mark (common in Excel exports).
    """
    source = files("bistpanel").joinpath("data").joinpath("mergers.csv") if path is None else Path(path)
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        return _read(stream)
