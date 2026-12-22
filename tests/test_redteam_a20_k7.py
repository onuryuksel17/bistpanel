"""A20 independent, offline financial-reader contract (K7; no real filings).

IDs include K7 cluster/skeleton and rule. A missing/foreign/contradictory claim
is not a benign spelling variant. A visible observed amount must be withheld
with a reason; silently dropping the input or always yielding NA is not success.
Run: python -m pytest -q tests/test_redteam_a20_k7.py tests/test_redteam_k1_layouts.py
"""
from __future__ import annotations

import json
import re
import unicodedata
import warnings
from copy import deepcopy
from pathlib import Path

import pandas as pd
import pytest
from lxml import html as dom

from bistpanel.kap import html, items

ROOT = Path(__file__).resolve().parent / "fixtures" / "kap_html"
NAMES = """A22-B A22-M A22-T-k A22-T-s A24-B A24-M A24-T-k A24-T-s A32-B A32-T A34-B A34-T
AD22-B AD22-T AD24-B AD24-T AD32-B B22-B B22-M B22-T-k B22-T-s B24-B B24-M B24-T-k B24-T-s
B32-B B32-T B34-B B34-T BD22-B BD22-T BD24-T BD34-T E22-B E24-B E32-B E34-B F22-B F22-T
F24-B F24-M F24-T F32-B F34-B K22-B-k K22-B-s K22-T K24-B-k K24-B-s K24-M K32-B K34-M
S22-T S24-T S32-T S34-T""".split()
SCALE = {"TL": 1, "1.000 TL": 1000, "1.000.000 TL": 1_000_000}
AMOUNTS = ("current", "previous", "current_3m", "previous_3m")


def cluster(name):
    return re.sub(r"-[ks]$", "", name)


def case_id(name):
    return f"K7_{cluster(name)}__{name}"


def _load(name):
    p = ROOT / name
    spec = json.loads((p / "expected.json").read_text(encoding="utf-8"))
    assert spec["synthetic"] is True
    return dom.fromstring((p / "skeleton.html").read_bytes()), spec


def _run(doc, spec):
    return html.parse_bytes(dom.tostring(doc, encoding="utf-8"), spec["file_name"])


def _check(spec, section):
    for check in spec["checks"]:
        if check["section"] == section:
            return check
    # General two-column skeletons give revenue in the long-form item oracle
    # rather than repeating it in the shorter list of physical-row checks.
    assert section == "income"
    return {"section": "income", "label": "Hasılat",
            "tl": [spec["items"]["ytd_revenue"], spec["previous"]["ytd_revenue"]]}


def _table(doc, check):
    """Locate by a known physical data row, never an assumed table position."""
    tables = doc.xpath('//body/table[@class="financial-table"]')
    matches = [t for t in tables if any(
        r[1].text_content().strip() == check["label"]
        for r in t.xpath('./tbody/tr[contains(@class,"data-input-row")]')
    )]
    assert len(matches) == 1, check
    return matches[0]


def _nfc(s):
    return unicodedata.normalize("NFC", s)


def _seen(lines, check):
    assert not lines.empty, "input with observed numeric cells vanished"
    found = lines.loc[lines.section.eq(check["section"]) & lines.label.map(_nfc).eq(check["label"])]
    assert not found.empty, f"observed {check['section']} / {check['label']} vanished"
    return found


def _good(lines, check, factor=1):
    rows = _seen(lines, check)
    assert len(rows) == 1
    r = rows.iloc[0]
    for col, v in zip(AMOUNTS, check["tl"]):
        assert r[col] == pytest.approx(v * factor, rel=1e-12), col
        if col in AMOUNTS[:2]:
            assert r[f"verified_{col}_tl"] == r[col]
            assert r[f"{col}_tl_status"] == "ok"


def _withheld(lines, check, cols):
    found = _seen(lines, check)
    for col in cols:
        assert found[col].isna().all(), (check["label"], col, found[col].tolist())
        if col in AMOUNTS[:2]:
            assert found[f"verified_{col}_tl"].isna().all(), col
            status = found[f"{col}_tl_status"]
            assert status.notna().all() and not status.isin(["", "ok", "missing"]).any(), status


def _meta(table):
    header = table.getprevious()
    assert header.get("class") == "financial-header-table"
    rows = header.xpath("./tbody/tr")
    assert len(rows) == 2 and "Para Birimi" in rows[0].text_content()
    return rows


def test_k7_expected_manifest_50_clusters_56_independent_skeletons():
    assert len(NAMES) == len(set(NAMES)) == 56
    assert len({cluster(name) for name in NAMES}) == 50
    assert {p.parent.name for p in ROOT.glob("*/expected.json")} == set(NAMES)
    assert {p.parent.name for p in ROOT.glob("*/skeleton.html")} == set(NAMES)


@pytest.mark.parametrize("name", NAMES, ids=case_id)
def test_clean_twin_proves_entire_table_and_its_unrelated_neighbours(name):
    doc, spec = _load(name)
    lines = _run(doc, spec)
    for check in spec["checks"]:
        _good(lines, check)
    _good(lines, _check(spec, "income"))


@pytest.mark.parametrize("name", NAMES, ids=case_id)
@pytest.mark.parametrize("bad", ["missing", "USD", "EUR"])
def test_local_income_unit_without_unique_tl_cannot_borrow_neighbours(name, bad):
    doc, spec = _load(name)
    inc = _check(spec, "income")
    unit, _ = _meta(_table(doc, inc))
    if bad == "missing":
        unit.getparent().remove(unit)
    else:
        unit[1].text = f"1.000 {bad}"
    lines = _run(doc, spec)
    _withheld(lines, inc, AMOUNTS[:len(inc["tl"])])
    _good(lines, _check(spec, "balance"))
    _good(lines, _check(spec, "cashflow"))


@pytest.mark.parametrize("name", NAMES, ids=case_id)
@pytest.mark.parametrize("bad", ["current_date_wrong", "swap_role_words_only"])
def test_header_claims_inconsistent_with_physical_dates(name, bad):
    doc, spec = _load(name)
    inc = _check(spec, "income")
    header = _table(doc, inc).xpath("./tbody/tr[1]")[0]
    cari, prev = (cell.xpath(".//br")[0] for cell in header[1:3])
    assert "Cari" in cari.getparent().text and "Önceki" in prev.getparent().text
    if bad == "current_date_wrong":
        cari.tail = "01.02.2073 - 31.03.2073"
        cols = ["current"]
    else:
        cari.getparent().text, prev.getparent().text = prev.getparent().text, cari.getparent().text
        cols = ["current", "previous"]
    lines = _run(doc, spec)
    _withheld(lines, inc, cols)
    _good(lines, _check(spec, "balance"))


@pytest.mark.parametrize("name", NAMES, ids=case_id)
def test_two_incompatible_statement_scopes_never_form_one_filing(name):
    doc, spec = _load(name)
    inc = _check(spec, "income")
    _, scope = _meta(_table(doc, inc))
    assert scope[1].text == spec["statement_type"]
    scope[1].text = "Konsolide" if scope[1].text == "Konsolide Olmayan" else "Konsolide Olmayan"
    lines = _run(doc, spec)
    for section in ("income", "balance", "cashflow"):
        check = _check(spec, section)
        _withheld(lines, check, AMOUNTS[:len(check["tl"])])


@pytest.mark.parametrize("name", NAMES, ids=case_id)
@pytest.mark.parametrize("unit", ["BinTL", "TL (Bin)"])
def test_positive_alias_padding_and_nfd_are_not_conflicts(name, unit):
    doc, spec = _load(name)
    inc = _check(spec, "income")
    table = _table(doc, inc)
    header_unit, scope = _meta(table)
    header_unit[1].text = unit
    header_unit.append(dom.fromstring("<td/>"))
    scope[0].text = unicodedata.normalize("NFD", scope[0].text)
    for node in table.xpath("./tbody/tr[@class='abstract-row']//div[not(*)]"):
        if node.text:
            node.text = unicodedata.normalize("NFD", node.text)
    lines = _run(doc, spec)
    _good(lines, inc, 1000 / SCALE[spec["unit"]])
    _good(lines, _check(spec, "balance"))


@pytest.mark.parametrize("name", NAMES, ids=case_id)
def test_empty_cell_and_recognized_alias_must_not_hide_explicit_eur(name):
    doc, spec = _load(name)
    inc = _check(spec, "income")
    unit, _ = _meta(_table(doc, inc))
    unit[1].text = "BinTL"
    unit.append(dom.fromstring("<td/>"))
    unit.append(dom.fromstring("<td>EUR</td>"))
    lines = _run(doc, spec)
    _withheld(lines, inc, AMOUNTS[:len(inc["tl"])])
    _good(lines, _check(spec, "balance"))


def _income_row(table, label):
    candidates = [r for r in table.xpath('./tbody/tr[contains(@class,"data-input-row")]')
                  if r[1].text_content().strip() == label]
    assert len(candidates) == 1, label
    return candidates[0]


@pytest.mark.parametrize("duplicate", [False, True], ids=["legitimate_footnote", "conflicting_footnote"])
def test_K7_B24_T__B24_T_k_footnote_does_not_resolve_conflicting_operating_profit(duplicate):
    doc, spec = _load("B24-T-k")
    table = _table(doc, _check(spec, "income"))
    original = _income_row(table, "ESAS FAALİYET KARI (ZARARI)")
    target = deepcopy(original) if duplicate else original
    title = target[1].xpath(".//div[text()]")[0]
    title.append(dom.fromstring("<sup>3</sup>"))
    if duplicate:
        numbers = [n for n in target[3].iter() if n.text and n.text.strip()]
        assert len(numbers) == 1
        numbers[0].text = "19.321"
        original.addnext(target)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        lines = _run(doc, spec)
        out = items.extract(lines)
    assert out["total_assets"] == spec["items"]["total_assets"]
    if duplicate:
        assert pd.isna(out["ytd_operating_profit"])
        assert any("ytd_operating_profit" in str(w.message) for w in seen), [str(w.message) for w in seen]
    else:
        assert out["ytd_operating_profit"] == spec["items"]["ytd_operating_profit"]


@pytest.mark.parametrize("reverse", [False, True], ids=["revenue_first", "profit_first"])
def test_K7_B24_T__B24_T_k_disjoint_profit_tables_are_not_a_complete_filing(reverse):
    doc, spec = _load("B24-T-k")
    first = _table(doc, _check(spec, "income"))
    meta = first.getprevious()
    second = deepcopy(first)
    first.addnext(second)
    second.addprevious(deepcopy(meta))
    labels = ["Hasılat", "ESAS FAALİYET KARI (ZARARI)"]
    if reverse:
        labels.reverse()
    for table, kept in zip((first, second), labels):
        _income_row(table, kept)
        for tr in table.xpath('./tbody/tr[contains(@class,"data-input-row")]'):
            if tr[1].text_content().strip() != kept:
                tr.getparent().remove(tr)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        lines = _run(doc, spec)
        out = items.extract(lines)
    assert out["total_assets"] == spec["items"]["total_assets"], "unrelated signed balance must still work"
    pair = [out["ytd_revenue"], out["ytd_operating_profit"]]
    assert not all(pd.notna(v) for v in pair), "two incomplete physical tables spliced into a false pair"
    for key in ("ytd_revenue", "ytd_operating_profit"):
        assert pd.isna(out[key]) or out[key] == spec["items"][key]
    if all(pd.isna(v) for v in pair):
        observed = lines[lines.section.eq("income")]
        assert seen or (not observed.empty and observed.current_tl_status.notna().all()
                        and not observed.current_tl_status.isin(["missing", "", "ok"]).any())
