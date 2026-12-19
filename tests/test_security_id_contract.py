"""T1-only acceptance tests on synthetic BIST equity quotes; no ISIN or vendor data."""
import pandas as pd
import pytest

from bistpanel import actions, bulletin

CUTOFF = "2020-04-30"
EMPTY_ITEMS = pd.DataFrame(columns=["year", "quarter", "paid_in_capital", "ytd_dividends_paid"])


def prices(*rows):
    frame = pd.DataFrame(rows, columns=["date", "code", "close"])
    frame["date"] = pd.to_datetime(frame.date)
    return frame


def periods(*rows):
    return pd.DataFrame(rows, columns=["code", "valid_from", "valid_to", "security_id"])


def case(which):
    if which == "destination":
        quotes = prices(("2020-02-28", "NEW.E", 100.0), ("2020-03-31", "OLD.E", 10.0), (CUTOFF, "NEW.E", 11.0))
        episodes = periods(
            ("NEW.E", "2020-01-01", "2020-03-01", "s-other"),
            ("OLD.E", "2020-03-01", CUTOFF, "s-renamed"),
            ("NEW.E", CUTOFF, None, "s-renamed"),
        )
        return quotes, episodes, -0.90, 0.10
    quotes = prices(("2010-12-31", "OLD.E", 6.20), ("2015-01-02", "OLD.E", 40.0), (CUTOFF, "NEW.E", 42.0))
    episodes = periods(
        ("OLD.E", "2005-01-01", "2011-01-01", "s-other"),
        ("OLD.E", "2015-01-01", CUTOFF, "s-renamed"),
        ("NEW.E", CUTOFF, None, "s-renamed"),
    )
    return quotes, episodes, 169 / 31, 0.05  # 40 / 6.20 - 1; 42 / 40 - 1 (next observation, not annualized)


def daily_returns(mapped, key):
    # The package entry point computes returns for ONE security, so the caller must group correctly.
    series = []
    for _, chunk in mapped.groupby(key, sort=False):
        daily, _ = actions.adjust_firm(chunk, EMPTY_ITEMS.copy())
        series.append(daily.set_index("date").ret)
    return pd.concat(series).sort_index()


@pytest.mark.parametrize("which", ["destination", "source"])
def test_edge_only_input_must_not_price_a_cross_security_jump(which):
    """Exposes the financial failure via TWO *existing* public entry points, not via a missing API."""
    quotes, _, false_return, genuine_return = case(which)
    changes = pd.DataFrame([("OLD", "NEW", CUTOFF)], columns=["old_code", "new_code", "effective_date"])
    try:
        mapped = bulletin.apply_code_changes(quotes, changes, as_of=CUTOFF)
    except ValueError as error:
        # T2 may decline incomplete identity evidence but must tell the user what evidence is missing.
        assert any(word in str(error).lower() for word in ("period", "interval", "valid_from", "security_id"))
        return
    got = daily_returns(mapped, "security_id" if "security_id" in mapped.columns else "code")
    assert got.iloc[2] == pytest.approx(genuine_return)
    assert pd.isna(got.iloc[1]), f"{which}: first quote for a different security; expected missing, got {got.iloc[1]:.8%} (wrong link: {false_return:.8%})"


@pytest.mark.parametrize("which", ["destination", "source"])
def test_period_map_separates_issuers_and_preserves_the_actual_rename(which):
    quotes, table, _, genuine_return = case(which)
    quotes.index = [31, 4, 15]  # identity matching must not sort or renumber the caller's rows
    original, original_table = quotes.copy(), table.copy()
    mapped = bulletin.apply_code_changes(quotes, table, as_of=CUTOFF)
    pd.testing.assert_frame_equal(quotes, original)
    pd.testing.assert_frame_equal(table, original_table)
    pd.testing.assert_frame_equal(mapped[quotes.columns], original)
    assert mapped.original_code.tolist() == quotes.code.tolist()
    assert mapped.security_id.tolist() == ["s-other", "s-renamed", "s-renamed"]
    assert pd.to_datetime(mapped.match_valid_from).tolist() == pd.to_datetime(table.valid_from).tolist()
    got = daily_returns(mapped, "security_id")
    assert got.isna().tolist() == [True, True, False]
    assert got.iloc[2] == pytest.approx(genuine_return)


def test_later_reuse_and_suspension_are_distinct():
    quotes = prices(("2017-02-01", "OLD.E", 9), ("2020-01-03", "OLD.E", 10),
                    ("2020-02-03", "MID.E", 11), ("2020-04-03", "OLD.E", 80))
    table = periods(("OLD.E", "2010-01-01", "2020-02-03", "s1"),
                    ("MID.E", "2020-02-03", None, "s1"), ("OLD.E", "2020-04-03", None, "s2"))
    mapped = bulletin.apply_code_changes(quotes, table)
    assert mapped.security_id.tolist() == ["s1", "s1", "s1", "s2"]
    got = daily_returns(mapped, "security_id")
    assert got.iloc[1] == pytest.approx(1 / 9)
    assert got.iloc[2] == pytest.approx(0.10)
    assert pd.isna(got.iloc[3])


def test_overlapping_periods_for_one_symbol_are_ambiguous_even_if_ids_match():
    quotes = prices(("2020-03-31", "AAA.E", 10))
    for second_id in ("s1", "s-other"):
        table = periods(("AAA.E", "2019-01-01", "2020-04-01", "s1"),
                        ("AAA.E", "2020-03-01", None, second_id))
        with pytest.raises(ValueError, match=r"(?i)overlap|ambiguous"):
            bulletin.apply_code_changes(quotes, table)


@pytest.mark.parametrize("code", ["AAA.E", "ZZZ.E"])
def test_uncovered_day_or_unknown_symbol_fails_instead_of_dropping_the_row(code):
    quotes = prices(("2020-04-01", code, 10))
    table = periods(("AAA.E", "2019-01-01", "2020-04-01", "s1"))
    with pytest.raises(ValueError, match=r"(?i)unmapped|unmatched|uncovered|no .*period|not covered"):
        bulletin.apply_code_changes(quotes, table)


def test_day_resolution_cannot_order_an_instantaneous_intermediate_symbol():
    quotes = prices(("2020-02-28", "AAA.E", 10), ("2020-03-02", "CCC.E", 11))
    # Trying to encode AAA -> BBB -> CCC, two transitions on 2 March:
    # BBB would have an empty interval [2 March, 2 March).
    table = periods(("AAA.E", "2019-01-01", "2020-03-02", "s1"),
                    ("BBB.E", "2020-03-02", "2020-03-02", "s1"),
                    ("CCC.E", "2020-03-02", None, "s1"))
    with pytest.raises(ValueError, match=r"(?i)empty|interval|valid_to|zero"):
        bulletin.apply_code_changes(quotes, table)


def test_same_security_cannot_trade_as_two_equities_on_one_day():
    quotes = prices(("2020-03-31", "AAA.E", 10), ("2020-03-31", "BBB.E", 20))
    table = periods(("AAA.E", "2018-01-01", None, "s1"), ("BBB.E", "2019-01-01", None, "s1"))
    with pytest.raises(ValueError, match=r"(?i)overlap|ambiguous|collision|duplicate"):
        bulletin.apply_code_changes(quotes, table)


def test_cutoff_is_inclusive_and_future_quotes_do_not_need_matching():
    quotes = prices(("2020-03-31", "AAA.E", 10), ("2020-04-30", "BBB.E", 11), ("2020-05-29", "ZZZ.E", 100))
    table = periods(("AAA.E", "2019-01-01", "2020-04-30", "s1"), ("BBB.E", "2020-04-30", None, "s1"))
    future = periods(("ZZZ.E", "2020-05-01", None, "s9"))
    before = bulletin.apply_code_changes(quotes, table, as_of=CUTOFF)
    full_table = pd.concat([table, future], ignore_index=True)
    again = bulletin.apply_code_changes(quotes, full_table, as_of=CUTOFF)
    pd.testing.assert_frame_equal(before, again)
    assert before.date.tolist() == quotes.date[:2].tolist()
    assert before.security_id.tolist() == ["s1", "s1"]
    assert bulletin.apply_code_changes(quotes, full_table).security_id.tolist() == ["s1", "s1", "s9"]


def test_non_equity_must_not_be_folded_into_equity():
    quotes = prices(("2020-03-31", "AAA.R", 10))
    table = periods(("AAA.E", "2019-01-01", None, "s1"))
    with pytest.raises(ValueError, match=r"(?i)equity|[.]E|unmapped|unmatched|uncovered|not covered"):
        bulletin.apply_code_changes(quotes, table)


def test_separate_share_classes_never_share_security_id_by_issuer_alone():
    quotes = prices(("2020-03-31", "CLASSA.E", 7), ("2020-03-31", "CLASSB.E", 70))
    table = periods(("CLASSA.E", "2019-01-01", None, "issuer-A-class-A"),
                    ("CLASSB.E", "2019-01-01", None, "issuer-A-class-B"))
    mapped = bulletin.apply_code_changes(quotes, table)
    assert mapped.security_id.tolist() == ["issuer-A-class-A", "issuer-A-class-B"]


def test_past_result_including_audit_does_not_disclose_a_future_rename():
    quotes = prices(("2020-03-31", "AAA.E", 10), ("2020-04-30", "BBB.E", 11))
    earlier = periods(("AAA.E", "2019-01-01", None, "s1"))
    later = periods(("AAA.E", "2019-01-01", "2020-04-30", "s1"), ("BBB.E", "2020-04-30", None, "s1"))
    past = bulletin.apply_code_changes(quotes, earlier, as_of="2020-03-31")
    with_later = bulletin.apply_code_changes(quotes, later, as_of="2020-03-31")
    pd.testing.assert_frame_equal(past, with_later)
    assert past.code.tolist() == ["AAA.E"]
