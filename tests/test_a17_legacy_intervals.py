"""A17: an annual heading is not a duration for every physical statement/column."""
import pandas as pd
import pytest

from bistpanel.kap import legacy

from .conftest import xlsx_bytes


def _parse(blocks):
    return legacy.parse_bytes(xlsx_bytes([["ÖRNEK / TEST , 2013/Yıllık [Konsolide]"], *blocks]), "MT_TEST.xls")


@pytest.mark.parametrize("punct", ["", ":", "  : "])
def test_period_evidence_is_explicit_per_section_and_physical_column(punct):
    h = [None, "Cari Dönem", "Önceki Dönem"]
    u = [f"Raporlama Birimi{punct}", "Bin TL", "TL"]
    frame = _parse([
        ["Gelir Tablosu"], h, u, [f"Dönem{punct}", "01.01.2013 - 31.12.2013", "01.07.2012 - 31.12.2012"],
        ["Hasılat", 150, 90], ["Nakit Akış Tablosu"], h, u, ["İşletme Faaliyetlerinden Nakit Akışları", 41, 32],
    ]).set_index("label")
    income = frame.loc["Hasılat"]
    assert income.current == 150_000 and income.current_flow_interval == "2013-01-01/2013-12-31"
    assert pd.isna(income.previous) and pd.isna(income.previous_flow_interval)
    cash = frame.loc["İşletme Faaliyetlerinden Nakit Akışları"]
    assert pd.isna(cash.current_flow_interval) and pd.isna(cash.previous_flow_interval)


@pytest.mark.parametrize("partial", ["31.12.2013", "2013"])
def test_endpoint_or_placeholder_does_not_promote_cashflow_span(partial):
    h = [None, "Cari Dönem", "Önceki Dönem"]
    frame = _parse([
        ["Nakit Akış Tablosu"], h, ["Raporlama Birimi", "TL", "TL"],
        ["Dönem", partial, "01.01.2012 - 31.12.2012"], ["Ödenen Temettüler", -8, -7],
    ]).iloc[0]
    assert pd.isna(frame.current_flow_interval)
    assert frame.previous_flow_interval == "2012-01-01/2012-12-31"


@pytest.mark.parametrize("reverse", [False, True])
def test_incompatible_headers_with_same_physical_column_never_prove_duration(reverse):
    h = [None, "Cari Dönem", "Önceki Dönem"]
    dates = [["Dönem:", "01.01.2013 - 31.12.2013"], ["Dönem:", "01.07.2013 - 31.12.2013"]]
    if reverse:
        dates.reverse()
    frame = _parse([["Gelir Tablosu"], h, ["Raporlama Birimi", "TL", "TL"], *dates, ["Hasılat", 88, 60]]).iloc[0]
    assert pd.isna(frame.current) and pd.isna(frame.current_flow_interval)


def test_shifted_period_column_does_not_inherit_prior_window():
    frame = _parse([
        ["Gelir Tablosu"], [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"],
        ["Dönem", "01.01.2013 - 31.12.2013", "01.01.2012 - 31.12.2012"], ["Hasılat", 55, 31],
        [None, None, "Önceki Dönem", "Cari Dönem"], ["Raporlama Birimi", None, "TL", "TL"],
        ["Brüt Kar", None, 7, 13],
    ]).set_index("label")
    assert frame.loc["Hasılat", "current_flow_interval"] == "2013-01-01/2013-12-31"
    assert pd.isna(frame.loc["Brüt Kar", "current_flow_interval"])
    assert frame.loc["Brüt Kar", "previous_flow_interval"] == "2012-01-01/2012-12-31"



@pytest.mark.parametrize("bad", ["(-8)", "(−8)", "Infinity", "nan", "bad"])
def test_unparseable_token_is_not_an_empty_total(bad):
    head = [None, "Cari Dönem", "Önceki Dönem"]
    frame = _parse([["Gelir Tablosu"], head, ["Raporlama Birimi", "TL", "TL"], ["Esas Faaliyet Kârı", bad, 0]]).iloc[0]
    assert frame.current_tl_status == "unparseable" and pd.isna(frame.verified_current_tl)
    assert frame.previous_tl_status == "ok" and frame.verified_previous_tl == 0


def test_duplicate_empty_and_malformed_can_never_hide_bad_token():
    head = [None, "Cari Dönem", "Önceki Dönem"]
    rows = [["Gelir Tablosu"], head, ["Raporlama Birimi", "TL", "TL"],
            ["Esas Faaliyet Kârı", None, 3], ["Esas Faaliyet Kârı", "bad", 3]]
    frame = _parse(rows)
    assert frame.current_tl_status.eq("unparseable").all() and frame.previous_tl_status.eq("ok").all()



@pytest.mark.parametrize("first", ["oci", "pnl"])
def test_equal_parent_rows_in_distinct_distributions_keep_both_source_positions(first):
    h = [None, "Cari Dönem", "Önceki Dönem"]
    def block(name):
        return [[name], ["Ana Ortaklık Payları", 42, 32]]
    pnl, oci = block("Dönem Karının Dağılımı"), block("Toplam Kapsamlı Gelirin Dağılımı")
    rows = [*pnl, *oci] if first == "pnl" else [*oci, *pnl]
    frame = _parse([["Kar veya Zarar ve Diğer Kapsamlı Gelir Tablosu"], h, ["Raporlama Birimi", "TL", "TL"], *rows])
    parent = frame.loc[frame.label.eq("Ana Ortaklık Payları")]
    assert parent[["current", "previous"]].values.tolist() == [[42, 32], [42, 32]]
    assert parent.row.nunique() == 2



def test_blank_nonmember_row_remains_a_distribution_boundary():
    h = [None, "Cari Dönem", "Önceki Dönem"]
    rows = [["Dönem Karının Dağılımı"], ["Sonraki Blok"], ["Ana Ortaklık Payları", 91, 81], ["Sonraki Blok", 17, 15]]
    frame = _parse([["Gelir Tablosu"], h, ["Raporlama Birimi", "TL", "TL"], *rows])
    assert frame.label.tolist() == ["Dönem Karının Dağılımı", "Sonraki Blok", "Ana Ortaklık Payları", "Sonraki Blok"]
    assert pd.isna(frame.iloc[1].current) and frame.iloc[3].current == 17
