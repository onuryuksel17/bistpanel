"""Independent A11 regression cases. Run with the candidate's src on PYTHONPATH."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

import pytest
from lxml import html as dom

from bistpanel.kap import html, items

ROOT = Path(os.environ.get("SYNTHETIC_KAP_HTML", Path(html.__file__).resolve().parents[3] / "tests/fixtures/kap_html"))
CASES = sorted(path.parent.name for path in ROOT.glob("*/expected.json"))
AMOUNTS = ["current", "previous", "current_3m", "previous_3m"]


def _fixture(name="B24-T-k"):
    path = ROOT / name
    expected = json.loads((path / "expected.json").read_text(encoding="utf-8"))
    assert expected["synthetic"] is True
    return dom.fromstring((path / "skeleton.html").read_bytes()), expected


def _parse(doc, spec):
    return html.parse_bytes(dom.tostring(doc, encoding="utf-8"), spec["file_name"])


def _rows(doc, nth=1):
    tables = doc.xpath('//body/table[@class="financial-table"]')
    table = tables[nth]
    meta = table.getprevious()
    return meta.xpath("./tbody/tr"), table.xpath("./tbody/tr")


def _blank(lines, cols=("current", "previous")):
    assert not lines.empty, "numeric input must yield an explicit rejection"
    for col in cols:
        assert lines[col].isna().all()
        if col in ("current", "previous"):
            assert lines[f"verified_{col}_tl"].isna().all()
            reasons = lines[f"{col}_tl_status"].dropna()
            assert len(reasons) and not reasons.eq("ok").any()
            assert reasons.ne("missing").any(), "observed but unverified is not the same as absent"


def test_matrix_is_complete():
    assert len(CASES) == 56


@pytest.mark.parametrize("name", CASES)
def test_reconcile_reported_and_standardized_values(name):
    doc, spec = _fixture(name)
    lines = _parse(doc, spec)
    assert not lines.empty
    for key in ("statement_type", "year", "quarter"):
        assert lines[key].eq(spec[key]).all()
    assert lines.unit.eq({"TL": 1, "1.000 TL": 1000, "1.000.000 TL": 1000000}[spec["unit"]]).all()
    assert set(lines.section) <= {"balance", "income", "cashflow"}
    for col, key in (("current", "items"), ("previous", "previous")):
        found = items.extract(lines, value_col=col)
        assert {k: found[k] for k in spec[key]} == spec[key]
    for check in spec["checks"]:
        match = lines[lines.section.eq(check["section"]) & lines.label.eq(check["label"])]
        assert len(match) == 1
        row = match.iloc[0]
        assert row[AMOUNTS].dropna().tolist() == check["tl"]
        for col in ("current", "previous"):
            assert row[f"verified_{col}_tl"] == row[col]
        if len(check["tl"]) == 4:
            assert row.current_3m_start == spec["current_3m_start"]
            assert row.current_3m_end == spec["current_3m_end"]


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("change", ["currency", "missing", "span"])
def test_balance_cannot_reuse_other_tables_units_or_read_shifted_amounts(name, change):
    doc, spec = _fixture(name)
    (unit, _), rows = _rows(doc, 0)
    if change == "currency":
        unit[-1].text = "1.000 USD"
    elif change == "missing":
        unit.getparent().remove(unit)
    else:
        rows[0][0].set("colspan", "4")
    result = _parse(doc, spec)
    _blank(result[result.section.eq("balance")])


def test_adjacent_tables_can_report_distinct_local_scales():
    doc, spec = _fixture()
    for nth, scale in enumerate(("1.000.000 TL", "TL", "1.000 TL")):
        (unit, _), _ = _rows(doc, nth)
        unit[-1].text = scale
    result = _parse(doc, spec)
    for col, key in (("current", "items"), ("previous", "previous")):
        got = items.extract(result, value_col=col)
        assert got["total_assets"] == spec[key]["total_assets"] * 1_000_000
        assert got["ytd_operating_profit"] == spec[key]["ytd_operating_profit"]
        assert got["ytd_cfo"] == spec[key]["ytd_cfo"] * 1000


@pytest.mark.parametrize("change", ["after_scope", "indented", "footer", "note", "nonadjacent"])
def test_relocated_unit_never_borrows_tl(change):
    doc, spec = _fixture()
    (unit, scope), rows = _rows(doc)
    unit[-1].text = "1.000 TL"
    if change == "after_scope":
        scope.addnext(unit)
    elif change == "indented":
        unit.insert(0, dom.fromstring("<td></td>"))
    elif change == "footer":
        rows[-1].addnext(unit)
    elif change == "note":
        unit.getparent().remove(unit)
        rows[2][2][0][0].text = "Sunum Para Birimi: 1.000 TL"
    else:
        rows[0].getparent().getparent().addprevious(dom.fromstring("<table><tr><td>Ek</td></tr></table>"))
    result = _parse(doc, spec)
    income = result[result.section.eq("income")]
    if change in ("after_scope", "indented") and income.current.notna().any():
        assert items.extract(result)["ytd_operating_profit"] == spec["items"]["ytd_operating_profit"] * 1000
    else:
        _blank(income)


@pytest.mark.parametrize("where", ["before_title", "after_title", "in_run", "shifted", "duplicate", "inline"])
def test_visible_foreign_declaration_vetoes_tl(where):
    doc, spec = _fixture()
    (unit, _), rows = _rows(doc)
    veto = deepcopy(unit)
    veto[-1].text = "USD"
    if where == "shifted":
        veto.insert(0, dom.fromstring("<td/>"))
    if where == "inline":
        veto[0].text = "SUNUM PARA BİRİMİ: USD"
        veto.remove(veto[-1])
    if where == "duplicate":
        unit.addnext(veto)
    else:
        rows[{"before_title": 0, "in_run": 2}.get(where, 1)].addnext(veto)
    result = _parse(doc, spec)
    _blank(result[result.section.eq("income")])


@pytest.mark.parametrize("where", ["other_section", "indented", "other_table", "inline"])
def test_solo_and_consolidated_must_not_merge(where):
    doc, spec = _fixture()
    (_, scope), _ = _rows(doc)
    scope[-1].text = "Konsolide Olmayan"
    if where == "indented":
        scope.insert(0, dom.fromstring("<td/>"))
    elif where == "other_table":
        table = dom.fromstring("<table><tbody></tbody></table>")
        scope.getparent().getparent().addprevious(table)
        table[0].append(scope)
    elif where == "inline":
        scope[0].text = "FİNANSAL TABLO NİTELİĞİ: KONSOLİDE OLMAYAN"
        scope.remove(scope[-1])
    result = _parse(doc, spec)
    _blank(result)
    assert result[["current_3m", "previous_3m"]].isna().all().all()


@pytest.mark.parametrize("variant", ["reversed", "colspan", "rowspan", "indented", "second_header", "amount_span", "note_span"])
def test_header_or_row_geometry_must_match_visible_periods(variant):
    doc, spec = _fixture()
    _, rows = _rows(doc)
    hdr = rows[0]
    if variant in {"reversed", "second_header"}:
        if variant == "second_header":
            hdr = deepcopy(hdr)
            rows[1].addnext(hdr)
        hdr[1].addprevious(hdr[2])
    elif variant == "colspan":
        hdr[1].set("colspan", "2")
    elif variant == "rowspan":
        rows[1][0].set("rowspan", "8")
    elif variant == "indented":
        hdr.insert(0, dom.fromstring("<td/>"))
    else:
        rows[4][3 if variant == "amount_span" else 2].set("colspan", "2")
    result = _parse(doc, spec)
    profit = result[result.label.eq("ESAS FAALİYET KARI (ZARARI)")]
    _blank(profit)


@pytest.mark.parametrize("idx", [1, 2, 3, 4])
def test_ordinal_name_cannot_override_wrong_date_range(idx):
    doc, spec = _fixture()
    _, rows = _rows(doc)
    rows[0][idx].xpath(".//br")[0].tail = "01.02.2097 - 31.03.2097"
    result = _parse(doc, spec)
    _blank(result[result.section.eq("income")], [AMOUNTS[idx - 1]])


@pytest.mark.parametrize("name", ["E34-B", "F34-B", "K34-M"])
@pytest.mark.parametrize("variant", ["dimension", "span", "stale_date", "rowspan"])
def test_total_cannot_be_replaced_by_tp_or_yp_or_stale_balance(name, variant):
    doc, spec = _fixture(name)
    _, rows = _rows(doc, 0)
    if variant == "dimension":
        rows[1][2].addprevious(rows[1][3])
    elif variant == "span":
        rows[1][0].set("colspan", "2")
    elif variant == "stale_date":
        rows[0][1].xpath(".//br")[0].tail = "31.12.2093"
    else:
        rows[0][0].set("rowspan", "3")
    result = _parse(doc, spec)
    _blank(result[result.section.eq("balance")], ["current"])
