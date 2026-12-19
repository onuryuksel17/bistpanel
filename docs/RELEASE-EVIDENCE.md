# Release evidence

These are checks for specific development commits and PR integrations, not a release or PyPI upload record. A passing result does not carry over to a later commit or a different distribution.

| Scope | Commit or PR head | Source tests and Ruff | Installed wheel and sdist |
| --- | --- | --- | --- |
| [#40](https://github.com/onuryuksel17/bistpanel/pull/40), installed-package checks on `main` | [`cf75b05c`](https://github.com/onuryuksel17/bistpanel/commit/cf75b05cb10548d5eecb75947a336f6875e920f8) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50486564816/attempts/1) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50486564833/attempts/1) |
| [#41](https://github.com/onuryuksel17/bistpanel/pull/41), verified dividend dates on `main` | [`de1e1f00`](https://github.com/onuryuksel17/bistpanel/commit/de1e1f00479584e8da60bd0fac8966e9fa30f441) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50487879996/attempts/1) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50487879981/attempts/1) |
| [#42](https://github.com/onuryuksel17/bistpanel/pull/42), vintage and units, PR integration | [`f652b4d2`](https://github.com/onuryuksel17/bistpanel/commit/f652b4d2d6a4b65c1e828d0b177557a573c1345b) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50487807214/attempts/1) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50487807196/attempts/1) |
| #42, merge on `main` | [`6274721c`](https://github.com/onuryuksel17/bistpanel/commit/6274721c62bb9346449c6439a3213e1fd0cc68ef) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50488059568/attempts/1) | [passed](https://github.com/onuryuksel17/bistpanel/actions/runs/50488059558/attempts/1) |

The source matrix runs on Ubuntu with Python 3.10, 3.12 and 3.13. The package matrix tests the wheel and source distribution from the same build on Ubuntu and Windows with Python 3.10 and 3.13. It installs them outside the checkout and exercises synthetic CLI/Parquet, security identity and missing-return cases. PR checks and default-branch checks are listed separately.

Independent checks used bounded samples from primary sources. Those checks do not establish broad historical or delisting coverage, validate inferred capital events, or verify published return and factor series. The CI checks above use synthetic inputs and do not establish those claims. No source data or derived series are included here.

For a release, record the exact commit and links to its completed checks in this card. Follow the [release checks](RELEASING.md), and record the exact GitHub tag and PyPI version only after separately verifying publication.
