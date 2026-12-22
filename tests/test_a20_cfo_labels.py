"""A20: offline, invented operating cash-flow totals and look-alike rows."""
import unicodedata
import warnings

import pandas as pd
import pytest

from bistpanel.kap import items

from .test_kap_operating_flows import item_rows

BASE = "İşletme Faaliyetlerinden Nakit Akışları"
ESAS = "Esas Faaliyetlerden Kaynaklanan Net Nakit"
ISLETME = "İşletme Faaliyetlerinden Kaynaklanan Nakit"


def lines(labels, amounts, *, section="cashflow", region=None):
    d = pd.DataFrame({"section": section, "row": range(len(labels)), "label": labels,
                      "current": [a for a, _ in amounts], "previous": [b for _, b in amounts]})
    for role in ("current", "previous"):
        d[f"verified_{role}_tl"] = d[role]
        d[f"{role}_tl_status"] = d[role].notna().map({True: "ok", False: "missing"})
    d = d.assign(source_file="MT_FICT.xls", code="FICT", year=2096, quarter=1, period="3 Aylık")
    if region is not None:
        d["distribution_region"] = region
    return d


def pair(d):
    return [items.extract(d, col)["ytd_cfo"] for col in ("current", "previous")]


@pytest.mark.parametrize("label", [
    ESAS, ISLETME, ESAS + " Akışları", ISLETME + " Akışları", "İşletme Faaliyetlerinden Kaynaklanan Net Nakit Akışları",
    "Esas Faaliyetlerden Net Nakit Akışları", "Esas Faaliyetlerden Sağlanan (Kullanılan) Net Nakit",
    "İşletme Faaliyetlerinden Sağlanan/(Kullanılan) Net Nakit Akışları",
    "Esas Faaliyetlerden Kaynaklanan / (Kullanılan) Nakit", "İşletme Faaliyetlerinden Kaynaklanan Net Nakit (Kullanılan)",
    "A. ESAS FAALİYETLERDEN KAYNAKLANAN NET NAKİT", "A)  " + unicodedata.normalize("NFD", "İşletme Faaliyetlerinden Net Nakit Akışları"),
    BASE,
])
def test_qualified_top_level_operating_total_preserves_signed_periods(label):
    assert pair(lines([label], [(-142., 0.)])) == [-142., 0.]


@pytest.mark.parametrize("format_", ["legacy", "html"])
@pytest.mark.parametrize("label", [ESAS, ISLETME, ESAS + " Akışları", "İşletme Faaliyetlerinden Sağlanan/(Kullanılan) Net Nakit Akışları"])
def test_parsed_bytes_feed_new_labels_through_unit_and_period_evidence(format_, label):
    output = item_rows(format_, [
        ("Kar veya Zarar Tablosu", [(label, 99, 88)]),
        ("Nakit Akış Tablosu", [(label, "(14)", 8), ("Çalışanlara Yapılan Nakit Ödemeler", 76, 50)]),
    ])
    if format_ == "legacy":
        assert output.iloc[0].ytd_cfo == -14_000
        assert pd.isna(output.iloc[1].ytd_cfo) and output.iloc[2].ytd_cfo == 8_000
    else:
        assert pd.isna(output.iloc[0].ytd_cfo)  # K43: no new HTML aliases in 0.5.0


@pytest.mark.parametrize("section", ["income", "comprehensive", "balance", "equity"])
def test_a_qualified_label_is_not_proof_outside_cashflow(section):
    assert all(pd.isna(pair(lines([ESAS], [(42., 31.)], section=section))))


@pytest.mark.parametrize("label", [
    "Net Nakit", "Net Nakit Akışları", "Kaynaklanan Net Nakit", "Esas Faaliyetlerden Diğer Gelirler",
    "Yatırım Faaliyetlerinden Kaynaklanan Net Nakit", "Finansman Faaliyetlerinden Kaynaklanan Nakit",
    "Maddi Duran Varlık Alımından Kaynaklanan Nakit Akışları", ESAS + " ile İlgili Düzeltmeler",
    "Düzeltmeler: " + ESAS, "Net Dönem Kârının İşletme Faaliyetlerinden Kaynaklanan Nakde Mutabakatı",
    ESAS + " (Vergi Öncesi)", ESAS + " hariç", "İşletme Faaliyetlerinden Kaynaklanan Nakit Çıkışları",
    "B. " + ESAS, "- " + ESAS, "1. " + ISLETME, "• " + ISLETME,
    "Esas Faaliyetlerden Kaynaklanan (Kullanılan) Net Nakit (Kullanılan)", "Esas Dışı Faaliyetlerden Kaynaklanan Net Nakit",
])
def test_partial_qualified_non_operating_or_subitem_labels_are_not_totals(label):
    assert all(pd.isna(pair(lines([label], [(99., 88.)]))))


@pytest.mark.parametrize("labels", [[ESAS, BASE], [BASE, ISLETME], [ESAS, ISLETME], [ISLETME, ESAS]])
def test_a_conflict_between_aliases_invalidates_only_the_affected_period(labels):
    d = lines(labels, [(7., -3.), (12., -3.)])
    with pytest.warns(UserWarning, match=r"ytd_cfo.*conflicting reported total.*current"):
        assert pd.isna(items.extract(d)["ytd_cfo"])
    assert items.extract(d, "previous")["ytd_cfo"] == -3.


def test_duplicate_compatible_totals_and_blank_comparative_never_create_sign_or_value():
    d = lines([ESAS, ISLETME], [(-3., None), (-3., None)])
    current, previous = pair(d)
    assert current == -3. and pd.isna(previous)


@pytest.mark.parametrize("bad", ["unparseable", "unverified_unit", "unverified_period", "conflict"])
def test_bad_evidence_on_a_new_alias_cannot_let_the_good_row_win(bad):
    d = lines([ESAS, BASE], [(None, -8.), (12., -8.)])
    d.loc[0, "current_tl_status"] = bad
    with pytest.warns(UserWarning, match="ytd_cfo"):
        assert pd.isna(items.extract(d)["ytd_cfo"])
    assert items.extract(d, "previous")["ytd_cfo"] == -8.


@pytest.mark.parametrize("format_", ["legacy", "html"])
def test_unreadable_filled_alias_is_not_a_blank_through_parser(format_):
    stmt = [("Nakit Akış Tablosu", [(ESAS, "(−8)", 6), (BASE, 12, 6)])]
    if format_ == "legacy":
        with pytest.warns(UserWarning, match="ytd_cfo"):
            assert pd.isna(item_rows(format_, stmt).iloc[0].ytd_cfo)
    else:
        # Even a malformed *unsupported* new spelling must not change the old HTML result.
        assert item_rows(format_, stmt).iloc[0].ytd_cfo == 12_000


@pytest.mark.parametrize("format_", ["legacy", "html"])
def test_recognition_does_not_authorize_foreign_currency(format_):
    stmt = [("Nakit Akış Tablosu", [(ESAS, 8, 7)])]
    if format_ == "legacy":
        with pytest.warns(UserWarning, match="ytd_cfo"):
            assert item_rows(format_, stmt, currency="Bin USD").ytd_cfo.isna().all()
    else:
        assert item_rows(format_, stmt, currency="Bin USD").ytd_cfo.isna().all()


@pytest.mark.parametrize("boundary", ["B. Yatırım Faaliyetlerinden Nakit Akışları", "C) Finansman Faaliyetleri", "Yatırım Faaliyetleri"])
def test_evidenced_other_block_cannot_feed_cfo_but_an_explicit_a_block_can(boundary):
    d = lines([boundary, ESAS], [(None, None), (88., 77.)])
    assert all(pd.isna(pair(d)))
    d = lines([boundary, ESAS, "A. İşletme Faaliyetleri", ISLETME], [(None, None), (88., 77.), (None, None), (-42., 32.)])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert pair(d) == [-42., 32.]


def _parsed_html(body):
    from html import escape

    from bistpanel.kap import html

    rows = [["Sunum Para Birimi", "Bin TL"], ["", "Nakit Akış Tablosu"]]
    rows += [["", label, "", a, b] for label, a, b in body]
    raw = "<table>" + "".join("<tr>" + "".join(f"<td>{escape(str(v)) if v is not None else ''}</td>" for v in r)
                               + "</tr>" for r in rows) + "</table>"
    return html.parse_bytes(raw.encode(), "FICT_9191_2096_1.xls")


@pytest.mark.parametrize("other", ["Yatırım Faaliyetlerinden Nakit Akışları", "Finansman Faaliyetlerinden Kaynaklanan Net Nakit"])
def test_unlettered_blank_foreign_total_is_a_boundary_but_filled_detail_is_not(other):
    empty = lines([other, ESAS], [(None, None), (88., 77.)])
    assert all(pd.isna(pair(empty)))
    filled = lines([other, ESAS], [(11., 10.), (42., 32.)])
    assert pair(filled) == [42., 32.]


@pytest.mark.parametrize("count", [0, 1, 2])
def test_two_invisible_html_category_headings_produce_the_same_long_and_both_withhold(count):
    visible = [(f"Kurgu sıradan kalem {idx}", 1, 1) for idx in range(count)]
    def parsed(title):
        return _parsed_html([("Kurgu açılış bakiyesi", 1, 1), (title, None, None), *visible, (ESAS, 88, 77)])
    affirmative = parsed("A. İşletme Faaliyetleri")
    negative = parsed("B. Yatırım Faaliyetlerinden Nakit Akışları")
    pd.testing.assert_frame_equal(affirmative, negative)
    for d in (affirmative, negative):
        assert all(pd.isna(pair(d)))




@pytest.mark.parametrize("prefix", ["", "A. ", "A) "])
@pytest.mark.parametrize("projection", ["full", "remove_html_ids", "common_only"])
def test_k43_new_html_alias_remains_missing_even_if_lettered_or_source_fields_are_projected(prefix, projection):
    d = _parsed_html([("A. İşletme Faaliyetleri", None, None), (prefix + ESAS, 88, 77)])
    assert d.current.dropna().tolist() == [88_000.]  # not a missing TL/unit false positive
    if projection == "remove_html_ids":
        d = d.drop(columns=["codes", "notification_id", "distribution_region"])
    elif projection == "common_only":
        d = d[["section", "row", "label", "current", "previous", "verified_current_tl", "current_tl_status", "verified_previous_tl", "previous_tl_status"]]
    assert all(pd.isna(pair(d)))


@pytest.mark.parametrize("new_value", [11, 88, "(-8)"])
def test_new_html_alias_never_overrides_or_conflicts_with_a_historical_canonical_total(new_value):
    d = _parsed_html([(BASE, 11, -10), ("C. Finansman Faaliyetleri", None, None), ("A. " + ESAS, new_value, 77)])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert pair(d) == [11_000., -10_000.]
        assert items.from_html(d).iloc[0].ytd_cfo == 11_000.


@pytest.mark.parametrize("name", ["MT_FICT.xls", "Kurgu arşivi.zip::MT_FICT.xls", r"C:\sentetik\MT_FICT.XLS"])
def test_union_of_schemas_retains_positive_legacy_origin_and_real_block_boundaries(name):
    d = lines([ESAS], [(42., 32.)]).assign(source_file=name, codes=pd.NA, notification_id=pd.NA, distribution_region=pd.NA)
    assert pair(d) == [42., 32.]
    heading = d.assign(row=0, label="Yatırım Faaliyetlerinden Nakit Akışları", current=None, previous=None,
                       verified_current_tl=None, verified_previous_tl=None, current_tl_status="missing", previous_tl_status="missing")
    assert all(pd.isna(pair(pd.concat([heading, d.assign(row=1)], ignore_index=True))))


@pytest.mark.parametrize("change", [{"code": ""}, {"source_file": None}, {"source_file": "FICT_9191_2096_1.xls"}, {"source_file": "MT_OTHER.xls"},
                                    {"period": "6 Aylık"}, {"quarter": 4}, {"notification_id": 77}, {"codes": "FICT"}])
def test_new_label_requires_consistent_positive_legacy_identity_but_old_labels_do_not(change):
    d = lines([ESAS], [(42., 32.)]).assign(**change)
    assert all(pd.isna(pair(d)))
    assert pair(d.assign(label=BASE)) == [42., 32.]


def test_two_distinct_source_workbooks_in_one_frame_cannot_prove_origin():
    d = lines([ESAS, ISLETME], [(42., 32.), (42., 32.)]).assign(source_file=["first.zip::MT_FICT.xls", "second.zip::MT_FICT.xls"])
    assert all(pd.isna(pair(d)))


@pytest.mark.parametrize("heading", ["Yatırım Faaliyetlerinden Nakit Akışları", "Finansman Faaliyetlerinden Kaynaklanan Net Nakit",
                                    "B. Yatırım Faaliyetlerinden Nakit Akışları", "C) Finansman Faaliyetleri"])
def test_workbook_parser_preserves_foreign_and_operating_block_boundaries(heading):
    wrong = [(heading, None, None), (ESAS, 88, 77)]
    right = [("A. İşletme Faaliyetleri", None, None), (ISLETME, -42, 32)]
    bad = item_rows("legacy", [("Nakit Akış Tablosu", wrong)])
    both = item_rows("legacy", [("Nakit Akış Tablosu", wrong + right)])
    assert bad.ytd_cfo.isna().all()
    assert both.iloc[0].ytd_cfo == -42_000 and both.iloc[2].ytd_cfo == 32_000


def test_historical_legacy_matcher_is_not_reclassified_by_new_scope_guard():
    d = lines(["B. Yatırım Faaliyetleri", "A. " + ESAS, "C) Finansman Faaliyetleri", BASE],
              [(None, None), (8., 9.), (None, None), (8., 9.)])
    assert pair(d) == [8., 9.]
