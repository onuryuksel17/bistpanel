# Release checks

A published GitHub release triggers [the PyPI publication workflow](../.github/workflows/publish.yml). Publishing a release is **not** a packaging rehearsal; a successful build job hands its artifacts to a separate PyPI job using the protected environment and OIDC.

Record the tested commit and check links in the [release evidence card](RELEASE-EVIDENCE.md).

1. Choose a tested target commit. Audit changes since the previous released tag, keep the changelog and migration notes accurate, and resolve all known critical correctness issues. For a financial fix keep an independently computed expectation and the input-data limits. A green run with a documented expected failure does not clear an unresolved critical issue.
2. Confirm the supported CI matrix in [tests.yml](../.github/workflows/tests.yml) is green on the final target or its reviewed integration, and verify the default branch after merge. Run Ruff and the full tests locally too. Check release blockers separately from expected failures.
3. In a dedicated release commit, align the version in `pyproject.toml` and `src/bistpanel/__init__.py`; check `CITATION.cff` and the changelog for the release's version and date. Match the intended `vX.Y.Z` tag to that exact commit. Do not substitute an old tag or try to replace existing PyPI files.
4. Build a source distribution and a wheel from it in a clean copy (`python -m build`). Install that wheel into a fresh environment with the project dependencies; from outside the checkout, verify distribution metadata and `bistpanel.__version__` agree, run `bistpanel --help`, and exercise one changed public entry point.
5. An authorized maintainer verifies the intended PyPI project and authorized GitHub owner, repository, workflow filename and environment in PyPI Trusted Publishing. Diagnostics must not print tokens or credentials. For setup consult [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers/). Previous uploads alone do not establish current authorization.
6. Only after the release criteria are satisfied, publish the GitHub release. Check the Actions build and publish jobs, then independently verify the GitHub release, the exact version on PyPI and its wheel and sdist. Report what actually happened; a GitHub release alone is not proof of a PyPI upload.
