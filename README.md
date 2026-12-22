# bistpanel

[![tests](https://github.com/onuryuksel17/bistpanel/actions/workflows/tests.yml/badge.svg)](https://github.com/onuryuksel17/bistpanel/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/bistpanel.svg)](https://pypi.org/project/bistpanel/)

> **⚠️ Using `0.4.0` or `0.3.0`? Upgrade to `0.5.0`.** The older versions cannot parse standard 2016+ nested KAP bulk HTML statements, can yield ~1,000× understated figures when a source filing misdeclares thousands as plain TL, can pull parent-attributable net income from comprehensive income (OCI), can carry wrong currency/unit multipliers or mix cells across filings in `quarterly_panel`, and report session-2-only values as daily OHLC/VWAP/volume in pre-December 2015 Excel bulletins. After upgrading, parse your original files again; reopening saved Parquet outputs cannot recover lost provenance. **`0.3.0` is not a safe fallback.** See [what changes and what to do](https://github.com/onuryuksel17/bistpanel/blob/main/docs/upgrade-0.5.md). While only the release candidate is on PyPI, install it with `pip install -U "bistpanel[parquet]>=0.5.0rc1"`.

[Türkçe Dokümantasyon (README.tr.md)](https://github.com/onuryuksel17/bistpanel/blob/main/README.tr.md) · 🤝 **New contributors welcome:** [good first issues](https://github.com/onuryuksel17/bistpanel/labels/good%20first%20issue)

**Tools for building a historical Borsa Istanbul equity panel from public sources.**

Using only today's listings can bias historical returns. `bistpanel` reads historical records directly, so your panel can include shares that no longer trade under their original ticker or are no longer listed. It works with the available files you supply or download:

| Source | What `bistpanel` gives you |
|---|---|
| **Borsa Istanbul daily bulletins** (2008 →) | Raw daily OHLC, VWAP, value and volume for share records in the supplied bulletins |
| **KAP financial statements** (2009 →) | Supported balance-sheet, income-statement and cash-flow items from legacy `.xls`, HTML and PDF/scanned filings |

On top of the parsed data it builds:

- **A quarterly panel** with TTM flows and observed or estimated publication dates. For historical snapshots, supply verified release times to `filings_as_of` before building the panel.
- **Estimated total-return series** where the inputs are available, including for formerly listed shares. Provide independently verified capital-event terms where possible.

> Türkçe: Borsa İstanbul günlük bültenlerinden ve KAP mali tablolarından, kottan çıkan payları da içerebilen tarihsel bir pay paneli kurmaya yardımcı olur. Katkılar Türkçe de olabilir. Ayrıntılar aşağıda ve [CONTRIBUTING.md](https://github.com/onuryuksel17/bistpanel/blob/main/CONTRIBUTING.md) dosyasında.

The code comes from a published replication of *Quality Minus Junk* (Asness, Frazzini & Pedersen, 2019) on Borsa Istanbul. See [qmj-bist](https://github.com/onuryuksel17/qmj-bist) for that study.

## Install

```bash
pip install "bistpanel[parquet]"
```

For the PDF/OCR module you also need `poppler` (`pdftotext`, `pdftoppm`) and `tesseract` with the Turkish language pack.

## Quick start

```python
import pandas as pd
from bistpanel import bulletin, panel, actions
from bistpanel.kap import archive, items

# 1) Daily bulletins. The downloader is polite and resumable; please keep the waits.
bulletin.download("2012-01-01", "2012-12-31", "data/thb")
prices, errors = bulletin.parse_dir("data/thb", equities_only=True)

# 2) KAP statements: put the bulk-download zips from kap.org.tr in one folder
legacy_lines, _ = archive.parse_folder("data/kap", kind="legacy")   # MT_<CODE>.xls, ~2009-2016Q1
html_lines, _ = archive.parse_folder("data/kap", kind="html")       # <CODES>_<id>_<YYYY>_<Q>.xls, 2016Q2+
fin = pd.concat([items.from_legacy(legacy_lines), items.from_html(html_lines)])

# 3) Quarterly panel with TTM figures and publication dates
q = panel.quarterly_panel(fin)

# 4) Total-return series. Positive dividend cash needs verified ex-dates, otherwise adjust_firm raises.
#    If a quarter has several filings with different paid-in capital, returns around it stay missing: pass one of them.
p = prices[prices.code == "TRKCM.E"][["date", "close"]]
divs = [actions.DividendEvent("2012-05-30", 0.25, "KAP notice id")]  # your verified schedule (example values)
daily, events = actions.adjust_firm(p, fin[fin.code == "TRKCM"], "TRKCM", dividends=divs)
# or unverified_dividends="infer" for the legacy estimate (warns; not verification)
monthly = actions.monthly(daily)
```

The same steps are available from the command line:

```bash
# 2 March 2012 always counts as failed (exit code 1); the other days are stored. See Known limitations.
bistpanel bulletin-download --start 2012-01-01 --end 2012-12-31 --dest data/thb
bistpanel bulletin-parse data/thb -o prices.parquet --equities-only
bistpanel kap-parse data/kap --kind legacy -o legacy_lines.parquet --workers 4
bistpanel kap-items legacy_lines.parquet --kind legacy -o legacy_items.parquet
bistpanel panel legacy_items.parquet html_items.parquet -o panel.parquet
```

## What did ASELSAN report for Q2 2025?

Subtracting [March sales](https://cdn.aselsan.com/aselsanweb-prod/documents/investor-relations/reports/tr/report-03-2025-2025-tr.pdf#page=6)
from [June year-to-date sales](https://cdn.aselsan.com/aselsanweb-prod/documents/investor-relations/reports/tr/report-06-2025-2025-tr.pdf#page=7)
mixes purchasing-power dates and overstates Q2 revenue by **4.63%**.
Try the reported column with a minimal example in TL, then replace `lines` with `html_lines` from Quick start.
Requires bistpanel 0.2.0 or later.

```python
import pandas as pd
from bistpanel.kap import items

lines = pd.DataFrame([dict(
    codes="ASELS", notification_id=1, year=2025, quarter=2,  # example ID
    statement_type="Konsolide", section="income", label="Hasılat",
    current=53_710_197_000, current_3m=29_550_382_000,
)])
sales = items.reported_revenue(lines)
print(sales[["codes", "quarter", "q_revenue", "method"]])
assert sales.q_revenue.iloc[0] == 29_550_382_000
```

Each filing stays separate. A missing three-month figure uses YTD in Q1 only.
Later quarters stay missing. This separate view leaves `quarterly_panel` and TTM calculations unchanged.

## Which filing was public at a given time?

The [original MTRKS report](https://www.kap.org.tr/tr/Bildirim/1693424) and its
[revision](https://www.kap.org.tr/tr/Bildirim/1709534) cover the same quarter.
At 18:00 on December 9 the [correction notice](https://www.kap.org.tr/tr/Bildirim/1709480)
was public, but the revised financial statement was still pending.

```python
import pandas as pd
from bistpanel import panel

rows = pd.DataFrame({
    "code": ["MTRKS", "MTRKS"], "year": [2026, 2026], "quarter": [3, 3],
    "statement_type": ["group", "group"], "notification_id": [1693424, 1709534],
})
times = {1693424: "2026-11-05 19:00:37", 1709534: "2026-12-09 18:42:36"}
at = panel.filings_as_of(rows, times, "2026-12-09 18:00:00")
assert at.notification_id.item() == 1693424
```

In version 0.3.0 or later, use the complete output of `items.from_html` or `items.reported_revenue`.
Provide verified timestamps for every filing, including superseded versions.
Times without an offset use Istanbul time. The cutoff includes the exact publication second.
Missing timestamps and ambiguous ties raise an error. Separate notices are outside this query.
Select one consolidation scope before building a panel. A single snapshot answers one cutoff only.
For a quarterly snapshot with caller-verified units and no cross-history scaling, see [`quarterly_panel_as_of`](docs/AS_OF_UNITS.md).

## Follow a share across symbol changes

Available from **0.4.0**.
Build a verified period table from the [exchange share code history](https://borsaistanbul.com/veriler/pay-piyasasi-verileri)
and evidence of earlier ticker ownership. A rename list alone does not establish ownership.

```python
import pandas as pd
from bistpanel import bulletin

# Synthetic example: NEW.E previously belonged to a different share.
periods = pd.DataFrame([
    ("NEW.E", "2020-01-01", "2020-03-01", "share-1"),
    ("OLD.E", "2020-03-01", "2020-04-30", "share-2"),
    ("NEW.E", "2020-04-30", None, "share-2"),
], columns=["code", "valid_from", "valid_to", "security_id"])
prices = pd.DataFrame([
    ("2020-02-28", "NEW.E", 100),
    ("2020-03-31", "OLD.E", 10),
    ("2020-04-30", "NEW.E", 11),
], columns=["date", "code", "close"])
linked = bulletin.apply_code_changes(prices, periods, as_of="2020-04-30")
assert linked.security_id.tolist() == ["share-1", "share-2", "share-2"]
```

Use one ID per share class, not per issuer. Starts are inclusive; ends are exclusive (missing means open).
Pass only `.E` prices and timezone-naive trading days in ISO format or as date objects.
The original `code` and prices are unchanged. The result adds `original_code`, `security_id` and `match_valid_from`;
group on `security_id` for returns. Unknown or ambiguous periods, overlaps and duplicate daily quotes raise an error.
The old `old_code/new_code/effective_date` input from an early draft is rejected rather than guessed.

`as_of` includes both quotes on the cutoff and periods that start by it. With no cutoff, **all** supplied periods,
including future changes, may be applied to the full price input. This is not a filter on when the reference
was published; for a historical snapshot, use a matching reference-data version. No price adjustment,
merger, exchange-ratio, delisting-return or automatic ISIN matching is performed.

## Standard items

`bistpanel.kap.items.ITEMS` lists every item with its Turkish source label.

- **Balance sheet** (period-end, TL): `total_assets`, `current_assets`, `current_liabilities`, `cash`, `st_debt`, `lt_debt`, `tax_payable`, `parent_equity`, `total_equity`, `minority_interest`, `retained_earnings`, `net_income_bs`, `paid_in_capital`, `ppe`, `intangibles`.
- **Flows** (year-to-date, as reported, TL): `ytd_revenue`, `ytd_operating_profit`, `ytd_cfo`, `ytd_gross_profit`, `ytd_pretax_income`, `ytd_net_income_parent`, `ytd_net_income`, `ytd_fin_income`, `ytd_fin_expense`, `ytd_depreciation`, `ytd_wc_change`, `ytd_capex`, `ytd_dividends_paid`.

## How reliable is it?

Audit a batch of parsed filings before building the panel (version 0.3.0 or later).

```python
audit = items.check_balance(html_lines, tol=0.01, include_ok=True)
print(audit["status"].value_counts())
print(audit.loc[audit.status != "ok", ["notification_id", "difference", "status"]])
```

Run separately on `legacy_lines`. The signed difference is assets minus liabilities
minus total equity in TL. We use the reported liabilities total or add both maturity
groups when available. A difference above 1% of absolute assets flags a mismatch by
default. Missing totals and contradictory figures are flagged separately. Passing
this check does not validate individual lines or their units.

The parsers were checked against the original research code, which had been audited in the study, on real files:

| Component | Check | Result |
|---|---|---|
| Legacy KAP parser | 297 random filings, 50,821 lines | identical |
| Current (HTML) KAP parser | 187 filings, 26,473 lines incl. labels | identical |
| Standard items | 292 filings | identical |
| Quarterly / TTM panel | 60 random companies, 1,006 firm-quarters | identical |
| Corporate-action adjustment | 15 companies, 52,922 trading days, 154 events | identical |
| Bulletin parser | 2012 (Excel) and 2020 (CSV) bulletins, 777 shares | identical |

The original study also validated the rebuilt return series of surviving companies against vendor-adjusted prices: the median monthly difference was 0.

## Known limitations

- **Units and unrecognized input.** Since `0.5.0`, unknown or non-TL reporting units leave affected TL amounts missing; contradictory scope, duplicate conflicting tables, unexplained zero totals, ~1,000× scale anomalies between neighbouring filings (`unit_suspect_1000`, `capital_suspect_1000`), or ambiguous column roles leave values `NA` or reject the filing. A failed CLI parse batch does not publish a partial table. Do not fill a missing amount with zero. `0.4.0` and earlier do **not** have these safeguards.
- **`ytd_cfo` on HTML filings with other labels.** `ytd_cfo` is read from 2016+ HTML filings under the standard heading `İşletme Faaliyetlerinden Nakit Akışları` (or `… Kaynaklanan/Sağlanan Net Nakit`); filings that name the total differently stay `NA`, because the parsed HTML cash-flow table does not keep the section headings needed to tell operating from investing totals. Wider spellings are read from legacy `.xls` workbooks only. Preserving HTML cash-flow headings is deferred to `0.6.0`.
- **Multi-share-code legacy filings and corporate actions (deferred to 0.6.0).** Legacy workbooks listing multiple share codes in their header are rejected explicitly (`multiple_codes`) in `0.5.0` and deferred to `0.6.0`. Automated KAP corporate-action disclosure parsing (`#53`) is also deferred to `0.6.0`; pass verified schedules directly to `bistpanel.actions`.
- **Inflation accounting (TMS 29).** In 2023 and later filings, two amounts labelled TL can be expressed in the purchasing power of different dates. Read each filing’s accounting policy, scope, and comparison basis before deriving a quarter or trailing twelve months (TTM). Neither a date nor a shared currency proves comparability. See the [0.4 → 0.5 migration notes](docs/upgrade-0.5.md).
- **Estimated publication dates look ahead.** `allow_estimated_publication=True` uses statutory deadlines; of 3,416 filings with a known release time, 176 came out after the estimate. Special fiscal years and unusual period spellings stay `NA`; the [migration notes](docs/upgrade-0.5.md#known-limitations-in-050) list all known gaps.
- **Historical coverage, banks, insurers, and delisted companies.** Retaining historically observed shares can reduce survivorship bias, but missing files, missing quotes or filings, incomplete ticker histories and absent delisting proceeds can still bias results. Banks and insurers use distinct financial statement templates (many standard items remain empty), and most banks, insurers, and delisted companies have not been independently cross-checked against external primary sources. Audit the universe and last holding-period outcomes for your sample, including suspensions and delistings. Parser checks on sampled files do not validate the full archive.
- **Excel-era daily bulletins (before 30 November 2015).** Since `0.5.0`, both trading sessions are downloaded and merged per instrument; a day without a readable second-session file (19 days in 2008–2015, including 2 March 2012) stays `NA` with a `session_issue`; where the first session is missing or does not connect to the second, only the closing price and the printed daily average remain; untraded zero prices (`open`/`low`/`high`/`vwap`/`close`) become `NA` (`zero_close=True`), and daily VWAP uses the official daily VWAP column (absent before 30 April 2010, when `value / volume` is used if each session reproduces its own average; `vwap_source` says `"official"` or `"computed"`). For 2 March 2012 the exchange serves an announcement instead of a second session: `bulletin-download` ends with exit code 1 for any range that includes it, on every run, although all other days are stored. Users upgrading from `0.4.0` with session-2-only caches should rerun `bulletin.download`.
- **Cash events and missing returns.** Supply verified dates and per-share terms for capital and cash events. Detected unverified capital changes can leave returns missing; legacy inference is explicit and not verification. Positive quarterly dividend cash without a verified schedule raises by default. `unverified_dividends="infer"` explicitly opts into the legacy estimate, not verification, and cannot replace the schedule when terminal cash is supplied. See [verified cash events](docs/verified-cash-actions.md) and [unverified capital changes](docs/UNVERIFIED_INCREASES.md).
- **Monthly coverage.** The first month, a resumed month after a missing calendar month, and a month with a broken return chain do not report a complete return. See [monthly coverage and cutoffs](docs/monthly-return-coverage.md).
- **PDF parsing** is heuristic; always check that assets equal liabilities plus equity. A dash standing apart from the digits is read as an empty column, not as a minus sign.
- **Recent bulletin sample.** Across eight trading days in 2023–2026, all 4,576 `.E` rows matched
  the source CSV for open, high, low, close, VWAP, turnover and volume. This checks the column
  mappings on those days only. See [sample dates and method](docs/bulletin-check.md).

## Data and terms of use

`bistpanel` contains **no data**; it downloads and parses public files on your machine. Bulletins and filings remain subject to the terms of Borsa Istanbul and KAP. Please do not hammer their servers: the downloader is deliberately slow.

## Contributing

There are many small, self-contained tasks: new label rules, sector templates, tests and docs. Start with the issues labelled [`good first issue`](https://github.com/onuryuksel17/bistpanel/labels/good%20first%20issue) and read [CONTRIBUTING.md](https://github.com/onuryuksel17/bistpanel/blob/main/CONTRIBUTING.md). Questions and PRs in Turkish or English are both fine. Comment on an issue before you start so two people don't work on the same task; we aim to reply within two days.

### Contributors

Thanks to everyone who has improved bistpanel:

- [@beyzabulkur](https://github.com/beyzabulkur): Turkish README ([#16](https://github.com/onuryuksel17/bistpanel/pull/16))

## Citation

If you use `bistpanel` in research, please cite the repository (see `CITATION.cff`) and the original QMJ paper if relevant.

## License

MIT
