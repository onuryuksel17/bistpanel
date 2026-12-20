"""Strict, explicitly declared TL units for new financial items (legacy outputs are unchanged)."""
from __future__ import annotations

import re
import unicodedata

import numpy as np
import pandas as pd

from .._text import ascii_upper


def _to_tl(label):
    text = ascii_upper(unicodedata.normalize("NFC", str(label)))
    match = re.fullmatch(r"(?:(1|BIN|1\.000|1000|MILYON|1\.000\.000|1000000) )?(?:TL|TRY|TURK LIRASI)", text)
    if not match:
        return None
    scale = match[1]
    if scale in {"BIN", "1.000", "1000"}:
        return 1000
    if scale in {"MILYON", "1.000.000", "1000000"}:
        return 1_000_000
    return 1


class DeclaredUnits:
    """Units attach only after a declaration. Conflicting declarations invalidate that scope."""

    def __init__(self):
        self.scales = {}

    def declare(self, key, *labels):
        values = {_to_tl(label) for label in labels if str(label).strip()}
        value = next(iter(values)) if len(values) == 1 else None
        if key in self.scales and self.scales[key] != value:
            value = None
        self.scales[key] = value

    def ref(self, key, fallback=None):
        if key in self.scales:
            return key, key
        if fallback in self.scales:
            return fallback, key
        return None

    def convert(self, raw, ref):
        if pd.isna(raw):
            return np.nan, "missing"
        if ref is not None:
            used, scope = ref
            scale = self.scales[used]
            if scale is not None and self.scales.get(scope, scale) == scale:
                with np.errstate(over="ignore", invalid="ignore"):
                    value = np.multiply(float(raw), scale)
                if np.isfinite(value):
                    return value, "ok"
                return np.nan, "nonfinite"
        return np.nan, "unverified_unit"


EVIDENCE_COLUMNS = ["verified_current_tl", "current_tl_status", "verified_previous_tl", "previous_tl_status"]


def add_evidence(d, rows, units, *, deduplicated=False):
    """Attach separately converted values without changing the old numeric columns."""
    for i, col in enumerate(("current", "previous")):
        observed = [units.convert(record[i], record[i + 2]) for record in rows]
        value, status = f"verified_{col}_tl", f"{col}_tl_status"
        d[value] = [entry[0] for entry in observed]
        d[status] = [entry[1] for entry in observed]
        if deduplicated and not d.empty:
            # The legacy parser historically collapses rows equal in its original
            # (less strict) columns. Do not lose a conflict in the added evidence.
            by = [d.section, d.label]
            counts = d[value].groupby(by).transform("nunique")
            uncertain = (~d[status].isin(["ok", "missing"])).groupby(by).transform("any")
            conflict = counts.gt(1) | (counts.gt(0) & uncertain)
            d.loc[conflict, [value, status]] = [np.nan, "conflict"]
            # Retaining an unknown rather than an empty member of an identical
            # legacy group must not depend on the source row order.
            d.loc[uncertain & counts.eq(0), status] = "unverified_unit"
