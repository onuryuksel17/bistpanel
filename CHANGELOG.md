# Changelog

## Unreleased

- The CLI publishes tabular outputs only after the whole input batch and CSV/Parquet serialization succeed (same-directory atomic replacement). Missing inputs, corrupt archives, parser or write errors and failed download days exit nonzero. Successful days in a resumable download are kept.
- Bulletin downloads remember a day in `missing.txt` only when both session paths confirm absence (HTTP 404 with the standard fetcher). Empty, non-ZIP or damaged response headers, network failures, rate limits and other HTTP errors are reported as failed and remain retryable. Existing `missing.txt` entries lack evidence; to recheck an older cache, retain a backup and rerun without those entries.
- Legacy KAP amounts require a recognized TL currency and scale in each section's current/previous columns. A section with no unit declaration stays missing instead of inheriting the previous section's scale. Missing, foreign or ambiguous unit labels now yield missing values, not TL amounts. Explicit `1.000 TL` and `1.000.000 TL` use their stated scales. Existing output columns are unchanged; reparse the source to correct older extracts.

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
