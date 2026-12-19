# Moving from a ticker to a security identifier

The rename-list prototype was not part of the 0.3.0 PyPI release. If you tried that development version, do **not** convert each old/new pair into a full-history mapping. An old ticker or its destination can have belonged to a different share class earlier.

Supply `code, valid_from, valid_to, security_id` from a verified period table. Starts are inclusive, ends exclusive; an absent end means open. A security ID belongs to one share class, not to every class of an issuer. Using the same display symbol is not evidence of shared identity. This matcher accepts daily equity prices; do not pass a mixed table and silently exclude other instruments.

- Keep the observed `code`. Use the added `security_id` for return-series grouping and retain `original_code` and `match_valid_from` for tracing.
- A cutoff includes prices on that date. Without `as_of`, the function considers the complete supplied history; a backtest must use the version of the verification table that was known at its cutoff. Effective time is not publication time.
- If a price is uncovered, a period is ambiguous, or two prices resolve to the same security on a trading day, stop and fix the reference data. Do not guess from trading gaps, names or price changes.
- A new share has no previous same-security close, so its first daily return is missing, not zero. The matcher does not change the behavior of monthly aggregation. It does not calculate an exchange ratio, identify a capital action or establish terminal proceeds.

For filings, do not use an older reported value or a zero when a selected revision carries `method="conflict"`. Count and report such rows. A real publication `datetime` or a timestamp with explicit time is preferable to an estimated statutory lag; timezone-naive timestamps are interpreted in Istanbul local time. A date alone cannot decide whether a filing was visible during that day.
