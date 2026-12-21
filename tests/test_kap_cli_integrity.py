"""The KAP CLI must not publish an incomplete batch (synthetic inputs only)."""
import gzip
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from bistpanel import cli
from bistpanel.kap.archive import parse_folder


def _run(folder, out, *, kind="html", workers=1):
    return subprocess.run(
        [sys.executable, "-m", "bistpanel.cli", "kap-parse", str(folder), "--kind", kind, "--workers", str(workers), "-o", str(out)],
        capture_output=True, text=True, check=False,
    )


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("failure", ["member", "empty_table", "archive", "legacy_member"])
def test_rejected_input_keeps_previous_output(tmp_path, html_statement, legacy_xlsx, failure, workers):
    legacy = failure == "legacy_member"
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("MT_GDFIC.xls" if legacy else "SYNTH_101_2019_1.xls", legacy_xlsx if legacy else html_statement)
        if failure in {"member", "legacy_member"}:
            z.writestr("MT_BDFIC.xls" if legacy else "SYNTH_102_2019_1.xls", b"")
        elif failure == "empty_table":
            z.writestr("SYNTH_102_2019_1.xls", "<html><p>No statement rows</p></html>")
    if failure == "archive":
        (tmp_path / "other.zip").write_bytes(b"not a zip file")

    out = tmp_path / "published.csv"
    original = b"prior,complete\n12,3\n"
    out.write_bytes(original)
    res = _run(tmp_path, out, kind="legacy" if legacy else "html", workers=workers)
    assert res.returncode != 0, (res.stdout, res.stderr)
    assert "wrote " not in res.stdout
    assert ("failed" in res.stderr or "invalid ZIP" in res.stderr)
    assert out.read_bytes() == original
    assert not list(tmp_path.glob(".bistpanel-*"))


@pytest.mark.parametrize("absent", [True, False])
def test_empty_batch_does_not_create_output(tmp_path, absent):
    folder = tmp_path / "inputs"
    if not absent:
        folder.mkdir()
    out = tmp_path / "new.csv"
    res = _run(folder, out)
    assert res.returncode != 0 and "no html statement inputs" in res.stderr
    assert not out.exists()


@pytest.mark.parametrize(("suffix", "writer"), [(".csv", "to_csv"), (".parquet", "to_parquet")])
@pytest.mark.parametrize("previous", [True, False])
def test_transactional_failure_leaves_destination_unchanged(tmp_path, html_statement, monkeypatch, capsys, suffix, writer, previous):
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
    out = tmp_path / ("table" + suffix)
    if previous:
        out.write_bytes(b"previous")
    before = set(tmp_path.iterdir())

    def broken(self, dest, **kwargs):
        assert Path(dest).parent.parent == out.parent
        Path(dest).write_bytes(b"partial")
        assert out.read_bytes() == b"previous" if previous else not out.exists()
        raise OSError("synthetic write failure")

    monkeypatch.setattr(pd.DataFrame, writer, broken)
    assert cli.main(["kap-parse", str(tmp_path), "--kind", "html", "-o", str(out)]) != 0
    msg = capsys.readouterr()
    assert "synthetic write failure" in msg.err and "wrote " not in msg.out
    assert before == set(tmp_path.iterdir())
    if previous:
        assert out.read_bytes() == b"previous"


def test_failed_replace_leaves_previous_output(tmp_path, html_statement, monkeypatch, capsys):
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
    out = tmp_path / "table.csv"
    out.write_bytes(b"previous")
    before = set(tmp_path.iterdir())

    def fail(staged, target):
        assert Path(staged).parent.parent == Path(target).parent and Path(staged).read_bytes()
        raise PermissionError("synthetic locked destination")

    monkeypatch.setattr(os, "replace", fail)
    assert cli.main(["kap-parse", str(tmp_path), "--kind", "html", "-o", str(out)]) != 0
    assert "synthetic locked destination" in capsys.readouterr().err
    assert out.read_bytes() == b"previous" and before == set(tmp_path.iterdir())


def test_complete_batch_replaces_output_and_preserves_gzip(tmp_path, html_statement):
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
        z.writestr("SYNTH_102_2019_1.xls", html_statement)
    out = tmp_path / "table.csv.gz"
    out.write_bytes(b"previous")
    res = _run(tmp_path, out)
    assert res.returncode == 0 and "wrote " in res.stdout
    with gzip.open(out, "rt") as f:
        lines = pd.read_csv(f)
    assert sorted(lines.notification_id.unique()) == [101, 102]
    assert not list(tmp_path.glob(".bistpanel-*"))


def test_partial_result_api_is_still_available_to_python_callers(tmp_path, html_statement):
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
        z.writestr("SYNTH_102_2019_1.xls", b"")
    lines, errors = parse_folder(tmp_path, "html")
    assert lines.notification_id.unique().tolist() == [101] and len(errors) == 1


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
                z.writestr(other, payload)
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


def test_atomic_zip_csv_keeps_output_basename(tmp_path, html_statement):
    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
    out = tmp_path / "reports" / "lines.csv.zip"
    out.parent.mkdir()
    res = _run(tmp_path, out)
    assert res.returncode == 0, res.stderr
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["lines.csv"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file mode semantics")
def test_atomic_replacement_preserves_regular_file_access_mode(tmp_path, html_statement):
    import stat

    with zipfile.ZipFile(tmp_path / "batch.zip", "w") as z:
        z.writestr("SYNTH_101_2019_1.xls", html_statement)
    out = tmp_path / "items.csv"
    out.write_bytes(b"previous")
    out.chmod(0o640)
    res = _run(tmp_path, out)
    assert res.returncode == 0, res.stderr
    assert stat.S_IMODE(out.stat().st_mode) == 0o640
