"""Loads the synthetic bundle generator, which lives outside the API package."""

from __future__ import annotations

import importlib.util
import sys
from typing import Any

from tests.support.packs import REPO


def generator_module(name: str) -> Any:
    """One module of the synthetic bundle generator, loaded from `evals/generator`."""
    generator = REPO / "evals" / "generator"
    sys.path.insert(0, str(generator))
    try:
        spec = importlib.util.spec_from_file_location(f"eval_{name}", generator / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # dataclasses look their own module up by name
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(generator))
    return module
