"""A22: annual workbooks without dates, and byte copies of filings that state no scope."""
import warnings
from hashlib import sha256
from itertools import permutations
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import archive

from .conftest import xlsx_bytes
from .test_a17_panel_contract import filing

SHA = sha256(b"fictional fund filing").hexdigest()
MONEY = {k: float(i + 20) for i, k in enumerate((*panel.BALANCE, *panel.FLOWS))}


def annual(evidence, year=2013, **changes):
    return filing(year, 4, year, **{**MONEY, "total_assets": 1000., "ytd_cfo": 41., "ytd_operating_profit": 52., "source": "kap_legacy",
                                    "period_start": None, "period_end": None, "fy_income_interval": None, "fy_cashflow_interval": None,
                                    "period_evidence": evidence, "published": f"20.02.{year + 1} 15:30:00", **changes})


@pytest.mark.parametrize("pit", [False, True])
@pytest.mark.parametrize("evidence", ["file_header_only", None, "other"])
def test_undated_annual_amounts_are_shown_but_nothing_is_derived_from_them(pit, evidence):
    d = pd.DataFrame([annual(evidence)])
    p = (panel.quarterly_panel_as_of(d, cutoff="2015-01-01T00:00:00") if pit else panel.quarterly_panel(d)).iloc[0]
    shown = evidence == "file_header_only"
    assert (p.ytd_cfo == 41 and p.ytd_operating_profit == 52) if shown else (pd.isna(p.ytd_cfo) and pd.isna(p.ytd_operating_profit))
    assert p[[c for c in p.index if c.startswith(("q_", "ttm_"))]].isna().all()
    assert (p.period_evidence == evidence) if evidence else pd.isna(p.period_evidence)


def test_undated_year_end_never_feeds_a_later_ttm():
    base = {"comparison_ref": "fiction#same", "measurement_basis": "TRY:nominal", "comparison_scope": "fiction:unchanged"}
    rows = [filing(2013, 1, 1, **{**MONEY, "total_assets": 1000., "ytd_cfo": 10., "published": "20.04.2013 10:00:00", **base}),
            annual("file_header_only", **base),
            filing(2014, 1, 3, **{**MONEY, "total_assets": 1000., "ytd_cfo": 12., "published": "20.04.2014 10:00:00", **base})]
    p = panel.quarterly_panel(pd.DataFrame(rows))
    assert p.ytd_cfo.tolist() == [10., 41., 12.]
    assert p.ttm_cfo.isna().all() and p.ttm_operating_profit.isna().all()


@pytest.mark.parametrize("scope", [None, "", "  ", np.nan])
def test_byte_identical_filings_without_a_stated_scope_count_once(scope):
    one = filing(2013, 4, 1, **{**MONEY, "statement_type": scope, "source_sha256": SHA, "source_file": "a.zip::MT_FUND.xls"})
    copy = {**one, "source_file": "b.zip::MT_FUND.xls"}
    expected = panel.quarterly_panel(pd.DataFrame([one]))
    for order in permutations([one, copy]):
        pd.testing.assert_frame_equal(panel.quarterly_panel(pd.DataFrame(order)), expected)


@pytest.mark.parametrize("changes", [
    {"source_sha256": None}, {"source_sha256": sha256(b"other").hexdigest()}, {"cash": 999.}, {"statement_type": "Konsolide"},
])
def test_unstated_scope_is_only_bridged_by_identical_bytes(changes):
    one = filing(2013, 4, 1, **{**MONEY, "statement_type": None, "source_sha256": SHA, "source_file": "a.zip::MT_FUND.xls"})
    with pytest.raises(ValueError, match="ambiguous"):
        panel.quarterly_panel(pd.DataFrame([one, {**one, "source_file": "b.zip::MT_FUND.xls", **changes}]))
    hashless = {**one, "source_sha256": None}
    with pytest.raises(ValueError, match="ambiguous"):
        panel.quarterly_panel(pd.DataFrame([hashless, {**hashless, "source_file": "b.zip::MT_FUND.xls"}]))


def _fund(amount):
    return xlsx_bytes([["ÖRNEK FON / FUND , 2013/Yıllık [] 20.02.2014 15:30:00"], ["Bilanço"], [None, "Cari Dönem", "Önceki Dönem"],
                       ["Dönem", "31.12.2013", "31.12.2012"], ["Raporlama Birimi", "TL", "TL"], ["TOPLAM VARLIKLAR", amount, 90]])


@pytest.mark.parametrize("same", [True, False])
def test_folder_reads_a_scopeless_copy_once_and_keeps_different_files(tmp_path, same):
    for name, amount in (("a.zip", 100), ("b.zip", 100 if same else 101)):
        with ZipFile(tmp_path / name, "w") as z:
            z.writestr("MT_FUND.xls", _fund(100) if amount == 100 else _fund(amount))
    if same:
        payload = ZipFile(tmp_path / "a.zip").read("MT_FUND.xls")
        with ZipFile(tmp_path / "b.zip", "w") as z:
            z.writestr("MT_FUND.xls", payload)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        table, bad = archive.parse_folder(tmp_path, "legacy")
    assert not bad and table.source_file.nunique() == (1 if same else 2)


