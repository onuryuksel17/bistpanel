# Changelog

## Unreleased

### Changed

- `kap.items.reported_revenue` keeps a filing with conflicting revenue rows and marks it `method="conflict"`: both `q_revenue` and `ytd_revenue` are missing. The conflict no longer aborts the full batch. If the conflicting filing is the latest one visible to `panel.filings_as_of`, its amounts remain missing; an older amount is not silently substituted.
- `panel.filings_as_of` accepts Python `datetime` timestamps alongside pandas timestamps and ISO strings with a time. A plain `date` is not evidence of the publication instant. The inclusive cutoff and Istanbul interpretation of naive timestamps are unchanged.
- `bulletin.apply_code_changes` maps observed equity prices to verified share-class periods without replacing their tickers. The three-column rename list used in the earlier development draft is rejected. See [migration and limits](docs/MIGRATION-security-identity.md).

### Fixed

- `actions.monthly` reports missing monthly return and squared-log-return sum when there are no valid daily returns (`n_days=0`). An observed flat month still reports zero; unobserved calendar months are not added.

### Known limitations

- Prices and paid-in capital alone cannot identify every rights versus bonus event. A wrong inferred kind may change the return; use verified event terms when available. The new identity matching does not resolve corporate actions, mergers, delisting payouts or missing returns.

## [0.3.0](https://pypi.org/project/bistpanel/0.3.0/) — 2026-12-16

Added point-in-time filing selection, balance-sheet checks and optional verified single capital events. Documented checks on sampled daily bulletins; they are not proof of full historical coverage.

## [0.2.0](https://pypi.org/project/bistpanel/0.2.0/) — 2026-12-16

Added extraction of explicitly reported quarterly revenue and a Turkish README.

## [0.1.0](https://pypi.org/project/bistpanel/0.1.0/) — 2026-12-15

Initial PyPI distribution.
