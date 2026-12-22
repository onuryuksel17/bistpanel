"""Synthetic notifications only; never fetch or redistribute real KAP filings."""
from decimal import Decimal
from html import escape

import pandas as pd
import pytest

from bistpanel.actions import adjust_firm
from bistpanel.kap.actions import COLUMNS, CapitalBasis, read_action_html, to_adjust_firm

CASH_TITLE = "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim"
CAPITAL_TITLE = "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim"
SHARE = "X Grubu, EXMPL, TR0000000001"
OTHER = "Y Grubu, İşlem Görmüyor, TR0000000002"
GROUP = "Pay Grup Bilgileri"
PAY = "Ödeme"
GROSS = "1 TL Nominal Değerli Paya Ödenecek Nakit Kar Payı - Brüt(TL)"
NET = "1 TL Nominal Değerli Paya Ödenecek Nakit Kar Payı - Net(TL)"
FINAL = "Kesinleşen Nakit Kar Payı Hak Kullanım Tarihi (2)"
RIGHTS = "Rüçhan Hakkı Kullanım Oranı (%)"
PRICE = "Rüçhan Hakkı Kullandırma Fiyatı (TL)"
BONUS = "Toplam Bedelsiz Pay Alma Oranı (%)"
ISSUED = "Verilecek Menkul Kıymet"
RIGHT_DATE = "Rüçhan Hakkı Kullanımı Başlangıç Tarihi"
BONUS_DATE = "Bedelsiz Pay Alma Hakkı Kullanım Başlangıç Tarihi"


def table(rows):
    return "<table><tbody>" + "".join(
        "<tr>" + "".join("<td>" + escape(str(cell)) + "</td>" for cell in row) + "</tr>" for row in rows
    ) + "</tbody></table>"


def doc(title, raw, *, ident="90000001", flag="Hayır", currency="TRY", stock="Ödenmeyecek"):
    # A layout table around the data tables resembles a rendered local save.
    return (f'<html><h2>{title}</h2><a href="/tr/api/BildirimPdf/{ident}">PDF</a>'
            "<table><tr><td>" + table([["Yapılan Açıklama Düzeltme mi ?", flag],
                                        ["Yapılan Açıklama Güncelleme mi ?", "Evet"],
                                        ["Para Birimi", currency], ["Pay Biçiminde Ödeme", stock]]) +
            "</td></tr><tr><td>" + raw + "</td></tr></table></html>")


def cash_tables(*, group=SHARE, date="20.02.2020", gross="2,50", duplicate=False, planned="01.01.2020"):
    amounts = [[GROUP, PAY, NET, GROSS], [OTHER, "Peşin", "0,5", "0,7"],
               [group, "Peşin", "1,49", gross]]
    days = [[PAY, "Teklif Edilen Nakit Kar Payı Hak Kullanım Tarihi (1)", "Ödeme Tarihi (3)", FINAL],
            ["Peşin", planned, "25.02.2020", date]]
    return table(amounts) + table(days + (days[1:] if duplicate else []))


def cap_tables(kind="rights", *, issued=SHARE, pct="50,00000", price="6,00", date="20.02.2020"):
    columns = [GROUP, ISSUED, RIGHTS, PRICE] if kind == "rights" else [GROUP, ISSUED, BONUS]
    values = [SHARE, issued, pct, price] if kind == "rights" else [SHARE, issued, pct]
    return table([columns, values]) + table([[RIGHT_DATE if kind == "rights" else BONUS_DATE, date], ["Kayıt Tarihi", "21.02.2020"]])


def read(tmp, content, *, ident="90000001"):
    path = tmp / "not-the-source-id.html"
    path.write_text(content, encoding="utf-8")
    return read_action_html(path, kap_id=ident, code="EXMPL", isin="TR0000000001", security_id="SEC:fixture")


def opts(**extra):
    return dict(code="EXMPL", security_id="SEC:fixture", nominal_tl_per_share=Decimal(1), **extra)


def test_groups_gross_final_date_canonical_fields(tmp_path):
    result = read(tmp_path, doc(CASH_TITLE, cash_tables()))
    assert list(result.columns[:10]) == list(COLUMNS)
    assert result.iloc[0].to_dict() == {
        "code": "EXMPL", "security_id": "SEC:fixture", "kind": "dividend", "ex_date": "2020-02-20",
        "cash_per_prior_share": Decimal("2.50"), "ratio": None, "subscription_price": None, "kap_id": "90000001",
        "status": "ok", "source_url": "https://www.kap.org.tr/tr/Bildirim/90000001",
        "share_isin": "TR0000000001", "installment": "pesin", "reason": None, "is_correction_flag": "Hayır", "correction_reason": "",
    }


def test_installments_are_matched_by_label_not_order_or_total(tmp_path):
    amounts = table([[PAY, GROSS, GROUP], ["1. Taksit", "3,1", SHARE], ["2. Taksit", "0,9", SHARE], ["TOPLAM", "4", SHARE]])
    days = table([[FINAL, PAY], ["04.05.2020", "2. Taksit"], ["24.01.2020", "1. Taksit"]])
    rows = read(tmp_path, doc(CASH_TITLE, amounts + days))
    assert list(zip(rows.ex_date, rows.cash_per_prior_share)) == [
        ("2020-01-24", Decimal("3.1")), ("2020-05-04", Decimal("0.9"))]


@pytest.mark.parametrize(("body", "kwargs", "msg"), [
    (cash_tables(date=""), {}, "ex-date"),
    (cash_tables(date="30.02.2020"), {}, "day"),
    (cash_tables(duplicate=True), {}, "duplicate installment"),
    (cash_tables(gross="1.2"), {}, "Turkish amount"),
    (cash_tables(gross="0"), {}, "positive amount"),
    (cash_tables().replace("<td>Peşin</td><td>1,49", "<td rowspan='2'>Peşin</td><td>1,49"), {}, "merged"),
    (cash_tables(), {"currency": "USD"}, "TRY"),
    (cash_tables(), {"stock": "Ödenecek"}, "simultaneous"),
    (cash_tables(group="X Grubu, EXMPL, TR0000000003"), {}, "ticker and ISIN"),
    (cash_tables(group="X Grubu, OTHER, TR0000000001"), {}, "ticker and ISIN"),
    (cash_tables().replace(FINAL, "Kesinleşmemiş tarih"), {}, "ex-date table"),
])
def test_incomplete_or_unsupported_cash_refused(tmp_path, body, kwargs, msg):
    rows = read(tmp_path, doc(CASH_TITLE, body, **kwargs))
    assert rows.status.tolist() == ["ambiguous"]
    assert msg in rows.reason.iloc[0]
    with pytest.raises(ValueError, match="ok rows"):
        to_adjust_firm(rows, **opts(verified_complete_dividends=True))


@pytest.mark.parametrize(("flag", "expected"), [("Evet", "revised"), ("", "ambiguous")])
def test_revision_status_blocks_engine(tmp_path, flag, expected):
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables(), flag=flag))
    assert rows.status.tolist() == [expected]


def test_no_pdf_no_unverified_kap_id_no_wrong_type(tmp_path):
    with pytest.raises(ValueError, match="local"):
        read_action_html(tmp_path / "fixture.pdf", kap_id="41", code="EXMPL", isin="TR0000000001")
    with pytest.raises(ValueError, match="KAP notification ID"):
        read(tmp_path, doc(CASH_TITLE, cash_tables(), ident="90000099"))
    with pytest.raises(ValueError, match="KAP notification ID"):
        read(tmp_path, doc(CASH_TITLE, cash_tables()).replace("/tr/api/BildirimPdf", "https://example.invalid/tr/api/BildirimPdf"))
    with pytest.raises(ValueError, match="notification type"):
        read(tmp_path, doc("Finansal Rapor", cash_tables()))
    with pytest.raises(ValueError, match="exactly one"):
        read(tmp_path, doc(CAPITAL_TITLE, cap_tables() + cap_tables("bonus")))


def test_capital_class_and_subscription_price(tmp_path):
    for kind, expected in [("bonus", "0"), ("rights", "6")]:
        row = read(tmp_path, doc(CAPITAL_TITLE, cap_tables(kind)))
        assert (row.status[0], row.kind[0], row.ratio[0], row.subscription_price[0]) == (
            "ok", kind, Decimal("0.5"), Decimal(expected))
    for raw in [cap_tables(price="0"), cap_tables(issued=OTHER), cap_tables().replace(ISSUED, "Menkul Grubu"),
                cap_tables(pct="50,0%"), cap_tables(date=""), cap_tables() + table([["Sermaye Azaltımı"]])]:
        assert read(tmp_path, doc(CAPITAL_TITLE, raw)).status.tolist() == ["ambiguous"]


def test_bonus_source_columns_when_total_blank_or_cross_checked(tmp_path):
    ic = "İç Kaynaklardan Bedelsiz Pay Alma Oranı (%)"
    kp = "Kar Payından Bedelsiz Pay Alma Oranı (%)"

    def bonus_doc(ic_val, kp_val, total_val, *, extra_cols=()):
        cols = [GROUP, ic, kp, BONUS, ISSUED, *extra_cols]
        vals = [SHARE, ic_val, kp_val, total_val, SHARE, *(["10"] * len(extra_cols))]
        return doc(CAPITAL_TITLE, table([cols, vals]) + table([[BONUS_DATE, "06.03.2025"]]))

    # Invented percentage, single-source bonus with a blank Total column.
    r_kp = read(tmp_path, bonus_doc("", "37,12567", ""))
    assert (r_kp.status[0], r_kp.ratio[0], r_kp.subscription_price[0]) == ("ok", Decimal("0.3712567"), Decimal(0))
    r_ic = read(tmp_path, bonus_doc("100,00", "0", ""))
    assert (r_ic.status[0], r_ic.ratio[0]) == ("ok", Decimal("1"))
    # Consistent dual-source bonus with populated Total column
    r_both = read(tmp_path, bonus_doc("20,00", "30,00", "50,00"))
    assert (r_both.status[0], r_both.ratio[0]) == ("ok", Decimal("0.5"))
    # Ambiguous / conflicting / malformed bonus source combinations are held
    for bad in [
        bonus_doc("20,00", "30,00", ""),          # dual-source without Total
        bonus_doc("20,00", "40,00", "50,00"),     # source sum conflicts with Total
        bonus_doc("20,00", "", "50,00"),          # partial source conflicts with Total
        bonus_doc("", "0", ""),                   # zero/empty everywhere
        bonus_doc("50,0%", "", ""),               # invalid Turkish decimal
        bonus_doc("", "37,12567", "", extra_cols=(kp,)),  # repeated source column
    ]:
        assert read(tmp_path, bad).status.tolist() == ["ambiguous"]


def test_parse_convert_and_engine_hand_recalculation(tmp_path):
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables()))
    cash = read(tmp_path, doc(CASH_TITLE, cash_tables(), ident="90000002"), ident="90000002")
    items = pd.DataFrame(dict(year=[2019, 2020], quarter=[4, 1], paid_in_capital=[100, 150], ytd_dividends_paid=[0, 0], security_id="SEC:fixture", code="EXMPL"))
    engine = opts(capital_bases={("90000001", "2020-02-20"): CapitalBasis(2020, 1, Decimal(100), Decimal(150))}, items=items)
    converted = to_adjust_firm(rows, **engine)
    assert converted["dividends"] is None  # no verified schedule, do not opt out of detection
    joined = pd.concat([rows, cash], ignore_index=True)
    with pytest.raises(ValueError, match="complete dividend"):
        to_adjust_firm(joined, **engine)
    engine["verified_complete_dividends"] = True
    with pytest.raises(ValueError, match="stacked"):
        to_adjust_firm(joined, **engine)
    converted = to_adjust_firm(joined, **engine, prior_cash_on_stacked_dates=frozenset({("90000002", "2020-02-20")}))
    prices = pd.DataFrame(dict(date=pd.to_datetime(["2020-02-19", "2020-02-20", "2020-02-21"]), close=[20., 15., 16.]))
    daily, log = adjust_firm(prices, items, **converted)
    # One prior share, 0.5 new shares at subscription price 6, 2.5 gross cash:
    # (1.5 * 15 - 0.5 * 6 + 2.5) / 20 - 1 = 10%, not 15/20 - 1.
    assert daily.ret.iloc[1] == pytest.approx(.10)
    assert len(log) == 1
    assert "90000002" in log[0][-1]


def test_basis_must_match_actual_adjacent_engine_items_and_declared_ratio(tmp_path):
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables("bonus", date="20.12.2019")))
    key = ("90000001", "2019-12-20")
    items = pd.DataFrame(dict(year=[2019, 2020], quarter=[4, 1], paid_in_capital=[120, 180], share_isin="TR0000000001"))
    basis = CapitalBasis(2020, 1, Decimal(120), Decimal(180))
    # The true registration quarter is explicitly supplied, never inferred from the ex-date.
    rights = read(tmp_path, doc(CAPITAL_TITLE, cap_tables("rights", date="20.12.2019")))
    kwargs = to_adjust_firm(rights, **opts(items=items, capital_bases={key: basis}))
    assert list(kwargs["events"]) == [(2020, 1)]
    for table_in, b, err in [
        (items, {}, "missing capital basis"), (None, {key: basis}, "exact one-security items"),
        (items.iloc[1:], {key: basis}, "adjacent exact"), (items, {key: CapitalBasis(2020, 1, Decimal(100), Decimal(150))}, "adjacent exact"),
        (items.assign(paid_in_capital=[120, 170]), {key: CapitalBasis(2020, 1, Decimal(120), Decimal(170))}, "ratio disagrees"),
    ]:
        with pytest.raises(ValueError, match=err):
            to_adjust_firm(rows, **opts(items=table_in, capital_bases=b))


def test_imported_schedule_fails_closed(tmp_path):
    row = read(tmp_path, doc(CASH_TITLE, cash_tables()))
    o = opts(verified_complete_dividends=True)
    d = row[list(COLUMNS)]
    assert len(to_adjust_firm(d, **o)["dividends"]) == 1
    with pytest.raises(ValueError, match="exactly one share ISIN"):
        to_adjust_firm(d, **(o | {"security_id": None}))
    for bad, pattern in [
        (pd.concat([row, row]), "duplicate"), (row.assign(status="revised"), "ok rows"),
        (row.assign(kap_id="090000001"), "KAP ID"), (row.assign(source_url="https://example.invalid"), "KAP ID"),
        (row.assign(ex_date="2020-2-1"), "ISO"), (row.assign(security_id="SEC:other"), "security ID"),
        (row.assign(cash_per_prior_share="Infinity"), "unsigned decimal"), (row.assign(ratio=1), "inconsistent"),
    ]:
        with pytest.raises(ValueError, match=pattern):
            to_adjust_firm(bad, **o)
    with pytest.raises(ValueError, match="1 TL nominal"):
        to_adjust_firm(row, **(o | {"nominal_tl_per_share": Decimal("0.01")}))
    with pytest.raises(ValueError, match="unique canonical"):
        to_adjust_firm(pd.concat([row, row], axis=1), **o)


def test_engine_items_must_belong_to_exact_security_not_just_equal_capital(tmp_path):
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables()))
    key = ("90000001", "2020-02-20")
    opt = opts(capital_bases={key: CapitalBasis(2020, 1, Decimal(100), Decimal(150))})
    legacy = pd.DataFrame(dict(year=[2019, 2020], quarter=[4, 1], paid_in_capital=[100, 150]))
    for tagged in [
        legacy.assign(code="OTHER", security_id="SEC:other"),
        legacy.assign(code="EXMPL", security_id=["SEC:fixture", "SEC:other"]),
        legacy.assign(ticker=["EXMPL", None], security_id="SEC:fixture"),
        legacy.assign(isin="TR0000000002"),
        legacy.assign(security_id="SEC:other").set_index("security_id"),
        legacy.assign(code="OTHER", security_id="SEC:fixture").set_index("code"),
    ]:
        with pytest.raises(ValueError, match="missing, mixed or mismatched"):
            to_adjust_firm(rows, **opt, items=tagged, verified_legacy_items=True)
    with pytest.raises(ValueError, match="unlabelled"):
        to_adjust_firm(rows, **opt, items=legacy)
    with pytest.raises(ValueError, match="ticker-only"):
        to_adjust_firm(rows, **opt, items=legacy.assign(code="EXMPL"))
    assert to_adjust_firm(rows, **opt, items=legacy, verified_legacy_items=True)["events"]
    assert to_adjust_firm(rows, **opt, items=legacy.assign(share_isin="TR0000000001").set_index("share_isin"))["events"]


@pytest.mark.parametrize(("flag", "raw_reason", "status"), [
    ("Evet", "Düzeltme yoktur", "revised"),
    ("Evet", "Temsili rüçhan tarihi ve ISIN bildirimi", "revised"),
    ("Hayır", "", "ok"),
    ("", "Temsili inceleme notu", "ambiguous"),
])
def test_private_correction_evidence_never_overrides_status(tmp_path, flag, raw_reason, status):
    body = cap_tables() + table([["Düzeltme Nedeni", raw_reason]])
    rows = read(tmp_path, doc(CAPITAL_TITLE, body, flag=flag))
    assert rows.status.tolist() == [status]
    assert rows.is_correction_flag.tolist() == [flag]
    assert rows.correction_reason.tolist() == [raw_reason]
    assert not {"is_correction_flag", "correction_reason"} & set(rows[list(COLUMNS)])
    if status != "ok":
        assert rows.ex_date.isna().all() and rows.ratio.isna().all()
        with pytest.raises(ValueError, match="ok rows"):
            to_adjust_firm(rows, **opts())


@pytest.mark.parametrize(("first", "second", "expected"), [
    ("Hayır", "Evet", "revised"), ("Evet", "Hayır", "revised"), ("Hayır", "Hayır", "ambiguous"),
])
def test_duplicate_correction_flags_never_mask_a_yes(tmp_path, first, second, expected):
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables() + table([["Yapılan Açıklama Düzeltme mi ?", second]]), flag=first))
    assert rows.status.tolist() == [expected]
    assert rows.is_correction_flag.tolist() == ["Evet" if expected == "revised" else ""]
    assert rows.correction_reason.tolist() == [""]


def test_adapter_refuses_private_flag_contradicting_an_ok_status(tmp_path):
    rows = read(tmp_path, doc(CASH_TITLE, cash_tables())).assign(is_correction_flag="Evet")
    with pytest.raises(ValueError, match="correction flag"):
        to_adjust_firm(rows, **opts(verified_complete_dividends=True))


def test_ex_date_table_cannot_borrow_another_class_date(tmp_path):
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "Peşin", "2,5"]])
    only_other = table([[GROUP, PAY, FINAL], [OTHER, "Peşin", "13.03.2020"]])
    rows = read(tmp_path, doc(CASH_TITLE, amounts + only_other))
    assert rows.status.tolist() == ["ambiguous"]
    assert rows.ex_date.isna().all()


def test_explicit_share_date_table_selects_matching_isin_first(tmp_path):
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "Peşin", "2,5"]])
    # Calendars for two different classes are not two dates for the selected installment.
    both = table([[GROUP, PAY, FINAL], [OTHER, "Peşin", "13.03.2020"], [SHARE, "Peşin", "17.03.2020"]])
    rows = read(tmp_path, doc(CASH_TITLE, amounts + both))
    assert list(zip(rows.status, rows.ex_date)) == [("ok", "2020-03-17")]


def test_unknown_date_stratification_is_not_a_global_calendar(tmp_path):
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "Peşin", "2,5"]])
    unmapped = table([["Pay Sınıfı", PAY, FINAL], ["Y", "Peşin", "13.03.2020"]])
    assert read(tmp_path, doc(CASH_TITLE, amounts + unmapped)).status.tolist() == ["ambiguous"]


@pytest.mark.parametrize("totals", [("9,00",), ("3,30", "3,30"), ("",)])
def test_selected_share_gross_total_must_be_unique_and_reconcile(tmp_path, totals):
    # 1.10 + 2.20 = 3.30 TL per selected share; never 9.00, a second total, or a missing figure.
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "1. Taksit", "1,10"], [SHARE, "2. Taksit", "2,20"],
                     *[[SHARE, "Toplam", s] for s in totals]])
    days = table([[PAY, FINAL], ["1. Taksit", "03.03.2020"], ["2. Taksit", "04.04.2020"]])
    assert read(tmp_path, doc(CASH_TITLE, amounts + days)).status.tolist() == ["ambiguous"]


@pytest.mark.parametrize("unexpected", [
    "Kar Payından Bedelsiz Pay Alma Oranı (%) (Dipnot A)",
    "Diğer Kaynaktan Bedelsiz Pay Alma Oranı (%)",
    "Kar Payından Bedelsiz Pay Alma Oranı (%) [2]",
])
def test_unknown_bonus_rate_header_never_disappears(tmp_path, unexpected):
    # Recognizing only the 20% source would silently lose an additional 15% source.
    columns = [GROUP, ISSUED, BONUS, "İç Kaynaklardan Bedelsiz Pay Alma Oranı (%)", unexpected]
    rows = table([columns, [SHARE, SHARE, "", "20", "15"]]) + table([[BONUS_DATE, "13.03.2020"]])
    assert read(tmp_path, doc(CAPITAL_TITLE, rows)).status.tolist() == ["ambiguous"]


def test_known_bonus_numeric_footnote_and_nonratio_amount_do_not_double_count(tmp_path):
    columns = [GROUP, ISSUED, BONUS, "Kar Payından Bedelsiz Pay Alma Oranı (%) (12)", "Bedelsiz Pay Alma Tutarı (TL)"]
    rows = table([columns, [SHARE, SHARE, "", "25", "400"]]) + table([[BONUS_DATE, "13.03.2020"]])
    result = read(tmp_path, doc(CAPITAL_TITLE, rows))
    assert list(zip(result.status, result.ratio)) == [("ok", Decimal("0.25"))]


@pytest.mark.parametrize("label_cell", [
    "<th>Sermaye Azaltımı</th>",
    "<td><b>Sermaye</b> <em>Azaltımı</em></td>",
    "<td><strong>Sermaye <span>Azaltımı</span></strong><table><tr><td>Ayrıntı</td></tr></table></td>",
    "<th><span>Bedelli Sermaye Artırımı</span> <span>(Diğer)</span></th>",
])
def test_combined_capital_labels_in_header_or_inline_markup_are_held(tmp_path, label_cell):
    extra = "<table><tr>" + label_cell + "</tr></table>"
    assert read(tmp_path, doc(CAPITAL_TITLE, cap_tables() + extra)).status.tolist() == ["ambiguous"]


def test_inconsistent_explicit_class_names_across_calendar_and_amounts_are_held(tmp_path):
    different_label = SHARE.replace("X Grubu", "Y Grubu")  # source contradicts itself despite equal code + ISIN
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "Peşin", "1,90"]])
    dates = table([[GROUP, PAY, FINAL], [different_label, "Peşin", "17.03.2020"]])
    assert read(tmp_path, doc(CASH_TITLE, amounts + dates)).status.tolist() == ["ambiguous"]


def test_issued_security_with_contradictory_explicit_class_name_is_held(tmp_path):
    different_label = SHARE.replace("X Grubu", "Y Grubu")
    assert read(tmp_path, doc(CAPITAL_TITLE, cap_tables(issued=different_label))).status.tolist() == ["ambiguous"]


def test_unallocated_per_share_gross_total_cannot_be_verified_across_classes(tmp_path):
    # These are amounts per ONE share of different classes, not additive across them.
    amounts = table([[GROUP, PAY, GROSS], [SHARE, "Peşin", "1,90"], [OTHER, "Peşin", "0,50"],
                     ["TOPLAM", "TOPLAM", "7,30"]])
    dates = table([[PAY, FINAL], ["Peşin", "17.03.2020"]])
    assert read(tmp_path, doc(CASH_TITLE, amounts + dates)).status.tolist() == ["ambiguous"]


@pytest.mark.parametrize("extra", [
    '<tr><td>Yapılan Açıklama Düzeltme mi ?</td><td colspan="2">Evet</td></tr>',
    '<tr><td>Yapılan Açıklama Düzeltme mi ?</td><td>Evet</td><td>Temsili dipnot</td></tr>',
    '<tr><th>Yapılan Açıklama Düzeltme mi ?</th><td><table><tr><td>Evet</td></tr></table></td></tr>',
    '<tr><td>Yapılan Açıklama Düzeltme mi ? <em>Evet</em></td></tr>',
])
def test_nonstandard_flag_layout_cannot_hide_explicit_yes_behind_a_clean_no(tmp_path, extra):
    body = cap_tables() + "<table>" + extra + "</table>"
    rows = read(tmp_path, doc(CAPITAL_TITLE, body, flag="Hayır"))
    assert (rows.status[0], rows.is_correction_flag[0]) == ("revised", "Evet")
    assert rows.ratio.isna().all()


@pytest.mark.parametrize("flag", ["Hayır", "Bilinmiyor", ""])
def test_uninterpretable_or_merged_negative_flag_cannot_authorize_the_event(tmp_path, flag):
    extra = "<table><tr><td>Yapılan Açıklama Düzeltme mi ?</td><td colspan='2'>" + flag + "</td></tr></table>"
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables() + extra, flag="Hayır"))
    assert (rows.status[0], rows.is_correction_flag[0]) == ("ambiguous", "")


def test_visible_correction_reason_survives_merged_value_cell(tmp_path):
    reason = "<table><tr><th>Düzeltme Nedeni</th><td colspan='2'>Temsili <b>inceleme</b> notu</td></tr></table>"
    rows = read(tmp_path, doc(CAPITAL_TITLE, cap_tables() + reason, flag="Evet"))
    assert (rows.status[0], rows.correction_reason[0]) == ("revised", "Temsili inceleme notu")
