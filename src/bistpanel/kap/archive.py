"""Walk folders of KAP bulk-download zips and parse every statement inside.

KAP's "Finansal Tablolar" bulk download gives one zip per period. Older zips contain legacy
``MT_<CODE>.xls`` workbooks; newer ones contain ``<CODES>_<id>_<YYYY>_<Q>.xls`` HTML files.
Both kinds can sit in the same folder; :func:`scan` finds them and :func:`parse_folder` parses them.
"""
from __future__ import annotations

import os
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Literal

import pandas as pd

from . import html, legacy

Kind = Literal["legacy", "html"]


def _kind(member: str) -> Kind | None:
    base = os.path.basename(member)
    if base.startswith("MT_") and base.lower().endswith(".xls"):
        return "legacy"
    if html.FILE_NAME.match(base):
        return "html"
    return None


def scan(folder: str | os.PathLike, *, strict: bool = False) -> list[tuple[str, str, Kind]]:
    """List ``(zip_path, member, kind)`` for every statement file found in the zips of ``folder``.

    Corrupt archives are skipped by default; strict mode reports them as input errors.
    """
    tasks = []
    for f in sorted(Path(folder).glob("*.zip")):
        try:
            with zipfile.ZipFile(f) as z:
                names = z.namelist()
        except zipfile.BadZipFile as exc:
            if strict:
                raise ValueError(f"invalid ZIP archive: {f}") from exc
            continue
        for m in names:
            k = _kind(m)
            if k:
                tasks.append((str(f), m, k))
    return tasks


def _job(task):
    src, member, kind = task
    try:
        with zipfile.ZipFile(src) as z:
            b = z.read(member)
        if kind == "legacy":
            return legacy.parse_bytes(b, os.path.basename(src) + "::" + os.path.basename(member)), None
        return html.parse_bytes(b, os.path.basename(member)), None
    except Exception as e:
        return None, (src, member, repr(e)[:200])


def parse_folder(
    folder: str | os.PathLike, kind: Kind, limit: int | None = None, workers: int = 1, *, strict: bool = False
) -> tuple[pd.DataFrame, list[tuple[str, str, str]]]:
    """Parse all statements of one ``kind`` found in ``folder``.

    Returns ``(long_table, errors)``. Use ``workers > 1`` for multiprocessing (call from a
    ``if __name__ == "__main__":`` block on Windows). In ``strict`` mode an
    unreadable ZIP or an empty input selection is an error, and a selected member
    with no recognizable statement rows is reported alongside other member failures.
    The same HTML disclosure ID, or legacy source identity within a ZIP, must not repeat.
    """
    tasks = [t for t in scan(folder, strict=strict) if t[2] == kind]
    if strict:
        # ZIP names can repeat, and overlapping exports can repeat the same disclosure.
        # Check the identity before limiting: a duplicate name makes zip.read(name)
        # ambiguous even if the caller selects only its first occurrence.
        seen = set()
        for src, member, _ in tasks:
            base = os.path.basename(member)
            if kind == "html":
                identity = int(html.FILE_NAME.fullmatch(base).group(2))
            else:
                # Historical issues reuse MT_<code>.xls in different period ZIPs.
                # It identifies an item source only together with its archive.
                identity = (src, base)
            if identity in seen:
                raise ValueError(f"repeated {kind} filing identity in KAP inputs: {identity}")
            seen.add(identity)
    tasks = tasks[:limit]
    if strict and not tasks:
        raise ValueError(f"no {kind} statement inputs in {folder}")
    out, bad = [], []
    if workers > 1:
        with ProcessPoolExecutor(workers) as ex:
            results = list(ex.map(_job, tasks, chunksize=10))
    else:
        results = [_job(t) for t in tasks]
    for (src, member, _), (d, e) in zip(tasks, results):
        if d is None:
            bad.append(e)
        elif strict and d.empty:
            bad.append((src, member, "no recognizable statement rows"))
        else:
            out.append(d)
    cols = legacy.COLUMNS if kind == "legacy" else html.COLUMNS
    table = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=cols)
    return table, bad
