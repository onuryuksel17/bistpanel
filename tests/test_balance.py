import pandas as pd
import pytest

from bistpanel.kap import html, items, legacy


def test_html_balance_audit(html_statement):
    lines = html.parse_bytes(html_statement, "ABCDE_123456_2025_2.xls")
    before = lines.copy()
    assert items.check_balance(lines).empty
    row = items.check_balance(lines, include_ok=True).iloc[0]
    assert row.total_liabilities == 400_000
    assert row.status == "ok" and row.difference == 0
    pd.testing.assert_frame_equal(lines, before)


def test_balance_tolerance_and_missing(html_statement):
    lines = html.parse_bytes(html_statement, "ABCDE_123456_2025_2.xls")
    equity = lines.label == "TOPLAM ÖZKAYNAKLAR"
    lines.loc[equity, "current"] = 590_000
    assert items.check_balance(lines, tol=0.01).empty
    problem = items.check_balance(lines, tol=0.009).iloc[0]
    assert problem.status == "mismatch" and problem.difference == 10_000
    unknown = lines.loc[~equity].assign(notification_id=999999)
    problems = items.check_balance(pd.concat([lines, unknown]), tol=0)
    assert problems.status.tolist() == ["mismatch", "missing"]
    assert pd.isna(problems.iloc[1].difference)
    with pytest.raises(ValueError, match="tol"):
        items.check_balance(lines, tol=-1)


def test_legacy_balance(legacy_xlsx):
    lines = legacy.parse_bytes(legacy_xlsx, "MT_ABCDE.xls")
    row = items.check_balance(lines, include_ok=True).iloc[0]
    assert row.status == "ok" and row.total_liabilities == 400


def test_explicit_liabilities_and_conflicting_totals(html_statement):
    lines = html.parse_bytes(html_statement, "ABCDE_123456_2025_2.xls")
    total = lines.iloc[[0]].assign(section="balance", label="TOPLAM YÜKÜMLÜLÜKLER", current=400_000)
    assert items.check_balance(pd.concat([lines, total])).empty
    bad = pd.concat([lines, total.assign(current=450_000)])
    assert items.check_balance(bad).status.item() == "conflict"
