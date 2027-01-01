"""Hand-made answers in the per-issue shape of T-07d (seventh review B.1). Words are made up."""

from __future__ import annotations

from typing import Any


def none(n: int) -> dict[str, Any]:
    return {"issue": f"i{n}", "grade": "none"}


def cannot(n: int) -> dict[str, Any]:
    return {"issue": f"i{n}", "grade": "cannot_assess"}


def link(n: int, grade: str, reason: str, *spans: tuple[str, str]) -> dict[str, Any]:
    return {"issue": f"i{n}", "grade": grade, "reason": reason, "spans": [{"from": a, "to": b} for a, b in spans]}


def entry(label: str, *issue_results: dict[str, Any]) -> dict[str, Any]:
    return {"entry": label, "issue_results": list(issue_results)}


def answer(*entries: dict[str, Any]) -> dict[str, Any]:
    return {"results": list(entries)}
