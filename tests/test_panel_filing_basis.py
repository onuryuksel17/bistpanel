"""Whole statement selection and guarded, calendar-period arithmetic. All inputs are fictitious."""
from itertools import permutations

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import html, items


def row(year, q, ytd, nid, **kw):
    end = panel.quarter_end(year, q)
    # Invented immutable notes, scopes, release times and accounting intervals.
    return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": year, "quarter": q,
            "source": "kap_html", "notification_id": nid, "statement_type": "Konsolide",
            "source_file": f"FICT_{nid}", "published": (end + pd.Timedelta(days=28)).strftime("%d.%m.%Y 13:00:00"),
            "period_start": f"{year}-01-01", "period_end": end.strftime("%Y-%m-%d"),
            "measurement_basis": "TRY:nominal", "comparison_scope": "FICT:group-perimeter-A", "comparison_ref": f"fiction-{nid}#reporting-note",
            "total_assets": 200.0, "ytd_revenue": ytd, **kw}


def result(*rows):
    return panel.quarterly_panel(pd.DataFrame(rows)).set_index(["year", "quarter"])


def test_latest_actual_same_day_wins_as_one_whole_filing_in_every_order():
    old = row(2024, 1, 7., 1, cash=2., total_assets=100., published="19.04.2024 10:00:01")
    new = row(2024, 1, np.nan, 2, published="19.04.2024 10:00:02")
    for order in permutations([old, new]):
        win = result(*order).iloc[0]
        assert win.total_assets == 200
        assert win[["q_revenue", "cash"]].isna().all()
        assert win.published == pd.Timestamp("2024-04-19")


@pytest.mark.parametrize("change", [
    {"published": ""}, {"published": "29.05.2024"}, {"published": "28.04.2024 13:00:00"},
    {"statement_type": "Solo"}, {"statement_type": None}, {"statement_type": "unknown"},
    {"notification_id": 1}, {"source": "unrecognized_source"},
])
def test_unprovable_revision_or_competing_scope_fails_in_either_order(change):
    old = row(2024, 1, 7., 1, cash=2., total_assets=100.)
    new = row(2024, 1, np.nan, 2, **{"published": "29.04.2024 13:00:00", **change})
    for order in permutations([old, new]):
        with pytest.raises(ValueError):
            result(*order)


def test_primary_whole_filing_wins_over_previous_column_without_backfill():
    primary = row(2024, 1, np.nan, 11)
    secondary = row(2024, 1, 7., 99, source="kap_legacy_previous", published="")
    win = result(secondary, primary).iloc[0]
    assert win.total_assets == 200 and pd.isna(win.q_revenue)


def test_default_future_or_superseded_median_does_not_rewrite_winning_report():
    # 667x: the opt-in median heuristic would rescale it, an exact 1,000x step would be screened (K49).
    a = row(2024, 1, 7., 11, paid_in_capital=1.5, published="01.05.2024 12:00:00")
    other = [row(2024, 1, 7., k, paid_in_capital=1000., published=f"{k:02}.04.2024 12:00:00") for k in [1, 2]]
    future = [row(2024, q, 7., 20 + q, paid_in_capital=1000.) for q in [2, 3, 4]]
    expected = result(a).iloc[0]
    assert expected.q_revenue == 7
    pd.testing.assert_series_equal(result(*other, a, *future).iloc[0], expected)


def test_original_schema_keeps_q1_but_q4_filename_is_not_proof_of_a_full_year():
    xs = [row(2024, q, 100. * q, q) for q in range(1, 5)]
    for x in xs:
        for key in ("period_start", "period_end", "measurement_basis", "comparison_scope", "comparison_ref"):
            del x[key]
    p = result(*xs)
    assert p.q_revenue.iloc[0] == 100 and pd.isna(p.ttm_revenue.iloc[-1])
    assert p.q_revenue.iloc[1:].isna().all()


def test_q2_uses_same_h1_purchasing_power_only_when_filing_evidence_agrees():
    q1 = row(2024, 1, 100., 1, measurement_basis="TRY:2024-03-31")
    h1 = row(2024, 2, 260., 2, measurement_basis="TRY:2024-06-30")
    assert pd.isna(result(q1, h1).q_revenue.iloc[-1])
    restated_q1 = {**q1, "ytd_revenue": 120., "measurement_basis": "TRY:2024-06-30",
                   "published": "01.07.2024 18:00:00", "notification_id": 3, "source_file": "FICT_3", "comparison_ref": "revision-3#p4"}
    for order in permutations([q1, restated_q1, h1]):
        assert result(*order).q_revenue.iloc[-1] == 140


@pytest.mark.parametrize("change", [
    {"period_start": None}, {"period_start": "2024-04-01"}, {"period_end": "2024-05-31"},
    {"statement_type": "Solo"}, {"statement_type": "unknown"}, {"published": ""},
    {"measurement_basis": ""}, {"measurement_basis": "TRY"}, {"measurement_basis": True}, {"comparison_scope": "FICT:another-perimeter"}, {"comparison_scope": None},
    {"measurement_basis": "TRY:2034-12-31"}, {"comparison_ref": ""}, {"comparison_ref": True}, {"comparison_ref": "just-a-filename.xls"},
])
def test_each_quarter_operand_needs_actual_documented_basis_scope_and_interval(change):
    left = row(2024, 1, 100., 1)
    right = row(2024, 2, 260., 2, **change)
    assert pd.isna(result(left, right).q_revenue.iloc[-1])


def test_later_available_comparative_cannot_enter_an_earlier_publication():
    left = row(2024, 1, 120., 1, published="30.07.2024 13:00:00")
    right = row(2024, 2, 260., 2, published="28.07.2024 13:00:00")
    assert pd.isna(result(left, right).q_revenue.iloc[-1])


@pytest.mark.parametrize("key", ["measurement_basis", "period_end", "comparison_ref", "comparison_scope", "statement_type", "published"])
def test_alternative_ttm_requires_evidence_for_every_operand(key):
    xs = [row(2023, 1, 100., 1), row(2023, 4, 500., 2), row(2024, 1, 130., 3)]
    assert result(*xs).ttm_revenue.iloc[-1] == 530
    for i in range(3):
        ys = [{**x} for x in xs]
        ys[i][key] = None
        assert pd.isna(result(*ys).ttm_revenue.iloc[-1])


def test_rolling_four_reported_quarters_require_one_common_basis_not_just_each_quarter():
    def rq(n, q, year):
        return {"reported_q_revenue": float(n), "reported_revenue_method": "reported_3m",
                "current_3m_start": f"{year}-{q * 3 - 2:02}-01", "current_3m_end": panel.quarter_end(year, q).strftime("%Y-%m-%d")}
    xs = [row(2023, 3, np.nan, 1, **rq(10, 3, 2023)), row(2023, 4, np.nan, 2, **rq(20, 4, 2023)),
          row(2024, 1, 30., 3), row(2024, 2, np.nan, 4, **rq(40, 2, 2024))]
    assert result(*xs).ttm_revenue.iloc[-1] == 100
    for i in range(4):
        ys = [{**x} for x in xs]
        ys[i]["measurement_basis"] = "TRY:2020-03-31"
        p = result(*ys)
        assert p.q_revenue.tolist() == [10, 20, 30, 40]
        assert pd.isna(p.ttm_revenue.iloc[-1])


def test_direct_reported_3m_from_dated_html_lines_to_panel_or_zero():
    raw = ("<table><tr><td>Sunum Para Birimi</td><td>TL</td></tr>"
           "<tr><td>Finansal Tablo Niteliği</td><td>Konsolide</td></tr>"
           "<tr><td></td><td>Finansal Durum Tablosu</td></tr>"
           "<tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>200</td><td>180</td></tr>"
           "<tr><td></td><td>Kar veya Zarar Tablosu</td></tr>"
           "<tr><td></td><td>Kalem</td><td>Dipnot</td><td>Cari Dönem 01.01.2024-30.06.2024</td>"
           "<td>Önceki Dönem</td><td>Cari Dönem 01.04.2024-30.06.2024</td><td>Önceki Dönem</td></tr>"
           "<tr><td></td><td>Hasılat</td><td></td><td>260</td><td>195</td><td>AMOUNT</td><td>99</td></tr></table>")
    for amount in (0, 140):
        lines = html.parse_bytes(raw.replace("AMOUNT", str(amount)).encode(), "FICT_77_2024_2.xls")
        # Isolate the items→panel contract from the separate dated-header parser test.
        lines = lines.assign(current_3m_start="2024-04-01", current_3m_end="2024-06-30")
        p = panel.quarterly_panel(items.from_html(lines))
        assert p.q_revenue.item() == amount


def test_conflicting_direct_revenue_lines_do_not_choose_an_arbitrary_one(html_statement):
    lines = html.parse_bytes(html_statement, "FICT_77_2024_2.xls")
    rev = lines.loc[lines.label.eq("Hasılat")].assign(current_3m=987., row=999.)
    for x in [pd.concat([lines, rev], ignore_index=True), pd.concat([rev, lines], ignore_index=True)]:
        p = panel.quarterly_panel(items.from_html(x))
        assert pd.isna(p.q_revenue.item())


def test_net_income_alt_never_switches_parent_and_total_between_terms():
    xs = [row(2023, 1, 100., 1, ytd_net_income_parent=10.),
          row(2023, 4, 500., 2, ytd_net_income=100.),
          row(2024, 1, 130., 3, ytd_net_income_parent=13.)]
    assert pd.isna(result(*xs).ttm_net_income.iloc[-1])


def test_no_missing_finance_component_or_stale_working_capital_in_cross_filing_ttm():
    xs = []
    for y, q, nid in [(2022, 4, 1), (2023, 1, 2), (2024, 1, 3), (2024, 4, 4), (2025, 1, 5)]:
        xs.append(row(y, q, 20., nid, ytd_pretax_income=20., ytd_fin_income=1.,
                      ytd_fin_expense=-2., ytd_depreciation=10., current_assets=50.,
                      cash=0., current_liabilities=8., st_debt=0., tax_payable=0.))
    xs[2]["ytd_fin_income"] = np.nan
    p = result(*xs)
    # Prior 2023 FY absent; a 2022 balance sheet cannot substitute for the missing FY
    # needed to reconstruct the 2024 Q1 WC operand of the alternative identity.
    assert pd.isna(p.ttm_dep_plus_wc.iloc[-1])
    assert pd.isna(p.ttm_ebit.iloc[-1])


def test_missing_working_capital_comparability_does_not_resurrect_through_balance_sheet():
    q1 = row(2024, 1, 100., 1, current_assets=50., current_liabilities=12., ytd_depreciation=6.)
    fy = row(2023, 4, 170., 2, current_assets=10., current_liabilities=10., ytd_depreciation=30.,
             measurement_basis="TRY:2023-12-31")
    assert not result(fy, q1).wc_from_balance_sheet.iloc[-1]


def test_as_of_masks_unproved_basis_and_late_comparatives_but_accepts_proved_ones():
    xs = [row(2024, 1, 100., 1, measurement_basis="TRY:2024-03-31"),
          row(2024, 2, 260., 2, measurement_basis="TRY:2024-06-30"),
          row(2024, 1, 120., 3, measurement_basis="TRY:2024-06-30")]
    d = pd.DataFrame(xs).assign(unit_to_tl=1.)
    times = {1: "2024-04-28T13:00:00", 2: "2024-07-28T13:00:00", 3: "2024-07-29T13:00:00"}
    for cutoff in ["2024-07-28T13:00:00", "2024-07-29T13:00:00"]:
        assert pd.isna(panel.quarterly_panel_as_of(d, times, cutoff).q_revenue.iloc[-1])
    times[3] = "2024-07-27T13:00:00"
    assert panel.quarterly_panel_as_of(d, times, "2024-07-28T13:00:00").q_revenue.iloc[-1] == 140


@pytest.mark.parametrize("field,value", [("quarter", 0), ("quarter", 5), ("year", 2024.5), ("quarter", True)])
def test_bad_period_cannot_be_reindexed_into_another_period(field, value):
    r = row(2024, 1, 100., 1)
    r[field] = value
    with pytest.raises(ValueError):
        result(r)



@pytest.mark.parametrize("dates", [(None, None), ("2024-01-01", "2024-06-30"), ("2023-04-01", "2023-06-30"), ("2024-04-02", "2024-06-30")])
def test_position_alone_is_not_a_reported_quarter_in_html(dates, html_statement):
    lines = html.parse_bytes(html_statement, "FICT_88_2024_2.xls").assign(current_3m_start=dates[0], current_3m_end=dates[1])
    p = panel.quarterly_panel(items.from_html(lines))
    assert pd.isna(p.q_revenue.item())


@pytest.mark.parametrize("unit", [None, True, 0, -1, 2])
def test_direct_amount_needs_valid_local_tl_unit(unit, html_statement):
    lines = html.parse_bytes(html_statement, "FICT_88_2024_2.xls").assign(
        unit=unit, current_3m_start="2024-04-01", current_3m_end="2024-06-30")
    assert pd.isna(panel.quarterly_panel(items.from_html(lines)).q_revenue.item())


def test_q1_disagreement_between_reported_quarter_and_ytd_not_used_for_either_term():
    q1 = row(2024, 1, 100., 1, reported_q_revenue=90., reported_revenue_method="reported_3m",
             current_3m_start="2024-01-01", current_3m_end="2024-03-31")
    h1 = row(2024, 2, 260., 2)
    assert result(q1, h1).q_revenue.isna().all()


@pytest.mark.parametrize("mode", ["source-row", "two-scopes", "one-unknown-scope", "issuer", "period"])
def test_ambiguous_html_long_source_fails_before_financial_rows_are_aggregated(mode, html_statement):
    lines = html.parse_bytes(html_statement, "FICT_88_2024_2.xls")
    if mode == "source-row":
        div = lines.loc[lines.label.eq("Ödenen Temettüler")]
        lines = pd.concat([lines, div], ignore_index=True)
    elif "scope" in mode:
        lines.loc[lines.section.eq("cashflow"), "statement_type"] = "Solo" if mode == "two-scopes" else None
    else:
        lines.loc[lines.section.eq("cashflow"), "codes" if mode == "issuer" else "quarter"] = "ELSE" if mode == "issuer" else 1
    with pytest.raises(ValueError):
        items.from_html(lines)


@pytest.mark.parametrize("field,value", [("code", "ANOTHER"), ("statement_type", "Solo"), ("year", 2024), ("published", "01.01.2050 13:00:00"), ("row", None)])
def test_ambiguous_legacy_long_source_fails_before_grouping(field, value, legacy_xlsx):
    from bistpanel.kap import legacy

    lines = legacy.parse_bytes(legacy_xlsx, "fiction.zip::MT_SYNTH.xls")
    if field == "row":
        lines = pd.concat([lines, lines.loc[lines.section.eq("cashflow")]], ignore_index=True)
    else:
        lines.loc[lines.section.eq("cashflow"), field] = value
    with pytest.raises(ValueError):
        items.from_legacy(lines)


def test_legacy_previous_amount_dates_from_original_or_is_undated(legacy_xlsx):
    from bistpanel.kap import legacy

    lines = legacy.parse_bytes(legacy_xlsx, "fiction.zip::MT_SYNTH.xls")
    historical = items.from_legacy(lines)
    comp = historical.loc[historical.source.eq("kap_legacy_previous") & historical.quarter.eq(4)]
    p = panel.quarterly_panel(comp)
    assert p.total_assets.item() == 900 and p.published.item() == pd.Timestamp("2009-04-30")
    old = panel.quarterly_panel(comp.assign(published=""))
    assert old.total_assets.item() == 900 and pd.isna(old.published.item())


def test_conflicting_explicit_reporting_perimeters_are_not_revisions_in_either_api():
    a = row(2024, 1, 100., 1)
    b = row(2024, 1, 110., 2, comparison_scope="FICT:perimeter-B", published="29.04.2024 14:01:00")
    for order in permutations([a, b]):
        with pytest.raises(ValueError):
            result(*order)
        times = {1: "2024-04-28T13:00:00", 2: "2024-04-29T14:01:00"}
        with pytest.raises(ValueError):
            panel.quarterly_panel_as_of(pd.DataFrame(order).assign(unit_to_tl=1.), times, times[2])


@pytest.mark.parametrize("scope", ["Konsolide", "group", "solo", "TRUE", "TRY"])
def test_comparison_perimeter_not_inferred_from_a_generic_scope_or_unit(scope):
    a = row(2024, 1, 100., 1, comparison_scope=scope)
    b = row(2024, 2, 260., 2, comparison_scope=scope)
    assert pd.isna(result(a, b).q_revenue.iloc[-1])


def test_explicit_timestamp_before_reporting_period_ends_cannot_date_direct_amount():
    with pytest.raises(ValueError):
        result(row(2024, 2, 100., 1, published="31.05.2024 23:59:00"))



def test_numeric_notification_aliases_cannot_create_two_revisions():
    a = row(2024, 1, 100., 710001)
    b = row(2024, 1, 110., "0710001", published="29.04.2024 14:01:00")
    with pytest.raises(ValueError):
        result(a, b)
    times = {710001: "2024-04-28T13:00:00", "0710001": "2024-04-29T14:01:00"}
    with pytest.raises(ValueError):
        panel.quarterly_panel_as_of(pd.DataFrame([a, b]).assign(unit_to_tl=1.), times, times["0710001"])


def test_html_source_ordinal_alias_cannot_double_dividend(html_statement):
    lines = html.parse_bytes(html_statement, "FICT_88_2024_2.xls")
    duplicate = lines.loc[lines.label.eq("Ödenen Temettüler")].copy()
    duplicate["row"] = duplicate.row.map(lambda x: f"{x:05}")
    duplicate["notification_id"] = "00088"
    with pytest.raises(ValueError):
        items.from_html(pd.concat([lines, duplicate], ignore_index=True))


@pytest.mark.parametrize("field,value", [("code", "OTHER"), ("quarter", 2)])
def test_standard_notification_id_cannot_silently_move_between_company_periods(field, value):
    a = row(2024, 1, 100., 710001)
    b = row(2024, 1, 110., "0710001")
    b[field] = value
    with pytest.raises(ValueError):
        result(a, b)


def test_winner_lacking_balance_sheet_is_not_completed_from_another_filing():
    a = row(2024, 1, 100., 1)
    b = row(2024, 1, 110., 2, total_assets=np.nan, published="29.04.2024 14:01:00")
    assert panel.quarterly_panel(pd.DataFrame([b, a])).empty


def test_selected_missing_dividend_cannot_be_inferred_from_a_depreciation_line():
    a = row(2024, 1, 100., 1, ytd_depreciation=1., ytd_dividends_paid=7.)
    b = row(2024, 1, 110., 2, ytd_depreciation=1., published="29.04.2024 14:01:00")
    assert pd.isna(result(a, b).q_dividends_paid.item())


@pytest.mark.parametrize("field,value", [("comparison_scope", "FICT:unknown"), ("comparison_scope", "FICT:?"), ("comparison_scope", "FICT:group"),
                                        ("comparison_scope", "?:group-A"), ("comparison_ref", "doc#N/A"), ("comparison_ref", "?#note-2")])
def test_reference_components_cannot_be_placeholders(field, value):
    a, b = row(2024, 1, 100., 1), row(2024, 2, 260., 2)
    a[field] = b[field] = value
    assert pd.isna(result(a, b).q_revenue.iloc[-1])


def _a6_filing(year, q, nid, revenue, release, **changes):
    end = pd.Period(f"{year}Q{q}", freq="Q-DEC").end_time.strftime("%Y-%m-%d")
    return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": year, "quarter": q,
            "source": "kap_legacy", "source_file": f"mock-{nid}", "notification_id": nid,
            "published": pd.Timestamp(release).strftime("%d.%m.%Y %H:%M:%S"), "statement_type": "Konsolide",
            "total_assets": 900., "ytd_revenue": revenue, "unit_to_tl": 1.,
            "period_start": f"{year}-01-01", "period_end": end, "measurement_basis": "TRY:nominal",
            "comparison_scope": "FICT:perimeter-A", "comparison_ref": f"fiction-{nid}#note1", **changes}


def test_snapshot_cannot_retime_a_known_future_revision_before_cutoff():
    a = _a6_filing(2023, 1, 11, 72., "2023-04-25T13:00:00")
    b = _a6_filing(2023, 1, 12, 900., "2023-04-25T17:00:00")
    # The external map disagrees with the revision's own explicitly timestamped row.
    times = {11: "2023-04-25T13:00:00", 12: "2023-04-25T15:00:00"}
    try:
        f = panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, "2023-04-25T16:00:00")
    except ValueError:
        return
    assert f.empty or pd.isna(f.q_revenue.item()) or f.q_revenue.item() == 72.


def test_uppercase_turkish_consolidated_label_is_not_an_unknown_scope():
    ts = "2023-04-25T13:00:00"
    a = _a6_filing(2023, 1, 11, 72., ts, statement_type="KONSOLİDE")
    f = panel.quarterly_panel_as_of(pd.DataFrame([a]), {11: ts}, ts)
    assert f.q_revenue.item() == 72.


@pytest.mark.parametrize("field", ["published", "published_at"])
@pytest.mark.parametrize("source_late", [True, False])
def test_later_independent_timestamp_sets_inclusive_floor_with_timezone_equivalence(field, source_late):
    early, late = "2023-04-25T12:00:00Z", "2023-04-25T14:00:00Z"  # 15:00 and 17:00 local
    old = _a6_filing(2023, 1, 11, 72., "2023-04-25T13:00:00")
    rev = _a6_filing(2023, 1, 12, 900., "2023-04-25T13:00:00", published=None)
    rev[field] = late if source_late else early
    times = {11: "2023-04-25T10:00:00Z", 12: early if source_late else late}
    for at, expected in [("2023-04-25T16:59:59+03:00", 72), ("2023-04-25T17:00:00+03:00", 900)]:
        p = panel.quarterly_panel_as_of(pd.DataFrame([rev, old]), times, at)
        assert p.q_revenue.item() == expected
    same = {11: times[11], 12: "2023-04-25T17:00:00+03:00"}
    rev[field] = "2023-04-25T14:00:00Z"
    assert panel.quarterly_panel_as_of(pd.DataFrame([old, rev]), same, late).q_revenue.item() == 900


@pytest.mark.parametrize("alias", ["KONSOLİDE", "KONSOLIDE", "KONSOlİDE", "KONSOLI\u0307DE"])
def test_scope_spelling_does_not_split_revisions_or_mix_solo_with_group(alias):
    times = {11: "2023-04-25T13:00:00", 12: "2023-04-25T17:00:00"}
    a = _a6_filing(2023, 1, 11, 72., times[11], statement_type="Konsolide")
    b = _a6_filing(2023, 1, 12, 90., times[12], statement_type=alias)
    assert panel.filings_as_of(pd.DataFrame([b, a]), times, times[12]).notification_id.tolist() == [12]
    assert panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, times[12]).q_revenue.item() == 90
    assert panel.quarterly_panel_as_of(pd.DataFrame([{**b, "statement_type": "SOLO"}]), times, times[12]).q_revenue.item() == 90
    with pytest.raises(ValueError, match="statement_type"):
        panel.quarterly_panel_as_of(pd.DataFrame([{**b, "statement_type": "SOLO"}, a]), times, times[12])


@pytest.mark.parametrize("fraction", ["125000", "000001", "999999"])
def test_equivalent_fractional_source_and_embedded_timestamps_preserve_the_exact_cutoff(fraction):
    local = f"2024-04-20T15:30:00.{fraction}+03:00"
    utc = f"2024-04-20T12:30:00.{fraction}Z"
    a = _a6_filing(2024, 1, 71, 74., "2024-04-20T15:30:00", published=local, published_at=utc)
    df = pd.DataFrame([a])
    assert panel.filings_as_of(df, {71: utc}, pd.Timestamp(utc) - pd.Timedelta(microseconds=1)).empty
    assert panel.quarterly_panel_as_of(df, {71: utc}, local).q_revenue.item() == 74
    # Native evidence at two materially different instants must not be silently identified.
    with pytest.raises(ValueError, match="contradictory"):
        panel.filings_as_of(df.assign(published_at=pd.Timestamp(utc) - pd.Timedelta(seconds=1)), {71: utc}, local)
