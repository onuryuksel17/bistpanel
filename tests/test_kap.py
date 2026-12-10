import zipfile

import pytest

from bistpanel.kap import archive, html, items, legacy
from bistpanel.kap.pdf import parse_text

from .conftest import legacy_rows, xlsx_bytes


def test_legacy_parse(legacy_xlsx):
    d = legacy.parse_bytes(legacy_xlsx, "mali.zip::MT_ABCDE.xls")
    assert d.code.iloc[0] == "ABCDE"
    assert d.year.iloc[0] == 2009 and d.quarter.iloc[0] == 1
    assert d.published.iloc[0] == "30.04.2009 18:01:02"
    assert d.statement_type.iloc[0] == "Konsolide"
    assert set(d.section) == {"balance", "income", "cashflow"}


def test_legacy_unit_multiplier():
    d = legacy.parse_bytes(xlsx_bytes(legacy_rows(unit="Bin TL")), "MT_ABCDE.xls")
    ta = d[(d.section == "balance") & (d.label == "TOPLAM VARLIKLAR")].current.iloc[0]
    assert ta == pytest.approx(1_000_000)


def test_legacy_items_and_2008_rows(legacy_xlsx):
    long = legacy.parse_bytes(legacy_xlsx, "mali.zip::MT_ABCDE.xls")
    it = items.from_legacy(long)
    assert len(it) == 3  # 2009Q1 + 2008Q4 balance sheet + 2008Q1 flows from the "previous" column
    cur = it[(it.year == 2009) & (it.quarter == 1)].iloc[0]
    assert cur.total_assets == 1000
    assert cur.current_assets == 400 and cur.current_liabilities == 250
    assert cur.cash == 100
    assert cur.st_debt == 120 and cur.lt_debt == 140
    assert cur.tax_payable == 5
    assert cur.parent_equity == 580 and cur.total_equity == 600 and cur.minority_interest == 20
    assert cur.paid_in_capital == 100
    assert cur.ytd_revenue == 500 and cur.ytd_gross_profit == 150 and cur.ytd_pretax_income == 60
    assert cur.ytd_net_income == 50 and cur.ytd_net_income_parent == 45
    assert cur.ytd_depreciation == 30 and cur.ytd_wc_change == -10
    assert cur.ytd_capex == -70 and cur.ytd_dividends_paid == 20
    b08 = it[(it.year == 2008) & (it.quarter == 4)].iloc[0]
    assert b08.total_assets == 900 and b08.source == "kap_legacy_previous"
    f08 = it[(it.year == 2008) & (it.quarter == 1)].iloc[0]
    assert f08.ytd_revenue == 450


def test_html_parse_and_items(html_statement):
    d = html.parse_bytes(html_statement, "ABCDE_123456_2019_1.xls")
    assert d.codes.iloc[0] == "ABCDE" and d.notification_id.iloc[0] == 123456
    assert d.unit.iloc[0] == 1000
    assert "equity_changes" not in set(d.section)  # equity-changes table is skipped
    it = items.from_html(d).iloc[0]
    assert it.year == 2019 and it.quarter == 1
    assert it.total_assets == 1_000_000
    assert it.st_debt == 120_000 and it.lt_debt == 140_000
    assert it.tax_payable == 5_000
    assert it.minority_interest == 20_000
    assert it.paid_in_capital == 100_000  # not the 999 in the equity-changes table
    assert it.ytd_revenue == 500_000
    assert it.ytd_net_income_parent == 45_000
    assert it.ytd_wc_change == -10_000
    assert it.ytd_capex == -70_000 and it.ytd_dividends_paid == 20_000


def test_html_rejects_unknown_file_name(html_statement):
    with pytest.raises(ValueError):
        html.parse_bytes(html_statement, "random.xls")


def test_html_foreign_currency_is_flagged():
    b = b"<table><tr><td>Sunum Para Birimi</td><td>USD</td></tr></table>"
    d = html.parse_bytes(b, "ABCDE_1_2019_1.xls")
    assert d.empty


def test_archive_scan_and_parse(tmp_path, legacy_xlsx, html_statement):
    with zipfile.ZipFile(tmp_path / "mali tablolar (1).zip", "w") as z:
        z.writestr("MT_ABCDE.xls", legacy_xlsx)
        z.writestr("readme.txt", b"ignore me")
    with zipfile.ZipFile(tmp_path / "FinancialTable.zip", "w") as z:
        z.writestr("ABCDE_123456_2019_1.xls", html_statement)
    (tmp_path / "broken.zip").write_bytes(b"not a zip")
    kinds = sorted(k for _, _, k in archive.scan(tmp_path))
    assert kinds == ["html", "legacy"]
    lg, bad = archive.parse_folder(tmp_path, "legacy")
    assert not bad and lg.code.iloc[0] == "ABCDE"
    hd, bad = archive.parse_folder(tmp_path, "html")
    assert not bad and hd.year.iloc[0] == 2019


def test_pdf_text_parser():
    txt = "\n".join([
        "FİNANSAL DURUM TABLOSU",
        "(Bin Türk Lirası)",
        "TOPLAM DÖNEN VARLIKLAR                 5    400   300",
        "TOPLAM VARLIKLAR                            1.000   900",
        "Ödenmiş Sermaye                             100   100",
        "KAR VEYA ZARAR TABLOSU",
        "Hasılat                          18    500   450   200   180",
    ])
    d = parse_text(txt)
    it = items.extract(d)
    assert it["total_assets"] == 1_000_000
    assert it["current_assets"] == 400_000
    assert it["ytd_revenue"] == 500_000  # first of four value columns = YTD current


def test_extract_handles_empty_statement():
    import pandas as pd

    empty = pd.DataFrame(columns=["section", "row", "label", "current"])
    out = items.extract(empty)
    assert set(out) == set(items.ITEMS)
