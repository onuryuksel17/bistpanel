# Changelog

## [0.5.0rc1](https://pypi.org/project/bistpanel/0.5.0rc1/) — 2026-12-22

Release candidate for `0.5.0`. Users of `0.4.0` and `0.3.0` should upgrade: see the [migration notes](docs/upgrade-0.5.md).

### Added

- Offline merger-ratio reader (`mergers.load_mergers`) and source index with header-only shipped CSV ([#48](https://github.com/onuryuksel17/bistpanel/pull/48), [#51](https://github.com/onuryuksel17/bistpanel/pull/51)).
- Signed YTD operating profit (`ytd_operating_profit`) and operating cash flow (`ytd_cfo`; standard heading on HTML, a wider set of labels on legacy workbooks) standard items backed by explicit `verified_*_tl` / `*_tl_status` provenance, plus derived `q_operating_profit`, `ttm_operating_profit`, `q_cfo` and `ttm_cfo` panel columns ([#47](https://github.com/onuryuksel17/bistpanel/pull/47), [#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Support for real 2016+ nested KAP bulk HTML statements (`financial-table`, `financial-header-table`, `taxonomy-title-panel`, `TP`/`YP`/`TOPLAM` balance-sheet matrices, 4-column quarterly income tables, `distribution_region` allocation markers, uniform local-unit evidence gating, and order-independent conflicting duplicate-table quarantine) ([#66](https://github.com/onuryuksel17/bistpanel/pull/66)).
- Explicit `publication_date_source` (`actual`, `date_only`, `estimate`) and opt-in `allow_estimated_publication` flag on PIT snapshot helpers ([#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Excel-era BIST daily bulletin two-session downloading and merging (`session_issue`, `zero_close`, `vwap_source`, `compute_missing_vwap` for days before 30 April 2010, `parse_zip` `session` column, `.thb-validated-v1.json` validation cache) ([#65](https://github.com/onuryuksel17/bistpanel/pull/65)).
- `period_evidence` on legacy annual items: undated statements share an uncontradicted workbook year; `capital_suspect_1000` on the panel; the identity row of a legacy workbook is also read below a list of annexes ([#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#62](https://github.com/onuryuksel17/bistpanel/pull/62), [#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Python 3.14 CI coverage and automated version-consistency checks ([#56](https://github.com/onuryuksel17/bistpanel/pull/56), [#57](https://github.com/onuryuksel17/bistpanel/pull/57)).

### Changed

- CLI parse batches publish tabular outputs atomically only after full batch and serialization success, exiting nonzero on input or download failures ([#49](https://github.com/onuryuksel17/bistpanel/pull/49)).
- Bulletin downloads record a day in `missing.txt` only when both session variants confirm HTTP 404 and the day is older than 7 calendar days; non-404 errors and recent 404s remain retryable ([#50](https://github.com/onuryuksel17/bistpanel/pull/50), [#60](https://github.com/onuryuksel17/bistpanel/pull/60), [#65](https://github.com/onuryuksel17/bistpanel/pull/65)).
- `bulletin.parse_zip` validates ZIP members, CRCs, headers and instrument rows (filtering `BÜLTEN TOPLAMI` and other totals) and raises `ValueError` on empty, totals-only or conflicting-sheet archives; invalid stale sibling caches are preserved as `.invalid-*` ([#60](https://github.com/onuryuksel17/bistpanel/pull/60), [#65](https://github.com/onuryuksel17/bistpanel/pull/65)).
- `panel.filings_as_of` and `panel.quarterly_panel_as_of` require actual publication timestamps by default and reject filings dated before their period end; `quarterly_panel` selects one whole filing per period, defaults to `fix_units=False`, and requires explicit period/scope/basis/release evidence for cross-filing Q/TTM and explicit 12-month interval evidence for direct FY ([#55](https://github.com/onuryuksel17/bistpanel/pull/55), [#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Legacy KAP workbooks with multiple share codes in the header are explicitly rejected with `multiple_codes` ([#62](https://github.com/onuryuksel17/bistpanel/pull/62)).
- All KAP and panel modules share one canonical statement-scope mapping (`consolidated` / `solo`), and PDF parsing shares `tr_number` with resettable unit multipliers ([#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#62](https://github.com/onuryuksel17/bistpanel/pull/62), [#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Updated English and Turkish READMEs with `0.4.0` accuracy notices, known limitations, and the `0.4 → 0.5` migration guide ([#54](https://github.com/onuryuksel17/bistpanel/pull/54), [#58](https://github.com/onuryuksel17/bistpanel/pull/58)).

### Fixed

- Scoped legacy and HTML reporting currencies/units strictly per table, section and period column, recognizing explicit TL variants (`1.000 TL`, `1.000.000 TL`, `BinTL`, `Bin T.L.`, `TL (Bin)`), ignoring blank alignment cells, normalizing Unicode NFC, and preserving unambiguous current scopes (`unverified_scope` on mixed comparatives) ([#52](https://github.com/onuryuksel17/bistpanel/pull/52), [#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#62](https://github.com/onuryuksel17/bistpanel/pull/62), [#66](https://github.com/onuryuksel17/bistpanel/pull/66)).
- Read the final operating cash total instead of the subtotal before interest, tax and severance payments, revenue from the combined 2009–2013 statement, and the trading gross profit where the total line is unfilled ([#61](https://github.com/onuryuksel17/bistpanel/pull/61)).
- Restricted `ytd_net_income_parent` extraction to `"Dönem Kârının (Zararının) Dağılımı"` block boundaries (preventing OCI leakage), quarantined unexplained zero parent income, skipped whole-row zero template duplicates while rejecting remaining conflicts, rejected duplicate conflicting legacy table sets, and preserved malformed tokens as `unparseable` so they cannot hide conflicting totals ([#61](https://github.com/onuryuksel17/bistpanel/pull/61), [#62](https://github.com/onuryuksel17/bistpanel/pull/62)).
- Added a ~1,000× total-assets anomaly quarantine decided by neighbouring filings (`unit_suspect_1000`, no auto-rescaling, no look-ahead in `as_of`) for filings that misdeclare their unit in either direction ([#63](https://github.com/onuryuksel17/bistpanel/pull/63)).
- Fixed Excel-era BIST daily bulletins (before 30 November 2015) that previously reported session-2-only values as daily OHLC/VWAP/volume, enforced strict finite positive continuity and non-finite masking, preserved single-session traded rows and Watchlist (`W2-`) sheets without silent zeros, recognized abbreviated `G.AĞIRLIKLI ORTALAMA FİYAT` daily VWAP headers, merged complementary duplicate Excel sheets while rejecting exact conflicts and non-empty unparseable cells, required a readable second-session file for every day (no notice parsing, versioned validation cache), rejected a workbook of the other session, converted zero `open/low/high/vwap/close` on untraded shares to `NA` (`zero_close=True`), filtered CSV summary/totals rows across all entry points, and added strict `cp1254` CSV fallback with NFC header normalization ([#65](https://github.com/onuryuksel17/bistpanel/pull/65)).
- Closed silent paths found by an external audit of the release candidate ([#67](https://github.com/onuryuksel17/bistpanel/pull/67)): a legacy balance sheet dated outside the filing's month, a column with two contradictory units, and a flow statement headed by another date interval now leave their amounts `NA` with a warning; the trading gross profit no longer stands for the total beside a financial-sector amount; `adjust_firm` no longer depends on row order when a quarter has different paid-in capitals; `bulletin-download` fails when one session could not be fetched; a "change against the previous close" column is not read as a price; two contradictory CSV files of one day leave the disputed instruments empty (`file_conflict`).

### Known limitations

- HTML filings that name the operating cash total differently from the standard heading leave `ytd_cfo` `NA`; multi-share-code legacy filings (`multiple_codes`) and the KAP corporate-action parser (`#53`) are deferred to `0.6.0`.
- Banks, insurers, and most delisted companies have not been cross-checked against another source; TMS 29 purchasing-power alignment needs explicit caller evidence; estimated publication dates can look ahead. See the full list in [docs/upgrade-0.5.md](docs/upgrade-0.5.md).

## [0.4.0](https://pypi.org/project/bistpanel/0.4.0/) — 2026-12-19

### Upgrade notes

Return estimates now stop or stay missing where the inputs cannot support them, instead of guessing:

- `actions.adjust_firm` raises when the statements show positive dividend cash but no verified `dividends=` schedule is given. Pass `DividendEvent` records, `dividends=[]` after checking there were none, or `unverified_dividends="infer"` for the old estimate.
- Unverified capital increases and material reductions leave returns missing in their candidate window. Pass verified `CapitalEvent` terms, or `unverified_increases="infer"` for the old heuristic.
- `bulletin.apply_code_changes` takes a verified period table (`code, valid_from, valid_to, security_id`), not a rename list.

### Added

- `panel.quarterly_panel_as_of` selects the available filing versions before applying caller-verified monetary units. The existing retrospective panel remains unchanged. See [units at a historical cutoff](docs/AS_OF_UNITS.md).

### Changed

- `kap.items.reported_revenue` keeps a filing with conflicting revenue rows and marks it `method="conflict"`: both `q_revenue` and `ytd_revenue` are missing. The conflict no longer aborts the full batch. If the conflicting filing is the latest one visible to `panel.filings_as_of`, its amounts remain missing; an older amount is not silently substituted.
- `panel.filings_as_of` accepts Python `datetime` timestamps alongside pandas timestamps and ISO strings with a time. A plain `date` is not evidence of the publication instant. The inclusive cutoff and Istanbul interpretation of naive timestamps are unchanged.
- `bulletin.apply_code_changes` maps observed equity prices to verified share-class periods without replacing their tickers. The three-column rename list used in the earlier development draft is rejected. See [migration and limits](docs/MIGRATION-security-identity.md).

### Fixed

- A rights ex-date can come a quarter before the balance sheet that shows the new capital, because subscription and registration take weeks. Verified rights dates in that earlier quarter are now accepted (they were rejected as outside the window), and the default unverified-increase window starts one quarter earlier for every increase, not only above a 1.3 ratio. Before, the raw ex-date drop could stay in the returns as a loss. The wider window also masks more returns, including verified ones inside it, so expect more missing months where increases are unverified. The opt-in `infer` heuristic still searches the old window.
- `shares` and `mcap` could keep an earlier quarter's capital after a later quarter's verified event dated before the earlier placeholder. Each later change now applies from its own day. Verified capital events out of reporting-quarter order are rejected.
- `actions.monthly(as_of=...)` keeps the month's total when the cutoff is the month's last weekday, such as a Friday before a weekend month end, or a later weekend day. A cutoff followed by a weekday exchange holiday still withholds it.
- `actions.monthly` reports missing monthly return and squared-log-return sum when there are no valid daily returns (`n_days=0`). An observed flat month still reports zero; unobserved calendar months are not added.

### Return quality

- `actions.adjust_firm` raises by default if statements indicate positive dividend cash but a verified ex-date schedule is missing. The warned, unverified legacy estimate is explicitly opt-in; it is not available with terminal cash.
- Detected unverified increases and material reductions no longer use price-based classification by default. Incomplete calendar months do not report a full return. Explicit cash terms support an ordinary dividend on a verified capital event date, or a separately verified cash-only terminal settlement. See [cash events](docs/verified-cash-actions.md), [capital inputs](docs/UNVERIFIED_INCREASES.md) and [month coverage](docs/monthly-return-coverage.md).

### Known limitations

- Prices and paid-in capital alone cannot identify every rights versus bonus event. A wrong inferred kind may change the return; use verified event terms when available. Identity matching alone does not resolve corporate actions, mergers or missing returns. Cash-only terminal settlement must be supplied explicitly; other delisting outcomes remain out of scope.

## [0.3.0](https://pypi.org/project/bistpanel/0.3.0/) — 2026-12-16

Added point-in-time filing selection, balance-sheet checks and optional verified single capital events. Documented checks on sampled daily bulletins; they are not proof of full historical coverage.

## [0.2.0](https://pypi.org/project/bistpanel/0.2.0/) — 2026-12-16

Added extraction of explicitly reported quarterly revenue and a Turkish README.

## [0.1.0](https://pypi.org/project/bistpanel/0.1.0/) — 2026-12-15

Initial PyPI distribution.
