"""A reported allocation heading and a malformed token must survive HTML -> long."""
from html import escape

import pandas as pd
import pytest

from bistpanel.kap import html, items

_FILE = "SYNTH_77_2098_4.xls"
_TITLE = ("", "Kar veya Zarar Tablosu")
_UNIT = ("Sunum Para Birimi", "TL")
_PAYOUT = "Dönem Kârının (Zararının) Dağılımı"
_OCI = "Toplam Kapsamlı Gelirin Dağılımı"
_PARENT = "Ana Ortaklık Payları"
_TOTAL = "Esas Faaliyet Kârı"


def _r(label, now="", prev=""):
    return ("", label, "", now, prev)


def _table(*rows):
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{escape(v)}</td>" for v in record) + "</tr>"
        for record in rows
    ) + "</table>"


def _parse(*tables):
    return html.parse_bytes(("<html><body>" + "".join(tables) + "</body></html>").encode(), _FILE)


@pytest.mark.parametrize("start", [("", _PAYOUT), ("", _PAYOUT, ""), ("", _PAYOUT, "", ""), _r(_PAYOUT)])
def test_empty_distribution_evidence_leaves_unit_header_order_unchanged(start):
    d = _parse(_table(_TITLE, start, _UNIT, _r(_PARENT, "42", "32"),
                      _r(_OCI), _r(_PARENT, "91", "81")))
    assert d.label.tolist() == [_PAYOUT, _PARENT, _OCI, _PARENT]
    assert d.distribution_region.nunique() == 1
    markers = d[d.label.isin([_PAYOUT, _OCI])]
    assert markers[["current", "verified_current_tl", "previous"]].isna().all().all()
    assert markers.current_tl_status.eq("missing").all()
    assert d[d.label.eq(_PARENT)].current.tolist() == [42, 91]


def test_same_section_name_in_separate_physical_tables_is_not_one_block():
    first = _table(_TITLE, _UNIT, _r(_PAYOUT), _r("Kontrol Gücü Olmayan Paylar", "7", "6"))
    second = _table(_TITLE, _UNIT, _r(_PARENT, "91", "81"))
    rows = _parse(first, second)
    assert rows.iloc[0].distribution_region != rows.iloc[-1].distribution_region


def test_new_group_can_end_a_distribution_without_supplying_a_value():
    d = _parse(_table(_TITLE, _UNIT, _r(_PAYOUT), _r("Bölüm B"), _r(_PARENT, "91", "81")))
    assert list(d.label) == [_PAYOUT, "Bölüm B", _PARENT]


@pytest.mark.parametrize("bad", ["(−8)", "(-8)", "not a number", "inf"])
def test_nonempty_unparseable_is_not_removed_with_blank_amounts(bad):
    d = _parse(_table(_TITLE, _UNIT, _r(_TOTAL, "21", "17"), _r(_TOTAL, bad, "")))
    assert list(d.current_tl_status) == ["ok", "unparseable"]
    assert list(d.previous_tl_status) == ["ok", "missing"]
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        assert pd.isna(items.extract(d)["ytd_operating_profit"])
    assert items.extract(d, "previous")["ytd_operating_profit"] == 17



def test_padded_scope_metadata_is_not_an_unparseable_monetary_row():
    scope = ("", "Finansal Tablo Niteliği", "", "Konsolide", "")
    rows = _parse(_table(_UNIT, scope, _TITLE, _r(_TOTAL, "42", "32")))
    assert rows.label.tolist() == [_TOTAL]
    assert rows.iloc[0][["verified_current_tl", "verified_previous_tl"]].tolist() == [42, 32]
