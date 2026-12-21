"""Command line interface: ``bistpanel --help``."""
from __future__ import annotations

import argparse
import logging
import os
import stat
import sys
import tempfile
from pathlib import Path

import pandas as pd


def _write_table(df: pd.DataFrame, path: str | Path) -> None:
    if str(path).endswith(".parquet"):
        df.to_parquet(path, index=False)
    else:
        df.to_csv(path, index=False)


def _save(df: pd.DataFrame, path: str, *, atomic: bool = False) -> None:
    if atomic:
        target = Path(path)
        # A private directory on the target filesystem keeps staging atomic, uses
        # normal creation permissions, and lets pandas retain the real member name
        # when writing a compressed CSV (including an output ending in .csv.zip).
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".bistpanel-") as tmp:
            staged = Path(tmp) / target.name
            _write_table(df, staged)
            try:
                mode = target.lstat().st_mode
            except FileNotFoundError:
                pass
            else:
                if stat.S_ISREG(mode):
                    staged.chmod(mode & 0o777)
            os.replace(staged, target)
    else:
        _write_table(df, path)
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

    if args.cmd == "bulletin-download":
        from .bulletin import download
        print(download(args.start, args.end, args.dest))
    elif args.cmd == "bulletin-parse":
        from .bulletin import parse_dir
        df, bad = parse_dir(args.folder, limit=args.limit, equities_only=args.equities_only)
        _save(df, args.out)
        if bad:
            print(f"{len(bad)} files failed, first: {bad[0]}", file=sys.stderr)
    elif args.cmd == "kap-parse":
        from .kap.archive import parse_folder
        try:
            df, bad = parse_folder(args.folder, args.kind, limit=args.limit, workers=args.workers, strict=True)
            if bad:
                raise ValueError(f"{len(bad)} input(s) failed, first: {bad[0]}")
            _save(df, args.out, atomic=True)
        except Exception as exc:  # CLI boundary: incomplete KAP batches are not successful output
            print(f"bistpanel kap-parse: {exc}", file=sys.stderr)
            return 1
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
