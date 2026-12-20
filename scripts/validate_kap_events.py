"""Validate a UTF-8 KAP events CSV structurally; never fetch or certify a source."""
from __future__ import annotations

import argparse
import csv
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

COLUMNS = (
    "code", "security_id", "kind", "ex_date", "cash_per_prior_share", "ratio",
    "subscription_price", "kap_id", "status", "source_url",
)
CODE = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}")
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
KAP = re.compile(r"[1-9][0-9]*")
SOURCE = "https://www.kap.org.tr/tr/Bildirim/"


def validate_event_csv(path: Path) -> int:
    """Return row count, or raise ValueError with row number and field, not values."""
    seen_codes: set[tuple[str, str, str]] = set()
    seen_ids: set[tuple[str, str, str]] = set()
    dated_identities: dict[tuple[str, str], str] = {}
    count = 0
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        if tuple(next(reader, ())) != COLUMNS:
            raise ValueError("line 1: exact canonical CSV header required")
        for values in reader:
            line = reader.line_num
            if len(values) != len(COLUMNS) or any(
                v != v.strip() or not v.isprintable() for v in values if v
            ):
                raise ValueError(f"line {line}: incorrect column count or non-canonical text")
            code, identity, kind, day, cash, ratio, price, kap_id, status, source = values
            if not CODE.fullmatch(code) or (identity and not IDENTITY.fullmatch(identity)):
                raise ValueError(f"line {line}: invalid code or security_id")
            try:
                if not ISO_DATE.fullmatch(day):
                    raise ValueError
                date.fromisoformat(day)
            except ValueError:
                raise ValueError(f"line {line}: ex_date must be a real YYYY-MM-DD") from None
            if not KAP.fullmatch(kap_id) or source != SOURCE + kap_id:
                raise ValueError(f"line {line}: kap_id and canonical source_url must match")
            if status != "ok":
                raise ValueError(f"line {line}: only reviewed ok rows belong in this CSV")
            if kind == "dividend":
                valid = _positive(cash) and not ratio and not price
            elif kind == "rights":
                valid = not cash and _positive(ratio) and _positive(price)
            elif kind == "bonus":
                valid = not cash and _positive(ratio) and price == "0"
            else:
                raise ValueError(f"line {line}: unknown kind")
            if not valid:
                raise ValueError(f"line {line}: event amounts do not match kind")
            if identity and dated_identities.setdefault((code, day), identity) != identity:
                raise ValueError(f"line {line}: conflicting security_id for code and ex_date")
            by_code, by_id = (code, day, kind), (identity, day, kind)
            if by_code in seen_codes or (identity and by_id in seen_ids):
                raise ValueError(f"line {line}: duplicate or conflicting event")
            seen_codes.add(by_code)
            if identity:
                seen_ids.add(by_id)
            count += 1
    return count


def _positive(value: str) -> bool:
    return bool(NUMBER.fullmatch(value)) and Decimal(value) > 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    try:
        count = validate_event_csv(parser.parse_args().path)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"KAP events invalid: {exc}", file=sys.stderr)
        return 1
    print(f"Validated {count} structural row(s); financial verification not performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
