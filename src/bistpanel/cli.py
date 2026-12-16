"""Command line interface: ``bistpanel --help``."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd


def _save(df: pd.DataFrame, path: str) -> None:
    if path.endswith(".parquet"):
        df.to_parquet(path, index=False)
    else:
        df.to_csv(path, index=False)
    print(f"wrote {len(df):,} rows -> {path}")


def _load_table(path: str) -> pd.DataFrame:
    if path.endswith(".parquet"):
        return pd.read_parquet(path)
    return pd.read_csv(path, dtype={"code": str})


def _monthly_actions(prices: pd.DataFrame, items: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    from .actions import adjust_firm, monthly

    prices = prices.loc[prices.code.str.endswith(".E", na=False)].copy()
    prices["date"] = pd.to_datetime(prices.date, errors="raise")
    if prices.date.isna().any() or prices.duplicated(["code", "date"]).any():
        raise ValueError("missing dates or duplicate daily prices")
    if items.duplicated(["code", "year", "quarter"]).any():
        raise ValueError("select a single filing per company and quarter before adjustment")
    firms = items.groupby("code", sort=False)
    parts, log = [], []
    for code, px in prices.groupby("code", sort=True):
        symbol = code.removesuffix(".E")
        if symbol not in firms.groups:
            print(f"skipping {code}: no matching KAP items", file=sys.stderr)
            continue
        fin = firms.get_group(symbol)
        if not fin.paid_in_capital.gt(0).any() or not px.close.gt(0).any():
            print(f"skipping {code}: no positive capital or price", file=sys.stderr)
            continue
        daily, events = adjust_firm(px, fin, label=code)
        result = monthly(daily)
        result.insert(0, "code", code)
        parts.append(result)
        log.extend(events)
    if not parts:
        raise ValueError("no .E symbols matched usable KAP items")
    records = pd.DataFrame(log, columns=["code", "date", "factor", "raw_ratio", "description"])
    return pd.concat(parts, ignore_index=True), records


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

    a = sub.add_parser("actions", help="monthly total returns and inferred event log")
    a.add_argument("prices", help="bulletin-parse output (.csv or .parquet)")
    a.add_argument("items", help="kap-items output, one filing per company and quarter")
    a.add_argument("-o", "--out", required=True, help="monthly returns (.csv or .parquet)")
    a.add_argument("--events", required=True, help="inferred event log (.csv)")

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
        df, bad = parse_folder(args.folder, args.kind, limit=args.limit, workers=args.workers)
        _save(df, args.out)
        if bad:
            print(f"{len(bad)} files failed, first: {bad[0]}", file=sys.stderr)
    elif args.cmd == "kap-items":
        from .kap import items
        long = pd.read_parquet(args.long_table)
        df = items.from_legacy(long) if args.kind == "legacy" else items.from_html(long)
        _save(df, args.out)
    elif args.cmd == "actions":
        paths = [args.prices, args.items, args.out, args.events]
        if len({Path(path).resolve() for path in paths}) != len(paths):
            p.error("use distinct input and output paths")
        if not args.events.endswith(".csv"):
            p.error("--events must be a CSV file")
        try:
            returns, log = _monthly_actions(_load_table(args.prices), _load_table(args.items))
        except (KeyError, ValueError) as exc:
            p.error(f"invalid actions input: {exc}")
        _save(returns, args.out)
        _save(log, args.events)
    elif args.cmd == "panel":
        from .panel import quarterly_panel
        df = quarterly_panel(pd.concat([pd.read_parquet(f) for f in args.items], ignore_index=True))
        _save(df, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
