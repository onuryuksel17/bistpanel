"""Synthetic KAP HTML: physical unit evidence for the four existing amount columns."""
import zipfile
from html import escape

import pandas as pd
import pytest

from bistpanel.cli import main
from bistpanel.kap import html

AMOUNTS = ["current", "previous", "current_3m", "previous_3m"]
BAL = ("", "Finansal Durum Tablosu")
INC = ("", "Kar veya Zarar Tablosu")
CF = ("", "Nakit Akış Tablosu")
A = ("", "TOPLAM VARLIKLAR", "", "2", "3", "0", "(4)")
B = ("", "Hasılat", "X", "7", "8", "0", "(9)")
C = ("", "Amortisman", "", "11", "0", "(13)", "14")
HEADER = ("", "Kalem", "Dipnot", "Cari Dönem", "Önceki Dönem")
STRUCT = ("", "Grouping label, not an amount", "", "-", "-", "", "")
FILENAME = "SYNTH_101_2020_2.xls"


def unit(*cells):
    return ("Sunum Para Birimi", *cells)


def row(cells):
    return "<tr>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>"


def table(*rows):
    return "<table>" + "".join(row(c) for c in rows if c is not None) + "</table>"


def document(*parts):
    return ("<html><body>" + "".join(parts) + "</body></html>").encode()


def parse(*tables):
    return html.parse_bytes(document(*tables), FILENAME)


def check(frame, record, scale, raw):
    result = frame.loc[frame.label.eq(record[1])].squeeze(axis=0)
    if scale is None:
        assert result[AMOUNTS + ["unit"]].isna().all()
    else:
        assert result.unit == scale
        assert result[AMOUNTS].tolist() == [v * scale for v in raw]


@pytest.mark.parametrize(("first", "second", "a", "b"), [
    ("1.000 TL", "1.000.000 TL", 1_000, 1_000_000),
    ("Bin TRY", None, 1_000, None),
    ("1.000 TL", "USD", 1_000, None),
    ("Bin USD", "TL", None, 1),
    (None, "Milyon Türk Lirası", None, 1_000_000),
])
def test_each_physical_table_has_its_own_amounts_and_unit(first, second, a, b):
    sections = (table(BAL, unit(first) if first else None, A), table(INC, unit(second) if second else None, B))
    for frame in (parse(*sections), parse(*reversed(sections))):
        check(frame, A, a, [2, 3, 0, -4])
        check(frame, B, b, [7, 8, 0, -9])


@pytest.mark.parametrize(("declaration", "expected"), [
    (unit("TL"), 1), (unit("TRY"), 1), (unit("(Bin Türk Lirası)"), 1_000),
    (unit("1.000.000 TL"), 1_000_000), (unit("MİLYON TRY"), 1_000_000),
    (None, None), (unit(), None), (unit(""), None), (unit("TL/USD"), None),
    (unit("Milyar TL"), None), (unit("1.000 TL + USD"), None),
    (unit("1.000.000.000 TL"), None), (unit("COUNTRY"), None),
    (unit("1.000 TL", "USD"), None), (unit("TL", "1.000 TL"), None),
])
def test_complete_explicit_declaration_not_substring_or_first_cell(declaration, expected):
    check(parse(table(INC, declaration, B)), B, expected, [7, 8, 0, -9])


def test_leading_table_declaration_preserves_sections_and_cannot_escape_or_be_rewritten():
    proven = table(unit("1.000 TL"), ("Finansal Tablo Niteliği", "Konsolide"), BAL, HEADER, A, INC, B)
    for frame in (parse(proven), parse(proven, table(CF, unit("USD"), C))):
        assert frame.columns.tolist() == html.COLUMNS
        check(frame, A, 1_000, [2, 3, 0, -4])
        check(frame, B, 1_000, [7, 8, 0, -9])
    check(parse(proven, table(CF, C)), C, None, [11, 0, -13, 14])


def test_section_local_post_title_unit_does_not_apply_to_new_instance():
    b2 = ("", "Second balance", "", *B[3:])
    f = parse(table(BAL, unit("Bin TL"), A, BAL, b2, CF, unit("Milyon TL"), C))
    check(f, A, 1_000, [2, 3, 0, -4])
    check(f, b2, None, [7, 8, 0, -9])
    check(f, C, 1_000_000, [11, 0, -13, 14])


def test_dashed_structural_row_does_not_consume_pre_title_unit():
    f = parse(table(BAL, unit("TL"), A, unit("Bin TL"), STRUCT, INC, HEADER, B))
    assert f.label.tolist() == [A[1], B[1]]
    check(f, A, 1, [2, 3, 0, -4])
    check(f, B, 1_000, [7, 8, 0, -9])


def test_ambiguous_mid_section_is_blank_but_other_scopes_remain_proven():
    b2 = ("", "Second income", "", *B[3:])
    f = parse(table(BAL, unit("Bin TL"), A, INC, unit("TL"), B, unit("Milyon TL"), b2,
                    CF, unit("Bin TL"), C))
    check(f, A, 1_000, [2, 3, 0, -4])
    check(f, B, None, [7, 8, 0, -9])
    check(f, b2, None, [7, 8, 0, -9])
    check(f, C, 1_000, [11, 0, -13, 14])


def test_late_or_conflicting_header_never_supplies_prior_amounts():
    f = parse(table(BAL, A, unit("Bin TL")), table(INC, unit("TL"), unit("Milyon TL"), B),
              table(CF, unit("Bin TL"), C))
    check(f, A, None, [2, 3, 0, -4])
    check(f, B, None, [7, 8, 0, -9])
    check(f, C, 1_000, [11, 0, -13, 14])


def test_headingless_continuation_neither_borrows_nor_lends_its_trailing_unit():
    f = parse(table(BAL, unit("TL"), A), table(B, unit("Bin TL")), table(CF, C))
    check(f, A, 1, [2, 3, 0, -4])
    check(f, B, None, [7, 8, 0, -9])
    check(f, C, None, [11, 0, -13, 14])


def test_adjacent_unit_only_preamble_can_prove_only_the_first_titled_section():
    f = parse(table(unit("1.000 TL")), table(BAL, A, INC, B))
    check(f, A, 1_000, [2, 3, 0, -4])
    check(f, B, None, [7, 8, 0, -9])


@pytest.mark.parametrize("parts", [
    (table(unit("TL")), "<p>Intervening block</p>", table(INC, B)),
    (table(unit("TL")), "unrelated text", table(INC, B)),
    (table(unit("TL")), table(), table(INC, B)),
    (table(("Unrelated", "metadata"), unit("TL")), table(INC, B)),
    ("<div>" + table(unit("TL")) + "</div>", table(INC, B)),
    (table(unit("Bin TL")), table(INC, unit("TL"), B)),
    (table(unit("Bin TL"), A, INC, B),),
    (table(unit("Bin TL")), table(A, INC, B)),
])
def test_mixed_distant_or_conflicting_preamble_is_not_evidence(parts):
    check(parse(*parts), B, None, [7, 8, 0, -9])


def test_nested_table_cannot_supply_the_parent_unit_or_vice_versa():
    # An enclosing cell's text_content() includes nested-table text. That text is not a declaration of the parent table.
    inner = table(INC, unit("Bin TL"), B)
    f = parse("<table>" + row(BAL) + row(unit("TL")) + row(A)
              + "<tr><td colspan='7'>" + inner + "</td></tr>" + row(CF) + row(C) + "</table>")
    check(f, A, 1, [2, 3, 0, -4])
    check(f, B, 1_000, [7, 8, 0, -9])
    check(f, C, None, [11, 0, -13, 14])
    nested_value = "<tr><td>Sunum Para Birimi</td><td><table><tr><td>TL</td></tr></table></td></tr>"
    check(parse("<table>" + row(INC) + nested_value + row(B) + "</table>"), B, None, [7, 8, 0, -9])


def test_zip_to_items_retains_proven_assets_and_never_publishes_unsupported_revenue(tmp_path):
    with zipfile.ZipFile(tmp_path / "synthetic.zip", "w") as archive:
        archive.writestr(FILENAME, document(table(BAL, unit("1.000 TL"), A), table(INC, unit("Bin USD"), B)))
    lines = tmp_path / "lines.parquet"
    items = tmp_path / "items.parquet"
    assert main(["kap-parse", str(tmp_path), "--kind", "html", "-o", str(lines)]) == 0
    assert main(["kap-items", str(lines), "--kind", "html", "-o", str(items)]) == 0
    f = pd.read_parquet(lines)
    check(f, A, 1_000, [2, 3, 0, -4])
    check(f, B, None, [7, 8, 0, -9])
    filing = pd.read_parquet(items).iloc[0]
    assert filing.total_assets == 2_000 and pd.isna(filing.ytd_revenue)


def test_conflicting_explicit_filing_scopes_cannot_form_one_standardized_filing(tmp_path):
    conflicting = document(table(("Finansal Tablo Niteliği", "Solo"), BAL, unit("TL"), A),
                           table(("Finansal Tablo Niteliği", "Konsolide"), INC, unit("TL"), B))
    uniform = document(table(("Finansal Tablo Niteliği", "Solo"), BAL, unit("TL"), A))
    with zipfile.ZipFile(tmp_path / "scopes.zip", "w") as archive:
        archive.writestr(FILENAME, conflicting)
        archive.writestr("SYNTH_102_2020_2.xls", uniform)
    path, out = tmp_path / "lines.parquet", tmp_path / "items.parquet"
    with pytest.warns(UserWarning, match="conflicting statement types"):
        assert main(["kap-parse", str(tmp_path), "--kind", "html", "-o", str(path)]) == 0
    lines = pd.read_parquet(path)
    assert lines.loc[lines.notification_id.eq(101), ["statement_type", *AMOUNTS, "unit"]].isna().all().all()
    assert main(["kap-items", str(path), "--kind", "html", "-o", str(out)]) == 0
    result = pd.read_parquet(out).set_index("notification_id")
    assert result.loc[101, ["statement_type", "total_assets", "ytd_revenue"]].isna().all()
    assert result.loc[102, ["statement_type", "total_assets"]].tolist() == ["Solo", 2]


def _period_header(col):
    return ("", "Kalem", "Dipnot", "Cari Dönem", "Önceki Dönem", col, "Önceki Dönem")


EXACT = _period_header("Cari Dönem 01.04.2024 - 30.06.2024")
WINDOW = ["current_3m_start", "current_3m_end"]


def test_direct_quarter_column_dates_come_from_its_local_header_not_filename():
    lines = parse(table(INC, unit("TL"), EXACT, B), table(CF, unit("TL"), C))
    by = lines.set_index("label")
    # Synthetic filename is 2020, but the header really says Apr-Jun 2024. Consumers must check the match.
    assert by.loc[B[1], WINDOW].tolist() == ["2024-04-01", "2024-06-30"]
    assert by.loc[C[1], WINDOW].isna().all()


@pytest.mark.parametrize("rows", [
    (INC, unit("TL"), B),
    (INC, unit("TL"), _period_header("Önceki Dönem 01.04.2024 - 30.06.2024"), B),
    (INC, unit("TL"), _period_header("Cari Dönem 01.01.2024 - 30.06.2024"), B),
    (INC, unit("TL"), _period_header("Cari Dönem 31.02.2024 - 30.06.2024"), B),
    (INC, unit("TL"), _period_header("Cari Dönem 01.04.2024 - 30.06.2024 veya 2023"), B),
    (INC, unit("TL"), _period_header("Cari Dönem 01.01.2024 - 31.03.2024"), EXACT, B),
    (INC, unit("TL"), B, EXACT),
    (INC, unit("TL"), B, EXACT, C),
    (INC, unit("USD"), EXACT, B),
    (EXACT, INC, unit("TL"), B),
])
def test_unproved_direct_quarter_columns_do_not_get_invented_dates(rows):
    assert parse(table(*rows))[WINDOW].isna().all().all()


def test_dates_do_not_certify_positions_in_merged_html_cells():
    merged = row(EXACT).replace("<td>Dipnot", "<td colspan='2'>Dipnot")
    f = parse("<table>" + row(INC) + row(unit("TL")) + merged + row(B) + "</table>")
    assert f[WINDOW].isna().all().all()
    merged_amounts = row(B).replace("<td>X", "<td rowspan='2'>X")
    f = parse("<table>" + row(INC) + row(unit("TL")) + row(EXACT) + merged_amounts + "</table>")
    assert f[WINDOW].isna().all().all()


@pytest.mark.parametrize(("header", "amounts"), [
    (EXACT, (*B, "999")),  # header cannot establish the positions in an extra-width data row
    (EXACT, B[:-1]),        # missing a physical cell, not just an empty value
    (("", *EXACT[1:3], "Cari Dönem 01.01.2023 - 30.06.2023", *EXACT[4:]), B),
    ((*EXACT[:-1], "Cari Dönem 01.04.2021 - 30.06.2021"), B),
])
def test_mismatching_header_geometry_or_current_period_role_is_not_date_evidence(header, amounts):
    assert parse(table(INC, unit("TL"), header, amounts))[WINDOW].isna().all().all()


def test_physically_blank_label_header_can_still_identify_the_exact_amount_column():
    header = ("", "", *EXACT[2:])
    f = parse(table(INC, unit("TL"), header, B))
    assert f.loc[0, WINDOW].tolist() == ["2024-04-01", "2024-06-30"]
