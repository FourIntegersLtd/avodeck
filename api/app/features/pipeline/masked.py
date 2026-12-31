"""Putting back the names the model was not shown (rules 2 and 7, WRONG-007): pure, no database.

Identifiers are replaced by placeholders before a page is sent (`pii.strip`). A name of several words becomes one
placeholder on the first word's line; the other words are not sent at all, so their ids are never seen. A model that
copies a sentence faithfully then gives "Mrs [NAME_1] reports ..." and cites every id it saw, which is refused twice
over: the placeholder is not on the page, and the ids have a gap. A letter names its patient in most sentences, so
that could cost a clean page every fact.

`Masked(ordered, sent)` compares the page's words with the text that was sent. `restore(answer)` gives the answer with
the unseen ids of a masked run added after its first id, and each name placeholder replaced by the words printed
there. When a name is printed several ways ("Mrs Smith", "Ann Smith"), the way that the fact's own words support is
taken; a field that is only a name is filled in when the page prints that name one way, else left to be dropped. The
provenance check then runs as for any other value, so nothing is accepted that the page does not print.

Two names with only space or a comma between them are one line under one id ("[NAME_1] [NAME_2]"), and a sentence
may quote one of them alone. `found` (`pii.spans` of the page's plain text) says which words each name covered, so
each placeholder is read back by itself. The stored value is always the page's own spelling: a name corrected on the
case later rewrites nothing (rule 2).

Only names are put back. A value holding any other identifier (a number, an address, a birth date) is still refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.ai import pii, provenance

_ANY = re.compile(r"\[[A-Z][A-Z_]*_\d+\]")
_NAME = re.compile(rf"\[{pii.NAME}_\d+\]")


class Masked:
    def __init__(self, ordered: Sequence[tuple[str, str]], sent: str, found: Sequence[pii.Span] = ()) -> None:
        """`ordered`: the page's words in reading order; `sent`: `extract.page_text`, one `<id> <words>` per line;
        `found`: where the identifiers are in `extract.plain_text(ordered)`."""
        place = {word_id: n for n, (word_id, _) in enumerate(ordered)}
        lines = [parts for line in sent.split("\n") if (parts := line.partition(" "))[0] in place]
        starts = [place[word_id] for word_id, _, _ in lines]
        ends = [*starts[1:], len(ordered)] if starts else []  # a page with no words sent no lines
        self._words = dict(ordered)
        self._run: dict[str, list[str]] = {}  # the first id of a masked run -> every id of it
        self._names: dict[str, list[tuple[str, str]]] = {}  # the same id -> each name as sent and as printed
        self._lines: list[tuple[str, str]] = []  # each such line's names together, as sent and as printed
        spans: list[pii.Span] = [s for s in found if s.kind == pii.NAME]
        texts = [" ".join(text.split()) for _, text in ordered]
        offsets = [0]  # where each word starts in the plain text, and where one more would
        for text in texts:
            offsets.append(offsets[-1] + len(text) + 1)
        plain = " ".join(texts)
        for (word_id, _, shown), start, end in zip(lines, starts, ends, strict=True):
            marks = list(_ANY.finditer(shown))
            if not marks:
                continue
            self._run[word_id] = [w for w, _ in ordered[start:end]]
            printed = " ".join(texts[start:end])
            before, after = shown[: marks[0].start()], shown[marks[-1].end() :]
            if (
                all(_NAME.fullmatch(m.group()) for m in marks)
                and len(before) + len(after) < len(printed)
                and printed.startswith(before)
                and printed.endswith(after)
            ):
                names = shown[len(before) : len(shown) - len(after)]
                line = (names, printed[len(before) : len(printed) - len(after)])
                self._lines.append(line)
                here = [s for s in spans if offsets[start] <= s.start and s.end < offsets[end]]
                if len(marks) > 1 and len(here) == len(marks):
                    pairs = zip(marks, here, strict=True)
                    self._names[word_id] = [(m.group(), plain[s.start : s.end]) for m, s in pairs]
                else:
                    self._names[word_id] = [line]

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
        here = [name for w in cited for name in self._names.get(w, [])]
        fields = {
            name: self._field(value) if isinstance(value, str) else value
            for name, value in (fact.get("fields") or {}).items()
        }
        value = self._read(str(fact.get("value", "")), here, whole)
        return {**fact, "fields": fields, "value": value, "word_ids": whole}

    def _field(self, text: str) -> str:
        everywhere = [name for names in self._names.values() for name in names]
        if _NAME.sub("", text).strip(" ,.;:"):  # other words with the name say which of its places is meant
            return self._read(text, everywhere, list(self._words))
        wanted = text.strip(" ,.;:")
        # What a whole line printed says it first; a name that only ever shared a line is taken from its own part.
        printed = {there for names, there in self._lines if names.strip(" ,.;:") == wanted}
        if not printed:
            printed = {there for names, there in everywhere if names == wanted}
        return printed.pop() if len(printed) == 1 else text

    def _read(self, text: str, names: Sequence[tuple[str, str]], word_ids: Sequence[str]) -> str:
        """`text` with its placeholders replaced by names printed one after another in `names`, starting at the first
        one that makes a run of words found in `word_ids`; unchanged when none does."""
        if not _NAME.search(text):
            return text
        for start in range(len(names)):
            read, at = text, 0
            for sent, printed in names[start:]:
                found = read.find(sent, at)
                if found < 0:
                    break
                read = read[:found] + printed + read[found + len(sent) :]
                at = found + len(printed)
            if not _NAME.search(read) and provenance.supported(read, word_ids, self._words):
                return read
        return text
