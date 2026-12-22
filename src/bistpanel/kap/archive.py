"""Walk folders of KAP bulk-download zips and parse every statement inside.

KAP's "Finansal Tablolar" bulk download gives one zip per period. Older zips contain legacy
``MT_<CODE>.xls`` workbooks; newer ones contain ``<CODES>_<id>_<YYYY>_<Q>.xls`` HTML files.
Both kinds can sit in the same folder; :func:`scan` finds them and :func:`parse_folder` parses them.
"""
from __future__ import annotations

import os
import zipfile
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Literal

import pandas as pd

from .._text import statement_scope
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


def _member_bytes(task):
    src, member, _ = task
    with zipfile.ZipFile(src) as z:
        return z.read(member)


def _checked_inputs(tasks, kind, strict):
    """Keep physical checks over the whole list, before --limit cuts the inputs."""
    local, ambiguous_legacy, html_groups = set(), set(), {}
    for i, (src, member, _) in enumerate(tasks):
        base = os.path.basename(member)
        if kind == "legacy":
            identity = src, base
            if identity in local:
                if strict:
                    raise ValueError(f"repeated legacy filing identity inside a KAP ZIP: {identity}")
                ambiguous_legacy.add(identity)
            local.add(identity)
        elif name := html.FILE_NAME.fullmatch(base):
            nid = int(name[2])
            html_groups.setdefault(nid, []).append((i, (name[1], int(name[3]), int(name[4]))))
        elif strict:
            raise ValueError(f"invalid HTML filing identity: {base!r}")

    redundant, proofs = set(), {}
    for nid, group in html_groups.items():
        if len(group) < 2:
            continue
        indices = [i for i, _ in group]
        # zip.read(name) cannot distinguish exactly repeated *paths*. Keep the
        # physical integrity guard for those, but check readable aliases below.
        if len({tasks[i][:2] for i in indices}) < len(indices):
            if strict:
                raise ValueError(f"repeated HTML filing identity inside a KAP ZIP: {nid}")
            continue
        same_zip = len({tasks[i][0] for i in indices}) < len(indices)
        if len({metadata for _, metadata in group}) > 1:
            if strict:
                raise ValueError(f"repeated HTML filing identity with conflicting metadata: {nid}")
            continue
        # Compressed container bytes and member names do not prove identity.
        # In best-effort mode retain per-file errors, but don't let an unreadable
        # member prevent the other readable members' digest comparison.
        digests = []
        for i in indices:
            try:
                digests.append(sha256(_member_bytes(tasks[i])).digest())
            except Exception:
                if strict:
                    raise
        if len(set(digests)) > 1:
            raise ValueError(f"ambiguous repeated HTML filing identity with different bytes: {nid}")
        if len(digests) != len(indices):
            continue
        if same_zip:
            if strict:
                raise ValueError(f"repeated HTML filing identity inside a KAP ZIP: {nid}")
            continue
        proofs[tasks[indices[0]]] = digests[0]
        redundant.update(indices[1:])
    return [task for i, task in enumerate(tasks) if i not in redundant], proofs, ambiguous_legacy


def _legacy_identity(d):
    if d.empty:
        return None
    row = d.iloc[0]
    # Funds and older workbooks may state no scope at all. Two such files can still be byte
    # copies; an unrecognized scope label, in contrast, is a statement this code cannot compare.
    unstated = pd.isna(row.statement_type) or not str(row.statement_type).strip()
    scope = "" if unstated else statement_scope(row.statement_type)
    if scope is None or pd.isna(row.year) or pd.isna(row.quarter) or not isinstance(row.code, str) or not row.code.strip():
        return None  # Incomplete metadata is not a same-filing assertion.
    return row.code, int(row.year), int(row.quarter), scope, row.published


def _job(task, expected_digest=None):
    src, member, kind = task
    try:
        raw = _member_bytes(task)
        digest = sha256(raw).digest() if kind == "legacy" or expected_digest is not None else None
        if expected_digest is not None and expected_digest != digest:
            raise ValueError("KAP ZIP member changed after duplicate preflight")
        if kind == "legacy":
            return legacy.parse_bytes(raw, os.path.basename(src) + "::" + os.path.basename(member)), digest, None
        return html.parse_bytes(raw, os.path.basename(member)), digest, None
    except Exception as e:
        return None, None, (src, member, repr(e)[:200])


def parse_folder(
    folder: str | os.PathLike, kind: Kind, limit: int | None = None, workers: int = 1, *, strict: bool = False
) -> tuple[pd.DataFrame, list[tuple[str, str, str]]]:
    """Parse all statements of one ``kind`` found in ``folder``.

    Returns ``(long_table, errors)``. Use ``workers > 1`` for multiprocessing (call from a
    ``if __name__ == "__main__":`` block on Windows). In ``strict`` mode an
    unreadable ZIP or an empty input selection is an error, not a successful empty batch.
    Identical filing bytes in different ZIPs count once when their filing identity
    agrees. Known byte disagreements between readable members with the same
    identity are errors in either mode: item extraction would lose that evidence.
    Strict mode also rejects repeated physical identities within one ZIP.
    Byte evidence is checked here, not persisted in the parsed output.
    """
    tasks = [t for t in scan(folder, strict=strict) if t[2] == kind]
    unique, expected, ambiguous_legacy = _checked_inputs(tasks, kind, strict)
    tasks = unique[:limit]
    if strict and not tasks:
        raise ValueError(f"no {kind} statement inputs in {folder}")
    out, bad = [], []
    digests = [expected.get(t) for t in tasks]
    if workers > 1:
        with ProcessPoolExecutor(workers) as ex:
            results = list(ex.map(_job, tasks, digests, chunksize=10))
    else:
        results = [_job(t, digest) for t, digest in zip(tasks, digests)]
    legacy_groups = {}
    if kind == "legacy":
        for i, (d, digest, _) in enumerate(results):
            if d is not None and (identity := _legacy_identity(d)) is not None:
                if not identity[3]:
                    identity += (digest,)  # without a stated scope, different bytes may be different scopes
                legacy_groups.setdefault(identity, []).append((i, digest))
    redundant = set()
    for identity, group in legacy_groups.items():
        if len(group) < 2:
            continue
        indices = [i for i, _ in group]
        # Even an existing same-ZIP identity violation must not hide a
        # byte disagreement that would disappear from the normalized rows.
        if len({digest for _, digest in group}) > 1:
            raise ValueError(f"ambiguous legacy filings with different bytes: {identity}")
        if len({tasks[i][0] for i in indices}) < len(indices):
            if strict:
                raise ValueError(f"repeated legacy filing identity inside a KAP ZIP: {identity}")
            continue
        if not any((tasks[i][0], os.path.basename(tasks[i][1])) in ambiguous_legacy for i in indices):
            redundant.update(indices[1:])
    for i, (d, _, error) in enumerate(results):
        if d is None:
            bad.append(error)
        elif i not in redundant:
            out.append(d)
    cols = legacy.COLUMNS if kind == "legacy" else html.COLUMNS
    table = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=cols)
    return table, bad
