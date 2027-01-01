"""Cuts a page into rows, lines and clauses (decision 0049 rule 1): pure, no database.

The first word of each is an anchor the model may point at, so the same words always give the same anchors. A
printed row with a column gap is read as a table row, whatever order its words are stored in, when a row close to
it has a gap in line with its own; two columns of running text are not a table. Everything else is a printed line,
never joined to the next one, cut at the pack's literal splitters.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise

from app.features.pipeline import dates
from app.features.pipeline.lane_types import Occurrence, PageWord
from app.features.pipeline.result_rows import Layout

_ROW_GAP = 4.0  # word heights: further apart than this, two rows are not one table
_PROSE_CELL = 3  # words: two cells of this many or more, side by side, are running text in two columns


class _Rows(Layout):
    """`Layout` with what telling a table needs: where a row is down the page and where its column gaps are,
    both measured along the way the text runs, so a turned page reads as an upright one."""

    def down(self, row: Sequence[str]) -> tuple[int, float]:
        place = self._places[row[0]]
        return place.turn, place.across

    def box(self, word: PageWord) -> Sequence[float]:
        """The word's box for `dates.line_numbers`, turned upright when its text runs another way."""
        place = self._places.get(word.word_id)
        if place is None or not place.turn:
            return word.polygon or ()
        top, bottom = place.across - place.height / 2, place.across + place.height / 2
        return (place.along, top, place.along, bottom)

    def gaps(self, row: Sequence[str]) -> list[tuple[float, float]]:
        ends = [
            (self._places[a], self._places[b]) for a, b in pairwise(self.row(row[0], row)) if not self.touching(a, b)
        ]
        return [(a.along + a.length / 2, b.along - b.length / 2) for a, b in ends]

    def prose(self, row: Sequence[str]) -> bool:
        """Whether the row is two long runs of words with one gap between them."""
        ordered = self.row(row[0], row)
        cuts = [n for n, (a, b) in enumerate(pairwise(ordered), start=1) if not self.touching(a, b)]
        return len(cuts) == 1 and min(cuts[0], len(ordered) - cuts[0]) >= _PROSE_CELL

    def one_table(self, one: Sequence[str], two: Sequence[str]) -> bool:
        """Whether two rows are close, with a column gap in line."""
        a, b = self._places[one[0]], self._places[two[0]]
        if a.turn != b.turn or abs(a.across - b.across) > _ROW_GAP * max(a.height, b.height):
            return False
        return any(left < end and start < right for left, right in self.gaps(one) for start, end in self.gaps(two))


def _table_rows(words: Sequence[PageWord], layout: _Rows) -> list[list[str]]:
    """The printed rows that sit next to another row of the same table. A block of such rows of which half or more
    are two long runs of words is two columns of running text, not a table."""
    rows: list[list[str]] = []
    for word in (w for w in words if layout.placed(w.word_id)):
        row = next((r for r in rows if layout.together(r[0], word.word_id)), None)
        if row is None:
            rows.append([word.word_id])
        else:
            row.append(word.word_id)
    rows.sort(key=layout.down)
    blocks = [rows[:1]]
    for above, below in pairwise(rows):
        if layout.one_table(above, below):
            blocks[-1].append(below)
        else:
            blocks.append([below])
    return [
        row for block in blocks if len(block) > 1 and 2 * sum(map(layout.prose, block)) < len(block) for row in block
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
    layout = _Rows((w.word_id, w.polygon or ()) for w in words)
    lines = dates.line_numbers((w.word_id, layout.box(w)) for w in words)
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
