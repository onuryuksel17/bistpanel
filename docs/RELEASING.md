# Release checks

Publishing a GitHub release runs [the PyPI workflow](../.github/workflows/publish.yml). It is a real upload, not a rehearsal, and a PyPI version can never be replaced.

1. Resolve every known critical correctness issue. A documented `xfail` does not clear one.
2. Keep `CHANGELOG.md` accurate: behaviour changes, migrations and known limitations.
3. In one release commit, set the same version in `pyproject.toml`, `src/bistpanel/__init__.py` and `CITATION.cff`, and date the changelog entry.
4. Confirm `tests.yml` and `package-smoke.yml` are green on that exact commit, and run `ruff check src tests` and `pytest` locally.
5. Publish the release with tag `vX.Y.Z` on that commit. Then check the Actions run and confirm the version, wheel and sdist on PyPI. A GitHub release alone does not prove the upload.
