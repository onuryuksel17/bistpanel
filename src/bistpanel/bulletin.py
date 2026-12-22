"""Borsa Istanbul daily equity market bulletins ("thb" archive).

Before 30 November 2015 the bulletin is an Excel workbook per trading session
(one sheet per market segment, up to two sessions per day); later it is a ``;``-separated CSV
with a Turkish header line followed by an English header line.

:func:`download` mirrors the archive politely (serial requests, random waits, back-off on
429/5xx, on-disk cache, remembered holidays). :func:`parse_zip` reads one file, which may
cover just one session. Use :func:`parse_dir` for one row per instrument and trading day.

Prices in the bulletins are **raw**: they are not adjusted for splits, bonus issues or dividends.
See :mod:`bistpanel.actions` for building adjusted return series.
"""
from __future__ import annotations

import http.client
import io
import json
import logging
import os
import random
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import warnings
import zipfile
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from ._text import ascii_upper

log = logging.getLogger(__name__)

URL = "https://www.borsaistanbul.com/data/thb/{y}/{m}/thb{y}{m}{d}{s}.zip"
USER_AGENT = "bistpanel (academic research; low request rate)"

#: Output columns of the parser. ``ca``, ``ref``, ``b100`` and ``mkt`` exist only in the CSV era.
COLUMNS = ["code", "date", "prev", "open", "low", "high", "close", "vwap", "value", "volume", "ca", "ref", "b100", "mkt", "zero_close", "session_issue", "vwap_source"]
_NUMERIC = ["prev", "open", "low", "high", "close", "vwap", "daily_vwap", "value", "volume", "ref"]
_MERGED = ["prev", "open", "low", "high", "value", "volume"]
_CODE = re.compile(r"^[A-Z0-9]{3,6}\.[A-Z]{1,2}$")
_FILE_RE = re.compile(r"^thb(\d{8})([12])\.zip$")
_NOTICE_RE = re.compile(
    r"\b(?:2\.?|IKINCI)\s*SEANS\b.*\b(?:"
    r"YAPILMAMIS(?:TIR)?|YAPILMADI|YAPILMAYACAK(?:TIR)?|"
    r"GERCEKLESMEMIS(?:TIR)?|GERCEKLESTIRILMEMIS(?:TIR)?|"
    r"ACILMAMIS(?:TIR)?|ACILMADI|ACILMAYACAK(?:TIR)?|"
    r"IPTAL\s+EDILMIS(?:TIR)?|IPTAL\s+EDILDI|IPTAL\s+OLMUS(?:TUR)?"
    r")\b"
)
_NOTICE_EXCLUDE_RE = re.compile(
    r"\b(?:EGER|ISE|HALINDE|DURUMUNDA|TAKDIRDE|OLURSA|OLMAZSA|EDILIRSE|EDILMEZSE|"
    r"YAPILIRSA|YAPILMAZSA|ACILIRSA|ACILMAZSA|GERCEKLESIRSE|GERCEKLESMEZSE|"
    r"IPTAL\s+EDILME\w*)\b"
)
_TOTALS = {"", "TOPLAM", "ARA TOPLAM", "GENEL TOPLAM", "BULTEN TOPLAMI", "TOTAL", "SUBTOTAL", "GRAND TOTAL"}
_CSV_START = "20151130"
_CACHE = ".thb-validated-v1.json"
_NO_SECOND = "notice: second session cancelled"
_RECENT_DAYS = 7


class _SessionNotice(ValueError):
    """An explicit single-cell second-session cancellation notice."""


class _SheetConflict(ValueError):
    """Two workbook sheets supply contradictory observations."""


def _norm_header(value: object) -> str:
    """Normalize header/code text to NFC before Turkish ASCII upper-casing."""
    return ascii_upper(unicodedata.normalize("NFC", str(value)))


def _to_numeric(series: pd.Series) -> pd.Series:
    if pd.api.types.is_float_dtype(series) or pd.api.types.is_integer_dtype(series):
        out = pd.to_numeric(series, errors="coerce")
    else:
        out = pd.to_numeric(series.astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce")
    return out.where(np.isfinite(out))


def _is_finite(value: object) -> bool:
    return pd.notna(value) and bool(np.isfinite(value))


def _finite_pos(value: object) -> bool:
    return _is_finite(value) and float(value) > 0


def _price_match(a: object, b: object) -> bool:
    return _finite_pos(a) and _finite_pos(b) and abs(float(a) - float(b)) <= 1e-6


def _is_blank_cell(value: object) -> bool:
    if pd.isna(value):
        return True
    return isinstance(value, str) and value.strip() in {"", "-"}


def _is_second_session_only_sheet(sheet: object) -> bool:
    if pd.isna(sheet):
        return False
    return bool(re.match(r"^W2(?:\b|[-_\s])", str(sheet).strip().upper()))


def _official_vwap_source(series: pd.Series) -> pd.Series:
    out = pd.Series(np.nan, index=series.index, dtype=object)
    valid = series.notna() & np.isfinite(series) & series.gt(0)
    out.loc[valid] = "official"
    return out


# --------------------------------------------------------------------------- download
def _read_bulletin_member(archive: zipfile.ZipFile) -> pd.DataFrame:
    """Return the first readable bulletin, not a directory, companion or empty document."""
    reasons = []
    for member in archive.infolist():
        lower = member.filename.lower()
        if member.is_dir() or not lower.endswith((".csv", ".xls", ".xlsx")):
            continue
        try:
            body = archive.read(member)  # read to EOF: validates the member's CRC
            if not body:
                raise ValueError("empty bulletin member")
            kind = "CSV" if lower.endswith(".csv") else "workbook"
            try:
                rows = _parse_csv(body, require_header=True) if kind == "CSV" else _parse_excel(body)
            except (_SheetConflict, _SessionNotice):
                raise
            except Exception as exc:  # CSV/Excel engines use different exceptions for malformed input
                raise ValueError(f"unreadable bulletin {kind} ({type(exc).__name__})") from exc
            # A summary/footer is not evidence of an instrument. Keep original rows unchanged,
            # and do not require equity-only codes or a nonmissing trade/price.
            codes = rows["code"].dropna().map(_norm_header).str.rstrip(" :") if not rows.empty else ()
            if not any(code not in _TOTALS for code in codes):
                raise ValueError(f"empty or unrecognized bulletin {kind}: no instrument rows")
            return rows
        except _SheetConflict:
            raise
        except Exception as exc:  # a damaged member or workbook need not be the only candidate
            reasons.append(str(exc))
    if reasons == [_NO_SECOND]:
        raise _SessionNotice(_NO_SECOND)
    raise ValueError("; ".join(dict.fromkeys(reasons)) or "no bulletin member (expected CSV, XLS or XLSX)")


def _zip_problem(value: object) -> str | None:
    """None for a readable bulletin, otherwise a diagnostic; never infer absence."""
    if isinstance(value, Path):
        source = value
    elif isinstance(value, bytes) and value.startswith(b"PK"):
        source = io.BytesIO(value)
    else:
        return "response is not a ZIP"
    try:
        with zipfile.ZipFile(source) as archive:
            _read_bulletin_member(archive)
    except _SessionNotice:
        return _NO_SECOND
    except (PermissionError, IsADirectoryError, FileNotFoundError):
        raise  # an inaccessible local path is not evidence of a damaged archive
    except Exception as exc:
        return f"unreadable bulletin ZIP: {exc}"
    return None


def _load_cache(dest: Path) -> dict:
    try:
        entries = json.loads((dest / _CACHE).read_text(encoding="utf-8"))
        if isinstance(entries, dict):
            return entries
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        pass
    log.warning("Ignoring unreadable bulletin validation cache in %s", dest)
    return {}


def _write_text(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        staged.write_text(text, encoding="utf-8")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _stamp(path: Path, *, single: bool = False) -> list:
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns, single]


def _inspect_cache(dest: Path, key: str, entries: dict) -> tuple[dict[int, Path], list[Path]]:
    healthy, invalid = {}, []
    for session in (1, 2):
        path = dest / f"thb{key}{session}.zip"
        try:
            stamp = _stamp(path)
        except FileNotFoundError:
            entries.pop(path.name, None)
            continue
        if entries.get(path.name) not in (stamp, [*stamp[:2], True]):
            reason = _zip_problem(path)
            if reason is not None:
                entries.pop(path.name, None)
                log.warning("Ignoring invalid cached bulletin %s: %s", path.name, reason)
                invalid.append(path)
                continue
            entries[path.name] = stamp
        healthy[session] = path
    return healthy, invalid


def _retire_invalid_siblings(invalid: list[Path], replaced: set[Path] | Path | None = None) -> None:
    """Only after a good session is available, preserve stale siblings outside parse_dir's ZIP glob."""
    skip = {replaced} if isinstance(replaced, Path) else (replaced or set())
    for path in invalid:
        if path not in skip:
            fd, backup = tempfile.mkstemp(prefix=path.name + ".invalid-", dir=path.parent)
            os.close(fd)
            try:
                path.replace(backup)
            except OSError:
                Path(backup).unlink()
                raise
            log.warning("Kept invalid session %s as %s", path.name, Path(backup).name)


def _fetch(url: str, timeout: float = 60, tries: int = 4) -> bytes | None | str:
    """Return ZIP bytes, None only on HTTP 404, or 'FAIL' on an uncertain result.

    A 200 HTML page, an empty body or an unrecognizable ZIP is not a holiday
    signature. Retry it like a network failure; never persist it as absence.
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(tries):
        wait = 30 * (attempt + 1)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
            reason = _zip_problem(b)
            if reason is None:
                return b
            if reason == _NO_SECOND and url.endswith("2.zip"):
                return _NO_SECOND
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            reason = f"HTTP {exc.code}"
            if exc.code in (429, 503):
                wait = 120 * (attempt + 1)
        except (OSError, http.client.HTTPException) as exc:
            reason = repr(exc)
        log.warning("%s: %s (attempt %d/%d)", url, reason, attempt + 1, tries)
        if attempt + 1 < tries:
            time.sleep(wait)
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

    Days with a complete readable cached bulletin and known non-trading days (``dest/missing.txt``)
    are skipped, so the function can be re-run to resume. In the Excel era (before 30 November 2015),
    both sessions are downloaded whenever available so daily OHLC, volume and value can be merged
    accurately; single-session days confirmed by a 404 or cancellation notice are remembered in the
    validation cache. Recent 404s (within the last 7 calendar days) are not persisted to ``missing.txt``.
    A custom fetch returns a readable bulletin ZIP on success, None only for confirmed absence, or
    'FAIL' for uncertain retrieval. Please keep the waits: the archive is a public service.

    Returns a summary dict with counts of ``downloaded``, ``missing``, ``skipped`` and ``failed`` days.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    miss_file = dest / "missing.txt"
    missing = set(miss_file.read_text().split()) if miss_file.exists() else set()
    missing_changed = False
    cache = _load_cache(dest)
    initial_cache_json = json.dumps(cache, sort_keys=True)
    recent_after = date.today() - timedelta(days=_RECENT_DAYS)
    out = {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 0}

    def _fetch_session(t: pd.Timestamp, key: str, session: int) -> tuple[str, bytes | None]:
        url = URL.format(y=t.strftime("%Y"), m=t.strftime("%m"), d=t.strftime("%d"), s=session)
        try:
            b = fetch(url)
        except urllib.error.HTTPError as exc:  # injected fetcher may raise rather than classify
            b = None if exc.code == 404 else "FAIL"
        except (OSError, http.client.HTTPException):
            b = "FAIL"
        time.sleep(random.uniform(min_wait, max_wait))
        if b is None:
            return "absent", None
        if b == _NO_SECOND:
            return ("absent", None) if session == 2 else ("failed", None)
        # The default fetcher already checked the member while deciding whether to retry.
        reason = None if fetch is _fetch and isinstance(b, bytes) else _zip_problem(b)
        if reason == _NO_SECOND and session == 2:
            return "absent", None
        if reason is not None:
            log.warning("Bulletin %s session %s: %s", key, session, reason)
            return "failed", None
        return "ok", b

    for t in pd.bdate_range(start, end):
        key = t.strftime("%Y%m%d")
        is_recent = t.date() > recent_after
        if key in missing:
            if not is_recent:
                out["skipped"] += 1
                continue
            missing.discard(key)
            missing_changed = True
        healthy, invalid = _inspect_cache(dest, key, cache)

        if key >= _CSV_START:
            if healthy:
                _retire_invalid_siblings(invalid)
                out["skipped"] += 1
                continue
            got: bool | None = False
            for s in (1, 2):
                status, body = _fetch_session(t, key, s)
                if status == "absent":
                    continue
                if status == "failed":
                    got = None
                    break
                target = dest / f"thb{key}{s}.zip"
                target.write_bytes(body)
                cache[target.name] = _stamp(target)
                _retire_invalid_siblings(invalid, replaced=target)
                got = True
                break
            if got is True:
                out["downloaded"] += 1
            elif got is None:
                log.warning("Bulletin %s not confirmed; left retryable for a subsequent run", key)
                out["failed"] += 1
            else:
                out["missing"] += 1
                if not is_recent:
                    missing.add(key)
                    missing_changed = True
            continue

        # Excel era (before 2015-11-30): try session 2 then session 1, retaining both when present.
        if 1 in healthy and 2 in healthy:
            cache[healthy[1].name] = _stamp(healthy[1], single=False)
            _retire_invalid_siblings(invalid)
            out["skipped"] += 1
            continue
        s1_single = 1 in healthy and not invalid and cache.get(healthy[1].name) == _stamp(healthy[1], single=True)
        if s1_single:
            _retire_invalid_siblings(invalid)
            out["skipped"] += 1
            continue

        downloaded_any = False
        replaced: set[Path] = set()
        if 2 in healthy:
            s2_status = "cached"
        else:
            s2_status, b2 = _fetch_session(t, key, 2)
            if s2_status == "ok":
                target = dest / f"thb{key}2.zip"
                target.write_bytes(b2)
                cache[target.name] = _stamp(target)
                healthy[2] = target
                replaced.add(target)
                downloaded_any = True

        if 1 in healthy:
            s1_status = "cached"
        else:
            s1_status, b1 = _fetch_session(t, key, 1)
            if s1_status == "ok":
                target = dest / f"thb{key}1.zip"
                target.write_bytes(b1)
                cache[target.name] = _stamp(target, single=(s2_status == "absent"))
                healthy[1] = target
                replaced.add(target)
                downloaded_any = True

        if 1 in healthy and 2 in healthy:
            cache[healthy[1].name] = _stamp(healthy[1], single=False)
        elif 1 in healthy and s2_status == "absent":
            cache[healthy[1].name] = _stamp(healthy[1], single=True)
        if healthy:
            _retire_invalid_siblings(invalid, replaced=replaced)

        if downloaded_any:
            out["downloaded"] += 1
        elif 1 in healthy and s2_status == "absent":
            out["skipped"] += 1
        elif s2_status == "absent" and s1_status == "absent":
            out["missing"] += 1
            if not is_recent:
                missing.add(key)
                missing_changed = True
        else:
            log.warning("Bulletin %s not confirmed; left retryable for a subsequent run", key)
            out["failed"] += 1

    if missing_changed:
        if missing:
            _write_text(miss_file, "\n".join(sorted(missing)) + "\n")
        elif miss_file.exists():
            miss_file.unlink()
    cache_json = json.dumps(cache, sort_keys=True)
    if cache_json != initial_cache_json:
        _write_text(dest / _CACHE, cache_json + "\n")
    return out


# --------------------------------------------------------------------------- parse
def _map_columns(header: Iterable) -> dict[str, int]:
    m: dict[str, int] = {}
    for j, h in enumerate(header):
        h = _norm_header(h)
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
        elif (h.startswith("GUNLUK AGIRLIKLI ORTALAMA") or re.match(r"^G\.\s*AGIRLIKLI ORTALAMA", h)) and "daily_vwap" not in m:
            m["daily_vwap"] = j
        elif h.startswith("AGIRLIKLI ORTALAMA") and "vwap" not in m:
            m["vwap"] = j
        elif h.startswith("TOPLAM ISLEM HACMI"):
            m["value"] = j
        elif h.startswith("TOPLAM ISLEM ADEDI") or h.startswith("TOPLAM ISLEM MIKTARI"):
            m["volume"] = j
    return m


def _merge_sheet_copies(combined: pd.DataFrame) -> pd.DataFrame:
    """Merge duplicate rows from complementary workbook sheets; raise on any conflict."""
    combined = combined.copy()
    combined["code"] = combined["code"].astype(str).str.strip()
    if not combined["code"].duplicated().any():
        return combined
    merged_rows = []
    for code, grp in combined.groupby("code", sort=False):
        if len(grp) == 1:
            merged_rows.append(grp.iloc[0].to_dict())
            continue
        row: dict[str, object] = {"code": code}
        for col in combined.columns:
            if col in ("code", "sheet"):
                continue
            raw_vals = [v for v in grp[col] if not _is_blank_cell(v)]
            if not raw_vals:
                row[col] = np.nan
            elif col in _NUMERIC:
                nums: list[float] = []
                for raw in raw_vals:
                    num = pd.to_numeric(str(raw).strip().replace(",", "."), errors="coerce")
                    if pd.isna(num) or not np.isfinite(num):
                        raise _SheetConflict(f"conflicting non-numeric duplicate sheet value for {code} ({col}): {raw!r}")
                    nums.append(float(num))
                if any(abs(v - nums[0]) > 1e-9 for v in nums[1:]):
                    raise _SheetConflict(f"conflicting duplicate sheet rows for {code} ({col})")
                row[col] = nums[0]
            else:
                uniq = {str(v).strip() for v in raw_vals}
                if len(uniq) > 1:
                    raise _SheetConflict(f"conflicting duplicate sheet rows for {code} ({col})")
                row[col] = raw_vals[0]
        if "sheet" in combined.columns:
            sheets = grp["sheet"].dropna().astype(str).tolist()
            primary = next((name for name in sheets if not name.strip().endswith("(2)")), sheets[0] if sheets else "")
            row["sheet"] = primary
        merged_rows.append(row)
    return pd.DataFrame(merged_rows, columns=combined.columns)


def _parse_excel(b: bytes) -> pd.DataFrame:
    out = []
    nonempty: list[str] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sheets = pd.read_excel(io.BytesIO(b), sheet_name=None, header=None)
    for name, v in sheets.items():
        if str(name).strip().upper().startswith("BDTSP"):  # off-exchange block sales, not prices
            continue
        if v.empty:
            continue
        s = v.apply(lambda col: col.map(lambda x: "" if pd.isna(x) else str(x)))
        u = v.apply(lambda col: col.map(lambda x: "" if pd.isna(x) else _norm_header(x)))
        is_hdr = u.apply(lambda col: col.str.contains("KAPANI", na=False)).any(axis=1)
        if not is_hdr.any():
            for cell in u.to_numpy().ravel():
                if cell:
                    nonempty.append(cell)
                    if len(nonempty) > 8:
                        break
            continue
        m = _map_columns(v.loc[is_hdr.idxmax()].tolist())
        if "code" not in m or "close" not in m:
            for cell in u.to_numpy().ravel():
                if cell:
                    nonempty.append(cell)
                    if len(nonempty) > 8:
                        break
            continue
        r = v[s[m["code"]].str.strip().str.match(_CODE)]
        if r.empty:
            continue
        d = pd.DataFrame({c: r[j].values for c, j in m.items()})
        d["sheet"] = str(name)
        out.append(d)
    if not out:
        notice_text = " ".join(nonempty)
        if 1 <= len(nonempty) <= 5 and _NOTICE_RE.search(notice_text) and not _NOTICE_EXCLUDE_RE.search(notice_text):
            raise _SessionNotice(_NO_SECOND)
        return pd.DataFrame()
    return _merge_sheet_copies(pd.concat(out, ignore_index=True))


def _parse_csv(b: bytes, *, require_header: bool = False) -> pd.DataFrame:
    raw = b[3:] if b[:3] == b"\xef\xbb\xbf" else b
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("cp1254")
    lines = txt.splitlines()
    if not lines:
        raise ValueError("empty bulletin CSV")
    # line 0: Turkish header, line 1: English header, then data
    d = pd.read_csv(io.StringIO("\n".join([lines[0]] + lines[2:])), sep=";", dtype=str)
    d.columns = [_norm_header(c) for c in d.columns]
    if require_header and not {"ISLEM KODU", "KAPANIS FIYATI"}.issubset(d.columns):
        raise ValueError("unrecognized bulletin CSV header")

    def g(c: str):
        return d[c] if c in d else np.nan

    out = pd.DataFrame(
        {
            "code": g("ISLEM KODU"), "prev": g("ONCEKI KAPANIS FIYATI"), "open": g("ACILIS FIYATI"),
            "low": g("EN DUSUK FIYAT"), "high": g("EN YUKSEK FIYAT"), "close": g("KAPANIS FIYATI"),
            "vwap": g("A.O.F"), "value": g("TOPLAM ISLEM HACMI"), "volume": g("TOPLAM ISLEM ADEDI"),
            "ca": g("OZSERMAYE HALI"), "ref": g("REFERANS FIYAT"), "b100": g("BIST 100 ENDEKS"), "mkt": g("PAZAR"),
        }
    )
    norm_codes = out["code"].fillna("").map(_norm_header).str.rstrip(" :")
    return out[~norm_codes.isin(_TOTALS)].reset_index(drop=True)


def parse_bytes(b: bytes, member_name: str, date: pd.Timestamp | str) -> pd.DataFrame:
    """Parse one bulletin file (the content of the zip) into the long format."""
    d = _parse_csv(b) if member_name.lower().endswith(".csv") else _parse_excel(b)
    return _with_date_and_numbers(d, date)


def _with_date_and_numbers(d: pd.DataFrame, date: pd.Timestamp | str, *, session: int | None = None) -> pd.DataFrame:
    if d.empty:
        return d
    d = d.copy()
    d["code"] = d["code"].astype(str).str.strip()
    d["date"] = pd.Timestamp(date)
    for c in _NUMERIC:
        if c in d:
            d[c] = _to_numeric(d[c])
    for price_col in ("open", "low", "high", "vwap", "daily_vwap"):
        if price_col in d:
            d.loc[d[price_col].eq(0), price_col] = np.nan
    if "close" in d:
        zero = d["close"].eq(0)
        d["zero_close"] = zero
        d.loc[zero, "close"] = np.nan
    else:
        d["zero_close"] = False
    if session is not None:
        d["session"] = session
    return d


def parse_zip(path: str | os.PathLike) -> pd.DataFrame:
    """Parse one ``thbYYYYMMDD{s}.zip`` file. The trading date and session are taken from the file name."""
    path = Path(path)
    match = _FILE_RE.match(path.name)
    day_str = match.group(1) if match else path.name[3:11]
    session = int(match.group(2)) if match else (int(path.name[11]) if len(path.name) >= 12 and path.name[11] in "12" else None)
    with zipfile.ZipFile(path) as z:
        rows = _read_bulletin_member(z)
    return _with_date_and_numbers(rows, pd.Timestamp(day_str), session=session)


def _merge_excel_day(
    s1: pd.DataFrame | None,
    s2: pd.DataFrame | None,
    *,
    confirmed_single: bool,
    day: pd.Timestamp,
    compute_missing_vwap: bool = False,
) -> pd.DataFrame:
    """Combine up to two Excel sessions into one daily row per instrument; fail closed on gaps or mismatches."""
    def _val(row: pd.Series | None, col: str) -> object:
        if row is None or col not in row.index:
            return np.nan
        return row[col]

    def _is_untraded(row: pd.Series) -> bool:
        vol = _val(row, "volume")
        val = _val(row, "value")
        if not (_is_finite(vol) and float(vol) == 0.0):
            return False
        if pd.notna(val) and not (_is_finite(val) and float(val) == 0.0):
            return False
        return all(pd.isna(_val(row, col)) for col in ("open", "low", "high", "close"))

    def _first_vwap(*values: object) -> tuple[object, object]:
        for value in values:
            if _finite_pos(value):
                return value, "official"
        return np.nan, np.nan

    if s1 is not None and s2 is None:
        d = s1.copy()
        d["date"] = day
        if confirmed_single:
            if "daily_vwap" in d:
                d["vwap"] = d["daily_vwap"].combine_first(d["vwap"]) if "vwap" in d else d["daily_vwap"]
            d["vwap_source"] = _official_vwap_source(d["vwap"]) if "vwap" in d else np.nan
            d["session_issue"] = np.nan
        else:
            for col in (*_MERGED, "close", "vwap"):
                d[col] = np.nan
            d["vwap_source"] = np.nan
            d["zero_close"] = False
            d["session_issue"] = "missing_second_session"
        return d.drop(columns=["daily_vwap", "session"], errors="ignore")

    if s1 is None and s2 is not None:
        d = s2.copy()
        d["date"] = day
        for col in _MERGED:
            d[col] = np.nan
        d["vwap"] = d["daily_vwap"] if "daily_vwap" in d else np.nan
        d["vwap_source"] = _official_vwap_source(d["vwap"])
        d["session_issue"] = "missing_first_session"
        return d.drop(columns=["daily_vwap", "session"], errors="ignore")

    assert s1 is not None and s2 is not None
    s1_has_watchlist = "sheet" in s1.columns and any(
        str(sh).strip().upper().startswith("W") for sh in s1["sheet"].dropna().unique()
    )
    m1 = s1.drop_duplicates("code").set_index("code")
    m2 = s2.drop_duplicates("code").set_index("code")
    codes = list(dict.fromkeys([*m1.index.tolist(), *m2.index.tolist()]))
    records = []
    for code in codes:
        r1 = m1.loc[code] if code in m1.index else None
        r2 = m2.loc[code] if code in m2.index else None
        sheet = r2["sheet"] if (r2 is not None and "sheet" in r2.index) else (r1["sheet"] if (r1 is not None and "sheet" in r1.index) else np.nan)
        rec: dict[str, object] = {
            "code": code, "date": day, "prev": np.nan, "open": np.nan, "low": np.nan, "high": np.nan,
            "close": np.nan, "vwap": np.nan, "value": np.nan, "volume": np.nan,
            "zero_close": False, "session_issue": np.nan, "vwap_source": np.nan,
        }
        if pd.notna(sheet):
            rec["sheet"] = sheet

        if r2 is None:
            rec["session_issue"] = "missing_second_session"
        elif r1 is None:
            if _is_second_session_only_sheet(_val(r2, "sheet")) and not s1_has_watchlist:
                for col in (*_MERGED, "close"):
                    rec[col] = _val(r2, col)
                rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"), _val(r2, "vwap"))
                rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
            else:
                rec["close"] = _val(r2, "close")
                rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"))
                rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                rec["session_issue"] = "missing_first_session"
        else:
            u1, u2 = _is_untraded(r1), _is_untraded(r2)
            p1, c1, p2 = _val(r1, "prev"), _val(r1, "close"), _val(r2, "prev")
            if not u1 and u2:
                if _price_match(c1, p2):
                    for col in (*_MERGED, "close"):
                        rec[col] = _val(r1, col)
                    rec["vwap"], rec["vwap_source"] = _first_vwap(
                        _val(r2, "daily_vwap"), _val(r1, "daily_vwap"), _val(r1, "vwap")
                    )
                    rec["zero_close"] = False
                else:
                    rec["close"] = _val(r2, "close")
                    rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"))
                    rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                    rec["session_issue"] = "session_mismatch"
            elif u1 and not u2:
                if _price_match(p1, p2):
                    for col in (*_MERGED, "close"):
                        rec[col] = _val(r2, col)
                    rec["prev"] = p1
                    rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"), _val(r2, "vwap"))
                    rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                else:
                    rec["close"] = _val(r2, "close")
                    rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"))
                    rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                    rec["session_issue"] = "session_mismatch"
            elif u1 and u2:
                if _price_match(p1, p2):
                    rec["prev"] = p1
                    rec["value"] = 0.0
                    rec["volume"] = 0.0
                    rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                else:
                    rec["close"] = _val(r2, "close")
                    rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"))
                    rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                    rec["session_issue"] = "session_mismatch"
            else:
                rec["close"] = _val(r2, "close")
                rec["vwap"], rec["vwap_source"] = _first_vwap(_val(r2, "daily_vwap"))
                rec["zero_close"] = bool(r2["zero_close"]) if "zero_close" in r2.index else False
                if not _price_match(c1, p2):
                    rec["session_issue"] = "session_mismatch"
                else:
                    rec["prev"] = _val(r1, "prev")
                    rec["open"] = _val(r1, "open")
                    l1, l2 = _val(r1, "low"), _val(r2, "low")
                    h1, h2 = _val(r1, "high"), _val(r2, "high")
                    v1, v2 = _val(r1, "value"), _val(r2, "value")
                    q1, q2 = _val(r1, "volume"), _val(r2, "volume")
                    rec["low"] = min(l1, l2) if _finite_pos(l1) and _finite_pos(l2) else np.nan
                    rec["high"] = max(h1, h2) if _finite_pos(h1) and _finite_pos(h2) else np.nan
                    rec["value"] = (v1 + v2) if _is_finite(v1) and _is_finite(v2) else np.nan
                    rec["volume"] = (q1 + q2) if _is_finite(q1) and _is_finite(q2) else np.nan
                    if pd.isna(rec["vwap"]) and compute_missing_vwap and _is_finite(rec["value"]) and _finite_pos(rec["volume"]):
                        rec["vwap"] = float(rec["value"]) / float(rec["volume"])
                        rec["vwap_source"] = "computed"
        records.append(rec)
    return pd.DataFrame(records)


def parse_dir(
    folder: str | os.PathLike,
    limit: int | None = None,
    equities_only: bool = False,
    *,
    compute_missing_vwap: bool = False,
) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Parse every bulletin zip in ``folder`` into one row per instrument and trading day.

    Returns ``(table, errors)``. With ``equities_only=True`` only ``.E`` instruments (shares) are kept.
    In the Excel era (before 30 November 2015), session 1 and session 2 archives for the same day are
    merged per instrument when continuity holds (``s2.prev == s1.close``); missing sessions or mismatches
    fail closed with ``NA`` and ``session_issue``. ``limit`` bounds the number of trading days read.
    Set ``compute_missing_vwap=True`` to compute ``value / volume`` (tagged ``vwap_source="computed"``)
    when a matched two-session day has no official daily VWAP column.
    """
    folder = Path(folder)
    cache = _load_cache(folder)
    grouped: dict[str, list[Path]] = {}
    for f in sorted(folder.glob("thb*.zip")):
        m = _FILE_RE.match(f.name)
        key = m.group(1) if m else f.name[3:11]
        grouped.setdefault(key, []).append(f)
    day_items = list(grouped.items())[:limit]

    parts, bad = [], []
    for key, paths in day_items:
        if key >= _CSV_START:
            day_parts = []
            for f in paths:
                try:
                    df = parse_zip(f).drop(columns=["daily_vwap", "session"], errors="ignore")
                    df["session_issue"] = np.nan
                    df["vwap_source"] = _official_vwap_source(df["vwap"]) if "vwap" in df else np.nan
                    day_parts.append(df)
                except Exception as e:  # keep going; report at the end
                    bad.append((str(f), repr(e)))
            if day_parts:
                parts.append(pd.concat(day_parts, ignore_index=True).drop_duplicates(["code", "date"]))
            continue

        by_session: dict[int, Path] = {}
        for f in paths:
            m = _FILE_RE.match(f.name)
            sess = int(m.group(2)) if m else (int(f.name[11]) if len(f.name) >= 12 and f.name[11] in "12" else 2)
            by_session[sess] = f
        f1, f2 = by_session.get(1), by_session.get(2)
        s1 = s2 = None
        notice_s2 = False
        if f1 is not None:
            try:
                s1 = parse_zip(f1)
            except Exception as e:
                bad.append((str(f1), repr(e)))
        if f2 is not None:
            try:
                s2 = parse_zip(f2)
            except _SessionNotice as e:
                notice_s2 = True
                if f1 is None:
                    bad.append((str(f2), repr(e)))
            except Exception as e:
                bad.append((str(f2), repr(e)))
        confirmed_single = notice_s2 or (f1 is not None and f2 is None and cache.get(f1.name) == _stamp(f1, single=True))
        if s1 is not None or s2 is not None:
            parts.append(
                _merge_excel_day(
                    s1, s2, confirmed_single=confirmed_single, day=pd.Timestamp(key),
                    compute_missing_vwap=compute_missing_vwap,
                )
            )

    if not parts:
        return pd.DataFrame(columns=COLUMNS), bad
    out = pd.concat(parts, ignore_index=True)
    if "zero_close" in out:
        out["zero_close"] = out["zero_close"].fillna(False).astype(bool)
    else:
        out["zero_close"] = False
    if "session_issue" not in out:
        out["session_issue"] = np.nan
    if "vwap_source" not in out:
        out["vwap_source"] = np.nan
    if equities_only:
        out = out[out["code"].str.endswith(".E")]
    return out.reset_index(drop=True), bad


def _history_days(values: pd.Series, field: str, *, allow_open_end: bool = False) -> pd.Series:
    """Interpret exchange trading-day labels without silently shifting dates across timezones."""
    message = f"{field} must contain ISO dates or timezone-naive date objects"
    kind = pd.api.types.infer_dtype(values, skipna=True)
    if kind not in {"datetime", "datetime64", "date", "string", "empty"}:
        if kind != "mixed" or not all(isinstance(value, (str, date, np.datetime64)) for value in values.dropna()):
            raise ValueError(message)
    try:
        with warnings.catch_warnings():
            # In pandas 2.x, mixed timezones may return object dtype with this warning.
            warnings.filterwarnings("ignore", message="In a future version of pandas, parsing datetimes with mixed time zones")
            parsed = pd.to_datetime(values, format="ISO8601")
        if parsed.dt.tz is not None:
            raise ValueError(message)
        result = parsed.dt.normalize()
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(message) from exc
    missing = result.isna()
    if allow_open_end:
        missing &= values.notna()
    if missing.any():
        raise ValueError(f"missing or invalid {field}")
    return result


def _history_codes(values: pd.Series, field: str, *, bare: bool = False) -> pd.Series:
    pattern = r"[A-Za-z0-9]{3,6}(?:\.[Ee])?" if bare else r"[A-Za-z0-9]{3,6}\.[Ee]"
    if not all(isinstance(value, str) for value in values):
        raise ValueError(f"{field}: expected nonmissing equity ticker strings")
    codes = values.astype("string").str.strip()
    if not codes.str.fullmatch(pattern).all():
        raise ValueError(f"{field}: expected equity tickers with .E suffix (bare symbols allowed only in periods)")
    return codes.str.upper().str.removesuffix(".E") + ".E"


def _validate_period_overlaps(history: pd.DataFrame, field: str) -> None:
    ordered = history.sort_values([field, "valid_from"])
    previous_end = ordered.valid_to.shift()
    overlap = ordered[field].eq(ordered[field].shift()) & (previous_end.isna() | ordered.valid_from.lt(previous_end))
    if overlap.any():
        row = ordered.loc[overlap].iloc[0]
        raise ValueError(f"overlapping periods for {field}={row[field]!r} on {row.valid_from.date()}")


def _check_unique_daily(days: np.ndarray, keys: pd.Series, field: str) -> None:
    duplicate = pd.MultiIndex.from_arrays([days, keys]).duplicated()
    if duplicate.any():
        row = np.flatnonzero(duplicate)[0]
        raise ValueError(f"ticker collision: multiple observations on {days[row]} for {field}={keys.iloc[row]!r}")


def apply_code_changes(prices: pd.DataFrame, periods: pd.DataFrame, *, as_of=None) -> pd.DataFrame:
    """Assign verified share-line IDs to .E prices; never infer identity from a ticker or a trading gap.

    Supply periods with code, valid_from, valid_to and security_id. Starts are inclusive;
    ends are exclusive (missing means open). IDs are nonempty strings, distinct by share
    class. A code or security_id cannot have overlapping periods at daily resolution.
    Symbol-only rename edges are insufficient to determine prior ownership.

    Preserve the original columns, order and index; append original_code, security_id and
    match_valid_from. Use security_id, not code, when grouping prices for returns. Missing,
    ambiguous and duplicate observations raise ValueError instead of dropping or joining rows.

    as_of is an inclusive exchange trading date for price observations and period starts.
    With no as_of, all supplied periods are considered. This is not a knowledge-time filter:
    for historical research use the reference data version that was available at that time.
    """
    required = ["code", "valid_from", "valid_to", "security_id"]
    if not prices.columns.is_unique or not periods.columns.is_unique:
        raise ValueError("duplicate columns in prices or periods")
    if not {"date", "code"}.issubset(prices.columns):
        raise ValueError("prices require date and code")
    if not set(required).issubset(periods.columns):
        raise ValueError("verified periods require code, valid_from, valid_to and security_id; rename edges are insufficient")
    if {"original_code", "security_id", "match_valid_from"}.intersection(prices.columns):
        raise ValueError("identity columns already present; use original prices")

    days = _history_days(prices.date, "price date")
    starts = _history_days(periods.valid_from, "valid_from")
    if as_of is not None:
        cutoff = _history_days(pd.Series([as_of]), "as_of").iloc[0]
        before_cutoff = days.le(cutoff).to_numpy()
        prices = prices.iloc[before_cutoff]
        days = days.iloc[before_cutoff]
        effective_starts = starts.le(cutoff).to_numpy()
        periods = periods.iloc[effective_starts]
        starts = starts.iloc[effective_starts]

    history = periods[required].copy().reset_index(drop=True)
    history["code"] = _history_codes(history.code, "period code", bare=True)
    history["valid_from"] = starts.array
    history["valid_to"] = _history_days(history.valid_to, "valid_to", allow_open_end=True)
    for i, identifier in enumerate(history.security_id):
        if not isinstance(identifier, str) or not identifier or identifier != identifier.strip():
            row = history.iloc[i]
            raise ValueError(f"security_id must be a nonempty string without outer whitespace for {row.code} on {row.valid_from.date()}")
    invalid_duration = history.valid_to.notna() & history.valid_from.ge(history.valid_to)
    if invalid_duration.any():
        row = history.loc[invalid_duration].iloc[0]
        raise ValueError(f"empty or reversed interval: valid_to must be after valid_from for {row.code} on {row.valid_from.date()}")
    for key in ("code", "security_id"):
        _validate_period_overlaps(history, key)

    codes = _history_codes(prices.code, "price code")
    day_labels = days.to_numpy(dtype="datetime64[D]")
    _check_unique_daily(day_labels, codes, "code")

    history = history.sort_values(["code", "valid_from"], ignore_index=True)
    from_days = history.valid_from.to_numpy(dtype="datetime64[D]")
    to_days = history.valid_to.to_numpy(dtype="datetime64[D]")
    periods_by_code = history.groupby("code", sort=False).indices
    matches = np.full(len(prices), -1, dtype=np.intp)
    # Per symbol, choose the last interval that started by the quote day, then
    # check its end. Do not use price gaps, rename edges or a many-to-many join.
    for code, quote_rows in codes.groupby(codes, sort=False).indices.items():
        candidates = periods_by_code.get(code)
        if candidates is None:
            continue
        previous = np.searchsorted(from_days[candidates], day_labels[quote_rows], side="right") - 1
        has_start = previous >= 0
        quote_rows = quote_rows[has_start]
        candidate_rows = candidates[previous[has_start]]
        valid_end = to_days[candidate_rows]
        within = np.isnat(valid_end) | (day_labels[quote_rows] < valid_end)
        matches[quote_rows[within]] = candidate_rows[within]

    uncovered = matches < 0
    if uncovered.any():
        row = np.flatnonzero(uncovered)[0]
        raise ValueError(f"no verified period for {codes.iloc[row]} on {day_labels[row]} ({uncovered.sum()} uncovered price rows)")
    matched = history.iloc[matches]
    _check_unique_daily(day_labels, matched.security_id, "security_id")
    rows = prices.copy()
    rows["original_code"] = prices.code
    rows["security_id"] = pd.array(matched.security_id, dtype="string")
    rows["match_valid_from"] = matched.valid_from.array
    return rows
