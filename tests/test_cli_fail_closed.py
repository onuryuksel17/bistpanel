"""CLI boundaries: a failed batch is not a published table."""
import gzip
import subprocess
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from bistpanel import bulletin, cli


def _run(*args):
    return subprocess.run([sys.executable, "-m", "bistpanel.cli", *map(str, args)], text=True, capture_output=True, check=False)


@pytest.mark.parametrize("kind", ["bulletin", "kap-member", "kap-archive"])
def test_partial_input_is_a_process_failure_without_replacing_output(tmp_path, csv_bulletin_zip, html_statement, kind):
    out = tmp_path / "prior.csv"
    out.write_bytes(b"previous good table\n")
    if kind == "bulletin":
        (tmp_path / "thb202001031.zip").write_bytes(b"broken")
        args = ["bulletin-parse", tmp_path]
    else:
        # One valid statement and either an unreadable member or an unreadable container.
        with zipfile.ZipFile(tmp_path / "statements.zip", "w") as z:
            z.writestr("SYNTH_12345_2019_1.xls", html_statement)
            if kind == "kap-member":
                z.writestr("SYNTH_12346_2019_1.xls", b"")
        if kind == "kap-archive":
            (tmp_path / "broken.zip").write_bytes(b"not a zip")
        args = ["kap-parse", tmp_path, "--kind", "html"]
    res = _run(*args, "-o", out)
    assert res.returncode != 0
    assert res.stderr.strip() and "wrote " not in res.stdout
    assert out.read_bytes() == b"previous good table\n"


@pytest.mark.parametrize("cmd", [["bulletin-parse"], ["kap-parse", "--kind", "legacy"]])
@pytest.mark.parametrize("absent", [True, False])
def test_no_input_never_publishes_an_empty_table(tmp_path, cmd, absent):
    folder = tmp_path / "input"
    if not absent:
        folder.mkdir()
    out = tmp_path / "out.csv"
    assert cli.main([*cmd, str(folder), "-o", str(out)]) != 0
    assert not out.exists()


@pytest.mark.parametrize(("suffix", "writer"), [(".csv", "to_csv"), (".parquet", "to_parquet")])
@pytest.mark.parametrize("old", [True, False])
def test_failed_serialization_leaks_neither_partial_output_nor_temp(tmp_path, csv_bulletin_zip, monkeypatch, capsys, suffix, writer, old):
    out = tmp_path / ("table" + suffix)
    if old:
        out.write_bytes(b"valid earlier result")
    before = set(tmp_path.iterdir())

    def broken(self, path, **kwargs):
        Path(path).write_bytes(b"partial")
        raise OSError("synthetic write failure")

    monkeypatch.setattr(pd.DataFrame, writer, broken)
    assert cli.main(["bulletin-parse", str(tmp_path), "-o", str(out)]) != 0
    message = capsys.readouterr()
    assert "synthetic write failure" in message.err and "wrote " not in message.out
    assert set(tmp_path.iterdir()) == before
    if old:
        assert out.read_bytes() == b"valid earlier result"


def test_failed_download_exits_nonzero_and_keeps_summary(monkeypatch, capsys):
    summary = {"downloaded": 1, "missing": 0, "skipped": 0, "failed": 1}
    monkeypatch.setattr(bulletin, "download", lambda *args: summary)
    assert cli.main(["bulletin-download", "--start", "2020-01-02", "--end", "2020-01-03", "--dest", "."]) != 0
    assert "'failed': 1" in capsys.readouterr().out


def test_success_as_module_replaces_output_and_preserves_compression(tmp_path, csv_bulletin_zip):
    out = tmp_path / "table.csv.gz"
    out.write_bytes(b"previous")
    assert _run("bulletin-parse", tmp_path, "--equities-only", "-o", out).returncode == 0
    with gzip.open(out, "rt") as f:
        d = pd.read_csv(f)
    # Two synthetic .E rows. The third fixture row is not equity.
    assert list(d.code) == ["AAAAA.E", "BBBBB.E"]
    assert list(d.close) == [10.4, 4.9]

def test_interrupted_writer_never_exposes_an_uncommitted_table(tmp_path, monkeypatch):
    out = tmp_path / "table.csv"
    out.write_bytes(b"published")
    seen = []

    def interrupted(self, staged, **kwargs):
        Path(staged).write_bytes(b"half")
        seen.append(out.read_bytes())  # an independent reader during the write
        raise KeyboardInterrupt

    monkeypatch.setattr(pd.DataFrame, "to_csv", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cli._save(pd.DataFrame({"x": [1]}), str(out))
    assert seen == [b"published"] and out.read_bytes() == b"published"
    assert list(tmp_path.iterdir()) == [out]


def test_replace_error_keeps_old_output_and_cleans_temp(tmp_path, csv_bulletin_zip, monkeypatch, capsys):
    import os

    out = tmp_path / "table.csv"
    out.write_bytes(b"published")
    before = set(tmp_path.iterdir())

    def fail_replace(src, dest):
        assert Path(src).parent == Path(dest).parent
        assert Path(src).read_bytes() and Path(dest).read_bytes() == b"published"
        raise PermissionError("synthetic locked destination")

    monkeypatch.setattr(os, "replace", fail_replace)
    assert cli.main(["bulletin-parse", str(tmp_path), "-o", str(out)]) != 0
    assert "synthetic locked destination" in capsys.readouterr().err
    assert out.read_bytes() == b"published" and set(tmp_path.iterdir()) == before
