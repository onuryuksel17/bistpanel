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
    for col, key in (("current", "items"), ("previous", "previous")):
        values = items.extract(lines, col)
        assert {k: v for k, v in values.items() if pd.notna(v)} == expected[key]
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
