"""Putting back the names the model was not shown (rules 2 and 7, WRONG-007): pure, no database.

Identifiers are replaced by placeholders before a page is sent (`pii.strip`). A name of several words becomes one
placeholder on the first word's line; the other words are not sent at all, so their ids are never seen. A model that
copies a sentence faithfully then gives "Mrs [NAME_1] reports ..." and cites every id it saw, which is refused twice
over: the placeholder is not on the page, and the ids have a gap. A letter names its patient in most sentences, so
that could cost a clean page every fact.

`Masked(ordered, sent)` compares the page's words with the text that was sent. `restore(answer)` gives the answer with
the unseen ids of a masked run added after its first id, and each name placeholder replaced by the words printed
there. The provenance check then runs as for any other value, so nothing is accepted that the page does not print.

Only names are put back. A value holding any other identifier (a number, an address, a birth date) is still refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.ai import pii

_ANY = re.compile(r"\[[A-Z][A-Z_]*_\d+\]")
_NAME = re.compile(rf"\[{pii.NAME}_\d+\]")


class Masked:
    def __init__(self, ordered: Sequence[tuple[str, str]], sent: str) -> None:
        """`ordered`: the page's words in reading order; `sent`: `extract.page_text`, one `<id> <words>` per line."""
        place = {word_id: n for n, (word_id, _) in enumerate(ordered)}
        lines = [parts for line in sent.split("\n") if (parts := line.partition(" "))[0] in place]
        starts = [place[word_id] for word_id, _, _ in lines]
        self._run: dict[str, list[str]] = {}  # the first id of a masked run -> every id of it
        self._names: dict[str, dict[str, str]] = {}  # a name's placeholder -> first id of a run -> the words there
        for (word_id, _, shown), start, end in zip(lines, starts, [*starts[1:], len(ordered)], strict=True):
            marks = _ANY.findall(shown)
            if not marks:
                continue
            self._run[word_id] = [w for w, _ in ordered[start:end]]
            real = " ".join(" ".join(text.split()) for _, text in ordered[start:end])
            before, _, after = shown.partition(marks[0])
            if len(marks) == 1 and _NAME.fullmatch(marks[0]) and real.startswith(before) and real.endswith(after):
                self._names.setdefault(marks[0], {})[word_id] = real[len(before) : len(real) - len(after)]

    def restore(self, answer: Mapping[str, Any]) -> dict[str, Any]:
        """The page's answer with its facts and entries as the page prints them; the rest is unchanged."""
        if not self._run:
            return dict(answer)
        entries = [
            {**e, "last_word_id": self._run.get(str(e.get("last_word_id")), [e.get("last_word_id")])[-1]}
            for e in answer.get("entries", [])
        ]
        return {**answer, "facts": [self._fact(f) for f in answer.get("facts", [])], "entries": entries}

    def _fact(self, fact: Mapping[str, Any]) -> dict[str, Any]:
        cited = [str(w) for w in fact.get("word_ids", [])]
        whole = list(dict.fromkeys(w for word_id in cited for w in self._run.get(word_id, [word_id])))
        fields = {
            name: self._named(value, cited) if isinstance(value, str) else value
            for name, value in (fact.get("fields") or {}).items()
        }
        return {**fact, "fields": fields, "value": self._named(str(fact.get("value", "")), cited), "word_ids": whole}

    def _named(self, text: str, cited: Sequence[str]) -> str:
        """`text` with each name placeholder replaced: by the words at the run the fact cites, taken in order when it
        cites several, else by those of the name's first run on the page."""
        seen: dict[str, int] = {}

        def words(match: re.Match[str]) -> str:
            mark = match.group()
            runs = self._names.get(mark)
            if not runs:
                return mark
            here = [runs[w] for w in cited if w in runs] or list(runs.values())
            n = seen.get(mark, 0)
            seen[mark] = n + 1
            return here[min(n, len(here) - 1)]

        return _NAME.sub(words, text)
