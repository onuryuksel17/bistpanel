"""A17: independent statement sets, explicit share identity and canonical legacy scopes."""
import unicodedata
import warnings

import pandas as pd
import pytest

from bistpanel.kap import items, legacy

from .conftest import xlsx_bytes

HEAD = [None, "Cari Dönem", "Önceki Dönem"]
UNIT = ["Raporlama Birimi", "TL", "TL"]
DEFAULT_TITLE = "KURGU / FICT , 2013/6 Aylık [Konsolide] 12.08.2013 10:00:00"


def _parse(rows, *, title=DEFAULT_TITLE):
    return legacy.parse_bytes(xlsx_bytes([[title], *rows]), "MT_FICT.xls")


def _section(title, *data, unit=UNIT, span=None):
    return [[title], HEAD, unit, *([["Dönem", *span]] if span is not None else []), *data]


@pytest.mark.parametrize("title", [
    "Kâr veya Zarar Tablosu", "KÂR VEYA ZARAR TABLOSU", "Kar veya Zarar Tablosu",
    "Kâr veya Zarar ve Diğer Kapsamlı Gelir Tablosu", unicodedata.normalize("NFD", "Kâr veya Zarar Tablosu"),
])
def test_income_header_with_circumflex_preserves_amounts(title):
    raw = _parse(_section(title, ["Hasılat", 51, 45]))
    assert raw[["section", "current", "previous"]].values.tolist() == [["income", 51, 45]]


@pytest.mark.parametrize(("scope", "out"), [
    ("SOLO", "solo"), ("Standalone", "solo"), ("Non-Consolidated", "solo"),
    ("Konsolide Olmayan", "solo"), ("Consolidated", "consolidated"), ("KONSOLİDE", "consolidated"),
    ("özel not", None), ("", None),
])
def test_header_only_scope_never_exports_free_text(scope, out):
    raw = _parse(_section("Gelir Tablosu", ["Hasılat", 51, 45]), title=DEFAULT_TITLE.replace("Konsolide", scope)).iloc[0]
    assert raw.current == 51 and raw.previous == 45
    assert pd.isna(raw.statement_type) if out is None else raw.statement_type == out


@pytest.mark.parametrize("scope", ["ANOTHER_SCOPE", "Unknown"])
def test_unrecognized_single_scope_is_not_published_as_mapped(scope):
    raw = _parse([["Bilanço"], HEAD, ["Finansal Tablo Türü", scope, scope], UNIT, ["TOPLAM VARLIKLAR", 100, 90]],
                 title=DEFAULT_TITLE.replace("Konsolide", "Not defined"))
    assert raw.statement_type.isna().all() and raw.current.tolist() == [100] and raw.previous.tolist() == [90]


@pytest.mark.parametrize("codes", [
    "FICTA, FICTB", "FICTA;FICTB", "FICTA / FICTB", "FICTA/FICTB", "FICTA_FICTB", "FICTA & FICTB",
    "FICTA FICTB", "FICTA - FICTB", "FICTA, FICTB, FICTC",
])
def test_multi_share_header_rejected_instead_of_filename_fallback(codes):
    with pytest.raises(ValueError, match=r"multiple_codes"):
        _parse(_section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90]), title=DEFAULT_TITLE.replace(" / FICT ", f" / {codes} "))


def test_company_punctuation_and_slash_are_not_a_multi_code_declaration():
    raw = _parse(_section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90]),
                 title=DEFAULT_TITLE.replace("KURGU / FICT", "Bir İmalat / Taahhüt A.Ş., Ortaklık / FICT"))
    assert raw.code.unique().tolist() == ["FICT"]


@pytest.mark.parametrize("side", ["current", "previous"])
@pytest.mark.parametrize("rev", [False, True])
def test_conflicting_balance_sets_mask_the_whole_statement_only(side, rev):
    one = _section("Bilanço", ["TOPLAM VARLIKLAR", 500, 440], ["Ödenmiş Sermaye", 12, 10])
    two = _section("Bilanço", ["TOPLAM VARLIKLAR", 600 if side == "current" else 500, 430 if side == "previous" else 440],
                   ["Ödenmiş Sermaye", 12, 10])
    income = _section("Gelir Tablosu", ["Hasılat", 90, 75])
    first, second = (two, one) if rev else (one, two)
    with pytest.warns(UserWarning, match="(?i)(balance.*conflict|conflict.*balance)"):
        raw = _parse(first + income + second)
    balance = raw[raw.section == "balance"]
    assert set(balance.label) == {"TOPLAM VARLIKLAR", "Ödenmiş Sermaye"}
    assert balance[["current", "previous", "verified_current_tl", "verified_previous_tl"]].isna().all().all()
    assert balance.current_tl_status.eq("conflicting_table_sets").all()
    assert balance.previous_tl_status.eq("conflicting_table_sets").all()
    assert items.extract(raw)["ytd_revenue"] == 90 and pd.isna(items.extract(raw)["paid_in_capital"])


def test_repeated_income_sets_do_not_mix_parent_from_one_with_profit_from_the_other():
    one = _section("Gelir Tablosu", ["Dönem Karı", 100, 95], ["Dönem Karının Dağılımı"],
                   ["Ana Ortaklık Payları", None, None])
    two = _section("Gelir Tablosu", ["Dönem Karı", 110, 95], ["Dönem Karının Dağılımı"],
                   ["Ana Ortaklık Payları", 70, 58])
    with pytest.warns(UserWarning, match="income"):
        raw = _parse(one + two + _section("Bilanço", ["TOPLAM VARLIKLAR", 500, 440]))
    assert raw.loc[raw.section.eq("income"), ["current", "previous", "verified_current_tl"]].isna().all().all()
    assert items.extract(raw)["total_assets"] == 500


def test_complementary_values_in_two_sets_are_not_a_filing():
    one = _section("Bilanço", ["TOPLAM VARLIKLAR", 500, None])
    two = _section("Bilanço", ["TOPLAM VARLIKLAR", None, 440])
    with pytest.warns(UserWarning, match="balance"):
        raw = _parse(one + two)
    assert raw[["current", "previous"]].isna().all().all()


def test_same_values_in_two_sets_collapse_once_and_preserve_real_zero():
    rows = _section("Bilanço", ["TOPLAM VARLIKLAR", 500, 440], ["Ödenmiş Sermaye", 0, 12])
    second = _section("Bilanço", ["Ödenmiş Sermaye", 0, 12], ["TOPLAM VARLIKLAR", 500, 440])
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        raw = _parse(rows + _section("Gelir Tablosu", ["Hasılat", 80, 69]) + second)
    assert raw.loc[raw.section == "balance", ["current", "previous"]].values.tolist() == [[500, 440], [0, 12]]
    assert items.extract(raw)["ytd_revenue"] == 80


@pytest.mark.parametrize("other_amounts", [(500, 440), (1, 1)])
def test_overlapping_amounts_without_unit_proof_cannot_certify_a_second_set(other_amounts):
    one = _section("Bilanço", ["TOPLAM VARLIKLAR", 500, 440], ["Ödenmiş Sermaye", 5, 4])
    foreign = _section("Bilanço", ["TOPLAM VARLIKLAR", *other_amounts], unit=["Raporlama Birimi", "USD", "USD"])
    with pytest.warns(UserWarning, match="balance"):
        raw = _parse(one + foreign)
    assert raw[["current", "previous"]].isna().all().all()


def test_double_set_duplicate_not_used_to_shift_one_allocation_to_another():
    pnl = ["Dönem Karının Dağılımı"]
    oci = ["Toplam Kapsamlı Gelirin Dağılımı"]
    one = _section("Gelir Tablosu", pnl, ["Ana Ortaklık Payları", 41, 31], oci, ["Ana Ortaklık Payları", 91, 81])
    two = _section("Gelir Tablosu", oci, ["Ana Ortaklık Payları", 41, 31], pnl, ["Ana Ortaklık Payları", 91, 81])
    with pytest.warns(UserWarning, match="income"):
        raw = _parse(one + two)
    assert raw[["current", "previous"]].isna().all().all()



@pytest.mark.parametrize("currency_order", [("TL", "USD"), ("USD", "TL")])
def test_same_zero_without_unit_proof_is_not_a_different_confirmed_value(currency_order):
    a, b = (_section("Gelir Tablosu", ["Esas Faaliyet Karı", 0, 7], unit=["Raporlama Birimi", curr, "TL"]) for curr in currency_order)
    with pytest.warns(UserWarning, match="unverified unit"):
        frame = _parse(a + b)
    assert len(frame) == 1 and frame.current.isna().all() and frame.verified_current_tl.isna().all()
    assert frame.previous.tolist() == [7] and frame.previous_tl_status.eq("ok").all()


@pytest.mark.parametrize("token", ["#N/A", "#VALUE!", "#DIV/0!"])
def test_excel_error_is_not_a_blank_total(token):
    rows = _section("Gelir Tablosu", ["Esas Faaliyet Kârı", token, 7], ["Esas Faaliyet Karı (Zararı)", 21, 7])
    frame = _parse(rows)
    bad = frame.loc[frame.label.eq("Esas Faaliyet Kârı")].iloc[0]
    assert bad.current_tl_status == "unparseable" and bad.previous_tl_status == "ok"
    with pytest.warns(UserWarning):
        assert pd.isna(items.extract(frame)["ytd_operating_profit"])


@pytest.mark.parametrize("ahead", [2, 17])
def test_moved_explicit_multi_code_identity_never_falls_back_to_filename(ahead):
    frame = [[None]] * ahead + [[DEFAULT_TITLE.replace(" / FICT ", " / FICTA, FICTB ")],
                                *_section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90])]
    with pytest.raises(ValueError, match="multiple_codes"):
        _parse(frame, title="BOŞ İLK SAYFA")

@pytest.mark.parametrize("word", ["Taahhüt", "Otomotiv", "ÇİMENTO"])
def test_issuer_component_does_not_become_an_ascii_share_code(word):
    title = DEFAULT_TITLE.replace("KURGU / FICT", f"Deneme / {word} / FICT")
    frame = _parse(_section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90]), title=title)
    assert frame.code.tolist() == ["FICT"] and frame.current.tolist() == [100]


@pytest.mark.parametrize("codes", ["FICTA, FICTB", "FICTA / FICTB"])
def test_repeated_title_does_not_hide_explicit_multiple_codes(codes):
    first = _section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90])
    later = DEFAULT_TITLE.replace("KURGU / FICT", f"İkinci / {codes}")
    with pytest.raises(ValueError, match="multiple_codes"):
        _parse(first + [[later]] + _section("Gelir Tablosu", ["Hasılat", 51, 45]))


def test_later_plain_comment_with_slashes_is_not_a_filing_title():
    frame = _parse(_section("Bilanço", ["TOPLAM VARLIKLAR", 100, 90], ["AÇIKLAMA / ALFA / BETA"]))
    assert frame.code.unique().tolist() == ["FICT"]
    assert frame.loc[frame.label.eq("TOPLAM VARLIKLAR"), "current"].tolist() == [100]

