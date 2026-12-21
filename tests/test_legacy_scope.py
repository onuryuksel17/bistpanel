"""A legacy extract has one statement_type, so contradictory explicit scopes cannot travel together."""
import pandas as pd
import pytest

from bistpanel.kap import items, legacy

from .conftest import xlsx_bytes


def _filing(scope_rows, *, bracket="SENTETİK"):
    rows = [[f"ÖRNEK / SYNTH , 2009/3 Aylık [{bracket}] 30.04.2009 18:01:02"]]
    for name, scopes, value, label in zip(
        ["Bilanço", "Gelir Tablosu"], scope_rows, [(100, 90), (7, 5)], ["TOPLAM VARLIKLAR", "Satış Gelirleri"], strict=True,
    ):
        rows += [[name], [None, "Cari Dönem", "Önceki Dönem"]]
        if scopes is not None:
            rows += [["Finansal Tablo Türü", *scopes]]
        rows += [["Raporlama Birimi", "TL", "TL"], [label, *value]]
    return xlsx_bytes(rows)


@pytest.mark.parametrize("scope_rows", [
    [("Konsolide", "Konsolide"), ("Solo", "Solo")],  # cross-section conflict
    [("Solo", "Solo"), ("Konsolide", "Konsolide")],  # no first/last preference
    [("Scope A", "Scope A"), ("Scope B", "Scope B")],  # contradictory nonempty labels cannot be reconciled
])
def test_conflicting_legacy_scope_is_not_extracted_as_one_filing(scope_rows):
    with pytest.raises(ValueError, match="conflicting legacy statement scopes"):
        legacy.parse_bytes(_filing(scope_rows), "MT_SYNTH.xls")


@pytest.mark.parametrize(("scope_rows", "bracket", "expected"), [
    ([("Konsolide", "KONSOLİDE "), (" konsolide ", "Konsolide")], "Konsolide", "consolidated"),
    ([("Solo", "Konsolide Olmayan"), ("SOLO", "")], "Solo", "solo"),
    ([("Konsolide", ""), None], "SENTETİK", "consolidated"),
    ([None, None], "SENTETİK", None),
    ([None, None], "Konsolide", "consolidated"),  # a recognized bracket is explicit scope evidence
])
def test_consistent_or_absent_legacy_scope_preserves_declared_amounts(scope_rows, bracket, expected):
    raw = legacy.parse_bytes(_filing(scope_rows, bracket=bracket), "MT_SYNTH.xls")
    current = items.from_legacy(raw, include_2008=False).iloc[0]
    assert current.total_assets == 100 and current.ytd_revenue == 7
    assert pd.isna(current.statement_type) if expected is None else current.statement_type == expected
    assert current.published == "30.04.2009 18:01:02"


def test_recognized_header_and_explicit_scope_row_must_not_contradict():
    with pytest.raises(ValueError, match="conflicting legacy statement scopes"):
        legacy.parse_bytes(_filing([("Konsolide", "Konsolide"), None], bracket="Solo"), "MT_SYNTH.xls")

@pytest.mark.parametrize("scopes", [
    [("Konsolide", "Solo"), None],
    [("Konsolide", ""), ("", "Konsolide Olmayan")],
    [("Konsolide", "Konsolide"), ("KONSOLİDE", "Solo")],
    [("Konsolide", "Solo"), ("KONSOLİDE", "Konsolide")],
])
def test_one_current_scope_kept_without_mislabeling_previous_filing(scopes):
    with pytest.warns(UserWarning, match="previous.*scope"):
        raw = legacy.parse_bytes(_filing(scopes), "MT_SYNTH.xls")
    assert raw.current.tolist() == [100, 7]
    assert raw.statement_type.unique().tolist() == ["consolidated"]
    assert raw.previous.isna().all() and raw.verified_previous_tl.isna().all()
    assert raw.previous_tl_status.eq("unverified_scope").all()
    assert raw.current_tl_status.eq("ok").all()
    standard = items.from_legacy(raw, include_2008=True)
    current = standard.loc[standard.year.eq(2009)].iloc[0]
    previous = standard.loc[standard.year.eq(2008)]
    assert current.total_assets == 100 and current.ytd_revenue == 7
    assert previous[["total_assets", "ytd_revenue"]].isna().all().all()


def test_known_matching_scope_in_both_columns_preserves_comparatives():
    raw = legacy.parse_bytes(_filing([("Solo", "Konsolide Olmayan"), ("SOLO", "Standalone")]), "MT_SYNTH.xls")
    assert raw.previous.tolist() == [90, 5] and raw.previous_tl_status.eq("ok").all()

@pytest.mark.parametrize("decomposed", ["header", "current", "previous"])
def test_canonically_identical_turkish_scope_never_creates_a_second_scope(decomposed):
    # U+0130 and I + U+0307 are the same Unicode text, not different filing perimeters.
    nfd = "KONSOLI\u0307DE"
    cur = nfd if decomposed == "current" else "Konsolide"
    prev = nfd if decomposed == "previous" else "Konsolide"
    bracket = nfd if decomposed == "header" else "Konsolide"
    raw = legacy.parse_bytes(_filing([(cur, prev), ("KONSOLİDE", "KONSOLİDE")], bracket=bracket), "MT_SYNTH.xls")
    assert raw.current.tolist() == [100, 7] and raw.previous.tolist() == [90, 5]
    # Even a decomposed header remains evidence against a genuinely conflicting solo perimeter.
    with pytest.raises(ValueError, match="conflicting legacy statement scopes"):
        legacy.parse_bytes(_filing([("Solo", "Solo"), None], bracket=nfd), "MT_SYNTH.xls")

def _shifted_scope_fixture(scope_line):
    return xlsx_bytes([
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:01:02"],
        ["Bilanço"], [None, "Dipnot", "Cari Dönem", "Önceki Dönem"],
        ["Finansal Tablo Türü", None, "Konsolide", "Konsolide"], ["Raporlama Birimi", None, "TL", "TL"],
        ["TOPLAM VARLIKLAR", None, 163, 128],
        ["Gelir Tablosu"], [None, "Dipnot", "Cari Dönem", "Önceki Dönem"], scope_line,
        ["Raporlama Birimi", None, "BinTL", "BinTL"], ["Satış Gelirleri", None, 7, 5],
    ])


@pytest.mark.parametrize("line", [
    [None, "FİNANSAL TABLO TÜRÜ", "Solo", "Konsolide"],  # mixed current scopes
    [None, "FİNANSAL TABLO TÜRÜ", None, "Konsolide", "Solo"],  # unbound third scope cell
    ["Finansal Tablo Türü", "Konsolide", "Solo", None],  # displaced declarations cannot rebind columns
    [None, None, "FİNANSAL TABLO TÜRÜ", "Solo"],  # label occupies the current value column
])
def test_shifted_scope_or_unbound_declaration_never_creates_a_mixed_current_filing(line):
    with pytest.raises(ValueError, match="scope"):
        legacy.parse_bytes(_shifted_scope_fixture(line), "MT_SYNTH.xls")


def test_shifted_scope_label_with_stable_current_suppresses_all_incompatible_comparatives():
    with pytest.warns(UserWarning, match="previous.*scope"):
        raw = legacy.parse_bytes(_shifted_scope_fixture([None, "FİNANSAL TABLO TÜRÜ", "Konsolide", "Solo"]), "MT_SYNTH.xls")
    assert raw.current.tolist() == [163, 7_000] and raw.previous.isna().all()
    assert raw.verified_previous_tl.isna().all() and raw.previous_tl_status.eq("unverified_scope").all()
    out = items.from_legacy(raw)
    assert out.loc[out.year.eq(2008), ["total_assets", "ytd_revenue"]].isna().all().all()


def test_shifted_scope_label_with_matching_scopes_preserves_valid_comparatives():
    raw = legacy.parse_bytes(_shifted_scope_fixture([None, "FİNANSAL TABLO TÜRÜ", "KONSOLİDE", "KONSOLİDE"]), "MT_SYNTH.xls")
    assert raw.current.tolist() == [163, 7_000] and raw.previous.tolist() == [128, 5_000]


@pytest.mark.parametrize("mode", ["trailing-colon", "immediately-before-header"])
@pytest.mark.parametrize("current,previous", [("Solo", "Konsolide"), ("Konsolide", "Solo"), ("Konsolide", "Konsolide")])
def test_exact_scope_label_variants_keep_physical_ownership(mode, current, previous):
    h = [None, "Dipnot", "Cari Dönem", "Önceki Dönem"]
    st = ["Finansal Tablo Türü" + (":" if mode == "trailing-colon" else ""), None, current, previous]
    pair = [st, h] if mode == "immediately-before-header" else [h, st]
    rows = [
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:01:02"], ["Bilanço"], h,
        ["Finansal Tablo Türü", None, "Konsolide", "Konsolide"], ["Raporlama Birimi", None, "TL", "TL"],
        ["TOPLAM VARLIKLAR", None, 163, 128], ["Gelir Tablosu"], *pair,
        ["Raporlama Birimi", None, "BinTL", "BinTL"], ["Satış Gelirleri", None, 7, 5],
    ]
    if current == "Solo":
        with pytest.raises(ValueError, match="scope"):
            legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    elif previous == "Solo":
        with pytest.warns(UserWarning, match="previous.*scope"):
            raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
        assert raw.current.tolist() == [163, 7_000] and raw.previous.isna().all()
        assert raw.previous_tl_status.eq("unverified_scope").all()
    else:
        raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
        assert raw.current.tolist() == [163, 7_000] and raw.previous.tolist() == [128, 5_000]


@pytest.mark.parametrize("label,cur,prev", [("Diğer Açıklama", "Solo", "Solo"), ("Satış Gelirleri", 11, 9)])
def test_scope_text_in_the_note_column_of_an_ordinary_row_is_not_a_declaration(label, cur, prev):
    rows = [
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:01:02"],
        ["Bilanço"], [None, "Dipnot", "Cari Dönem", "Önceki Dönem"],
        ["Finansal Tablo Türü", None, "Konsolide", "Konsolide"], ["Raporlama Birimi", None, "TL", "TL"],
        ["TOPLAM VARLIKLAR", None, 163, 128], ["Gelir Tablosu"], [None, "Dipnot", "Cari Dönem", "Önceki Dönem"],
        [None, "Finansal Tablo Türü", "Konsolide", "Konsolide"], ["Raporlama Birimi", None, "TL", "TL"],
        [label, "Finansal Tablo Türü", cur, prev],
    ]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    assert raw.statement_type.eq("consolidated").all() and raw.loc[raw.label.eq("TOPLAM VARLIKLAR"), "current"].item() == 163
    if label == "Satış Gelirleri":
        assert raw.loc[raw.label.eq(label), ["current", "previous"]].iloc[0].tolist() == [11, 9]


def _extended_scope_filing(header, scope, label="Satış Gelirleri"):
    width = len(header)
    values = [None] * width
    values[0] = label
    values[2] = 120
    previous = next((i for i, value in enumerate(header) if str(value).startswith("Önceki Dönem")), None)
    if previous is not None:
        values[previous] = 110
    unit = [None] * width
    unit[0] = "Raporlama Birimi"
    for i in range(2, width):
        unit[i] = "TL"
    return xlsx_bytes([
        ["ÖRNEK / SYNTH , 2097/9 Aylık [Konsolide] 30.10.2097 18:01:02"],
        ["Gelir Tablosu"], header, scope, unit, values,
    ])


def test_four_period_income_scope_accepts_repeated_consistent_declarations():
    header = [None, "Dipnot Referansları", "Cari Dönem", "Önceki Dönem", "Cari Dönem 3 Aylık", "Önceki Dönem 3 Aylık"]
    scope = ["Finansal Tablo Türü", None, "Konsolide", "Konsolide", "Konsolide", "Konsolide"]
    raw = legacy.parse_bytes(_extended_scope_filing(header, scope), "MT_SYNTH.xls")
    row = raw.loc[raw.label.eq("Satış Gelirleri")].iloc[0]
    assert row.current == row.verified_current_tl == 120
    assert row.previous == row.verified_previous_tl == 110
    assert row.statement_type == "consolidated"


def test_four_period_income_scope_still_rejects_a_current_contradiction():
    header = [None, "Dipnot Referansları", "Cari Dönem", "Önceki Dönem", "Cari Dönem 3 Aylık", "Önceki Dönem 3 Aylık"]
    scope = ["Finansal Tablo Türü", None, "Konsolide", "Konsolide", "Solo", "Konsolide"]
    with pytest.raises(ValueError, match="conflicting legacy statement scopes in the current period"):
        legacy.parse_bytes(_extended_scope_filing(header, scope), "MT_SYNTH.xls")


def test_bank_total_tp_yp_layout_binds_scope_to_total_columns():
    header = [None, "Dipnot Referansları", "Cari Dönem Toplam", "Cari Dönem TP", "Cari Dönem YP",
              "Önceki Dönem Toplam", "Önceki Dönem  TP", "Önceki Dönem YP"]
    scope = ["Finansal Tablo Türü", None, "Konsolide", None, None, "Konsolide", None, None]
    raw = legacy.parse_bytes(_extended_scope_filing(header, scope, "TOPLAM VARLIKLAR"), "MT_SYNTH.xls")
    row = raw.loc[raw.label.eq("TOPLAM VARLIKLAR")].iloc[0]
    assert row.current == row.verified_current_tl == 120
    assert row.previous == row.verified_previous_tl == 110
    assert row.statement_type == "consolidated"


def test_bank_layout_rejects_scope_contradiction_in_an_auxiliary_current_column():
    header = [None, "Dipnot Referansları", "Cari Dönem Toplam", "Cari Dönem TP", "Cari Dönem YP",
              "Önceki Dönem Toplam", "Önceki Dönem TP", "Önceki Dönem YP"]
    scope = ["Finansal Tablo Türü", None, "Konsolide", "Solo", None, "Konsolide", None, None]
    with pytest.raises(ValueError, match="conflicting legacy statement scopes in the current period"):
        legacy.parse_bytes(_extended_scope_filing(header, scope), "MT_SYNTH.xls")


@pytest.mark.parametrize("period", ["GG.AA.YYYY", "2097", "30.09.97"])
def test_incomplete_period_spelling_requires_and_uses_matching_legacy_title(period):
    rows = [
        ["ÖRNEK / SYNTH , 2097/9 Aylık [Konsolide] 30.10.2097 18:01:02"],
        ["Gelir Tablosu"], [None, "Cari Dönem", "Önceki Dönem"],
        ["Raporlama Birimi", "TL", "TL"], ["Dönem", period, "30.09.96"],
        ["Satış Gelirleri", 120, 110],
    ]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    row = raw.loc[raw.label.eq("Satış Gelirleri")].iloc[0]
    assert row.current == row.verified_current_tl == 120
    assert row.previous == row.verified_previous_tl == 110


@pytest.mark.parametrize("period", ["2096", "30.09.96", "31.06.97"])
def test_incomplete_or_invalid_period_spelling_cannot_overrule_legacy_title(period):
    rows = [
        ["ÖRNEK / SYNTH , 2097/9 Aylık [Konsolide] 30.10.2097 18:01:02"],
        ["Gelir Tablosu"], [None, "Cari Dönem", "Önceki Dönem"],
        ["Raporlama Birimi", "TL", "TL"], ["Dönem", period, "30.09.96"],
        ["Satış Gelirleri", 120, 110],
    ]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    row = raw.loc[raw.label.eq("Satış Gelirleri")].iloc[0]
    assert pd.isna(row.current) and pd.isna(row.verified_current_tl)
    assert row.current_tl_status == "unverified_period"


def test_vertical_previous_period_label_in_label_column_is_not_a_column_layout():
    rows = [
        ["ÖRNEK / SYNTH , 2097/9 Aylık [Konsolide] 30.10.2097 18:01:02"],
        ["Bilanço"], [None, "Cari Dönem", "Önceki Dönem"],
        ["Raporlama Birimi", "TL", "TL"], ["TOPLAM VARLIKLAR", 120, 110],
        ["Nakit Akış Tablosu"], ["Cari Dönem"], ["Önceki Dönem"],
    ]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    row = raw.loc[raw.label.eq("TOPLAM VARLIKLAR")].iloc[0]
    assert row.current == row.verified_current_tl == 120
    assert row.previous == row.verified_previous_tl == 110
