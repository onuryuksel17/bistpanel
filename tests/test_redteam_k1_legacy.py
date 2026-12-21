"""Independent A13 audit of legacy filing scopes/units. All filings/amounts are invented."""
import unicodedata
import warnings

import pandas as pd
import pytest

from bistpanel.kap import items, legacy

from .conftest import xlsx_bytes

SCOPE = "Finansal Tablo Türü"
UNIT = "Raporlama Birimi"
PROFIT = "Esas Faaliyet Kârı"
KNOWN = ["Bin TL", "BinTL", "BİN TL", "Bin T.L.", "TL (Bin)", "1.000 TL"]


def block(name, label, values, scopes, *, scope_key=SCOPE, shift=False, early=False,
          reverse=False, units=("Bin TL", "Bin TL"), distractor=False):
    def pair(a, b):
        return [b, a] if reverse else [a, b]

    hdr = ["", "Dipnot", *pair("Cari Dönem", "Önceki Dönem")]
    sc = (["", scope_key] if shift else [scope_key, ""]) + pair(*scopes)
    note = [["Diğer Açıklama", SCOPE, "Solo", "Solo"]] if distractor else []
    return [[name], *([sc, hdr] if early else [hdr, sc]), [UNIT, "", *pair(*units)],
            *note, [label, 81, *pair(*values)]]


def base(**kwargs):
    return block("Bilanço", "TOPLAM VARLIKLAR", (163, 109), ("Konsolide", "Konsolide"),
                 units=("TL", "TL"), **kwargs)


def income(scopes=("Konsolide", "Konsolide"), **kwargs):
    return block("Gelir Tablosu", PROFIT, (7, 5), scopes, **kwargs)


def read(*blocks, heading="Konsolide"):
    title = [f"KURGU / FICT , 2009/3 Aylık [{heading}] 29.04.2009 18:00:00"]
    return legacy.parse_bytes(xlsx_bytes([title, *(r for b in blocks for r in b)]), "MT_FICT.xls")


def expected_current_and_no_backfill(d):
    a = items.from_legacy(d, include_2008=True)
    current = a[a.year.eq(2009)].iloc[0]
    assert current.statement_type == "Konsolide"
    assert (current.total_assets, current.ytd_operating_profit) == (163, 7_000)
    assert d.previous.isna().all() and d.verified_previous_tl.isna().all()
    assert not a[a.year.eq(2008)][["total_assets", "ytd_operating_profit"]].notna().any().any()
    assert d.previous_tl_status.eq("unverified_scope").all()


@pytest.mark.parametrize("layout", [
    {}, {"reverse": True}, {"scope_key": "fİNANSAL TaBlO TÜrÜ"},
    {"shift": True}, {"scope_key": "FİNANSAL TABLO TÜRÜ:"}, {"early": True},
])
def test_comparative_mixed_never_backfills_solo_profit_as_consolidated(layout):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        d = read(base(), income(("Konsolide", "Solo"), **layout))
    expected_current_and_no_backfill(d)
    assert any("scope" in str(x.message).lower() or "kapsam" in str(x.message).lower() for x in caught)


@pytest.mark.parametrize("layout", [
    {}, {"reverse": True}, {"scope_key": "fİNANSAL TaBlO TÜrÜ"},
    {"shift": True}, {"shift": True, "reverse": True}, {"scope_key": "Finansal Tablo Türü:"}, {"early": True},
])
def test_current_conflict_must_not_join_consolidated_assets_to_solo_profit(layout):
    with pytest.raises(ValueError):
        read(base(), income(("Solo", "Konsolide"), **layout))


@pytest.mark.parametrize("layout", [
    {}, {"reverse": True}, {"shift": True}, {"early": True},
    {"scope_key": "FİNANSAL TABLO TÜRÜ:"}, {"distractor": True},
])
def test_consistent_scopes_survive_layout_change_and_an_unrelated_note(layout):
    d = read(base(), income(("KONSOLİDE", "consolidated"), **layout))
    a = items.from_legacy(d)
    assert a[a.year.eq(2009)].iloc[0].ytd_operating_profit == 7_000
    assert a[a.year.eq(2008) & a.quarter.eq(1)].iloc[0].ytd_operating_profit == 5_000


def test_canonically_identical_capital_turkish_scope_values_are_not_conflicts():
    d = read(base(), income((unicodedata.normalize("NFD", "KONSOLİDE"), "KONSOLİDE")))
    assert d.verified_current_tl.notna().all() and d.verified_previous_tl.notna().all()


@pytest.mark.parametrize("unit", KNOWN)
def test_listed_thousand_spellings_are_physical_column_specific_even_when_roles_swap(unit):
    d = read(base(), income(reverse=True, units=(unit, "USD"))).set_index("label")
    assert d.loc[PROFIT, "current"] == d.loc[PROFIT, "verified_current_tl"] == 7_000
    assert d.loc[PROFIT, "current_tl_status"] == "ok" and pd.isna(d.loc[PROFIT, "previous"])
    assert d.loc[PROFIT, "previous_tl_status"] != "ok"


@pytest.mark.parametrize(("unit", "expected"), [
    ("Bin USD", None), ("BinTL.", None), ("1000 USD", None), ("Bin TL / USD", None),
    ("BinTRY", None), ("TL(Bin)", None), ("Milyon TL", 7_000_000), ("TL", 7),
])
def test_lookalikes_do_not_turn_into_thousands_and_historical_scales_are_retained(unit, expected):
    d = read(base(), income(units=(unit, "BinTL"))).set_index("label")
    assert d.loc[PROFIT, "verified_previous_tl"] == 5_000
    curr = d.loc[PROFIT, "verified_current_tl"]
    if expected is None:
        assert pd.isna(curr) and pd.isna(d.loc[PROFIT, "current"]) and d.loc[PROFIT, "current_tl_status"] != "ok"
    else:
        assert curr == expected and d.loc[PROFIT, "current"] == expected and d.loc[PROFIT, "current_tl_status"] == "ok"
