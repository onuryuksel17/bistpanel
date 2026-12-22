"""Synthetic nested KAP tables. Expected TL amounts come from the fixture, never the parser."""

import json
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
