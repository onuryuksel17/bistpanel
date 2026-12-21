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
import urllib.error
import urllib.request
import warnings
import zipfile
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path

import numpy as np
import pandas as pd

from ._text import ascii_upper

log = logging.getLogger(__name__)

URL = "https://www.borsaistanbul.com/data/thb/{y}/{m}/thb{y}{m}{d}{s}.zip"
USER_AGENT = "bistpanel (academic research; low request rate)"

#: Output columns of the parser. ``ca``, ``ref``, ``b100`` and ``mkt`` exist only in the CSV era.
COLUMNS = ["code", "date", "prev", "open", "low", "high", "close", "vwap", "value", "volume", "ca", "ref", "b100", "mkt"]
COLUMNS += ["zero_close", "session_issue"]
_NUMERIC = ["prev", "open", "low", "high", "close", "vwap", "daily_vwap", "value", "volume", "ref"]
_CODE = re.compile(r"^[A-Z0-9]{3,6}\.[A-Z]{1,2}$")
_CSV_START = "20151130"
_CACHE = ".thb-validated-v1.json"
_NO_SECOND = "notice: second session cancelled"


class _SessionNotice(ValueError):
    """An explicit single-cell second-session cancellation notice."""


class _SheetConflict(ValueError):
    """Two workbook sheets supply contradictory observations."""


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
            totals = {"", "TOPLAM", "ARA TOPLAM", "GENEL TOPLAM", "TOTAL", "SUBTOTAL", "GRAND TOTAL"}
            codes = rows["code"].dropna().map(ascii_upper).str.rstrip(" :") if not rows.empty else ()
            if not any(code not in totals for code in codes):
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


def _retire_invalid_siblings(invalid: list[Path], replaced: Path | None = None) -> None:
    """Only after a good session is available, preserve stale siblings outside parse_dir's ZIP glob."""
    for path in invalid:
        if path != replaced:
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

    Days with a readable cached bulletin and known non-trading days (``dest/missing.txt``) are skipped, so the
    function can be re-run to resume. A custom fetch returns a readable bulletin ZIP on
    success, None only for confirmed absence, or 'FAIL' for uncertain retrieval.
    The default fetcher recognizes HTTP 404 as absence; unrecognized response bodies,
    network errors and other HTTP statuses are not negative-cached. Both session
    variants must be confirmed absent. If an old invalid session has a usable sibling,
    its bytes are preserved in a distinct ``.invalid-*`` file outside the parser glob.
    Please keep the waits: the archive is a public service.

    Returns a summary dict with counts of ``downloaded``, ``missing``, ``skipped`` and ``failed`` days.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    miss_file = dest / "missing.txt"
    missing = set(miss_file.read_text().split()) if miss_file.exists() else set()
    out = {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 0}
    for t in pd.bdate_range(start, end):
        key = t.strftime("%Y%m%d")
        if key in missing:
            out["skipped"] += 1
            continue
        healthy, invalid = _inspect_cache(dest, key)
        if healthy:
            _retire_invalid_siblings(invalid)
            out["skipped"] += 1
            continue
        got: bool | None = False
        # up to 2016 the end-of-day file is session 2; afterwards there is a single session (1)
        for s in ((2, 1) if t.year <= 2016 else (1, 2)):
            url = URL.format(y=t.strftime("%Y"), m=t.strftime("%m"), d=t.strftime("%d"), s=s)
            try:
                b = fetch(url)
            except urllib.error.HTTPError as exc:  # injected fetcher may raise rather than classify
                b = None if exc.code == 404 else "FAIL"
            except (OSError, http.client.HTTPException):
                b = "FAIL"
            time.sleep(random.uniform(min_wait, max_wait))
            if b is None:  # only affirmative absence lets us try another session or record the day
                continue
            # The default fetcher already checked the member while deciding whether to retry.
            reason = None if fetch is _fetch and isinstance(b, bytes) else _zip_problem(b)
            if reason is not None:
                log.warning("Bulletin %s session %s: %s", key, s, reason)
                got = None
                break
            target = dest / f"thb{key}{s}.zip"
            target.write_bytes(b)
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


def _parse_csv(b: bytes, *, require_header: bool = False) -> pd.DataFrame:
    txt = b[3:].decode("utf-8") if b[:3] == b"\xef\xbb\xbf" else b.decode("utf-8", errors="replace")
    lines = txt.splitlines()
    # line 0: Turkish header, line 1: English header, then data
    d = pd.read_csv(io.StringIO("\n".join([lines[0]] + lines[2:])), sep=";", dtype=str)
    d.columns = [ascii_upper(c) for c in d.columns]
    if require_header and not {"ISLEM KODU", "KAPANIS FIYATI"}.issubset(d.columns):
        raise ValueError("unrecognized bulletin CSV header")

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
    return _with_date_and_numbers(d, date)


def _with_date_and_numbers(d: pd.DataFrame, date: pd.Timestamp | str) -> pd.DataFrame:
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
        rows = _read_bulletin_member(z)
    return _with_date_and_numbers(rows, date)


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
