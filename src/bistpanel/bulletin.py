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
# The whole header: anything beside it ("... FİYATINA GÖRE DEĞİŞİM") is another figure.
_PREVIOUS_CLOSE = re.compile(r"(?:BIR )?ONCEKI (?:GUN )?KAPANIS(?: FIYATI)?(?: \((?:TL|TRY|YTL)\))?[ :.*]*")
_CODE = re.compile(r"^[A-Z0-9]{3,6}\.[A-Z]{1,2}$")
_FILE_RE = re.compile(r"^thb(\d{8})([12])\.zip$")
_TOTALS = {"", "TOPLAM", "ARA TOPLAM", "GENEL TOPLAM", "BULTEN TOPLAMI", "TOTAL", "SUBTOTAL", "GRAND TOTAL"}
_CSV_START = "20151130"
_CACHE = ".thb-validated-v1.json"
_CACHE_SCHEMA = 2
_NO_ROWS = "no instrument rows"
_RECENT_DAYS = 7
#: From this date the workbook itself carries the official daily average price.
_DAILY_AOF_START = pd.Timestamp("2010-04-30")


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


def _is_watchlist_sheet(sheet: object, session: str = "[12]") -> bool:
    """The watchlist market (``W1-``/``W2-`` sheets) may trade in the second session only."""
    return isinstance(sheet, str) and bool(re.match(rf"^W{session}(?:\b|[-_\s])", sheet.strip().upper()))


def _wrong_session(rows: pd.DataFrame, session: int | None) -> bool:
    """A quoted sheet names the other session (``N1- 1``, ``W2- 3`` ...), whatever the file is called.

    One such sheet is enough: its rows would enter the day twice or as the wrong half.
    """
    if session is None or "sheet" not in rows:
        return False
    # Names as printed, before copies of a share were merged into one row.
    names = rows.attrs.get("quoted_sheets", tuple(rows["sheet"].dropna().unique()))
    named = {m[1] for s in names if (m := re.match(r"[^\W\d_]([12])(?!\d)", str(s).strip()))}
    return bool(named - {str(session)})


def _has_trades(rows: pd.DataFrame) -> bool:
    return "volume" in rows and bool(_to_numeric(rows["volume"]).gt(0).any())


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
            except _SheetConflict:
                raise
            except Exception as exc:  # CSV/Excel engines use different exceptions for malformed input
                raise ValueError(f"unreadable bulletin {kind} ({type(exc).__name__})") from exc
            # A summary/footer is not evidence of an instrument. Keep original rows unchanged,
            # and do not require equity-only codes or a nonmissing trade/price.
            codes = rows["code"].dropna().map(_norm_header).str.rstrip(" :") if not rows.empty else ()
            if not any(code not in _TOTALS for code in codes):
                raise ValueError(f"empty or unrecognized bulletin {kind}: {_NO_ROWS}")
            return rows
        except _SheetConflict:
            raise
        except Exception as exc:  # a damaged member or workbook need not be the only candidate
            reasons.append(str(exc))
    raise ValueError("; ".join(dict.fromkeys(reasons)) or "no bulletin member (expected CSV, XLS or XLSX)")


def _zip_problem(value: object) -> str | None:
    """None for a readable bulletin, otherwise a diagnostic; never infer absence.

    A stored file is also checked against the session in its name.
    """
    if isinstance(value, Path):
        source = value
    elif isinstance(value, bytes) and value.startswith(b"PK"):
        source = io.BytesIO(value)
    else:
        return "response is not a ZIP"
    try:
        with zipfile.ZipFile(source) as archive:
            rows = _read_bulletin_member(archive)
            if isinstance(value, Path) and (m := _FILE_RE.match(value.name)) and _wrong_session(rows, int(m[2])):
                return f"workbook of the other session under {value.name}"
    except (PermissionError, IsADirectoryError, FileNotFoundError):
        raise  # an inaccessible local path is not evidence of a damaged archive
    except Exception as exc:
        return f"unreadable bulletin ZIP: {exc}"
    return None


def _load_cache(dest: Path) -> dict:
    """Files already verified as readable, by name. Never a statement about a trading day.

    Records of an earlier schema also certified single-session days; none of them is reused.
    """
    try:
        content = json.loads((dest / _CACHE).read_text(encoding="utf-8"))
        if isinstance(content, dict) and content.get("schema") == _CACHE_SCHEMA and isinstance(content.get("files"), dict):
            return content["files"]
        log.info("Rebuilding the bulletin validation cache in %s", dest)
        return {}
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


def _stamp(path: Path) -> list:
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _inspect_cache(dest: Path, key: str, entries: dict) -> tuple[dict[int, Path], list[Path]]:
    healthy, invalid = {}, []
    for session in (1, 2):
        path = dest / f"thb{key}{session}.zip"
        try:
            stamp = _stamp(path)
        except FileNotFoundError:
            entries.pop(path.name, None)
            continue
        if entries.get(path.name) != stamp:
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
            if reason.endswith(_NO_ROWS) or "conflicting" in reason:
                # The exchange answered with a readable document that is no usable bulletin, e.g.
                # an announcement. Asking again within minutes cannot change it; a later run may.
                log.warning("%s: %s", url, reason)
                return "FAIL"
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
    accurately. If only one session can be had, the other is requested again by every later run: neither
    a 404 nor an announcement proves that a single session was the whole day. A day with an uncertain
    answer for either session counts as ``failed``, although the good file is kept. Where the other
    session is a plain 404, the day counts as ``downloaded`` when something was stored, later as ``skipped``.
    Recent 404s (within the last 7 calendar days) are not persisted to ``missing.txt``.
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

    def _fetch_session(t: pd.Timestamp, key: str, session: int, healthy: dict[int, Path]) -> tuple[str, bytes | None]:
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
        # The default fetcher already checked the member while deciding whether to retry.
        reason = None if fetch is _fetch and isinstance(b, bytes) else _zip_problem(b)
        if reason is not None:
            log.warning("Bulletin %s session %s: %s", key, session, reason)
            return "failed", None
        if key < _CSV_START:
            with zipfile.ZipFile(io.BytesIO(b)) as archive:
                rows = _read_bulletin_member(archive)
            sibling = healthy.get(3 - session)  # a rejected file proves nothing about this one
            if _wrong_session(rows, session) or (sibling is not None and sibling.read_bytes() == b and _has_trades(rows)):
                log.warning("Bulletin %s session %s: the exchange returned the other session", key, session)
                return "failed", None
        return "ok", b

    for t in pd.bdate_range(start, end):
        key = t.strftime("%Y%m%d")
        is_recent = t.date() > recent_after
        if key in missing:
            if not is_recent and not any((dest / f"thb{key}{s}.zip").exists() for s in (1, 2)):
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
                status, body = _fetch_session(t, key, s, healthy)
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
            elif invalid:
                log.warning("Bulletin %s: the stored file is damaged and no copy is available", key)
                out["failed"] += 1
            else:
                out["missing"] += 1
                if not is_recent:
                    missing.add(key)
                    missing_changed = True
            continue

        # Excel era (before 2015-11-30): a day needs both sessions. Session 2 comes first.
        if 1 in healthy and 2 in healthy:
            _retire_invalid_siblings(invalid)
            out["skipped"] += 1
            continue

        statuses = []
        replaced: set[Path] = set()
        for s in (2, 1):
            if s in healthy:
                continue
            status, body = _fetch_session(t, key, s, healthy)
            statuses.append(status)
            if status == "ok":
                target = dest / f"thb{key}{s}.zip"
                target.write_bytes(body)
                cache[target.name] = _stamp(target)
                healthy[s] = target
                replaced.add(target)
        if healthy:
            _retire_invalid_siblings(invalid, replaced=replaced)

        if replaced and "failed" not in statuses:
            out["downloaded"] += 1
        elif healthy and set(statuses) == {"absent"}:
            log.warning("Bulletin %s: only one session is available; the day stays incomplete", key)
            out["skipped"] += 1
        elif not healthy and not invalid and set(statuses) == {"absent"}:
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
        _write_text(dest / _CACHE, json.dumps({"schema": _CACHE_SCHEMA, "files": cache}, sort_keys=True) + "\n")
    return out


# --------------------------------------------------------------------------- parse
def _map_columns(header: Iterable) -> dict[str, int]:
    m: dict[str, int] = {}
    for j, h in enumerate(header):
        h = _norm_header(h)
        if re.search(r"DEGISIM|%|\bFARK", h):  # "change against the previous close" is no price
            continue
        if "KODU" in h and "code" not in m:
            m["code"] = j
        elif _PREVIOUS_CLOSE.fullmatch(" ".join(h.split())):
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
    """Count an instrument once per file, whatever the order of the sheets it is printed on.

    Copies of one market sheet must agree, otherwise the workbook is rejected. A share printed
    differently on a watchlist and an ordinary sheet has no decidable market: only its own
    row is withheld, marked ``sheet_conflict``.
    """
    combined = combined.copy()
    combined["code"] = combined["code"].astype(str).str.strip()
    # Taken before copies are merged: a share printed on both kinds of sheet proves it as well.
    watch_opened = bool((combined["sheet"].map(_is_watchlist_sheet) & combined["code"].str.endswith(".E")).any())
    combined.attrs["watchlist_shares"] = watch_opened
    if not combined["code"].duplicated().any():
        return combined
    merged_rows = []
    for code, grp in combined.groupby("code", sort=False):
        watch = grp["sheet"].map(_is_watchlist_sheet)
        sides = [_merge_copies(code, part) for part in (grp[~watch], grp[watch]) if len(part)]
        if len(sides) == 2:
            try:
                sides = [_merge_copies(code, pd.DataFrame(sides))]
            except _SheetConflict as exc:
                warnings.warn(f"{exc}; watchlist and ordinary sheets disagree, instrument left missing", UserWarning, stacklevel=2)
                sides = [{"code": code, "sheet": sides[0]["sheet"], "session_issue": "sheet_conflict"}]
        merged_rows.append(sides[0])
    columns = [*combined.columns, *(["session_issue"] if any("session_issue" in r for r in merged_rows) else [])]
    out = pd.DataFrame(merged_rows, columns=columns)
    out.attrs["watchlist_shares"] = watch_opened
    return out


def _merge_copies(code: str, grp: pd.DataFrame) -> dict[str, object]:
    if len(grp) == 1:
        return grp.iloc[0].to_dict()
    row: dict[str, object] = {"code": code}
    for col in grp.columns:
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
            if len({str(v).strip() for v in raw_vals}) > 1:
                raise _SheetConflict(f"conflicting duplicate sheet rows for {code} ({col})")
            row[col] = raw_vals[0]
    sheets = sorted(grp["sheet"].dropna().astype(str))
    # An ordinary sheet outranks the watchlist copy: only an exclusive W2 listing explains
    # why an instrument is absent from the first session.
    row["sheet"] = min(sheets, key=lambda n: (_is_watchlist_sheet(n), n.strip().endswith("(2)"), n)) if sheets else ""
    return row


def _parse_excel(b: bytes) -> pd.DataFrame:
    out = []
    unread_shares = False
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
        shares = u.apply(lambda col: col.str.fullmatch(r"[A-Z0-9]{3,6}\.E", na=False)).to_numpy().any()
        if not is_hdr.any():
            unread_shares |= _is_watchlist_sheet(name) and shares
            continue
        m = _map_columns(v.loc[is_hdr.idxmax()].tolist())
        if "code" not in m or "close" not in m:
            unread_shares |= _is_watchlist_sheet(name) and shares
            continue
        r = v[s[m["code"]].str.strip().str.match(_CODE)]
        if r.empty:
            unread_shares |= _is_watchlist_sheet(name) and shares
            continue
        d = pd.DataFrame({c: r[j].values for c, j in m.items()})
        d["sheet"] = str(name)
        out.append(d)
    if not out:
        return pd.DataFrame()
    rows = _merge_sheet_copies(pd.concat(out, ignore_index=True))
    rows.attrs["quoted_sheets"] = tuple(d["sheet"].iloc[0] for d in out)
    # A watchlist sheet that lists shares but cannot be read still says the market was open.
    rows.attrs["watchlist_shares"] |= bool(unread_shares)
    return rows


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
    for price_col in ("prev", "open", "low", "high", "vwap", "daily_vwap"):
        if price_col in d:
            d.loc[d[price_col].le(0), price_col] = np.nan
    if "close" in d:
        zero = d["close"].eq(0)
        d["zero_close"] = zero
        d.loc[d["close"].le(0), "close"] = np.nan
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
    if match and _wrong_session(rows, session):
        raise ValueError(f"{path.name} holds the workbook of the other session")
    return _with_date_and_numbers(rows, pd.Timestamp(day_str), session=session)


def _cell(row: pd.Series, col: str) -> object:
    return row[col] if col in row.index else np.nan


def _untraded(row: pd.Series) -> bool:
    """Zero lots are no trades; quotes printed beside them are not prices of the day."""
    volume, value = _cell(row, "volume"), _cell(row, "value")
    return _is_finite(volume) and float(volume) == 0 and (pd.isna(value) or float(value) == 0)


def _day_totals(live: list[pd.Series]) -> tuple[float, float]:
    """Traded value and lots of the day; missing when a session's own figures make no sense."""
    values, volumes = ([_cell(row, col) for row in live] for col in ("value", "volume"))
    if any(_is_finite(v) and _is_finite(q) and (float(v) == 0) != (float(q) == 0) for v, q in zip(values, volumes)):
        return np.nan, np.nan
    totals = [sum(map(float, xs)) if all(_is_finite(x) and float(x) >= 0 for x in xs) else np.nan for xs in (values, volumes)]
    return tuple(x if np.isfinite(x) else np.nan for x in totals)


def _computed_vwap(live: list[pd.Series], value: float, volume: float) -> float:
    """Day average from both sessions, if every session reproduces its own printed average.

    A session whose value/lots disagrees with its average holds trades that the average
    leaves out. The tolerance is one price step or 0.2%.
    """
    if not (_finite_pos(value) and _finite_pos(volume)):
        return np.nan
    for row in live:
        own, traded, lots = (_cell(row, col) for col in ("vwap", "value", "volume"))
        if not (_finite_pos(own) and _finite_pos(traded) and _finite_pos(lots)):
            return np.nan
        if abs(float(traded) / float(lots) - float(own)) > max(0.0101, 0.002 * float(own)):
            return np.nan
    return float(value) / float(volume)


def _merge_excel_day(
    s1: pd.DataFrame | None, s2: pd.DataFrame | None, *, day: pd.Timestamp, compute_missing_vwap: bool = True
) -> pd.DataFrame:
    """Combine two Excel sessions into one daily row per instrument.

    A day exists only with a verified second session. Everything a missing, contradictory or
    discontinuous session leaves open stays missing, with the reason in ``session_issue``.
    """
    # The watchlist market also opens in some first sessions. Its sheet then lists shares (.E),
    # not only rights and other instruments.
    watch_opened = s1 is not None and bool(s1.attrs.get("watchlist_shares", False))
    first, second = ({} if s is None else {row["code"]: row for _, row in s.drop_duplicates("code").iterrows()} for s in (s1, s2))
    records = []
    for code in dict.fromkeys([*first, *second]):
        r1, r2 = first.get(code), second.get(code)
        rec: dict[str, object] = {
            "code": code, "date": day, **dict.fromkeys([*_MERGED, "close", "vwap"], np.nan),
            "zero_close": False, "session_issue": np.nan, "vwap_source": np.nan,
        }
        sheet = _cell(r1 if r2 is None else r2, "sheet")
        if pd.notna(sheet):
            rec["sheet"] = sheet
        records.append(rec)
        if any(r is not None and _cell(r, "session_issue") == "sheet_conflict" for r in (r1, r2)):
            rec["session_issue"] = "sheet_conflict"
            continue
        if r2 is None:
            rec["session_issue"] = "missing_second_session"
            continue

        # What the second session states about the whole day by itself.
        rec["zero_close"] = bool(_cell(r2, "zero_close"))
        rec["close"] = np.nan if _untraded(r2) else _cell(r2, "close")  # a quote beside zero lots is no trade
        official = _cell(r2, "daily_vwap")
        if r1 is None:
            sessions = [r2]
            if s1 is None or watch_opened or not _is_watchlist_sheet(_cell(r2, "sheet"), "2"):
                rec["session_issue"] = "missing_first_session"
        else:
            sessions = [r1, r2]
            if not _price_match(_cell(r1, "prev" if _untraded(r1) else "close"), _cell(r2, "prev")):
                rec["session_issue"] = "session_mismatch"
        if pd.notna(rec["session_issue"]):
            if _finite_pos(official):
                rec["vwap"], rec["vwap_source"] = official, "official"
            continue

        live = [row for row in sessions if not _untraded(row)]
        rec["prev"] = _cell(sessions[0], "prev")
        if not live:
            rec["value"] = rec["volume"] = 0.0
            if _finite_pos(_cell(r2, "close")):
                rec["session_issue"] = "untraded_quotes"
            continue
        rec["open"], rec["close"] = _cell(live[0], "open"), _cell(live[-1], "close")
        rec["zero_close"] = bool(_cell(live[-1], "zero_close"))
        for col, pick in (("low", min), ("high", max)):
            prices = [_cell(row, col) for row in live]
            if all(map(_finite_pos, prices)):
                rec[col] = pick(map(float, prices))
        rec["value"], rec["volume"] = _day_totals(live)
        if any(pd.isna(rec[c]) for c in ("low", "high", "value", "volume")) or (pd.isna(rec["close"]) and not rec["zero_close"]):
            rec["session_issue"] = "incomplete_session"  # a cell of a traded session is blank or impossible
        if not _finite_pos(official) and live[-1] is r1:
            official = _cell(r1, "daily_vwap")  # nothing traded afterwards
        if _finite_pos(official):
            rec["vwap"], rec["vwap_source"] = official, "official"
        elif compute_missing_vwap and day < _DAILY_AOF_START:
            average = _computed_vwap(live, rec["value"], rec["volume"])
            # An average of trades lies between the day's extremes; the session check allows a price step.
            inside = _finite_pos(rec["low"]) and _finite_pos(rec["high"]) and rec["low"] - 0.005 <= average <= rec["high"] + 0.005
            if inside:
                rec["vwap"], rec["vwap_source"] = average, "computed"
    return pd.DataFrame(records)


def _one_csv_day(files: list[pd.DataFrame], key: str) -> pd.DataFrame:
    """One row per instrument from the CSV files of a day, whatever their order.

    Two files that differ about an instrument, be it a blank against a value, give no reason to
    prefer one: its row stays empty, marked ``file_conflict``.
    """
    day = pd.concat(files, ignore_index=True)
    copies = day[day["code"].duplicated(keep=False)]
    if copies.empty:
        return day
    # A column that one file lacks altogether contradicts nothing; the other file fills it.
    partial = [c for c in day if any(c not in f or f[c].isna().all() for f in files) and c != "session_issue"]
    differing = copies.drop(columns=partial).groupby("code").nunique(dropna=False).gt(1).any(axis=1)
    differing |= copies.groupby("code")[partial].nunique().gt(1).any(axis=1)
    disputed = day["code"].isin(differing.index[differing])
    for col in partial:
        if day[col].notna().any():
            day[col] = day["code"].map(day.dropna(subset=[col]).drop_duplicates("code").set_index("code")[col])
    day = day.drop_duplicates("code").copy()
    if disputed.any():
        warnings.warn(f"bulletin files of {key} contradict each other for {int(differing.sum())} instrument(s); left missing",
                      UserWarning, stacklevel=3)
        disputed = disputed.loc[day.index]
        for col in day.columns.difference(["code", "date"]):
            day[col] = day[col].mask(disputed, False if col == "zero_close" else np.nan)
        day["session_issue"] = day["session_issue"].astype(object).mask(disputed, "file_conflict")
    return day.reset_index(drop=True)


def parse_dir(
    folder: str | os.PathLike,
    limit: int | None = None,
    equities_only: bool = False,
    *,
    compute_missing_vwap: bool = True,
) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Parse every bulletin zip in ``folder`` into one row per instrument and trading day.

    Returns ``(table, errors)``. With ``equities_only=True`` only ``.E`` instruments (shares) are kept.
    In the Excel era (before 30 November 2015), session 1 and session 2 archives for the same day are
    merged per instrument when continuity holds (``s2.prev == s1.close``). Without a readable second
    session there is no day: its fields stay ``NA`` with a ``session_issue``, even if the exchange really
    held one session only (2 March 2012). ``limit`` bounds the number of trading days read.

    ``vwap`` is the exchange's own daily average (``vwap_source="official"``), never a session's.
    Workbooks print it since 30 April 2010. For earlier days ``value / volume`` of the merged day is
    used (``"computed"``), provided each session reproduces its printed session average; pass
    ``compute_missing_vwap=False`` to leave those days empty. A missing ``vwap`` on a day without
    ``session_issue`` means just that: no official average was printed and none could be reproduced.
    """
    folder = Path(folder)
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
                parts.append(_one_csv_day([d.drop_duplicates(["code", "date"]) for d in day_parts], key))
            continue

        by_session: dict[int, Path] = {}
        for f in paths:
            if m := _FILE_RE.match(f.name):
                by_session[int(m.group(2))] = f
        for f in paths:
            if f not in by_session.values():  # a renamed or foreign copy cannot say which half of the day it holds
                log.warning("Ignoring %s: its name does not state the session", f.name)
                if not by_session:
                    bad.append((str(f), "ValueError('file name does not state the session')"))
        f1, f2 = by_session.get(1), by_session.get(2)
        s1 = s2 = None
        if f1 is not None:
            try:
                s1 = parse_zip(f1)
            except Exception as e:
                bad.append((str(f1), repr(e)))
        if f2 is not None:
            try:
                s2 = parse_zip(f2)
            except Exception as e:
                bad.append((str(f2), repr(e)))
        if s1 is not None and s2 is not None and _has_trades(s1) and f1.read_bytes() == f2.read_bytes():
            bad.append((str(f2), "ValueError('both sessions are the same file')"))
            s2 = None
        if s1 is not None or s2 is not None:
            parts.append(_merge_excel_day(s1, s2, day=pd.Timestamp(key), compute_missing_vwap=compute_missing_vwap))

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
