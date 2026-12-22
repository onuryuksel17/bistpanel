"""Exercise the public structural CSV validator via its real command entry point."""
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "validate_kap_events.py"
HEADER = "code,security_id,kind,ex_date,cash_per_prior_share,ratio,subscription_price,kap_id,status,source_url"
URL = "https://www.kap.org.tr/tr/Bildirim/"
DIVIDEND = f"TESTX,synthetic-01,dividend,2024-02-29,1.25,,,987654321,ok,{URL}987654321"
RIGHTS = f"TESTX,synthetic-01,rights,2024-02-29,,0.5,2.25,987654322,ok,{URL}987654322"
BONUS = f"TESTX,,bonus,2024-02-29,,0.5,0,987654323,ok,{URL}987654323"


def run(tmp_path, *lines):
    path = tmp_path / "synthetic.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)


@pytest.mark.parametrize(("events", "count"), [((), 0), ((DIVIDEND, RIGHTS, BONUS), 3)])
def test_kinds_and_empty_template(tmp_path, events, count):
    result = run(tmp_path, HEADER, *events)
    assert result.returncode == 0
    assert f"Validated {count} structural" in result.stdout


@pytest.mark.parametrize(
    ("events", "error"),
    [
        ((DIVIDEND.replace("2024", "2023"),), "real YYYY-MM-DD"),
        ((RIGHTS.replace("2.25", "0"),), "amounts"),
        ((RIGHTS.replace("0.5", "nan"),), "amounts"),
        ((BONUS.replace(",0,9", ",1,9"),), "amounts"),
        ((DIVIDEND.replace("1.25", "0"),), "amounts"),
        ((DIVIDEND.replace("987654321,ok", "987654320,ok"),), "must match"),
        ((DIVIDEND.replace(",ok,", ",revised,"),), "only reviewed ok"),
        ((DIVIDEND, DIVIDEND.replace("987654321", "987654325")), "duplicate"),
        ((DIVIDEND, DIVIDEND.replace("TESTX", "TESTY")), "duplicate"),
        ((DIVIDEND.replace("TESTX", "=TESTX"),), "invalid code"),
        ((DIVIDEND, RIGHTS.replace("synthetic-01", "synthetic-02")), "conflicting security_id"),
    ],
)
def test_malformed_or_conflicting_rows_fail_closed(tmp_path, events, error):
    result = run(tmp_path, HEADER, *events)
    assert result.returncode == 1
    assert error in result.stderr


@pytest.mark.parametrize("held", ["ambiguous", "revised", "pending"])
def test_every_non_ok_status_remains_private(tmp_path, held):
    result = run(tmp_path, HEADER, DIVIDEND.replace(",ok,", f",{held},"))
    assert result.returncode == 1 and "only reviewed ok" in result.stderr


def test_extra_private_correction_fields_are_not_in_public_schema(tmp_path):
    result = run(tmp_path, HEADER + ",is_correction_flag,correction_reason", DIVIDEND + ",Hayır,")
    assert result.returncode == 1 and "exact canonical CSV header" in result.stderr
