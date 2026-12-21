"""Check the latest public bulletin's *schema* without retaining or printing any source data."""
from __future__ import annotations

import csv
import http.client
import io
import logging
import os
import sys
import urllib.error
import urllib.request
import warnings
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import numpy as np

from bistpanel import bulletin
from bistpanel._text import ascii_upper

# Confirm both the source and parsed columns: the production parser can pad a missing column with NA.
REQUIRED = {
    "ISLEM KODU": "code", "ACILIS FIYATI": "open", "EN YUKSEK FIYAT": "high",
    "EN DUSUK FIYAT": "low", "KAPANIS FIYATI": "close", "A.O.F": "vwap",
    "TOPLAM ISLEM HACMI": "value", "TOPLAM ISLEM ADEDI": "volume",
}
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_CSV = 64 * 1024 * 1024


class NetworkFailure(RuntimeError):
    pass


class FormatFailure(RuntimeError):
    pass


class NoPublication(RuntimeError):
    pass


def fetch(url: str) -> bytes | None:
    """The downloader's public fetch hook preserves transport vs HTTP-200 format diagnostics."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": bulletin.USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise NetworkFailure("unexpected HTTP status")
            body = response.read(MAX_ARCHIVE + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise NetworkFailure("HTTP error") from None
    except (OSError, http.client.HTTPException) as exc:
        raise NetworkFailure("transport error") from exc
    if len(body) > MAX_ARCHIVE or not zipfile.is_zipfile(io.BytesIO(body)):
        raise FormatFailure("HTTP 200 did not contain an admissible ZIP")
    return body


def check_schema(file: Path, day: date) -> None:
    try:
        with zipfile.ZipFile(file) as archive:
            members = archive.infolist()
            if len(members) != 1 or not members[0].filename.lower().endswith(".csv") or members[0].file_size > MAX_CSV:
                raise FormatFailure("expected one bounded daily CSV")
            with archive.open(members[0]) as member:
                header = member.readline(16385)
            if len(header) > 16384:
                raise FormatFailure("unexpected header size")
            fields = [ascii_upper(s) for s in next(csv.reader([header.decode("utf-8-sig")], delimiter=";"))]
            if any(fields.count(key) != 1 for key in REQUIRED):
                raise FormatFailure("required source headers are missing or duplicated")
        table = bulletin.parse_zip(file)
        if table.empty or not ({"date"} | set(REQUIRED.values())).issubset(table.columns):
            raise FormatFailure("empty or incomplete parser output")
        equities = table.loc[table["code"].str.endswith(".E", na=False)]
        if equities.empty or not equities["date"].dt.date.eq(day).all():
            raise FormatFailure("missing equity rows or inconsistent trading date")
        for col in REQUIRED.values():
            if col != "code" and not np.isfinite(equities[col]).any():
                raise FormatFailure("a required numeric output has no usable values")
    except FormatFailure:
        raise
    except Exception as exc:
        # Parser exceptions can include input text; never copy their details into Actions logs.
        raise FormatFailure("archive or parser contract failed") from exc


def latest(today: date, download=bulletin.download) -> None:
    with TemporaryDirectory(prefix="bistpanel-bulletin-") as temp:
        folder = Path(temp)
        for offset in range(14):
            day = today - timedelta(days=offset)
            if day.weekday() >= 5:
                continue
            iso = day.isoformat()
            status = download(iso, iso, folder, fetch=fetch)
            if status["failed"]:
                raise NetworkFailure("download not confirmed")
            if status["missing"] == 1:
                continue  # Both sessions returned 404. No fallback on network or schema errors.
            files = list(folder.glob(f"thb{day:%Y%m%d}?.zip"))
            if status["downloaded"] != 1 or len(files) != 1:
                raise FormatFailure("unexpected downloader result")
            check_schema(files[0], day)
            return
    raise NoPublication("no published bulletin in the 14-calendar-day window")


def main() -> int:
    if os.environ.get("BIST_BULLETIN_CI_AUTHORIZED") != "true":
        print("NOT RUN: live source authorization is not enabled.")
        return 4
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            latest(datetime.now(ZoneInfo("Europe/Istanbul")).date())
    except NetworkFailure:
        print("NETWORK: source access failed; format was not verified.")
        return 2
    except FormatFailure:
        print("FORMAT: bulletin archive, source headers or parsed schema did not match.")
        return 3
    except NoPublication:
        print("NO PUBLICATION: both sessions absent throughout the lookback.")
        return 5
    except Exception:
        print("INTERNAL: monitor could not complete; no financial output was emitted.")
        return 1
    print("PASS: the latest available daily equity bulletin met the structural contract.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
