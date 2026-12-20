"""Command line interface: ``bistpanel --help``."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

import pandas as pd


def _save(df: pd.DataFrame, path: str) -> None:
    """Publish one complete table. Failed writes leave the destination untouched."""
    target = Path(path)
    # Preserve pandas' suffix-based compression (including .csv.gz). Close the
    # temporary descriptor before using a filename, including on Windows.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".bistpanel-", suffix="".join(target.suffixes), delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        if target.suffix == ".parquet":
            df.to_parquet(staged, index=False)
        else:
            df.to_csv(staged, index=False)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    print(f"wrote {len(df):,} rows -> {path}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="bistpanel", description="Borsa Istanbul bulletins and KAP statements -> tidy tables")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("bulletin-download", help="download daily bulletins (polite, resumable)")
    d.add_argument("--start", required=True, help="YYYY-MM-DD")
    d.add_argument("--end", required=True, help="YYYY-MM-DD")
    d.add_argument("--dest", required=True, help="folder for the zip files")

    b = sub.add_parser("bulletin-parse", help="parse a folder of bulletin zips")
    b.add_argument("folder")
    b.add_argument("-o", "--out", required=True, help=".parquet or .csv")
    b.add_argument("--equities-only", action="store_true", help="keep only .E instruments (shares)")
    b.add_argument("--limit", type=int)

    k = sub.add_parser("kap-parse", help="parse KAP bulk-download zips into a long table")
    k.add_argument("folder")
    k.add_argument("--kind", choices=["legacy", "html"], required=True)
    k.add_argument("-o", "--out", required=True)
    k.add_argument("--workers", type=int, default=1)
    k.add_argument("--limit", type=int)

    i = sub.add_parser("kap-items", help="standard items from a parsed long table")
    i.add_argument("long_table", help="output of kap-parse (.parquet)")
    i.add_argument("--kind", choices=["legacy", "html"], required=True)
    i.add_argument("-o", "--out", required=True)

    q = sub.add_parser("panel", help="quarterly panel with TTM flows from one or more items tables")
    q.add_argument("items", nargs="+", help="outputs of kap-items (.parquet)")
    q.add_argument("-o", "--out", required=True)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    try:
        return _run(args)
    except Exception as exc:  # CLI boundary: diagnostics on stderr, nonzero for batch callers
        print(f"bistpanel {args.cmd}: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    if args.cmd == "bulletin-download":
        from .bulletin import download
        result = download(args.start, args.end, args.dest)
        print(result)
        if result["failed"]:
            raise ValueError(f"{result['failed']} bulletin day(s) failed; rerun to resume")
    elif args.cmd == "bulletin-parse":
        from .bulletin import parse_dir
        if not any(Path(args.folder).glob("thb*.zip")):
            raise ValueError(f"no bulletin input archives in {args.folder}")
        df, bad = parse_dir(args.folder, limit=args.limit, equities_only=args.equities_only)
        if bad:
            raise ValueError(f"{len(bad)} input(s) failed, first: {bad[0]}")
        _save(df, args.out)
    elif args.cmd == "kap-parse":
        from .kap.archive import parse_folder
        df, bad = parse_folder(args.folder, args.kind, limit=args.limit, workers=args.workers, strict=True)
        if bad:
            raise ValueError(f"{len(bad)} input(s) failed, first: {bad[0]}")
        _save(df, args.out)
    elif args.cmd == "kap-items":
        from .kap import items
        long = pd.read_parquet(args.long_table)
        df = items.from_legacy(long) if args.kind == "legacy" else items.from_html(long)
        _save(df, args.out)
    elif args.cmd == "panel":
        from .panel import quarterly_panel
        df = quarterly_panel(pd.concat([pd.read_parquet(f) for f in args.items], ignore_index=True))
        _save(df, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
