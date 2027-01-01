"""Cuts a page into rows, lines and clauses (decision 0049 rule 1): pure, no database.

The first word of each is an anchor the model may point at, so the same words always give the same anchors. A
printed row with a column gap, next to another such row, is read as a table row, whatever order its words are
stored in. Everything else is a printed line, never joined to the next one, cut at the pack's literal splitters.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise

from app.features.pipeline import dates
from app.features.pipeline.lane_types import Occurrence, PageWord
from app.features.pipeline.result_rows import Layout


def _table_rows(words: Sequence[PageWord], layout: Layout) -> list[list[str]]:
    """The printed rows that have a column gap and sit next to another row that has one."""
    placed = [w for w in words if layout.placed(w.word_id)]
    height = {w.word_id: sum((w.polygon or ())[1::2]) / 4 for w in placed}
    rows: list[list[str]] = []
    for word in placed:
        row = next((r for r in rows if layout.together(r[0], word.word_id)), None)
        if row is None:
            rows.append([word.word_id])
        else:
            row.append(word.word_id)
    rows.sort(key=lambda r: height[r[0]])
    gapped = [any(not layout.touching(a, b) for a, b in pairwise(layout.row(r[0], r))) for r in rows]
    return [
        row
        for n, row in enumerate(rows)
        if gapped[n] and ((n > 0 and gapped[n - 1]) or (n + 1 < len(rows) and gapped[n + 1]))
    ]


def _cuts(texts: Sequence[str], splitters: Sequence[str]) -> list[int]:
    """The places in a line (word numbers) where a new clause starts. A splitter with words in it starts the new
    clause at its first word; one that is only punctuation ends the clause with the word that carries it."""
    joined = " ".join(texts).lower()
    starts = [0]
    for text in texts[:-1]:
        starts.append(starts[-1] + len(text.lower()) + 1)

    def word_at(position: int) -> int:
        return sum(1 for start in starts if start <= position) - 1

    cuts: set[int] = set()
    for splitter in splitters:
        wanted = splitter.strip().lower()
        letters = re.search(r"\w", wanted)
        if not wanted:
            continue
        before = r"(?<!\w)" if wanted[0].isalnum() else ""
        after = r"(?!\w)" if wanted[-1].isalnum() else ""
        if letters is None:
            after = r"(?!\S)"
        for match in re.finditer(before + re.escape(wanted) + after, joined):
            if letters is None:
                cuts.add(word_at(match.end() - 1) + 1)
            else:
                cuts.add(word_at(match.start() + letters.start()))
    return sorted(c for c in cuts if 0 < c < len(texts))


def segment(words: Sequence[PageWord], splitters: Sequence[str]) -> tuple[Occurrence, ...]:
    """The page's occurrences in the order of their first words; every word is in exactly one."""
    layout = Layout((w.word_id, w.polygon or ()) for w in words)
    lines = dates.line_numbers((w.word_id, w.polygon or ()) for w in words)
    position = {w.word_id: n for n, w in enumerate(words)}
    found: list[Occurrence] = []
    taken: set[str] = set()
    for row in _table_rows(words, layout):
        ids = tuple(sorted(row, key=position.__getitem__))
        taken.update(ids)
        found.append(Occurrence(ids[0], "row", ids))
    runs: list[list[PageWord]] = []
    previous: int | None | str = "start"
    for word in words:
        if word.word_id in taken:
            previous = "start"
            continue
        # words with no place on the picture share one line while they follow each other
        key = lines[word.word_id] if layout.placed(word.word_id) else None
        if key != previous:
            runs.append([])
        runs[-1].append(word)
        previous = key
    for run in runs:
        cuts = _cuts([w.text for w in run], splitters)
        for first, end in pairwise([0, *cuts, len(run)]):
            ids = tuple(w.word_id for w in run[first:end])
            found.append(Occurrence(ids[0], "clause" if cuts else "line", ids))
    return tuple(sorted(found, key=lambda o: position[o.occurrence_id]))
