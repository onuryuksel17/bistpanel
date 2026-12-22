"""Whole-filing identity must survive strict KAP CLI input selection (synthetic only)."""
import subprocess
import sys
import zipfile

import pandas as pd
import pytest


def _run(folder, out, *, kind="html", limit=None):
    args = [sys.executable, "-m", "bistpanel.cli", "kap-parse", str(folder), "--kind", kind, "-o", str(out)]
    if limit is not None:
        args += ["--limit", str(limit)]
    return subprocess.run(args, text=True, capture_output=True, check=False)


@pytest.mark.parametrize("layout", ["two_archives", "two_names_one_archive", "same_exact_name", "same_legacy_basename", "same_id_other_metadata"])
def test_repeated_filing_identity_fails_before_writing(tmp_path, html_statement, legacy_xlsx, layout):
    import warnings

    kind = "legacy" if layout == "same_legacy_basename" else "html"
    one = "A/MT_SYNTH.xls" if kind == "legacy" else "SYNTH_101_2019_1.xls"
    other = {
        "same_legacy_basename": "B/MT_SYNTH.xls",
        "same_id_other_metadata": "DIFFERENT_00101_2020_2.xls",
        "two_names_one_archive": "folder/SYNTH_101_2019_1.xls",
    }.get(layout, one)
    payload = legacy_xlsx if kind == "legacy" else html_statement
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Duplicate name:.*", category=UserWarning)
        with zipfile.ZipFile(tmp_path / "first.zip", "w") as z:
            z.writestr(one, payload)
            if layout != "two_archives":
                z.writestr(other, payload)
        if layout == "two_archives":
            with zipfile.ZipFile(tmp_path / "second.zip", "w") as z:
                z.writestr(other, payload + b"<!-- distinct filing bytes -->")
    out = tmp_path / "prior.parquet"
    out.write_bytes(b"unchanged")
    result = _run(tmp_path, out, kind=kind)
    assert result.returncode != 0 and "repeated" in result.stderr
    assert out.read_bytes() == b"unchanged"


def test_legitimate_legacy_periods_may_reuse_basename_in_different_zips(tmp_path):
    from tests.conftest import legacy_rows, xlsx_bytes

    for q, period in enumerate(["3 Aylık", "6 Aylık"], 1):
        with zipfile.ZipFile(tmp_path / f"period{q}.zip", "w") as z:
            z.writestr("MT_SYNTH.xls", xlsx_bytes(legacy_rows(code="SYNTH", year=2010, period=period)))
    out = tmp_path / "rows.parquet"
    result = _run(tmp_path, out, kind="legacy")
    assert result.returncode == 0, result.stderr
    assert sorted(pd.read_parquet(out).quarter.unique()) == [1, 2]


def test_conflicting_disclosure_beyond_limit_is_not_hidden(tmp_path, html_statement):
    for name, member in [("a.zip", "SYNTH_101_2019_1.xls"), ("b.zip", "SYNTH_0101_2019_1.xls")]:
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            z.writestr(member, html_statement if name == "a.zip" else html_statement + b"<!-- distinct bytes beyond limit -->")
    out = tmp_path / "new.parquet"
    res = _run(tmp_path, out, limit=1)
    assert res.returncode != 0 and "repeated" in res.stderr and not out.exists()


def test_different_disclosure_ids_are_distinct(tmp_path, html_statement):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        for i in (101, 102):
            z.writestr(f"SYNTH_{i}_2019_1.xls", html_statement)
    out = tmp_path / "rows.parquet"
    res = _run(tmp_path, out)
    assert res.returncode == 0, res.stderr
    assert sorted(pd.read_parquet(out).notification_id.unique()) == [101, 102]
