"""Small text helpers for Turkish financial documents."""
from __future__ import annotations

import re
import unicodedata
from numbers import Real

import numpy as np
import pandas as pd

_ASCII_MAP = str.maketrans("İŞĞÜÖÇıışğüöç", "ISGUOCIisguoc")


def tr_upper(s: str) -> str:
    """Upper-case with Turkish dotted/dotless i rules (``i`` -> ``İ``, ``ı`` -> ``I``)."""
    return unicodedata.normalize("NFC", s).replace("i", "İ").replace("ı", "I").upper()


def ascii_upper(s: object) -> str:
    """Upper-case, fold Turkish letters to ASCII and collapse whitespace (for header matching)."""
    h = unicodedata.normalize("NFC", str(s)).upper().replace("\n", " ")
    h = h.translate(_ASCII_MAP)
    return re.sub(r"\s+", " ", h).strip()


def norm_label(s: object) -> str:
    """Normalise a statement line label: collapse whitespace, drop leading '- ' sub-item markers."""
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(s))).strip()
    return re.sub(r"^[\-–]+\s*", "", s)


def tr_number(x: object) -> float:
    """Parse a number written in Turkish style.

    Handles ``1.234.567,89``, ``(1.234)`` (negative), ``-``/empty (NaN) and plain floats.
    """
    if x is None or isinstance(x, (bool, np.bool_, np.timedelta64)):
        return np.nan
    if isinstance(x, Real):
        try:
            value = float(x)
        except (ValueError, TypeError, OverflowError):
            return np.nan
        return value if np.isfinite(value) else np.nan

    s = str(x).strip().replace(" ", "").replace("\xa0", "")
    accounting = "(" in s or ")" in s
    if accounting:
        # A single pair supplies the negative sign. Never flip an already signed
        # value, peel arbitrary parentheses, or silently repair a broken token.
        if not re.fullmatch(r"\([^()+\-−]+\)", s):
            return np.nan
        s = s[1:-1]
    if s.startswith("−") and s[1:2].isdecimal():
        s = "-" + s[1:]
    if "," in s:
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+", s):
            return np.nan
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", s):
        return np.nan
    v = float(s)
    if not np.isfinite(v):
        return np.nan
    return -v if accounting else v


def number_status(token: object, parsed: float) -> str:
    """Distinguish a blank/sentinel from a present, rejected financial value."""
    if np.isfinite(parsed):
        return "ok"
    if isinstance(token, str):
        return "missing" if token.strip() in {"", "-"} else "unparseable"
    return "missing" if pd.isna(token) else "unparseable"


_SCOPE_KEYS = {
    **dict.fromkeys(("KONSOLIDE", "CONSOLIDATED", "GROUP"), "consolidated"),
    **dict.fromkeys(("SOLO", "BIREYSEL", "SEPARATE", "STANDALONE", "NON-CONSOLIDATED",
                     "KONSOLIDE OLMAYAN", "KONSOLIDE DEGIL"), "solo"),
}


def statement_scope(value: object) -> str | None:
    """Closed statement perimeter vocabulary; unrelated labels are not evidence."""
    return _SCOPE_KEYS.get(ascii_upper(value)) if isinstance(value, str) else None
