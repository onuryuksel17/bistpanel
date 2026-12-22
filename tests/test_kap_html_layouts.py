"""Synthetic nested KAP tables. Expected TL amounts come from the fixture, never the parser."""

import json
import warnings
from pathlib import Path

import lxml.html
import pandas as pd
import pytest

from bistpanel.kap import html, items

ROOT = Path(__file__).parent / "fixtures" / "kap_html"
CASES = sorted(p.name for p in ROOT.iterdir() if p.is_dir())
AMOUNTS = ["current", "previous", "current_3m", "previous_3m"]
PROOF = ["unit", "verified_current_tl", "verified_previous_tl", "current_flow_interval", "current_3m_start", "current_3m_end"]


def _case(name):
    folder = ROOT / name
    return (folder / "skeleton.html").read_bytes(), json.loads((folder / "expected.json").read_text(encoding="utf-8"))


def _parse(doc, expected):
    return html.parse_bytes(lxml.html.tostring(doc, encoding="utf-8"), expected["file_name"])


def _withheld(lines, reason):
    assert not lines.empty
    assert lines[AMOUNTS + PROOF].isna().all().all()
    assert set(lines.current_tl_status) == set(lines.previous_tl_status) == {reason}


@pytest.mark.parametrize("name", CASES)
def test_nested_statements(name):
    data, expected = _case(name)
    assert expected["synthetic"]
    lines = html.parse_bytes(data, expected["file_name"])
    assert set(lines.section) == {"balance", "income", "cashflow"}
    assert lines.row.is_unique
    assert "SENTETİK" not in set(lines.label)  # equity notes are not line labels
    assert set(lines.note) == {"", "SENTETİK"}
    for key in ("statement_type", "year", "quarter"):
        assert set(lines[key]) == {expected[key]}
    assert set(lines.unit) == {{"TL": 1, "1.000 TL": 1000, "1.000.000 TL": 1_000_000}[expected["unit"]]}
    for idx, (col, key) in enumerate((("current", "items"), ("previous", "previous"))):
        values = items.extract(lines, col)
        got = {k: v for k, v in values.items() if pd.notna(v)}
        expected_items = dict(expected[key])
        if "ytd_net_income" not in expected_items and "ytd_net_income" in got:
            # #61@1f8cfbf broadened items._NET_TOTAL after K7 generated expected.json;
            # verify the newly matched net income against the fixture's own ground-truth checks.
            net_checks = [
                check["tl"][idx]
                for check in expected["checks"]
                if check["section"] == "income" and "KARI" in check["label"].upper()
            ]
            assert len(net_checks) == 1
            expected_items["ytd_net_income"] = net_checks[0]
        assert got == expected_items
        assert set(lines[f"{col}_tl_status"]) == {"ok"}
        assert lines[f"verified_{col}_tl"].equals(lines[col])
    for check in expected["checks"]:
        row = lines[(lines.section == check["section"]) & (lines.label == check["label"])]
        assert len(row) == 1
        amounts = check["tl"]
        assert row[AMOUNTS[:len(amounts)]].iloc[0].tolist() == amounts
    income = lines.section.eq("income")
    for key in ("current_3m_start", "current_3m_end"):
        if key in expected:
            assert set(lines.loc[income, key]) == {expected[key]}
        else:
            assert lines[key].isna().all()
    three_months = income & ("current_3m_start" in expected)
    assert lines.loc[~three_months, AMOUNTS[2:]].isna().all().all()
    assert lines.loc[three_months, AMOUNTS[2:]].notna().all().all()


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("damage", ["missing", "usd", "shifted"])
def test_nested_proof_is_local(name, damage):
    data, expected = _case(name)
    doc = lxml.html.fromstring(data)
    meta, balance = doc.xpath("//body/table")[:2]
    unit = meta.find("tbody/tr")
    if damage == "missing":
        unit.getparent().remove(unit)
    elif damage == "usd":
        unit[1].text = "1.000 USD"
    else:
        header = balance.find("tbody/tr")
        header.append(header[1])
    lines = _parse(doc, expected)
    _withheld(lines[lines.section == "balance"], "unverified_period" if damage == "shifted" else "unverified_unit")
    assert set(lines[lines.section != "balance"].section) == {"income", "cashflow"}
    assert lines.loc[lines.section != "balance", "current"].notna().all()


def test_d1_6_trailing_blank_unit_cells_preserve_valid_tl_in_flat_and_bulk():
    flat = """<html><body><table>
      <tr><td>Sunum Para Birimi</td><td>Bin TL</td><td></td></tr>
      <tr><td>Finansal Tablo Niteliği</td><td>Konsolide</td><td></td></tr>
      <tr><td></td><td>Finansal Durum Tablosu</td></tr>
      <tr><td></td><td>Kalem</td><td>Dipnot</td><td>Cari Dönem</td><td>Önceki Dönem</td></tr>
      <tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>100</td><td>90</td></tr>
    </table></body></html>"""
    df = html.parse_bytes(flat.encode("utf-8"), "SYNTH_801_2024_1.xls")
    assert df.unit.tolist() == [1000.0]
    assert df.current.tolist() == [100_000.0]
    assert df.current_tl_status.tolist() == ["ok"]

    inline = """<html><body><table>
      <tr><td>Sunum Para Birimi: Bin TL</td><td></td></tr>
      <tr><td></td><td>Finansal Durum Tablosu</td></tr>
      <tr><td></td><td>Kalem</td><td>Dipnot</td><td>Cari Dönem</td><td>Önceki Dönem</td></tr>
      <tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>50</td><td>40</td></tr>
    </table></body></html>"""
    df2 = html.parse_bytes(inline.encode("utf-8"), "SYNTH_802_2024_1.xls")
    assert df2.unit.tolist() == [1000.0] and df2.current.tolist() == [50_000.0]

    # Conflicting trailing non-blank cell still fails closed.
    conflict = flat.replace("<td>Bin TL</td><td></td>", "<td>Bin TL</td><td>USD</td>")
    df_bad = html.parse_bytes(conflict.encode("utf-8"), "SYNTH_803_2024_1.xls")
    assert df_bad.unit.isna().all() and df_bad.current_tl_status.tolist() == ["unverified_unit"]

    # Bulk financial-header-table with a trailing blank alignment cell also survives.
    data, expected = _case("A22-B")
    doc = lxml.html.fromstring(data)
    meta = doc.xpath("//body/table")[0]
    for tr in meta.findall("tbody/tr"):
        tr.append(lxml.html.Element("td"))
    lines = _parse(doc, expected)
    assert set(lines.loc[lines.section == "balance", "current_tl_status"]) == {"ok"}


@pytest.mark.parametrize(("spelling", "expected_scale"), [
    ("Bin TL", 1000.0), ("BinTL", 1000.0), ("BİN TL", 1000.0), ("BI\u0307N TL", 1000.0),
    ("Bin T.L.", 1000.0), ("TL (Bin)", 1000.0), ("1.000 TL", 1000.0),
    ("(BinTL)", 1000.0), ("(Bin T.L.)", 1000.0), ("(TL (Bin))", 1000.0),
    ("BinTL.", None), ("Bin USD", None), ("TL / USD", None),
])
def test_d1_11a_thousand_tl_spellings_match_legacy_set(spelling, expected_scale):
    scale = html._unit_multiplier(spelling)
    if expected_scale is None:
        assert pd.isna(scale)
    else:
        assert scale == expected_scale


def test_d1_10_nfd_unicode_labels_and_headers_in_flat_and_bulk():
    nfd_flat = (
        "<html><body><table>"
        "<tr><td>SUNUM PARA BI\u0307RI\u0307MI\u0307</td><td>BI\u0307N TL</td></tr>"
        "<tr><td>FI\u0307NANSAL TABLO NI\u0307TELI\u0307G\u0306I\u0307</td><td>KONSOLI\u0307DE</td></tr>"
        "<tr><td></td><td>Nakit Akıs\u0327 Tablosu</td></tr>"
        "<tr><td></td><td>Kalem</td><td>Dipnot</td>"
        "<td>Cari Do\u0308nem 01.01.2024 - 30.06.2024</td>"
        "<td>O\u0308nceki Do\u0308nem 01.01.2023 - 30.06.2023</td></tr>"
        "<tr><td></td><td>I\u0307s\u0327letme Faaliyetlerinden Nakit Akıs\u0327ları</td><td></td><td>12</td><td>9</td></tr>"
        "</table></body></html>"
    )
    df = html.parse_bytes(nfd_flat.encode("utf-8"), "SYNTH_804_2024_2.xls")
    assert df.section.tolist() == ["cashflow"]
    assert df.current.tolist() == [12_000.0]
    assert items.from_html(df).iloc[0].ytd_cfo == 12_000.0

    data, expected = _case("A22-B")
    doc = lxml.html.fromstring(data)
    meta = doc.xpath("//body/table")[0]
    meta.findall("tbody/tr")[0][1].text = "BI\u0307N TL"
    lines = _parse(doc, expected)
    assert set(lines.loc[lines.section == "balance", "unit"]) == {1000.0}


def test_d1_11b_bulk_multitable_applies_same_rule_to_a0_and_a1_items():
    data, expected = _case("A22-B")
    doc = lxml.html.fromstring(data)
    # Damage the income header table to USD: BOTH A0 (ytd_revenue) and A1 (ytd_operating_profit) must become NA.
    headers = doc.xpath("//body/table[contains(@class,'financial-header-table')]")
    headers[1].findall("tbody/tr")[0][1].text = "1.000 USD"
    lines = _parse(doc, expected)
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        extracted = items.from_html(lines).iloc[0]
    assert pd.isna(extracted.ytd_revenue) and pd.isna(extracted.ytd_operating_profit)
    assert extracted.total_assets == expected["items"]["total_assets"]
    assert extracted.ytd_cfo == expected["items"]["ytd_cfo"]


def test_bulk_distribution_region_and_unparseable_token_follow_a17_contracts():
    data, expected = _case("A22-B")
    doc = lxml.html.fromstring(data)
    income_table = doc.xpath("//body/table[contains(@class,'financial-table')]")[1]
    tbody = income_table.find("tbody")

    def make_panel_row(label, cur="", prev="", abstract=False):
        if abstract:
            return lxml.html.fromstring(
                f'<tr class="abstract-row"><td class="taxonomy-nondimensional-context-cell"></td>'
                f'<td class="taxonomy-field-title"><table class="taxonomy-title-panel"><tbody>'
                f'<tr><td><div>{label}</div></td><td></td><td></td><td></td></tr>'
                f'</tbody></table></td></tr>'
            )
        return lxml.html.fromstring(
            f'<tr class="data-input-row"><td class="taxonomy-nondimensional-context-cell"></td>'
            f'<td class="taxonomy-field-title"><table class="taxonomy-title-panel"><tbody>'
            f'<tr><td><div>{label}</div></td><td></td><td></td><td></td></tr>'
            f'</tbody></table></td><td class="taxonomy-footnote-cell"></td>'
            f'<td class="taxonomy-context-value"><div>{cur}</div></td>'
            f'<td class="taxonomy-context-value"><div>{prev}</div></td></tr>'
        )

    tbody.append(make_panel_row("Dönem Karının (Zararının) Dağılımı", abstract=True))
    tbody.append(make_panel_row("Ana Ortaklık Payları", "42", "31"))
    tbody.append(make_panel_row("Toplam Kapsamlı Gelirin Dağılımı", abstract=True))
    tbody.append(make_panel_row("Ana Ortaklık Payları", "99", "88"))
    lines = _parse(doc, expected)
    assert items.from_html(lines).iloc[0].ytd_net_income_parent == 42_000.0

    # Malformed token on a second operating profit row must survive as unparseable and block silent winner.
    tbody.append(make_panel_row("Esas Faaliyet Kârı", "(−8)", ""))
    lines_bad = _parse(doc, expected)
    assert "unparseable" in set(lines_bad.current_tl_status)
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        assert pd.isna(items.from_html(lines_bad).iloc[0].ytd_operating_profit)


@pytest.mark.parametrize("income_unit", [False, True])
def test_tur2_b1_flat_multitable_uses_uniform_local_evidence_gate(income_unit):
    inc_unit = "<tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>" if income_unit else ""
    raw = (
        "<html><body><table>"
        "<tr><td>Sunum Para Birimi</td><td>Bin TL</td></tr>"
        "<tr><td>Finansal Tablo Niteliği</td><td>Konsolide</td></tr>"
        "<tr><td></td><td>Finansal Durum Tablosu</td></tr>"
        "<tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>80</td><td>70</td></tr>"
        "<tr><td></td><td>Kar veya Zarar Tablosu</td></tr>"
        f"{inc_unit}"
        "<tr><td></td><td>Hasılat</td><td></td><td>33</td><td>21</td></tr>"
        "<tr><td></td><td>Esas Faaliyet Kârı</td><td></td><td>7</td><td>6</td></tr>"
        "</table><table><tr><td>FİHRİST</td></tr></table></body></html>"
    )
    df = html.parse_bytes(raw.encode("utf-8"), "SYNTH_810_2097_2.xls")
    out = items.extract(df)
    assert out["total_assets"] == 80_000.0
    if income_unit:
        assert [out["ytd_revenue"], out["ytd_operating_profit"]] == [33_000.0, 7_000.0]
        assert set(df.loc[df.section.eq("income"), "current_tl_status"]) == {"ok"}
    else:
        assert pd.isna(out["ytd_revenue"]) and pd.isna(out["ytd_operating_profit"])
        assert set(df.loc[df.section.eq("income"), "current_tl_status"]) == {"unverified_unit"}


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("foreign", [False, True])
def test_tur2_b2_distinct_duplicate_pl_tables_are_not_spliced(reverse, foreign):
    from copy import deepcopy

    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    t1 = doc.xpath("//body/table[contains(@class,'financial-table')]")[1]
    m1 = t1.getprevious()
    b1 = t1.find("tbody")
    b1[1][1].xpath(".//td[1]/div")[0].text = "Kar veya Zarar Tablosu"
    t2, m2 = deepcopy(t1), deepcopy(m1)
    b2 = t2.find("tbody")
    if foreign:
        m2.xpath("./tbody/tr")[0][-1].text = "USD"
    # Table 1 keeps only revenue (row index 2); Table 2 keeps only operating profit (row index 4).
    for idx in range(len(b1) - 1, 2, -1):
        b1.remove(b1[idx])
    for idx in range(len(b2) - 1, 1, -1):
        if idx != 4:
            b2.remove(b2[idx])
    if reverse:
        m1.addprevious(m2)
        m1.addprevious(t2)
    else:
        t1.addnext(t2)
        t1.addnext(m2)
    with pytest.warns(UserWarning, match="conflicting duplicate income tables"):
        lines = _parse(doc, expected)
    out = items.extract(lines)
    assert pd.isna(out["ytd_revenue"]) and pd.isna(out["ytd_operating_profit"])
    assert out["total_assets"] == expected["items"]["total_assets"]


def test_tur2_b2_identical_duplicate_pl_table_survives():
    from copy import deepcopy

    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    t1 = doc.xpath("//body/table[contains(@class,'financial-table')]")[1]
    m1 = t1.getprevious()
    t1.find("tbody")[1][1].xpath(".//td[1]/div")[0].text = "Kar veya Zarar Tablosu"
    t1.addnext(deepcopy(t1))
    t1.addnext(deepcopy(m1))
    out = items.extract(_parse(doc, expected))
    assert out["ytd_revenue"] == expected["items"]["ytd_revenue"]
    assert out["ytd_operating_profit"] == expected["items"]["ytd_operating_profit"]


@pytest.mark.parametrize("pl_mode", ["present", "prev_only", "absent"])
@pytest.mark.parametrize("boundary", ["normal", "extra_blank_td", "nonempty_role_td"])
def test_tur2_b3_oci_header_variants_always_close_pl_allocation_block(pl_mode, boundary):
    from copy import deepcopy

    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    b = doc.xpath("//body/table[contains(@class,'financial-table')]")[1].find("tbody")
    start = deepcopy(b[1])
    start[1].xpath(".//td[1]/div")[0].text = "Dönem Kârının (Zararının) Dağılımı"
    oci = deepcopy(b[1])
    oci[1].xpath(".//td[1]/div")[0].text = "Toplam Kapsamlı Gelirin Dağılımı"
    if boundary == "extra_blank_td":
        oci.append(lxml.html.fromstring("<td></td>"))
    elif boundary == "nonempty_role_td":
        oci[0].text = "SENTETİK"

    def set_vals(row, vals):
        for cell, val in zip(row[3:], vals):
            cell.xpath(".//div[not(div)]")[0].text = None if val is None else str(val)

    oci_parent = deepcopy(b[2])
    oci_parent[1].xpath(".//td[1]/div")[0].text = "Ana Ortaklık Payları"
    set_vals(oci_parent, (91, 81, None, None))
    rows_to_add = [start]
    if pl_mode != "absent":
        pl_parent = deepcopy(b[2])
        pl_parent[1].xpath(".//td[1]/div")[0].text = "Ana Ortaklık Payları"
        set_vals(pl_parent, (42 if pl_mode == "present" else None, 32, None, None))
        rows_to_add.append(pl_parent)
    rows_to_add.extend([oci, oci_parent])
    b.extend(rows_to_add)

    lines = _parse(doc, expected)
    cur = items.extract(lines, "current")["ytd_net_income_parent"]
    prev = items.extract(lines, "previous")["ytd_net_income_parent"]
    if pl_mode == "present":
        assert (cur, prev) == (42.0, 32.0)
    elif pl_mode == "prev_only":
        assert pd.isna(cur) and prev == 32.0
    else:
        assert pd.isna(cur) and pd.isna(prev)


def test_tur2_medium_equivalent_scope_alias_preserved_and_real_conflict_rejected():
    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    meta_inc = doc.xpath("//body/table[contains(@class,'financial-header-table')]")[1]
    meta_inc.xpath("./tbody/tr")[1][-1].text = "Consolidated"
    lines = _parse(doc, expected)
    out = items.extract(lines)
    assert out["total_assets"] == expected["items"]["total_assets"]
    assert out["ytd_revenue"] == expected["items"]["ytd_revenue"]
    assert out["ytd_operating_profit"] == expected["items"]["ytd_operating_profit"]
    assert set(lines.statement_type) == {"Konsolide"}

    meta_inc.xpath("./tbody/tr")[1][-1].text = "NON-CONSOLIDATED"
    with pytest.warns(UserWarning, match="conflicting statement types"):
        bad = _parse(doc, expected)
    assert bad[AMOUNTS + ["verified_current_tl", "verified_previous_tl"]].isna().all().all()


@pytest.mark.parametrize("existing_parent", [False, True])
@pytest.mark.parametrize("geometry", ["inner_padding", "decorative_sibling", "extra_panel_class", "text_only"])
def test_unrecognized_oci_boundary_withholds_the_parent_share_with_a_warning(geometry, existing_parent):
    # K44: neither the amounts after the boundary nor those before it have a proven block.
    from copy import deepcopy

    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    b = doc.xpath("//body/table[contains(@class,'financial-table')]")[1].find("tbody")
    pl = deepcopy(b[1])
    pl[1].xpath(".//td[1]/div")[0].text = "Dönem Kârının (Zararının) Dağılımı"
    oci = deepcopy(b[1])
    oci[1].xpath(".//td[1]/div")[0].text = "Toplam Kapsamlı Gelirin Dağılımı"
    if geometry == "inner_padding":
        inner_row = oci[1][0].find("tbody/tr")
        while len(inner_row) < 6:
            inner_row.append(lxml.html.fromstring("<td/>"))
    elif geometry == "decorative_sibling":
        oci[1].append(lxml.html.fromstring('<span aria-hidden="true"/>'))
    elif geometry == "extra_panel_class":
        oci[1][0].set("class", "taxonomy-title-panel-decorated")
    elif geometry == "text_only":
        oci[1].remove(oci[1][0])
        oci[1].text = "Toplam Kapsamlı Gelirin Dağılımı"

    def make_owner(cur, prev):
        row = deepcopy(b[2])
        row[1].xpath(".//td[1]/div")[0].text = "Ana Ortaklık Payları"
        for cell, val in zip(row[3:], (cur, prev, None, None)):
            cell.xpath(".//div[not(div)]")[0].text = None if val is None else str(val)
        return row

    b.append(pl)
    if existing_parent:
        b.append(make_owner(42, 32))
    b.extend((oci, make_owner(91, 81)))

    lines = _parse(doc, expected)
    assert items.extract(lines)["total_assets"] == expected["items"]["total_assets"]
    for column in ("current", "previous"):
        with pytest.warns(UserWarning, match="ytd_net_income_parent: unrecognized boundary"):
            assert pd.isna(items.extract(lines, column)["ytd_net_income_parent"])


@pytest.mark.parametrize("known", [True, False])
def test_unrecognized_profit_distribution_heading_is_reported(known):
    from copy import deepcopy

    data, expected = _case("B24-T-k")
    doc = lxml.html.fromstring(data)
    b = doc.xpath("//body/table[contains(@class,'financial-table')]")[1].find("tbody")
    opening = deepcopy(b[1])
    opening[1].xpath(".//td[1]/div")[0].text = "Dönem Kârının (Zararının) Dağılımı"
    if not known:
        opening[1][0].set("class", "taxonomy-title-panel-decorated")
    owner = deepcopy(b[2])
    owner[1].xpath(".//td[1]/div")[0].text = "Ana Ortaklık Payları"
    for cell, val in zip(owner[3:], ("42", "32", None, None)):
        cell.xpath(".//div[not(div)]")[0].text = val
    b.extend((opening, owner))
    lines = _parse(doc, expected)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        value = items.extract(lines)["ytd_net_income_parent"]
    assert value == 42 if known else pd.isna(value)
    assert known != any("unrecognized boundary" in str(w.message) for w in caught)


@pytest.mark.parametrize("different_proof", [False, True])
def test_tur3_b2_duplicate_copy_order_independent_for_distribution_region_proof(different_proof):
    from copy import deepcopy

    observations = []
    for malformed_first in (False, True):
        data, expected = _case("B24-T-k")
        doc = lxml.html.fromstring(data)
        first = doc.xpath("//body/table[contains(@class,'financial-table')]")[1]
        metadata = first.getprevious()
        body = first.find("tbody")
        body[1][1].xpath(".//td[1]/div")[0].text = "Kar veya Zarar Tablosu"
        start = deepcopy(body[1])
        start[1].xpath(".//td[1]/div")[0].text = "Dönem Kârının (Zararının) Dağılımı"
        owner = deepcopy(body[2])
        owner[1].xpath(".//td[1]/div")[0].text = "Ana Ortaklık Payları"
        for cell, val in zip(owner[3:], (42, 32, None, None)):
            cell.xpath(".//div[not(div)]")[0].text = None if val is None else str(val)
        body.extend((start, owner))

        other, other_meta = deepcopy(first), deepcopy(metadata)
        if different_proof:
            other.find("tbody")[-2][0].text = "FİHRİST"
        if malformed_first:
            metadata.addprevious(other_meta)
            metadata.addprevious(other)
        else:
            first.addnext(other)
            first.addnext(other_meta)

        if different_proof:
            with pytest.warns(UserWarning, match="conflicting duplicate income tables"):
                lines = _parse(doc, expected)
        else:
            lines = _parse(doc, expected)
        assert items.extract(lines)["total_assets"] == expected["items"]["total_assets"]
        vals = tuple(
            None if pd.isna(items.extract(lines, col)["ytd_net_income_parent"]) else items.extract(lines, col)["ytd_net_income_parent"]
            for col in ("current", "previous")
        )
        observations.append(vals)

    assert observations[0] == observations[1]
    assert observations[0] == ((None, None) if different_proof else (42.0, 32.0))
