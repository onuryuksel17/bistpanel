"""A10: independent, synthetic label/sign controls for the stacked operating-profit fix."""
import unicodedata
import warnings
from html import escape

import pandas as pd
import pytest

from bistpanel.kap import html, items, legacy

from .conftest import xlsx_bytes

BARE = "Esas Faaliyet Kârı"
BOTH = "Esas Faaliyet Karı (Zararı)"
LOSS = "Esas Faaliyet Zararı"
OTHER = "Finansman Gideri Öncesi Faaliyet Kârı"
FORMATS = ["html", "legacy"]


def note_label(label, fmt):
    # The tuple is label text, footnote number, tail. The superscript is
    # genuine markup in HTML; in the workbook it is a Unicode superscript.
    if isinstance(label, tuple):
        text, number, tail = label
        if fmt == "html":
            return escape(text) + "<sup>" + escape(number) + "</sup>" + escape(tail)
        return text + number.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")) + tail
    return escape(label) if fmt == "html" else label


def totals(fmt, entries, *, unit="Bin TL"):
    if fmt == "html":
        def row(*cells):
            return "<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>"

        rows = [row("", "Kar veya Zarar Tablosu"), row("Sunum Para Birimi", unit),
                row("", "Kalem", "Dipnot", "Cari Dönem", "Önceki Dönem")]
        rows += [row("", note_label(label, fmt), "83", escape(str(cur)), escape(str(prev)))
                 for label, cur, prev in entries]
        doc = ("<table>" + "".join(rows) + "</table>").encode()
        lines = html.parse_bytes(doc, "FICT_732_2022_4.xls")
        output = items.from_html(lines)
    else:
        rows = [["KURGU / FICT , 2013/3 Aylık [Konsolide] 26.04.2013 18:00:00"],
                ["Kar veya Zarar Tablosu"], ["", "Dipnot", "Cari Dönem", "Önceki Dönem"],
                ["Raporlama Birimi", "", unit, unit]]
        rows += [[note_label(label, fmt), "83", cur, prev] for label, cur, prev in entries]
        lines = legacy.parse_bytes(xlsx_bytes(rows), "MT_FICT.xls")
        output = items.from_legacy(lines)
    return output.iloc[0].ytd_operating_profit, items.extract(lines, "previous")["ytd_operating_profit"]


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("label", [
    "Esas Faaliyet Karı", "ESAS FAALİYET KÂRI", "ESAS FAALIYET KARİ",
    unicodedata.normalize("NFD", "ESAS FAALİYET KÂRI"), "Esas\nFaaliyet\u202fKârı:\u00a0",
    "Esas Faaliyet Karı [Dipnot: 17]:", ("Esas Faaliyet Kârı", "23", ":"),
])
def test_unqualified_profit_with_separate_note_is_the_amount_not_the_note(fmt, label):
    assert totals(fmt, [(OTHER, 118, 195), (label, "(37)", "5")]) == (-37_000, 5_000)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("label", ["Esas Faaliyet Kâr", "Esas Faaliyet Kar"])
def test_short_noun_without_possessive_does_not_select_a_distractor(fmt, label):
    # Not promised by A9. Whichever spelling policy is chosen, never return
    # the other named subtotal or the note number.
    value, _ = totals(fmt, [(OTHER, 118, 195), (label, 37, 5)])
    assert pd.isna(value) or value == 37_000


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize(("currency_text", "expected"), [("-17", -17_000), ("(6)", -6_000), (0, 0)])
def test_loss_label_signed_loss_or_zero(fmt, currency_text, expected):
    assert totals(fmt, [(LOSS, currency_text, -11), (OTHER, 470, 105)]) == (expected, -11_000)


@pytest.mark.parametrize("fmt", FORMATS)
def test_loss_label_positive_magnitude_does_not_become_a_profit(fmt):
    with pytest.warns(UserWarning, match=r"ytd_operating_profit.*ambiguous sign.*\(current\)"):
        cur, prev = totals(fmt, [(LOSS, "+17", -11)])
    assert pd.isna(cur) and prev == -11_000


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("reverse", [True, False])
def test_disagreeing_totals_must_veto_only_the_conflicting_period(fmt, reverse):
    rr = [(BARE, 7, "(11)"), (BOTH, 21, "-11")]
    with pytest.warns(UserWarning, match=r"conflicting reported total.*\(current\)"):
        cur, prev = totals(fmt, rr[::-1] if reverse else rr)
    assert pd.isna(cur) and prev == -11_000


@pytest.mark.parametrize("fmt", FORMATS)
def test_genuine_empty_duplicate_does_not_block_and_matching_totals_survive(fmt):
    cur, prev = totals(fmt, [(BARE, "", 0), (BOTH, "(17)", 0)])
    assert (cur, prev) == (-17_000, 0)
    assert totals(fmt, [(BARE, "(17)", 0), (BOTH, "-17", 0)]) == (-17_000, 0)


@pytest.mark.parametrize("fmt", FORMATS)
def test_subtotals_and_qualified_or_marked_rows_are_not_total(fmt):
    rr = [(x, 110+i, 110+i) for i, x in enumerate([
        "Esas Faaliyet Dışı Kârı", "Esas Faaliyet Dışı Gelir", OTHER, "Sürdürülen Faaliyetler Vergi Öncesi Kârı",
        "Esas Faaliyet Kârı (Devam Eden)", " – Esas Faaliyet Kârı ", "Esas Faaliyet Kârı / Pay Başına",
    ])]
    cur, prev = totals(fmt, rr)
    assert pd.isna(cur) and pd.isna(prev)
    assert totals(fmt, [*rr[:3], (BARE, 7, 8), *rr[3:]]) == (7_000, 8_000)


@pytest.mark.parametrize("fmt", FORMATS)
def test_signed_bare_profit_remains_missing_when_no_tl_proof(fmt):
    with pytest.warns(UserWarning, match="unverified unit"):
        cur, prev = totals(fmt, [(BARE, -7, 8)], unit="USD")
    assert pd.isna(cur) and pd.isna(prev)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("bare", [BARE, LOSS])
def test_unicode_minus_cannot_hide_disagreement_with_a_second_reported_total(fmt, bare):
    # Real minus sign, U+2212. -8 and +21 are two distinct reported amounts.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cur, prev = totals(fmt, [(bare, "−8", "(11)"), (BOTH, 21, -11)])
    assert pd.isna(cur), f"visible −8 and 21 conflict; got {cur} TL"
    assert prev == -11_000
    assert any("current" in str(w.message) and "ytd_operating_profit" in str(w.message) for w in caught)


@pytest.mark.parametrize("fmt", FORMATS)
def test_unicode_minus_on_single_reported_loss_is_explicitly_negative(fmt):
    assert totals(fmt, [(LOSS, "−8", "(11)")]) == (-8_000, -11_000)


@pytest.mark.parametrize("fmt", FORMATS)
def test_colon_then_superscript_does_not_hide_disagreement(fmt):
    # Only the order of the footnote and punctuation changes vs the green
    # counterpart. +8 and +21 cannot both be the signed total for this period.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cur, prev = totals(fmt, [((BARE + ":", "3", ""), 8, 4), (BOTH, 21, 4)])
    assert pd.isna(cur), f"two conflicting totals (8, 21); got {cur} TL"
    assert prev == 4_000
    assert any("conflicting reported total" in str(w.message) for w in caught)


@pytest.mark.parametrize("fmt", FORMATS)
def test_colon_then_superscript_is_still_a_bare_profit_with_a_note(fmt):
    assert totals(fmt, [((BARE + ":", "3", ""), 8, 4)]) == (8_000, 4_000)
