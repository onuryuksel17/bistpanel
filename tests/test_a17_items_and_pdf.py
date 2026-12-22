"""A17 extraction and PDF checks: all labels and amounts are synthetic."""
import io
import unicodedata

import pandas as pd
import pytest
from openpyxl import Workbook

from bistpanel.kap import items, legacy, pdf


def _lines(rows, section="income"):
    return pd.DataFrame([
        {"section": section, "row": i, "label": label, "current": c, "previous": p}
        for i, (label, c, p) in enumerate(rows)
    ])


BLOCK = ("Dönem Kârının (Zararının) Dağılımı", None, None)
PARENT = "Ana Ortaklık Payları"
MINORITY = "Kontrol Gücü Olmayan Paylar"
OCI = ("Toplam Kapsamlı Gelirin Dağılımı", None, None)


def _parents(d):
    return [items.extract(d, period)["ytd_net_income_parent"] for period in ("current", "previous")]


@pytest.mark.parametrize("section", ["income", "comprehensive"])
@pytest.mark.parametrize("header", ["Dönem Kârının (Zararının) Dağılımı", "Dönem Karı/Zararının Dağılımı",
                                    "DÖNEM KARI (ZARARI) DAĞILIMI", "Dönem Karının Dağılımı",
                                    unicodedata.normalize("NFD", "Dönem Kârı veya Zararının Dağılımı:")])
def test_distribution_block_not_statement_title_selects_parent(section, header):
    d = _lines([(header, None, None), (MINORITY, 1., 2.), (PARENT, 42., 32.), OCI, (PARENT, 91., 81.)], section)
    assert _parents(d) == [42., 32.]


@pytest.mark.parametrize("boundary", ["Toplam Kapsamlı Gelirin Dağılımı", "Diğer Kâr Dağılımı", "Yeni tablo başlığı", "Finansman Giderleri"])
def test_different_block_or_item_closes_parent_search(boundary):
    d = _lines([BLOCK, (MINORITY, 4., 3.), (boundary, None, None), (PARENT, 91., 81.)])
    assert all(pd.isna(x) for x in _parents(d))


def test_missing_parent_never_borrows_other_period_or_later_oci():
    d = _lines([BLOCK, (PARENT, None, 32.), OCI, (PARENT, 91., 81.)])
    cur, prev = _parents(d)
    assert pd.isna(cur) and prev == 32.
    assert all(pd.isna(x) for x in _parents(_lines([OCI, (PARENT, 91., 81.)])))


def test_two_valid_distributions_never_pick_first_conflicting_parent():
    d = _lines([BLOCK, (PARENT, 42., 32.), BLOCK, (PARENT, 43., 32.)])
    with pytest.warns(UserWarning, match="ytd_net_income_parent"):
        cur, prev = _parents(d)
    assert pd.isna(cur) and prev == 32.


def test_oci_cannot_supply_parent_or_minority_across_a_region_boundary():
    d = _lines([BLOCK, (PARENT, 91., 81.)]).assign(distribution_region=[4, 9])
    assert all(pd.isna(x) for x in _parents(d))


@pytest.mark.parametrize("net_label", ["DÖNEM KARI (ZARARI)", "Dönem Net Kârı", "Net Dönem Kârı/Zararı"])
def test_zero_parent_requires_explaining_same_block_minority(net_label):
    d = _lines([(net_label, 100., -90.), BLOCK, (MINORITY, 0., -90.), (PARENT, 0., 0.), OCI, (MINORITY, 100., -90.), (PARENT, 0., 0.)])
    d = pd.concat([d, _lines([(MINORITY, 700., 600.)], "balance").assign(row=90)], ignore_index=True)
    with pytest.warns(UserWarning, match="ytd_net_income_parent"):
        cur, prev = _parents(d)
    assert pd.isna(cur) and prev == 0.


def test_zero_net_zero_parent_and_explained_zero_are_kept():
    d = _lines([("DÖNEM KARI", 0., 100.), BLOCK, (PARENT, 0., 0.), (MINORITY, 0., 100.), OCI, (PARENT, 0., 0.), (MINORITY, 5., 95.)])
    d = pd.concat([d, _lines([(MINORITY, 700., 600.)], "balance").assign(row=90)], ignore_index=True)
    assert _parents(d) == [0., 0.]


def test_revenue_in_the_combined_legacy_statement_counts_but_never_overrides_the_income_statement():
    # A22/K45: 2009-2013 workbooks hold the whole P&L under "Kapsamlı Gelir Tablosu".
    d = _lines([("Hasılat", 77., 66.)], "comprehensive")
    assert items.extract(d)["ytd_revenue"] == 77.
    assert pd.isna(items.extract(d.assign(notification_id=5, codes="FICT"))["ytd_revenue"])
    d = pd.concat([d, _lines([("Hasılat", 42., 66.)]).assign(row=1)], ignore_index=True)
    with pytest.warns(UserWarning, match="ytd_revenue"):
        assert pd.isna(items.extract(d)["ytd_revenue"])
    assert items.extract(d, "previous")["ytd_revenue"] == 66.


@pytest.mark.parametrize("note", ["Esas Faaliyet Kârı: (3)", "Esas Faaliyet Kârı: [3]", "Esas Faaliyet Kârı:(3)",
                                  "Faaliyet Kârı (Zararı): [3]", "Faaliyet Karı/Zararı:"])
def test_additional_operating_total_spellings_are_subject_to_conflict(note):
    d = _lines([("Esas Faaliyet Kârı (Zararı)", 21., 8.), (note, 8., 8.)])
    for c in ("current", "previous"):
        d[f"verified_{c}_tl"] = d[c]
        d[f"{c}_tl_status"] = "ok"
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        assert pd.isna(items.extract(d)["ytd_operating_profit"])
    assert items.extract(d, "previous")["ytd_operating_profit"] == 8.


@pytest.mark.parametrize("bad", [" : (2026)", ": [Dipnot 3 şirketler]", ": (0)", ": 3 gideri", ": 3 4"])
def test_unsupported_qualifier_is_not_an_operating_total(bad):
    d = _lines([("Esas Faaliyet Kârı" + bad, 99., 88.)])
    d["verified_current_tl"], d["current_tl_status"] = d.current, "ok"
    assert pd.isna(items.extract(d)["ytd_operating_profit"])


def test_cell_with_invalid_token_and_positive_peer_warns_without_losing_comparative():
    rows = [
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:00:00"], ["Gelir Tablosu"],
        [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"],
        ["Esas Faaliyet Kârı", "(−8)", "8"], ["Faaliyet Kârı (Zararı)", "21", "8"],
    ]
    w = Workbook()
    for row in rows:
        w.active.append(row)
    buf = io.BytesIO()
    w.save(buf)
    d = legacy.parse_bytes(buf.getvalue(), "MT_SYNTH.xls")
    assert d.loc[d.label.eq("Esas Faaliyet Kârı"), "current_tl_status"].item() == "unparseable"
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        assert pd.isna(items.extract(d)["ytd_operating_profit"])
    assert items.extract(d, "previous")["ytd_operating_profit"] == 8.


def test_pdf_uses_common_signs_and_resets_unit_at_every_declaration():
    d = pdf.parse_text("\n".join([
        "FİNANSAL DURUM TABLOSU", "(Bin TL)", "Kalem A   10  (8)",
        "(TL)", "Kalem B   −8   -", "(USD)", "Kalem X   31  29",
        "(Milyon Türk Lirası)", "Kalem C   4  2", "(Milyon EUR)", "Kalem Y   5  3",
    ])).set_index("label")
    assert list(d.loc["Kalem A", ["current", "previous"]]) == [10_000., -8_000.]
    assert d.loc["Kalem B", "current"] == -8 and pd.isna(d.loc["Kalem B", "previous"])
    assert d.loc[["Kalem X", "Kalem Y"], ["current", "previous"]].isna().all().all()
    assert list(d.loc["Kalem C", ["current", "previous"]]) == [4_000_000., 2_000_000.]


def test_pdf_explicit_foreign_or_mixed_unit_never_defaults_to_tl():
    d = pdf.parse_text("FİNANSAL DURUM TABLOSU\n(Bin TL)\nA  2  1\n(Bin TL / USD)\nB  4  3\n(EUR)\nC  7  6")
    assert d.current.iloc[0] == 2_000.
    assert d.current.iloc[1:].isna().all()


def test_annual_legacy_proof_is_per_section_and_explicit():
    d = _lines([("Hasılat", 150., 120.)])
    d.loc[1] = ["cashflow", 1, "İşletme Faaliyetlerinden Nakit Akışları", 41., 32.]
    d["current_flow_interval"] = ["2012-01-01/2012-12-31", None]
    d["verified_current_tl"] = d.current
    d["current_tl_status"] = "ok"
    d = d.assign(code="SYNTH", year=2012, quarter=4, period="Yıllık", published="20.02.2013 15:30:00",
                 statement_type="Konsolide", source_file="MT_SYNTH.xls")
    r = items.from_legacy(d).iloc[0]
    assert r.fy_income_interval == "2012-01-01/2012-12-31" and pd.isna(r.fy_cashflow_interval)
    assert r.ytd_revenue == 150 and pd.isna(r.ytd_cfo) and pd.isna(r.get("period_start"))
    old = items.from_legacy(d.drop(columns="current_flow_interval")).iloc[0]
    assert pd.isna(old.ytd_revenue) and pd.isna(old.ytd_cfo)


def test_check_balance_normalizes_decomposed_scope_labels():
    rows = [
        ("TOPLAM VARLIKLAR", 150., 100.), ("TOPLAM KISA VADELİ YÜKÜMLÜLÜKLER", 20., 10.),
        ("TOPLAM UZUN VADELİ YÜKÜMLÜLÜKLER", 30., 20.), ("TOPLAM ÖZKAYNAKLAR", 100., 70.),
    ]
    d = _lines([(unicodedata.normalize("NFD", k), c, p) for k, c, p in rows], "balance")
    d = d.assign(code="SYNTH", source_file="MT_SYNTH.xls", year=2012, quarter=2, statement_type="solo")
    result = items.check_balance(d, include_ok=True).iloc[0]
    assert result.status == "ok" and result.difference == 0


@pytest.mark.parametrize("invalid", ["(-8)", "(−8)", "((8))", "inf"])
def test_pdf_invalid_current_amount_keeps_previous_in_its_slot(invalid):
    d = pdf.parse_text(f"FİNANSAL DURUM TABLOSU\nRaporlama Birimi (TL)\nA   {invalid}   7")
    assert d.label.tolist() == ["A"] and pd.isna(d.current.iloc[0]) and d.previous.iloc[0] == 7


def test_pdf_unknown_scale_declaration_does_not_reuse_thousands():
    d = pdf.parse_text("FİNANSAL DURUM TABLOSU\n(Bin TL)\nA  2  1\n(BinTL.)\nB  4  3")
    assert d.current.iloc[0] == 2000 and pd.isna(d.current.iloc[1])
