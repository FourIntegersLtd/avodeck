"""The fixed sample of synthetic pages for the paid live check: every planted item and every page style
first, then a fill in a fixed order. No randomness, so both arms read the same pages.
"""

from __future__ import annotations

import collections
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PER_ITEM = 16  # a planted item on more pages than this is represented by the first ones
DUPLICATE_ITEM, DUPLICATES_TAKEN = "1", 3


@dataclass(frozen=True)
class Sample:
    pages: tuple[int, ...]
    styles: dict[str, int]


def _rows(expected: Path, name: str) -> Any:
    return json.loads((expected / name).read_text())


def planted_pages(expected: Path) -> dict[str, list[int]]:
    """Each planted item with a page of its own, and its pages."""
    found: dict[str, set[int]] = collections.defaultdict(set)
    for item, pages in _rows(expected, "planted.json").items():
        found[str(item)].update(int(p) for p in pages)
    for name in ("facts.json", "missing.json"):
        for row in _rows(expected, name):
            if row.get("planted"):
                found[str(row["planted"])].add(int(row["page"]))
    for row in _rows(expected, "pages.json"):
        for key in ("references_out", "availability"):
            for entry in row.get(key) or []:
                if entry.get("planted"):
                    found[str(entry["planted"])].add(int(row["page"]))
    return {item: sorted(pages) for item, pages in sorted(found.items())}


def _styles(expected: Path) -> dict[int, str]:
    types = {int(r["page"]): r["document_type"] for r in _rows(expected, "sources.json")}
    return {
        int(p["page"]): f"{p['group']}/{types[int(p['page'])]}/{p['quality']}" for p in _rows(expected, "pages.json")
    }


def _wanted_first(expected: Path) -> list[int]:
    originals = {int(r["page"]): int(r["copy_of_page"]) for r in _rows(expected, "duplicates.json")}
    chosen: list[int] = []
    for item, pages in planted_pages(expected).items():
        if item == DUPLICATE_ITEM:
            for page in pages[:DUPLICATES_TAKEN]:
                chosen += [page, *([originals[page]] if page in originals else [])]
        else:
            chosen += pages[:PER_ITEM]
    return chosen


def _also_wanted(expected: Path) -> list[int]:
    """A few pages of the harder cases: crossed out, unreadable, dates received, repeat or one-off."""
    pages = _rows(expected, "pages.json")
    facts = _rows(expected, "facts.json")
    return [
        *[int(p["page"]) for p in pages if p.get("struck_out")][:4],
        *sorted(int(p) for p in _rows(expected, "unreadable.json"))[:3],
        *[int(p["page"]) for p in pages if p.get("availability")][:8],
        *[int(f["page"]) for f in facts if f["fields"].get("issue_type")][:6],
    ]


def select(expected: Path, pages: int) -> Sample:
    styles = _styles(expected)
    chosen = set(_wanted_first(expected))
    covered = {styles[p] for p in chosen}
    for page in sorted(styles):
        if styles[page] not in covered:
            covered.add(styles[page])
            chosen.add(page)
    if len(chosen) > pages:
        raise ValueError(f"covering every page style and planted item needs {len(chosen)} pages")
    rest = [p for p in _also_wanted(expected) if p not in chosen]
    rest += sorted(styles, key=lambda p: hashlib.sha256(f"live-check:{p}".encode()).hexdigest())
    for page in rest:
        if len(chosen) >= pages:
            break
        chosen.add(page)
    ordered = tuple(sorted(chosen))
    return Sample(ordered, dict(sorted(collections.Counter(styles[p] for p in ordered).items())))
