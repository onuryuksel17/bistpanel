"""Check the repository's three version declarations without importing bistpanel (Python 3.11+)."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[1]


def check(root: Path) -> str:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    init = ast.parse((root / "src/bistpanel/__init__.py").read_text(encoding="utf-8"))
    assignments = [
        node.value for node in init.body if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(isinstance(t, ast.Name) and t.id == "__version__"
                for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))
    ]
    if len(assignments) != 1 or not isinstance(assignments[0], ast.Constant):
        raise ValueError("__init__.py needs exactly one literal __version__ declaration")
    package = assignments[0].value
    # Our CFF convention is one top-level, single-line scalar. Ignore nested reference versions.
    lines = (root / "CITATION.cff").read_text(encoding="utf-8").splitlines()
    fields = [line for line in lines if re.match(r"^version[ \t]*:", line)]
    scalar = re.fullmatch(r"""version[ \t]*:[ \t]+(['"]?)([0-9][A-Za-z0-9.+!_-]*)\1(?:[ \t]+#.*)?[ \t]*""", fields[0]) if len(fields) == 1 else None
    if not scalar:
        raise ValueError("CITATION.cff needs exactly one top-level single-line version")
    citation = scalar[2]
    if not isinstance(project, str) or project != package or project != citation:
        raise ValueError(f"version mismatch: pyproject={project!r}, __init__={package!r}, CITATION={citation!r}")
    return project


if __name__ == "__main__":
    try:
        print(f"Version declarations agree: {check(ROOT)}")
    except (OSError, ValueError, SyntaxError, KeyError, TypeError) as exc:
        sys.exit(f"Version check failed: {exc}")
