"""All rows, issuer symbols, periods and amounts in these tests are invented."""

import unicodedata
from html import escape

import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import html, items, legacy

from .conftest import xlsx_bytes

FIELDS = ["ytd_operating_profit", "ytd_cfo"]
SPELLINGS = [
    ("ESAS FAALİYET KARI (ZARARI)", "İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI"),
    ("Faaliyet Karı/Zararı", "İşletme Faaliyetlerinden Kaynaklanan Net Nakit"),
    ("Esas Faaliyet Kârı (Zararı)", "A. İşletme Faaliyetlerinden Nakit Akışları"),
    ("Faaliyet Karı / Zararı", "İşletme Faaliyetlerinden Sağlanan Net Nakit"),
    (unicodedata.normalize("NFD", "ESAS FAALİYET KÂRI (ZARARI)"), "isletme faaliyetlerinden nakit akislari"),
]


def item_rows(format_, sections, currency=None):
    """Pass actual workbook/HTML bytes through the two supported parsers."""
    if format_ == "legacy":
        rows = [["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:00:00"]]
        for section, data in sections:
            rows += [[section], [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", currency or "Bin TL", currency or "Bin TL"]]
            rows += list(data)
        parsed = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
        return items.from_legacy(parsed)
    rows = [["Sunum Para Birimi", currency or "1.000 TL"]]
    for section, data in sections:
        rows.append(["", section])
        # In HTML the last two numbers are single-quarter, not YTD.
        rows += [["", label, "", current, previous, 19, 23] for label, current, previous in data]
    table = "".join("<tr>" + "".join(f"<td>{escape(str(v)) if v is not None else ''}</td>" for v in row) + "</tr>" for row in rows)
    return items.from_html(html.parse_bytes(f"<table>{table}</table>".encode(), "SYNTH_101_2019_1.xls"))


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("profit,cfo", SPELLINGS)
def test_exact_reported_totals_are_signed_ytd_in_tl(format_, profit, cfo):
    records = item_rows(format_, [
        ("Finansal Durum Tablosu", [("TOPLAM VARLIKLAR", 100, 90), ("UZUN VADELİ YÜKÜMLÜLÜKLER", 18, 17),
                                    (profit, 921, 919), (cfo, 920, 918)]),
        ("Kar veya Zarar Tablosu", [(cfo, 819, 817), (profit, -6, 0)]),
        ("Nakit Akış Tablosu", [(profit, 719, 717), (cfo, 0, -4), (cfo, 0, -4)]),
    ])
    assert records.iloc[0][FIELDS].tolist() == [-6000, 0]
    if format_ == "legacy":
        # Q1 previous YTD flows must not escape into the extra 2008 Q4 *stock* row.
        assert records.iloc[2][FIELDS].tolist() == [0, -4000]
        assert records.iloc[1][FIELDS].isna().all()


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_unreported_totals_not_guessed_from_subtotals(format_):
    records = item_rows(format_, [
        ("Finansal Durum Tablosu", [(SPELLINGS[0][0], 70, 71), (SPELLINGS[0][1], 80, 81)]),
        ("Kar veya Zarar Tablosu", [("FİNANSMAN GİDERİ ÖNCESİ FAALİYET KARI (ZARARI)", 20, 21),
                                   ("Esas Faaliyetlerden Diğer Gelirler", 22, 23)]),
        ("Nakit Akış Tablosu", [("Faaliyetlerden Elde Edilen Nakit Akışları", 30, 31),
                                ("Yatırım Faaliyetlerinden Nakit Akışları", 32, 33),
                                ("- İşletme Faaliyetlerinden Nakit Akışları", 34, 35)]),
    ])
    assert records[FIELDS].isna().all().all()


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_conflict_is_reported_for_only_the_ambiguous_item(format_):
    sections = [
        ("Kar veya Zarar Tablosu", [(SPELLINGS[0][0], 10, 8), (SPELLINGS[1][0], 12, 8)]),
        ("Nakit Akış Tablosu", [(SPELLINGS[0][1], 7, 6), (SPELLINGS[1][1], 7, 6)]),
    ]
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        records = item_rows(format_, sections)
    assert pd.isna(records.iloc[0].ytd_operating_profit) and records.iloc[0].ytd_cfo == 7000
    if format_ == "legacy":
        assert records.iloc[2][FIELDS].tolist() == [8000, 6000]


def test_legacy_standalone_and_combined_income_templates():
    profit, cfo = SPELLINGS[0]
    records = item_rows("legacy", [
        ("Kar veya Zarar Tablosu", [(profit, 3, 4)]),
        ("Kapsamlı Gelir Tablosu", [(profit, 11, 12)]),
        ("Nakit Akış Tablosu", [(cfo, 1, 2)]),
    ])
    assert records.iloc[0].ytd_operating_profit == 3000  # separate OCI statement cannot override P&L
    combined = item_rows("legacy", [("Kapsamlı Gelir Tablosu", [(profit, 5, 6)])])
    assert combined.iloc[0].ytd_operating_profit == 5000


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_unknown_currency_does_not_create_tl_flows(format_):
    profit, cfo = SPELLINGS[0]
    with pytest.warns(UserWarning, match="unverified unit"):
        records = item_rows(format_, [
            ("Kar veya Zarar Tablosu", [(profit, 9, 8)]),
            ("Nakit Akış Tablosu", [(cfo, 7, 6)]),
        ], currency="USD")
    assert records[FIELDS].isna().all().all()


def test_log_identifies_conflicting_html_filing_without_values():
    profit, cfo = SPELLINGS[0]
    with pytest.warns(UserWarning, match=r"ytd_cfo \(codes=SYNTH, notification_id=101\)"):
        records = item_rows("html", [
            ("Kar veya Zarar Tablosu", [(profit, 3, 4)]),
            ("Nakit Akış Tablosu", [(cfo, 7, 6), (cfo, 2, 6)]),
        ])
    assert records.iloc[0].ytd_operating_profit == 3000 and pd.isna(records.iloc[0].ytd_cfo)


def test_historical_item_schema_remains_accepted(html_statement):
    # Older persisted extracts do not contain the new fields; existing public panel output must not break.
    modern = items.from_html(html.parse_bytes(html_statement, "SYNTH_102_2019_1.xls"))
    old = modern.drop(columns=FIELDS)
    pd.testing.assert_frame_equal(panel.quarterly_panel(old), panel.quarterly_panel(modern))


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("unit,scale", [("Bin TL", 1000), ("1.000 TL", 1000), ("Milyon Türk Lirası", 1_000_000),
                                         ("1.000.000 TRY", 1_000_000), ("TL", 1), ("1 TRY", 1)])
def test_explicit_tl_sign_and_scale_only(format_, unit, scale):
    profit, cfo = SPELLINGS[0]
    rows = item_rows(format_, [("Kar veya Zarar Tablosu", [(profit, -3, 5)]), ("Nakit Akış Tablosu", [(cfo, 2, 6)])], currency=unit)
    assert rows.iloc[0][FIELDS].tolist() == [-3 * scale, 2 * scale]
    if format_ == "legacy":
        assert rows.iloc[2][FIELDS].tolist() == [5 * scale, 6 * scale]


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("unit", ["Bin USD", "Milyon EUR", "Bin TL / USD", "0 TL", "1,000 TL"])
def test_foreign_or_ambiguous_currency_is_not_tl(format_, unit):
    profit, cfo = SPELLINGS[0]
    with pytest.warns(UserWarning, match="unverified unit"):
        rows = item_rows(format_, [("Kar veya Zarar Tablosu", [(profit, 2, 5)]), ("Nakit Akış Tablosu", [(cfo, 2, 6)])], currency=unit)
    assert rows[FIELDS].isna().all().all()


def test_legacy_units_must_be_declared_per_section_and_period():
    profit, cfo = SPELLINGS[0]
    book = [
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:00:00"],
        ["Bilanço"], ["", "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "Bin TL", "Bin TL"], ["TOPLAM VARLIKLAR", 15, 14],
        ["Gelir Tablosu"], ["", "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "1.000 TL", "Bin USD"], [profit, 2, 2],
        ["Nakit Akış Tablosu"], ["", "Cari Dönem", "Önceki Dönem"], [cfo, 2, 2],
    ]
    raw = legacy.parse_bytes(xlsx_bytes(book), "MT_SYNTH.xls")
    with pytest.warns(UserWarning, match="unverified unit"):
        frame = items.from_legacy(raw)
    assert frame.iloc[0].ytd_operating_profit == 2000  # legacy 1.000 TL (not 2)
    assert pd.isna(frame.iloc[2].ytd_operating_profit) and frame.ytd_cfo.isna().all()
    # A0 fixes the former raw-2 bug: both views now agree on the A0 conversion.
    income = raw.loc[raw.label.eq(profit)].iloc[0]
    assert income.current == income.verified_current_tl == 2000 and pd.isna(income.previous)


def test_legacy_repeated_section_declaration_conflict_invalidates_even_earlier_rows():
    profit = SPELLINGS[0][0]
    rows = [
        ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:00:00"],
        ["Gelir Tablosu"], ["", "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "Bin TL"],
        [profit, 2, 2], ["Raporlama Birimi", "Bin TL", "Bin TL"], [profit, 2, 2],
    ]
    with pytest.warns(UserWarning, match="unverified unit"):
        frame = items.from_legacy(legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls"))
    assert pd.isna(frame.iloc[0].ytd_operating_profit) and frame.iloc[2].ytd_operating_profit == 2000


def test_html_no_implicit_tl_no_leak_across_statements_or_later_headers():
    profit, cfo = SPELLINGS[0]
    # Mid-section late unit header after data rows must not backfill or validate either row.
    mid = [
        ["", "Kar veya Zarar Tablosu"], ["", profit, "", "2", "3"],
        ["Sunum Para Birimi", "TL"], ["", "Hasılat", "", "5", "6"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "2", "3"],
    ]
    mid_table = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in mid)
    long_mid = html.parse_bytes(f"<table>{mid_table}</table>".encode(), "SYNTH_102_2019_1.xls")
    # A0 withholds even the four ordinary amounts for these unsupported sections.
    assert long_mid[["current", "previous", "current_3m", "previous_3m", "unit"]].isna().all().all()
    with pytest.warns(UserWarning, match="unverified unit"):
        assert items.from_html(long_mid)[FIELDS].isna().all().all()

    # A local unit declared inside one statement does not leak to a following undeclared statement.
    scoped = [
        ["", "Kar veya Zarar Tablosu"], ["Sunum Para Birimi", "TL"], ["", profit, "", "2", "3"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "4", "5"],
    ]
    scoped_table = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in scoped)
    long_scoped = html.parse_bytes(f"<table>{scoped_table}</table>".encode(), "SYNTH_102_2019_1.xls")
    with pytest.warns(UserWarning, match="ytd_cfo"):
        frame = items.from_html(long_scoped)
    assert frame.iloc[0].ytd_operating_profit == 2 and pd.isna(frame.iloc[0].ytd_cfo)


def test_html_real_kap_preamble_units_scope_to_following_statement():
    profit, cfo = SPELLINGS[0]
    # Real KAP HTML places "Sunum Para Birimi" before each statement title, including
    # skipped comprehensive-income and trailing equity-changes sections.
    rows = [
        ["Sunum Para Birimi", "TL"], ["Finansal Tablo Niteliği", "Konsolide"],
        ["", "Finansal Durum Tablosu"], ["", "TOPLAM VARLIKLAR", "", "100", "90"],
        ["Sunum Para Birimi", "1.000 TL"], ["Finansal Tablo Niteliği", "Konsolide"],
        ["", "Kar veya Zarar Tablosu"], ["", profit, "", "5", "4"],
        ["Sunum Para Birimi", "TL"], ["Finansal Tablo Niteliği", "Konsolide"],
        ["", "Diğer Kapsamlı Gelir Tablosu"], ["", "Diğer", "", "1", "1"],
        ["Sunum Para Birimi", "USD"], ["Finansal Tablo Niteliği", "Konsolide"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "7", "6"],
        ["Sunum Para Birimi", "TL"], ["Finansal Tablo Niteliği", "Konsolide"],
        ["Özkaynaklar Değişim Tablosu"],
    ]
    table = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows)
    long = html.parse_bytes(f"<table>{table}</table>".encode(), "SYNTH_103_2022_4.xls")
    with pytest.warns(UserWarning, match="ytd_cfo"):
        frame = items.from_html(long)
    # Income uses its own preceding 1.000 TL (not poisoned by USD cashflow or TL balance);
    # USD cashflow stays unverified rather than falling back to TL balance/equity headers.
    assert frame.iloc[0].ytd_operating_profit == 5000
    assert pd.isna(frame.iloc[0].ytd_cfo)


def test_html_preamble_unit_does_not_backfill_prior_undeclared_statement():
    profit, cfo = SPELLINGS[0]
    rows = [
        ["", "Kar veya Zarar Tablosu"], ["", profit, "", "2", "3"],
        ["Sunum Para Birimi", "1.000 TL"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "4", "5"],
    ]
    table = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows)
    long = html.parse_bytes(f"<table>{table}</table>".encode(), "SYNTH_104_2022_4.xls")
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        frame = items.from_html(long)
    assert pd.isna(frame.iloc[0].ytd_operating_profit) and frame.iloc[0].ytd_cfo == 4000


def test_html_conflicting_preamble_and_post_title_units_invalidate_statement():
    profit = SPELLINGS[0][0]
    rows = [
        ["Sunum Para Birimi", "TL"],
        ["", "Kar veya Zarar Tablosu"],
        ["Sunum Para Birimi", "1.000 TL"],
        ["", profit, "", "3", "4"],
    ]
    table = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows)
    long = html.parse_bytes(f"<table>{table}</table>".encode(), "SYNTH_105_2022_4.xls")
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        frame = items.from_html(long)
    assert pd.isna(frame.iloc[0].ytd_operating_profit)


def test_html_document_unit_and_section_override_are_scoped():
    profit, cfo = SPELLINGS[0]
    table = f"""<table>
        <tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>
        <tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
        <tr><td></td><td>{profit}</td><td></td><td>3</td><td>5</td></tr>
        <tr><td></td><td>Nakit Akış Tablosu</td></tr>
        <tr><td>Sunum Para Birimi</td><td>Milyon TL</td></tr>
        <tr><td></td><td>{cfo}</td><td></td><td>2</td><td>6</td></tr>
        </table>"""
    long = html.parse_bytes(table.encode(), "SYNTH_102_2019_1.xls")
    assert items.from_html(long).iloc[0][FIELDS].tolist() == [3000, 2_000_000]
    # Prior saved long tables can still be read, but do not establish units for these two new outputs.
    old = long.drop(columns=["verified_current_tl", "current_tl_status", "verified_previous_tl", "previous_tl_status"])
    with pytest.warns(UserWarning, match="reparse"):
        assert items.from_html(old)[FIELDS].isna().all().all()


def test_html_first_table_unit_does_not_leak_to_undeclared_later_table():
    profit, cfo = SPELLINGS[0]
    # B1 regression: three separate HTML tables (balance Bin TL -> income USD -> undeclared cashflow).
    doc = f"""
    <table>
      <tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>
      <tr><td></td><td>Finansal Durum Tablosu</td></tr>
      <tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>100</td><td>90</td></tr>
    </table>
    <table>
      <tr><td>Sunum Para Birimi</td><td>USD</td></tr>
      <tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
      <tr><td></td><td>{profit}</td><td></td><td>5</td><td>4</td></tr>
    </table>
    <table>
      <tr><td></td><td>Nakit Akış Tablosu</td></tr>
      <tr><td></td><td>{cfo}</td><td></td><td>7</td><td>6</td></tr>
    </table>
    """
    long = html.parse_bytes(doc.encode(), "SYNTH_106_2022_4.xls")
    cfo_row = long[long.section == "cashflow"].iloc[0]
    assert pd.isna(cfo_row.verified_current_tl) and cfo_row.current_tl_status == "unverified_unit"
    with pytest.warns(UserWarning, match="unverified unit"):
        frame = items.from_html(long)
    assert frame[FIELDS].isna().all().all()


def test_html_skipped_and_empty_sections_do_not_carry_pending_unit():
    cfo = SPELLINGS[0][1]
    # B2 direction 1: skipped comprehensive section has Bin TL, followed by undeclared cashflow.
    rows1 = [
        ["", "Diğer Kapsamlı Gelir Tablosu"], ["Sunum Para Birimi", "Bin TL"], ["", "Diğer", "", "1", "1"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "7", "6"],
    ]
    t1 = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows1)
    long1 = html.parse_bytes(f"<table>{t1}</table>".encode(), "SYNTH_107_2022_4.xls")
    assert pd.isna(long1.iloc[0].verified_current_tl) and long1.iloc[0].current_tl_status == "unverified_unit"
    with pytest.warns(UserWarning, match="ytd_cfo"):
        assert pd.isna(items.from_html(long1).iloc[0].ytd_cfo)

    # B2 direction 2: skipped comprehensive section has USD, followed by cashflow declaring 1.000 TL.
    rows2 = [
        ["", "Diğer Kapsamlı Gelir Tablosu"], ["Sunum Para Birimi", "USD"], ["", "Diğer", "", "1", "1"],
        ["Sunum Para Birimi", "1.000 TL"], ["", "Nakit Akış Tablosu"], ["", cfo, "", "7", "6"],
    ]
    t2 = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows2)
    long2 = html.parse_bytes(f"<table>{t2}</table>".encode(), "SYNTH_108_2022_4.xls")
    assert long2.iloc[0].verified_current_tl == 7000 and long2.iloc[0].verified_previous_tl == 6000
    assert items.from_html(long2).iloc[0].ytd_cfo == 7000

    # B2 direction 3: section with only empty numeric rows does not leak its unit to undeclared cashflow.
    rows3 = [
        ["", "Kar veya Zarar Tablosu"], ["Sunum Para Birimi", "Bin TL"], ["", "Hasılat", "", "-", "-"],
        ["", "Nakit Akış Tablosu"], ["", cfo, "", "7", "6"],
    ]
    t3 = "".join("<tr>" + "".join(f"<td>{s}</td>" for s in cells) + "</tr>" for cells in rows3)
    long3 = html.parse_bytes(f"<table>{t3}</table>".encode(), "SYNTH_109_2022_4.xls")
    assert pd.isna(long3.iloc[0].verified_current_tl) and long3.iloc[0].current_tl_status == "unverified_unit"


def test_items_rejects_inconsistent_missing_status_with_non_null_value():
    cfo = SPELLINGS[0][1]
    long = pd.DataFrame([{
        "section": "cashflow", "row": 1, "label": cfo, "note": "",
        "current": 7.0, "previous": 6.0, "current_3m": float("nan"), "previous_3m": float("nan"),
        "codes": "SYNTH", "notification_id": 110, "year": 2022, "quarter": 4,
        "statement_type": "Konsolide", "unit": 1.0,
        "verified_current_tl": 7.0, "current_tl_status": "missing",
        "verified_previous_tl": float("nan"), "previous_tl_status": "missing",
    }])
    with pytest.warns(UserWarning, match="inconsistent unit status"):
        frame = items.from_html(long)
    assert pd.isna(frame.iloc[0].ytd_cfo)


def test_html_trailing_unit_in_prior_table_does_not_leak_to_next_table():
    cfo = SPELLINGS[0][1]
    doc = f"""
    <table>
      <tr><td>Sunum Para Birimi</td><td>TL</td></tr>
      <tr><td></td><td>Finansal Durum Tablosu</td></tr>
      <tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>100</td><td>90</td></tr>
      <tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>
    </table>
    <table>
      <tr><td></td><td>Nakit Akış Tablosu</td></tr>
      <tr><td></td><td>{cfo}</td><td></td><td>7</td><td>6</td></tr>
    </table>
    """
    long = html.parse_bytes(doc.encode(), "SYNTH_111_2022_4.xls")
    cfo_row = long[long.section == "cashflow"].iloc[0]
    assert pd.isna(cfo_row.verified_current_tl) and cfo_row.current_tl_status == "unverified_unit"
    assert pd.isna(cfo_row.verified_previous_tl) and cfo_row.previous_tl_status == "unverified_unit"


def test_html_title_only_first_table_and_empty_row_before_unit():
    cfo = SPELLINGS[0][1]
    # Table 1 ends with title only; Table 2 carries its own preamble 1.000 TL.
    doc1 = f"""
    <table>
      <tr><td></td><td>Finansal Durum Tablosu</td></tr>
    </table>
    <table>
      <tr><td>Sunum Para Birimi</td><td>1.000 TL</td></tr>
      <tr><td></td><td>Nakit Akış Tablosu</td></tr>
      <tr><td></td><td>{cfo}</td><td></td><td>7</td><td>6</td></tr>
    </table>
    """
    long1 = html.parse_bytes(doc1.encode(), "SYNTH_112_2022_4.xls")
    assert long1.iloc[0].verified_current_tl == 7000 and long1.iloc[0].verified_previous_tl == 6000

    # Single table: cashflow title -> all-empty numeric row -> 1.000 TL -> CFO 7/6.
    doc2 = f"""
    <table>
      <tr><td></td><td>Nakit Akış Tablosu</td></tr>
      <tr><td></td><td>Boş Satır</td><td></td><td>-</td><td>-</td></tr>
      <tr><td>Sunum Para Birimi</td><td>1.000 TL</td></tr>
      <tr><td></td><td>{cfo}</td><td></td><td>7</td><td>6</td></tr>
    </table>
    """
    long2 = html.parse_bytes(doc2.encode(), "SYNTH_113_2022_4.xls")
    assert long2.iloc[0].verified_current_tl == 7000 and long2.iloc[0].verified_previous_tl == 6000


def test_items_rejects_ok_status_mixed_with_nan_duplicate():
    cfo = SPELLINGS[0][1]
    base = {
        "section": "cashflow", "row": 1, "label": cfo, "note": "",
        "current": 7.0, "previous": 6.0, "current_3m": float("nan"), "previous_3m": float("nan"),
        "codes": "SYNTH", "notification_id": 114, "year": 2022, "quarter": 4,
        "statement_type": "Konsolide", "unit": 1.0,
        "verified_previous_tl": 6.0, "previous_tl_status": "ok",
    }
    long = pd.DataFrame([
        {**base, "verified_current_tl": 7.0, "current_tl_status": "ok"},
        {**base, "row": 2, "verified_current_tl": float("nan"), "current_tl_status": "ok"},
    ])
    with pytest.warns(UserWarning, match="inconsistent ok status"):
        frame = items.from_html(long)
    assert pd.isna(frame.iloc[0].ytd_cfo)


def test_one_polarity_unqualified_operating_profit_is_usable():
    # A8 oracle from test/redteam-a1@ad9a1c9. Same section, local unit, amounts and distractor.
    source = """<table>
        <tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
        <tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>
        <tr><td></td><td>Esas Faaliyet Kârı</td><td></td><td>7</td><td>6</td></tr>
        <tr><td></td><td>Finansman Gideri Öncesi Faaliyet Kârı</td><td></td><td>19</td><td>18</td></tr>
        </table>"""
    assert items.from_html(html.parse_bytes(source.encode(), "FICT_961_2022_4.xls")).iloc[0].ytd_operating_profit == 7_000


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize(("label", "reported", "expected"), [
    ("Esas Faaliyet Karı", "-4", -4_000),
    ("esas faaliyet kârı:", "(3)", -3_000),
    (unicodedata.normalize("NFD", "ESAS FAALİYET KÂRI"), 0, 0),
    ("  Esas Faaliyet Kârı [7]:  ", 6, 6_000),
    ("ESAS FAALİYET KÂRI (12)", 5, 5_000),
    ("Esas Faaliyet Kârı (Dipnot: 17)", 4, 4_000),
    ("Esas Faaliyet Kârı 8", 3, 3_000),
    ("Esas Faaliyet Kârı¹²:", 2, 2_000),
    ("Esas Faaliyet Kârı (Zararı) [7]:", -1, -1_000),
])
def test_a9_exact_modern_labels_keep_signed_total(format_, label, reported, expected):
    result = item_rows(format_, [("Kar veya Zarar Tablosu", [(label, reported, 1)])])
    assert result.iloc[0].ytd_operating_profit == expected


def test_a9_html_superscript_and_separate_note_are_not_amounts():
    doc = """<table>
        <tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
        <tr><td>Sunum Para Birimi</td><td>TL</td></tr>
        <tr><td></td><td>Esas Faaliyet Kârı<sup>9</sup></td><td>17</td><td>11</td><td>13</td></tr>
        </table>"""
    assert items.from_html(html.parse_bytes(doc.encode(), "FICT_962_2022_4.xls")).iloc[0].ytd_operating_profit == 11


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize(("value", "answer"), [("-7", -7_000), ("(8)", -8_000), (0, 0)])
def test_a9_loss_only_respects_explicit_negative_or_zero(format_, value, answer):
    result = item_rows(format_, [("Kar veya Zarar Tablosu", [("ESAS FAALİYET ZARARI [8]:", value, -1)])])
    assert result.iloc[0].ytd_operating_profit == answer


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("other", [[], [("Esas Faaliyet Karı (Zararı)", 5, -2)]])
def test_a9_positive_loss_magnitude_cannot_be_used_as_signed_profit(format_, other):
    parts = [("Kar veya Zarar Tablosu", [("Esas Faaliyet Zararı", 5, "(2)"), *other]),
             ("Nakit Akış Tablosu", [(SPELLINGS[0][1], 3, 4)])]
    with pytest.warns(UserWarning, match=r"ytd_operating_profit.*ambiguous sign.*\(current\)"):
        result = item_rows(format_, parts)
    assert pd.isna(result.iloc[0].ytd_operating_profit)
    assert result.iloc[0].ytd_cfo == 3_000
    if format_ == "legacy":
        assert result.iloc[2].ytd_operating_profit == -2_000


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("reverse", [False, True])
def test_a9_conflicting_bare_and_bipolar_totals_are_not_ranked(format_, reverse):
    totals = [("Esas Faaliyet Kârı", 7, -3), ("Esas Faaliyet Kârı (Zararı)", 9, -3)]
    with pytest.warns(UserWarning, match=r"ytd_operating_profit.*conflicting reported total.*\(current\)"):
        result = item_rows(format_, [("Kar veya Zarar Tablosu", totals[::-1] if reverse else totals)])
    assert pd.isna(result.iloc[0].ytd_operating_profit)
    if format_ == "legacy":
        assert result.iloc[2].ytd_operating_profit == -3_000


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_a9_agreeing_signed_totals_are_not_a_conflict(format_):
    records = item_rows(format_, [("Kar veya Zarar Tablosu", [
        ("Esas Faaliyet Karı", -7, -6), ("Esas Faaliyet Kârı (Zararı)", "(7)", -6), ("Esas Faaliyet Zararı", "(7)", -6),
    ])])
    assert records.iloc[0].ytd_operating_profit == -7_000


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_a9_other_accounts_qualifiers_and_subitems_never_match(format_):
    others = [
        "Esas Faaliyet Dışı", "Esas Faaliyet Dışı Kârı", "Finansman Gideri Öncesi Faaliyet Kârı",
        "Sürdürülen Faaliyetler Vergi Öncesi Kârı", "- Esas Faaliyet Kârı", "Esas Faaliyet Kârı (Ana Ortaklık Payı)",
        "Esas Faaliyet Kârı [7] devam eden işler", "Esas Faaliyet Kârı 2023", "FAALİYET KARI", "FAALİYET ZARARI",
    ]
    rows = [(label, 20 + idx, 31 + idx) for idx, label in enumerate(others)]
    # All distractors must be ignored: even one false positive would conflict with the legitimate seven.
    got = item_rows(format_, [("Kar veya Zarar Tablosu", [("Esas Faaliyet Kârı", 7, 6), *rows])])
    assert got.iloc[0].ytd_operating_profit == 7_000
    no_total = item_rows(format_, [("Kar veya Zarar Tablosu", rows)])
    assert pd.isna(no_total.iloc[0].ytd_operating_profit)


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_a9_new_label_still_requires_tl_unit_evidence(format_):
    with pytest.warns(UserWarning, match="ytd_operating_profit.*unverified unit"):
        got = item_rows(format_, [("Kar veya Zarar Tablosu", [("Esas Faaliyet Kârı", 7, 6)])], currency="USD")
    assert pd.isna(got.iloc[0].ytd_operating_profit)


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("label", ["Esas Faaliyet Kârı", "Esas Faaliyet Zararı"])
def test_a10_unicode_minus_is_numeric_and_cannot_hide_a_conflict(format_, label):
    row = (label, "−8", "(11)")
    section = "Kar veya Zarar Tablosu"
    assert item_rows(format_, [(section, [row])]).iloc[0].ytd_operating_profit == -8_000
    with pytest.warns(UserWarning, match=r"conflicting reported total.*\(current\)"):
        got = item_rows(format_, [(section, [row, (SPELLINGS[0][0], 21, -11)])])
    assert pd.isna(got.iloc[0].ytd_operating_profit)


@pytest.mark.parametrize("format_", ["html", "legacy"])
@pytest.mark.parametrize("conflict", [False, True])
def test_a10_colon_before_superscript_preserves_total_and_conflict(format_, conflict):
    def read():
        if format_ == "legacy":
            rows = [("Esas Faaliyet Kârı:³", 8, 4)]
            if conflict:
                rows.append((SPELLINGS[0][0], 21, 4))
            return item_rows(format_, [("Kar veya Zarar Tablosu", rows)])
        # Real markup, not the source string "<sup>" transported as plain cell text.
        extra = f"<tr><td></td><td>{SPELLINGS[0][0]}</td><td>83</td><td>21</td><td>4</td></tr>" if conflict else ""
        body = f"""<table><tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
            <tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>
            <tr><td></td><td>Esas Faaliyet Kârı:<sup>3</sup></td><td>83</td><td>8</td><td>4</td></tr>{extra}</table>"""
        return items.from_html(html.parse_bytes(body.encode(), "FICT_963_2022_4.xls"))

    if conflict:
        with pytest.warns(UserWarning, match=r"conflicting reported total.*\(current\)"):
            assert pd.isna(read().iloc[0].ytd_operating_profit)
    else:
        assert read().iloc[0].ytd_operating_profit == 8_000


@pytest.mark.parametrize("format_", ["html", "legacy"])
def test_a10_colon_does_not_legalize_a_year_qualifier_or_second_footnote(format_):
    suffixes = [": 2023", ": 3 (devam eden)", ":²³⁴⁵", ": 3 [4]", ":³: 4"]
    rows = [("Esas Faaliyet Kârı" + suffix, 21, 4) for suffix in suffixes]
    rows.append(("Esas Faaliyet Kârı", 8, 4))
    got = item_rows(format_, [("Kar veya Zarar Tablosu", rows)])
    assert got.iloc[0].ytd_operating_profit == 8_000
