"""Evaluation code never reaches the product: nothing outside `app/evals` imports `app.evals`.

What the harnesses print comes from invented bundles and says nothing about real records (decision 0048, point 10),
so no route, job, report or screen may be able to read it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"


def _imports(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            names |= {base} | {f"{base.rstrip('.') if node.module else base}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)  # importlib.import_module("app.evals...")
    return names


def _reaches_evals(source: str) -> bool:
    return any(re.match(r"(app\.|\.+)evals(\.|$)", name) for name in _imports(source))


def test_the_check_sees_every_way_to_import_it() -> None:
    for line in (
        "import app.evals.links",
        "from app.evals import focus_routes",
        "from app import evals",
        "from app.evals.focus_routes import report",
        "importlib.import_module('app.evals.run')",
        "from .evals import links",
        "from .. import evals",
    ):
        assert _reaches_evals(line), line
    assert not _reaches_evals("from app.features.pipeline import focus")


def test_product_code_never_imports_the_evaluation_code() -> None:
    evals = APP / "evals"
    found = [
        str(path.relative_to(APP))
        for path in sorted(APP.rglob("*.py"))
        if evals not in path.parents and _reaches_evals(path.read_text())
    ]
    assert found == []
