"""Physical HTML-table topology for strict unit evidence. All labels/amounts are synthetic fixtures."""
from html import escape

import pandas as pd
import pytest

from bistpanel.kap import html, items

U = ("Sunum Para Birimi", "1.000 TL")
TL = ("Sunum Para Birimi", "TL")
INCOME = ("", "Kar veya Zarar Tablosu")
CASH = ("", "Nakit Akış Tablosu")
OCI = ("", "Diğer Kapsamlı Gelir Tablosu")
P = ("", "Esas Faaliyet Karı (Zararı)", "", "-2", "3")
C = ("", "İşletme Faaliyetlerinden Nakit Akışları", "", "7", "6")
DATA = ("", "Unrelated synthetic amount", "", "41", "43")
STRUCTURE = ("", "Grouping label", "", "-", "-")


def table(*rows):
    trs = ("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return "<table>" + "".join(trs) + "</table>"


def parse(*parts):
    return html.parse_bytes(("<html><body>" + "".join(parts) + "</body></html>").encode(), "SYNTH_601_2020_2.xls")


def unverified(df, label):
    row = df.loc[df.label.eq(label)].squeeze(axis=0)
    assert row.current_tl_status == row.previous_tl_status == "unverified_unit"
    assert pd.isna(row.verified_current_tl) and pd.isna(row.verified_previous_tl)


def check_missing_cfo(long):
    unverified(long, C[1])
    with pytest.warns(UserWarning, match="ytd_cfo"):
        assert pd.isna(items.from_html(long).iloc[0].ytd_cfo)


@pytest.mark.parametrize("source", [table(U, DATA), table(DATA, U)], ids=["unit-first", "unit-last"])
@pytest.mark.parametrize("earlier", ["", table(INCOME, TL, P)], ids=["before-first-title", "after-an-earlier-title"])
def test_non_preamble_table_cannot_lend_unit_to_next_title(source, earlier):
    # Only a standalone unit row may cross tables. Order in a mixed source table cannot help.
    df = parse(earlier, source, table(CASH, C))
    check_missing_cfo(df)
    if earlier:
        assert df.loc[df.label.eq(P[1]), "verified_current_tl"].item() == -2


@pytest.mark.parametrize("middle", [
    table(DATA), table(), table(OCI, DATA), table(("Unrelated", "metadata")), "<p>Different block</p>",
], ids=["numeric", "empty-table", "other-section", "metadata-table", "intervening-element"])
def test_unit_only_table_does_not_jump_over_an_intervening_block(middle):
    check_missing_cfo(parse(table(U), middle, table(CASH, C)))


@pytest.mark.parametrize("parts", [
    (table(U, DATA, CASH, C),),             # even a one-table default cannot cross intervening data
    (table(U), table(DATA, CASH, C)),       # data intervenes in the receiving table
    (table(U, ("Other", "metadata")), table(CASH, C)),  # source is not unit-only
    ("<div>" + table(U) + "</div>", "<div>" + table(CASH, C) + "</div>"),  # unrelated containers
], ids=["one-table-intervening-data", "target-intervening-data", "source-not-unit-only", "different-parents"])
def test_header_requires_a_provable_local_preamble(parts):
    check_missing_cfo(parse(*parts))


@pytest.mark.parametrize("parts", [
    (table(U, CASH, C),), (table(CASH, U, C),), (table(U), table(CASH, C)),
], ids=["before-title", "after-title", "adjacent-unit-only-table"])
def test_allowed_unit_topologies_preserve_both_periods(parts):
    df = parse(*parts)
    row = df.iloc[0]
    assert row.current_tl_status == row.previous_tl_status == "ok"
    assert [row.verified_current_tl, row.verified_previous_tl] == [7000, 6000]
    assert items.from_html(df).iloc[0].ytd_cfo == 7000


def test_document_default_requires_one_physical_table():
    one = table(U, INCOME, P, CASH, C)
    assert items.from_html(parse(one)).iloc[0][["ytd_operating_profit", "ytd_cfo"]].tolist() == [-2000, 7000]
    # In a multi-table document the same leading declaration is a section preamble, not a document default.
    multi = parse(one, table(("Other", "metadata")))
    assert multi.loc[multi.label.eq(P[1]), "verified_current_tl"].item() == -2000
    check_missing_cfo(multi)


def test_structural_row_does_not_consume_a_pending_same_table_preamble():
    df = parse(table(INCOME, TL, P, U, STRUCTURE, CASH, C))
    assert items.from_html(df).iloc[0][["ytd_operating_profit", "ytd_cfo"]].tolist() == [-2, 7000]
    assert df.verified_previous_tl.tolist() == [3, 6000]


def test_headingless_continuation_is_not_evidence_and_its_tail_cannot_escape():
    df = parse(table(INCOME, TL, P), table(DATA, U), table(CASH, C))
    assert df.loc[df.label.eq(P[1]), "verified_current_tl"].item() == -2
    unverified(df, DATA[1])   # 41 is not proved to be 41 TL, regardless of the previous section
    check_missing_cfo(df)    # 7 is not proved to be 7,000 TL by the other table's tail


def test_standalone_header_is_consumed_by_first_section_only():
    df = parse(table(U), table(INCOME, P, CASH, C))
    assert df.loc[df.label.eq(P[1]), "verified_current_tl"].item() == -2000
    check_missing_cfo(df)


def test_conflicting_adjacent_and_local_headers_fail_closed():
    check_missing_cfo(parse(table(U), table(CASH, TL, C)))
