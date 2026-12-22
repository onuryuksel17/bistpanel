"""A21: one complete disclosure copied into two archives is not a second vintage."""
import subprocess
import sys
from hashlib import sha256
from itertools import permutations
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import archive, items

from .conftest import legacy_rows, xlsx_bytes
from .test_a17_panel_contract import filing

CUT = "2024-06-17T12:00:00+03:00"
MONEY = {k: float(i + 20) for i, k in enumerate((*panel.BALANCE, *panel.FLOWS))}
SHA = sha256(b"fictional exact filing bytes").hexdigest()


def run(rows, surface, **kwargs):
    frame = pd.DataFrame(rows)
    if surface == "panel":
        return panel.quarterly_panel(frame, **kwargs)
    fn = panel.filings_as_of if surface == "filings" else panel.quarterly_panel_as_of
    return fn(frame, cutoff=kwargs.pop("cutoff", CUT), **kwargs)


def complete(**changes):
    return filing(**{**MONEY, "total_assets": 120_000., "published": "11.05.2024 11:42:56.123",
                     "source_file": "a.zip::fictional.xls", **changes})


@pytest.mark.parametrize("surface", ["panel", "filings", "as_of"])
@pytest.mark.parametrize("digest", [None, SHA])
def test_exact_full_filing_copies_collapse_without_warning(surface, digest, recwarn):
    one = complete(source_sha256=digest)
    other = {**one, "source_file": "b.zip::renamed.xls", "statement_type": "Konsolide",
             "notification_id": "00001", "published": "2024-05-11T08:42:56.123Z"}
    expected = run([one], surface)
    for order in permutations([one, other]):
        pd.testing.assert_frame_equal(run(order, surface), expected, check_dtype=False)
    assert not [w for w in recwarn if issubclass(w.category, UserWarning)]


@pytest.mark.parametrize("surface", ["panel", "filings", "as_of"])
@pytest.mark.parametrize("change", [
    {"cash": 999.}, {"ytd_cfo": np.nan}, {"previous_extra_financial_metric": 123.},
    {"comparison_ref": "fiction#different-proof"}, {"current_3m_start": "2024-01-01"},
    {"period_start": "2024-02-01"}, {"fy_cashflow_interval": "2024-01-01/2024-12-31"},
    {"statement_type": None}, {"unit_to_tl": 1000.}, {"cash": True},
    {"cash": np.timedelta64(25, "ns")}, {"cash": np.datetime64("1970-01-01T00:00:00.000000025")},
    {"source_sha256": sha256(b"other file").hexdigest()}, {"source_sha256": None},
    {"publication_date_source": "estimate"}, {"publication_not_before": "2024-05-11T10:00:00"},
])
def test_genuine_financial_provenance_and_partial_hash_disagreements_are_not_removed(surface, change):
    one = complete(source_sha256=SHA)
    copy = {**one, "source_file": "b.zip::copy.xls", **change}
    for order in permutations([one, copy]):
        with pytest.raises(ValueError, match="ambiguous"):
            run(order, surface, **({} if surface == "panel" else {"allow_estimated_publication": True}))


@pytest.mark.parametrize("surface", ["panel", "filings", "as_of"])
@pytest.mark.parametrize("proof", ["missing_columns", "missing_assets", "missing_clock", "invalid_digest", "unknown_scope", "only_assets"])
def test_hashless_or_invalid_duplicate_evidence_is_not_inferred(surface, proof):
    one = complete()
    if proof == "missing_columns":
        del one["ytd_cfo"]
    elif proof == "missing_assets":
        one["total_assets"] = np.nan
    elif proof == "missing_clock":
        one["published"] = "11.05.2024"
    elif proof == "invalid_digest":
        one["source_sha256"] = "not-a-sha256"
    elif proof == "only_assets":
        one.update(dict.fromkeys(set(MONEY) - {"total_assets"}, np.nan))
    else:
        one["statement_type"] = "unrecognized"
    copy = {**one, "source_file": "b.zip::copy.xls"}
    with pytest.raises(ValueError, match="ambiguous"):
        run([one, copy], surface, **({} if surface == "panel" else {"allow_estimated_publication": True}))


@pytest.mark.parametrize("surface", ["panel", "filings", "as_of"])
def test_identical_amounts_but_actual_revision_stays_distinct(surface):
    early = complete(source_sha256=SHA)
    later = {**early, "notification_id": 2, "source_file": "b.zip::amendment.xls",
             "published": "11.05.2024 11:42:56.124"}
    if surface == "panel":
        got = run([early, later], surface)
        assert got.published_at.item().microsecond == 124_000
    else:
        lo = run([later, early], surface, cutoff="2024-05-11T08:42:56.123Z")
        hi = run([early, later], surface, cutoff="2024-05-11T08:42:56.124Z")
        assert (lo.published_at.item().microsecond, hi.published_at.item().microsecond) == (123_000, 124_000)
        if surface == "filings":
            assert (lo.notification_id.item(), hi.notification_id.item()) == (1, 2)


@pytest.mark.parametrize("surface", ["panel", "filings", "as_of"])
def test_external_mapping_cannot_make_distinct_source_instants_copies(surface):
    one = complete(source_sha256=SHA)
    copy = {**one, "source_file": "b.zip::copy.xls", "published": "11.05.2024 11:42:56.124"}
    with pytest.raises(ValueError, match="ambiguous"):
        run([one, copy], surface, published_at={1: "2024-05-11T12:00:00+03:00"})


@pytest.mark.parametrize("surface", ["filings", "as_of"])
def test_identical_source_digest_does_not_supply_the_missing_hour(surface):
    one = complete(source_sha256=SHA, published="11.05.2024")
    copy = {**one, "source_file": "b.zip::copy.xls"}
    with pytest.raises(ValueError, match="actual publication timestamp"):
        run([one, copy], surface)
    p = run([one, copy], surface, allow_estimated_publication=True)
    assert len(p) == 1 and p.publication_date_source.item() == "date_only" and pd.isna(p.published_at.item())


def _two_zips(tmp_path, names, payloads):
    for k, (member, payload) in enumerate(zip(names, payloads), 1):
        with ZipFile(tmp_path / f"{k}.zip", "w", ZIP_STORED if k == 1 else ZIP_DEFLATED) as z:
            z.writestr(member, payload)


@pytest.mark.parametrize("kind", ["legacy", "html"])
@pytest.mark.parametrize("strict", [False, True])
def test_two_zip_parser_items_panel_end_to_end(tmp_path, html_statement, kind, strict):
    if kind == "legacy":
        names = ["dir1/MT_ABCDE.xls", "dir2/MT_RENAMED.xls"]
        same = xlsx_bytes(legacy_rows(code="ABCDE", year=2011, period="Yıllık", published="14.02.2012 18:01:02"))
    else:
        names, same = ["dir1/ABCDE_101_2019_1.xls", "dir2/ABCDE_0101_2019_1.xls"], html_statement
    _two_zips(tmp_path, names, [same, same])
    long, bad = archive.parse_folder(tmp_path, kind, strict=strict)
    assert not bad
    data = items.from_html(long) if kind == "html" else items.from_legacy(long)
    assert len(data) == 1 and data.total_assets.notna().all()
    expected = data.total_assets.item()
    assert panel.quarterly_panel(data).total_assets.item() == expected
    # Legacy has precise original clock but no public notification ID; a synthetic
    # fixture ID gives the existing PIT API its required identity, not a made-up clock.
    if kind == "legacy":
        data = data.assign(notification_id=901)
        cutoff = "2012-02-14T18:01:02"
        mapping = None
    else:
        cutoff = "2019-04-14T18:01:02"
        mapping = {101: cutoff}
    data = data.assign(unit_to_tl=1.)
    assert panel.filings_as_of(data, mapping, cutoff).total_assets.item() == expected
    assert panel.quarterly_panel_as_of(data, mapping, cutoff).total_assets.item() == expected


@pytest.mark.parametrize("kind", ["legacy", "html"])
@pytest.mark.parametrize("strict", [False, True])
def test_different_zip_member_bytes_cannot_be_hidden_by_same_normalized_metrics(tmp_path, html_statement, kind, strict):
    if kind == "legacy":
        names = ["MT_ABCDE.xls"] * 2
        rows = legacy_rows()
        a, b = xlsx_bytes(rows), xlsx_bytes([*rows, ["Finansal Tablo Dipnotları"], ["changed fictional text only"]])
        da, db = (items.from_legacy(archive.legacy.parse_bytes(raw, "same.xls")) for raw in (a, b))
    else:
        names = ["ABCDE_101_2019_1.xls"] * 2
        a, b = html_statement, html_statement + b"<!-- changed fictional text only -->"
        da, db = (items.from_html(archive.html.parse_bytes(raw, names[0])) for raw in (a, b))
    pd.testing.assert_frame_equal(da, db)
    assert a != b
    _two_zips(tmp_path, names, [a, b])
    with pytest.raises(ValueError, match="ambiguous|repeated"):
        archive.parse_folder(tmp_path, kind, strict=True)

@pytest.mark.parametrize("kind", ["legacy", "html"])
def test_duplicate_zips_cli_produces_one_financial_row(tmp_path, html_statement, kind):
    if kind == "legacy":
        one, two = "MT_ABCDE.xls", "MT_COPIED.xls"
        raw = xlsx_bytes(legacy_rows(year=2011, period="3 Aylık", published="01.05.2011 13:51:19"))
    else:
        one, two, raw = "ABCDE_101_2019_1.xls", "foo/ABCDE_000101_2019_1.xls", html_statement
    _two_zips(tmp_path, [one, two], [raw, raw])
    long, records, out = (tmp_path / f"{n}.parquet" for n in ("parsed", "items", "panel"))
    for args, dest in [(("kap-parse", str(tmp_path), "--kind", kind), long),
                       (("kap-items", str(long), "--kind", kind), records), (("panel", str(records)), out)]:
        proc = subprocess.run([sys.executable, "-m", "bistpanel.cli", *args, "-o", str(dest)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
    d = pd.read_parquet(out)
    assert len(d) == 1 and d.code.item() == "ABCDE"
    assert d.total_assets.item() == (1000. if kind == "legacy" else 1_000_000.)


@pytest.mark.parametrize("strict", [False, True])
def test_two_legacy_revisions_with_the_same_values_are_kept_until_selection(tmp_path, strict):
    raw = [xlsx_bytes(legacy_rows(year=2010, published=f"01.05.2010 13:12:{second:02d}")) for second in (0, 1)]
    _two_zips(tmp_path, ["MT_ABCDE.xls"] * 2, raw)
    long, bad = archive.parse_folder(tmp_path, "legacy", strict=strict)
    assert not bad
    data = items.from_legacy(long)
    assert len(data) == 2 and data.total_assets.tolist() == [1000., 1000.]
    assert panel.quarterly_panel(data).published_at.item() == pd.Timestamp("2010-05-01T13:12:01+03:00")


@pytest.mark.parametrize("surface", ["filings", "as_of"])
def test_copy_collapse_does_not_erase_a_whole_later_revision_or_affect_old_snapshot(surface):
    early = complete(source_sha256=SHA)
    duplicate = {**early, "source_file": "copy.zip::copy.xls"}
    later = {**early, "notification_id": 2, "source_file": "amendment.xls",
             "source_sha256": sha256(b"fictional amendment bytes").hexdigest(), "cash": np.nan,
             "published": "11.05.2024 18:00:00"}
    known = run([early, duplicate, later], surface, cutoff="2024-05-11T17:59:59")
    assert len(known) == 1 and known.cash.item() == early["cash"]
    new = run([early, duplicate, later], surface, cutoff="2024-05-11T18:00:00")
    assert len(new) == 1 and pd.isna(new.cash.item())


@pytest.mark.parametrize("digest", [None, SHA])
def test_canonical_missing_amount_types_do_not_crash_or_fill_the_whole_filing(digest):
    one = complete(ytd_fin_income=pd.NA, source_sha256=digest)
    same = {**one, "source_file": "b.zip::copy.xls", "ytd_fin_income": np.nan}
    expected = panel.quarterly_panel(pd.DataFrame([same], dtype=object))
    for order in permutations([one, same]):
        actual = panel.quarterly_panel(pd.DataFrame(order, dtype=object))
        pd.testing.assert_frame_equal(actual, expected)
        assert pd.isna(actual.ttm_ebit.item())


@pytest.mark.parametrize("strict", [False, True])
def test_archive_never_picks_a_winner_for_same_release_with_different_values(tmp_path, strict):
    names = ["MT_ABCDE.xls"] * 2
    rows = legacy_rows()
    revised = [r.copy() for r in rows]
    next(r for r in revised if r[0] == "TOPLAM VARLIKLAR")[1] = 777
    _two_zips(tmp_path, names, [xlsx_bytes(rows), xlsx_bytes(revised)])
    with pytest.raises(ValueError, match="ambiguous.*different bytes"):
        archive.parse_folder(tmp_path, "legacy", strict=strict)


def test_nonstrict_html_keeps_conflicting_filename_metadata_for_existing_item_error(tmp_path, html_statement):
    names = ["ABCDE_101_2019_1.xls", "QQQQQ_101_2019_1.xls"]
    _two_zips(tmp_path, names, [html_statement, html_statement])
    d, bad = archive.parse_folder(tmp_path, "html", strict=False)
    assert not bad and set(d.codes) == {"ABCDE", "QQQQQ"}
    with pytest.raises(ValueError, match="conflicting company"):
        items.from_html(d)
    with pytest.raises(ValueError, match="conflicting metadata"):
        archive.parse_folder(tmp_path, "html", strict=True)


@pytest.mark.parametrize("kind", ["legacy", "html"])
def test_nonstrict_archive_does_not_hide_a_same_zip_physical_violation(tmp_path, legacy_xlsx, html_statement, kind):
    member, raw = ("MT_ABCDE.xls", legacy_xlsx) if kind == "legacy" else ("ABCDE_101_2019_1.xls", html_statement)
    with ZipFile(tmp_path / "one.zip", "w") as z:
        z.writestr("a/" + member, raw)
        z.writestr("b/" + member, raw)
    with ZipFile(tmp_path / "another.zip", "w") as z:
        z.writestr(member, raw)
    d, bad = archive.parse_folder(tmp_path, kind, strict=False)
    assert not bad and not d.empty
    with pytest.raises(ValueError, match="repeated source row"):
        (items.from_html if kind == "html" else items.from_legacy)(d)
    with pytest.raises(ValueError, match="repeated"):
        archive.parse_folder(tmp_path, kind, strict=True)


@pytest.mark.parametrize("kind", ["legacy", "html"])
@pytest.mark.parametrize("third_copy", [False, True])
@pytest.mark.parametrize("strict", [False, True])
def test_same_zip_aliases_cannot_hide_known_byte_disagreement(tmp_path, html_statement, kind, third_copy, strict):
    if kind == "legacy":
        names = ["MT_FIRST.xls", "MT_SECOND.xls"]
        rows = legacy_rows()
        first = xlsx_bytes(rows)
        second = xlsx_bytes([*rows, ["Finansal Tablo Dipnotları"], ["other fictional note"]])
        first_items, second_items = (items.from_legacy(archive.legacy.parse_bytes(raw, "same.xls")) for raw in (first, second))
    else:
        names = ["ABCDE_101_2019_1.xls", "ABCDE_000101_2019_1.xls"]
        first, second = html_statement, html_statement + b"<!-- other fictional note -->"
        first_items, second_items = (items.from_html(archive.html.parse_bytes(raw, names[0])) for raw in (first, second))
    pd.testing.assert_frame_equal(first_items, second_items)
    assert first != second
    with ZipFile(tmp_path / "one.zip", "w") as z:
        z.writestr(names[0], first)
        z.writestr(names[1], second)
    if third_copy:
        with ZipFile(tmp_path / "two.zip", "w") as z:
            z.writestr(names[0], first)
    with pytest.raises(ValueError, match="ambiguous.*different bytes"):
        archive.parse_folder(tmp_path, kind, strict=strict)


@pytest.mark.parametrize("conflict", [False, True])
def test_unreadable_html_member_does_not_suppress_comparison_of_other_readable_copies(tmp_path, html_statement, monkeypatch, conflict):
    for i in range(3 if conflict else 2):
        with ZipFile(tmp_path / f"{i}.zip", "w") as z:
            z.writestr("ABCDE_101_2019_1.xls", html_statement + (b"<!-- different bytes -->" if i == 2 else b""))
    real_read = archive._member_bytes

    def failing_read(task):
        if task[0].endswith("1.zip"):
            raise OSError("synthetic unreadable member")
        return real_read(task)

    monkeypatch.setattr(archive, "_member_bytes", failing_read)
    if conflict:
        with pytest.raises(ValueError, match="ambiguous.*different bytes"):
            archive.parse_folder(tmp_path, "html", strict=False)
    else:
        rows, bad = archive.parse_folder(tmp_path, "html", strict=False)
        assert not rows.empty and len(bad) == 1 and "synthetic unreadable member" in bad[0][2]
