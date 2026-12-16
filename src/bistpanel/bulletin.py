"""Borsa Istanbul daily equity market bulletins ("thb" archive).

The exchange publishes one zip per trading day. Up to about 2016 the bulletin is an Excel workbook
(one sheet per market segment, sometimes two sessions per day); later it is a ``;``-separated CSV
with a Turkish header line followed by an English header line.

:func:`download` mirrors the archive politely (serial requests, random waits, back-off on
429/5xx, on-disk cache, remembered holidays). :func:`parse_zip` / :func:`parse_dir` turn the
files into one long table with one row per instrument and day.

Prices in the bulletins are **raw**: they are not adjusted for splits, bonus issues or dividends.
See :mod:`bistpanel.actions` for building adjusted return series.
"""
from __future__ import annotations

import io
import logging
import os
import random
import re
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np
import pandas as pd

from ._text import ascii_upper

log = logging.getLogger(__name__)

URL = "https://www.borsaistanbul.com/data/thb/{y}/{m}/thb{y}{m}{d}{s}.zip"
USER_AGENT = "bistpanel (academic research; low request rate)"

#: Output columns of the parser. ``ca``, ``ref``, ``b100`` and ``mkt`` exist only in the CSV era.
COLUMNS = ["code", "date", "prev", "open", "low", "high", "close", "vwap", "value", "volume", "ca", "ref", "b100", "mkt"]
_NUMERIC = ["prev", "open", "low", "high", "close", "vwap", "value", "volume", "ref"]
_CODE = re.compile(r"^[A-Z0-9]{3,6}\.[A-Z]{1,2}$")


# --------------------------------------------------------------------------- download
def _fetch(url: str, timeout: float = 60, tries: int = 4) -> bytes | None | str:
    """Return the zip bytes, ``None`` for a missing day (404 / not a zip) or ``'FAIL'`` after retries."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                return b if b[:2] == b"PK" else None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            wait = 120 * (attempt + 1) if e.code in (429, 503) else 30 * (attempt + 1)
            log.warning("%s HTTP %s, sleeping %ss", url, e.code, wait)
            time.sleep(wait)
        except Exception as e:  # network errors: back off and retry
            log.warning("%s %r, retrying", url, e)
            time.sleep(30 * (attempt + 1))
    return "FAIL"


def download(
    start: str,
    end: str,
    dest: str | os.PathLike,
    min_wait: float = 1.2,
    max_wait: float = 2.0,
    fetch: Callable[[str], bytes | None | str] = _fetch,
) -> dict:
    """Download daily bulletins for business days in ``[start, end]`` into ``dest``.

    Already downloaded days and known non-trading days (``dest/missing.txt``) are skipped, so the
    function can be re-run to resume. Please keep the waits: the archive is a public service.

    Returns a summary dict with counts of ``downloaded``, ``missing``, ``skipped`` and ``failed`` days.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    miss_file = dest / "missing.txt"
    missing = set(miss_file.read_text().split()) if miss_file.exists() else set()
    out = {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 0}
    for t in pd.bdate_range(start, end):
        key = t.strftime("%Y%m%d")
        if key in missing or any((dest / f"thb{key}{s}.zip").exists() for s in (1, 2)):
            out["skipped"] += 1
            continue
        got: bool | None = False
        # up to 2016 the end-of-day file is session 2; afterwards there is a single session (1)
        for s in ((2, 1) if t.year <= 2016 else (1, 2)):
            url = URL.format(y=t.strftime("%Y"), m=t.strftime("%m"), d=t.strftime("%d"), s=s)
            b = fetch(url)
            time.sleep(random.uniform(min_wait, max_wait))
            if b == "FAIL":
                got = None
                break
            if b:
                (dest / f"thb{key}{s}.zip").write_bytes(b)
                got = True
                break
        if got is True:
            out["downloaded"] += 1
        elif got is None:
            out["failed"] += 1
        else:
            out["missing"] += 1
            missing.add(key)
            with miss_file.open("a") as f:
                f.write(key + "\n")
    return out


# --------------------------------------------------------------------------- parse
def _map_columns(header: Iterable) -> dict[str, int]:
    m: dict[str, int] = {}
    for j, h in enumerate(header):
        h = ascii_upper(h)
        if "KODU" in h and "code" not in m:
            m["code"] = j
        elif "ONCEKI KAPANIS" in h:
            m["prev"] = j
        elif h.startswith("ACILIS FIYATI"):
            m["open"] = j
        elif h.startswith("EN DUSUK"):
            m["low"] = j
        elif h.startswith("EN YUKSEK"):
            m["high"] = j
        elif h.startswith("KAPANIS FIYATI") and "close" not in m:
            m["close"] = j
        elif h.startswith("AGIRLIKLI ORTALAMA") and "vwap" not in m:
            m["vwap"] = j
        elif h.startswith("TOPLAM ISLEM HACMI"):
            m["value"] = j
        elif h.startswith("TOPLAM ISLEM ADEDI") or h.startswith("TOPLAM ISLEM MIKTARI"):
            m["volume"] = j
    return m


def _parse_excel(b: bytes) -> pd.DataFrame:
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sheets = pd.read_excel(io.BytesIO(b), sheet_name=None, header=None)
    for name, v in sheets.items():
        if str(name).strip().upper().startswith("BDTSP"):  # off-exchange block sales, not prices
            continue
        s = v.astype(str)
        is_hdr = s.apply(lambda c: c.str.contains("KAPANI", na=False)).any(axis=1)
        if not is_hdr.any():
            continue
        m = _map_columns(v.loc[is_hdr.idxmax()].tolist())
        if "code" not in m or "close" not in m:
            continue
        r = v[s[m["code"]].str.strip().str.match(_CODE)]
        if r.empty:
            continue
        d = pd.DataFrame({c: r[j].values for c, j in m.items()})
        d["sheet"] = str(name)
        out.append(d)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def _parse_csv(b: bytes) -> pd.DataFrame:
    txt = b[3:].decode("utf-8") if b[:3] == b"\xef\xbb\xbf" else b.decode("utf-8", errors="replace")
    lines = txt.splitlines()
    # line 0: Turkish header, line 1: English header, then data
    d = pd.read_csv(io.StringIO("\n".join([lines[0]] + lines[2:])), sep=";", dtype=str)
    d.columns = [ascii_upper(c) for c in d.columns]

    def g(c: str):
        return d[c] if c in d else np.nan

    return pd.DataFrame(
        {
            "code": g("ISLEM KODU"), "prev": g("ONCEKI KAPANIS FIYATI"), "open": g("ACILIS FIYATI"),
            "low": g("EN DUSUK FIYAT"), "high": g("EN YUKSEK FIYAT"), "close": g("KAPANIS FIYATI"),
            "vwap": g("A.O.F"), "value": g("TOPLAM ISLEM HACMI"), "volume": g("TOPLAM ISLEM ADEDI"),
            "ca": g("OZSERMAYE HALI"), "ref": g("REFERANS FIYAT"), "b100": g("BIST 100 ENDEKS"), "mkt": g("PAZAR"),
        }
    )


def parse_bytes(b: bytes, member_name: str, date: pd.Timestamp | str) -> pd.DataFrame:
    """Parse one bulletin file (the content of the zip) into the long format."""
    d = _parse_csv(b) if member_name.lower().endswith(".csv") else _parse_excel(b)
    if d.empty:
        return d
    d["code"] = d["code"].astype(str).str.strip()
    d["date"] = pd.Timestamp(date)
    for c in _NUMERIC:
        if c in d:
            d[c] = pd.to_numeric(d[c].astype(str).str.replace(",", ".", regex=False), errors="coerce")
    return d


def parse_zip(path: str | os.PathLike) -> pd.DataFrame:
    """Parse one ``thbYYYYMMDD{s}.zip`` file. The trading date is taken from the file name."""
    path = Path(path)
    date = pd.Timestamp(path.name[3:11])
    with zipfile.ZipFile(path) as z:
        name = z.namelist()[0]
        b = z.read(name)
    return parse_bytes(b, name, date)


def parse_dir(
    folder: str | os.PathLike, limit: int | None = None, equities_only: bool = False
) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Parse every bulletin zip in ``folder``.

    Returns ``(table, errors)``. With ``equities_only=True`` only ``.E`` instruments (shares) are kept.
    Duplicate (code, date) rows, e.g. from two sessions, keep the first occurrence.
    """
    files = sorted(Path(folder).glob("thb*.zip"))[:limit]
    parts, bad = [], []
    for f in files:
        try:
            parts.append(parse_zip(f))
        except Exception as e:  # keep going; report at the end
            bad.append((str(f), repr(e)))
    if not parts:
        return pd.DataFrame(columns=COLUMNS), bad
    out = pd.concat(parts, ignore_index=True).drop_duplicates(["code", "date"])
    if equities_only:
        out = out[out["code"].str.endswith(".E")]
    return out.reset_index(drop=True), bad


def apply_code_changes(prices: pd.DataFrame, changes: pd.DataFrame, *, as_of=None) -> pd.DataFrame:
    """Link .E ticker renames up to a cutoff day, preserving prices and original codes.

    Pass old_code, new_code (bare symbols or .E) and effective_date (first new trading day).
    Use only verified renames. The inclusive cutoff applies to prices and changes.
    """
    if "original_code" in prices:
        raise ValueError("original_code already present, use original prices")
    rows = prices.copy()
    history = changes[["old_code", "new_code", "effective_date"]].copy()
    days = pd.to_datetime(rows.date).dt.normalize()
    history["effective_date"] = pd.to_datetime(history.effective_date).dt.normalize()
    if history.isna().any().any() or rows.code.isna().any() or days.isna().any():
        raise ValueError("missing date or symbol")
    if as_of is not None:
        cutoff = pd.Timestamp(as_of).normalize()
        if pd.isna(cutoff):
            raise ValueError("missing cutoff")
        rows = rows.loc[days <= cutoff].copy()
        days = days.loc[days <= cutoff]
        history = history.loc[history.effective_date <= cutoff].copy()
    fields = ["old_code", "new_code"]
    for field in fields:
        symbols = history[field].astype(str).str.strip().str.upper().str.removesuffix(".E")
        if not symbols.str.fullmatch("[A-Z0-9]{3,6}").all():
            raise ValueError("expected equity tickers with optional .E suffix")
        history[field] = symbols + ".E"
    history = history.drop_duplicates()
    if any(history.duplicated(["effective_date", field]).any() for field in fields):
        raise ValueError("ambiguous ticker changes on the same date")
    rows["original_code"] = rows.code
    codes = rows.code.to_numpy(dtype=object, copy=True)
    positions = rows.groupby("code", observed=True).indices.copy()
    for day, group in history.groupby("effective_date", sort=True):
        if set(group.old_code).intersection(group.new_code):
            raise ValueError("ambiguous same-day chain")
        for old, new in zip(group.old_code, group.new_code):
            if old not in positions:
                continue
            idx = positions[old]
            before = (days.iloc[idx] < day).to_numpy()
            codes[idx[before]] = new
            positions[old] = idx[~before]
            positions[new] = np.concatenate([positions.get(new, np.empty(0, dtype=int)), idx[before]])
    rows["code"] = codes
    if pd.MultiIndex.from_arrays([days, codes]).has_duplicates:
        raise ValueError("ticker collision: multiple observations for the same day and code")
    return rows
