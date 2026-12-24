"""The codes search of focused review (decision 0048): codes printed on an entry that the pack lists for the case.

The pack's code systems say what a code looks like and its list says which ones belong to a topic, and between which
dates. A piece of text only counts when it is exactly a listed code in use on the entry's own date, so a telephone
number, a date or an identifier never raises. An entry with no date is compared with every line: doubt includes.
Pure: no database and no model. A raise holds word ids, never the code itself.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from app.core.focus_rules import CodeSystem, FocusCode
from app.features.pipeline.focus import Entry, Raise

LISTED_CODE = "listed_code"  # the reason key of every raise of this search
NO_LIST = "the pack has no code list for the topic"


@dataclass(frozen=True)
class CodeSearch:
    systems: tuple[CodeSystem, ...]
    listed: tuple[FocusCode, ...]

    @classmethod
    def from_pack(cls, pack: Any, topics: Collection[str]) -> CodeSearch | None:
        """None when the pack lists no code for these topics: there is nothing to look for."""
        listed = tuple(line for line in pack.focus_codes(None) if line.topic in topics)
        used = {line.system for line in listed}
        return cls(tuple(s for s in pack.focus_code_systems() if s.key in used), listed) if listed else None

    def raises(self, entry: Entry) -> tuple[Raise, ...]:
        """One raise for each place a listed code stands, in reading order, citing the words it is printed in."""
        wanted = {(line.system, line.code) for line in self.listed if line.applies_on(entry.event_date)}
        ends, text = [], ""
        for word in entry.words:
            text += word.text + " "
            ends.append(len(text) - 1)
        starts = [0, *(end + 1 for end in ends[:-1])]
        places = sorted(
            {
                match.span()
                for system in self.systems
                for pattern in system.patterns
                for match in pattern.finditer(text)
                if (system.key, match.group(0)) in wanted
            }
        )
        cited = (
            tuple(w.word_id for w, a, b in zip(entry.words, starts, ends, strict=True) if a < last and first < b)
            for first, last in places
        )
        return tuple(Raise("codes", reason_key=LISTED_CODE, word_ids=ids) for ids in dict.fromkeys(cited))
