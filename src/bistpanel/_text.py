"""Small text helpers for Turkish financial documents."""
from __future__ import annotations

import re

import numpy as np

_ASCII_MAP = str.maketrans("İŞĞÜÖÇıışğüöç", "ISGUOCIisguoc")


def tr_upper(s: str) -> str:
    """Upper-case with Turkish dotted/dotless i rules (``i`` -> ``İ``, ``ı`` -> ``I``)."""
    return s.replace("i", "İ").replace("ı", "I").upper()


def ascii_upper(s: object) -> str:
    """Upper-case, fold Turkish letters to ASCII and collapse whitespace (for header matching)."""
    h = str(s).upper().replace("\n", " ")
    h = h.translate(_ASCII_MAP)
    return re.sub(r"\s+", " ", h).strip()


def norm_label(s: object) -> str:
    """Normalise a statement line label: collapse whitespace, drop leading '- ' sub-item markers."""
    s = re.sub(r"\s+", " ", str(s)).strip()
    return re.sub(r"^[\-–]+\s*", "", s)


def tr_number(x: object) -> float:
    """Parse a number written in Turkish style.

    Handles ``1.234.567,89``, ``(1.234)`` (negative), ``-``/empty (NaN) and plain floats.
    """
    if x is None:
        return np.nan
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(" ", "").replace("\xa0", "")
    if s in ("", "-", "nan", "NaN"):
        return np.nan
    # U+2212 is a numeric sign, not a dash placeholder. Only normalize a
    # single leading sign before a digit; leave embedded/doubled signs invalid.
    if s.startswith("−") and s[1:2].isdecimal():
        s = "-" + s[1:]
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if re.fullmatch(r"-?[\d\.]+,\d+", s) or re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "").replace(",", ".")
    elif "," in s and "." not in s:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return np.nan
    return -v if neg else v
