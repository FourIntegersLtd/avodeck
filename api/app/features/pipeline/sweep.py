"""The recall sweep (decision 0049 rule 3): parts of a page that look like facts and that no fact cites. Pure: no
database, no model, no clock, no logging.

- `candidates(words, occurrences, facts, pack, rules)`: one region per occurrence that a detector or a structural
  check raises (and one per uncovered action-target pair), highest rank first. A region is kept whatever its context
  says (negated, historical, a relative's): it is labelled. A match on the pack's `not_a_fact` lists only lowers rank.
- `batches(candidates, size)`: the candidates in rank order, cut into questions; none is left out.

Vocabularies, dates and context cues come from the pack (rule 11). Terms match whole words, ignoring case.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from app.core.ai.provenance import atoms
from app.core.packs import MergedPack
from app.features.pipeline import dates
from app.features.pipeline.lane_types import Candidate, Occurrence, PageWord, PointedFact

SWEEP_BATCH_REGIONS = 8
LOW_CONFIDENCE = 0.6
_LOOSE_WORDS = 40  # the longest run of words in no occurrence, where the page gives no lines
_NEAR = 8  # words from a drug to its dose number and frequency
_NOT_A_FACT_RANK = 0.1
_RANGE = re.compile(r"^\W*\d+(?:\.\d+)?\s*[-\u2013]\s*\d+(?:\.\d+)?")
_SPAN = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[-\u2013]\s*\d+(?:\.\d+)?")
_DAY_FIRST = re.compile(r"^\W*\d{1,2}[^\W\d_]{0,2}\W*$")
_SHORT_YEAR = re.compile(r"^\W*\d{2}\W*$")
_FULL_YEAR = re.compile(r"^\W*\d{4}\W*$")
_HEADING_WORDS = 4
_CARRIED = ("temporality", "attribution")  # a heading says these of what is under it
_UNIT_CLASSES = ("result_unit", "result_flag", "dose_unit")
_RESULT_CLASSES = ("result_unit", "result_flag")
_LISTS = ("allergy_list", "past_medication_list")
_DEFAULTS = {"polarity": "stated", "temporality": "current", "attribution": "patient"}
_RANKS = {"prescription_like": 2.5, "number_unit": 2.0, "table_row": 1.5, "date": 1.0, "heading_value": 0.8}
_TERM_RANK = 1.5
_CHECK_RANK = 3.0
_LOW_NEAR_RANK, _LOW_FAR_RANK = 0.7, 0.3


class SweepRules(Protocol):
    """The slots of the pack's extraction rules that the sweep reads (`MergedPack.extraction_rules()`)."""

    @property
    def sweep(self) -> Mapping[str, Mapping[str, Sequence[str]]]: ...  # "terms", "kinds", "not_a_fact"

    @property
    def context(self) -> Mapping[str, Mapping[str, Sequence[str]]]: ...  # feature: value: cue words

    @property
    def mandatory_fields(self) -> Mapping[str, Sequence[str]]: ...

    @property
    def action_kinds(self) -> Sequence[str]: ...

    @property
    def clause_splitters(self) -> Sequence[str]: ...


@lru_cache(maxsize=4096)  # the packs' phrases only, never a page's words
def _wanted(phrase: str) -> tuple[str, ...]:
    return tuple(atoms(phrase))


@dataclass(frozen=True)
class _Hit:
    name: str
    at: tuple[int, ...]  # word positions, in order


class _Segment:
    """One occurrence (or a run of words in none), with its atoms and term matches."""

    def __init__(
        self, words: Sequence[PageWord], at: Sequence[int], occurrence: Occurrence | None, rules: SweepRules
    ) -> None:
        self.at = tuple(at)
        self.occurrence_id = occurrence.occurrence_id if occurrence else None
        self.kind = occurrence.kind if occurrence else "line"
        self.stream = [(atom, i) for i in self.at for atom in atoms(words[i].text)]
        self.hits: list[_Hit] = []
        for name, terms in rules.sweep["terms"].items():
            longest = {found[0]: found for found in sorted(self.find(terms), key=len)}  # one match per start
            self.hits += [_Hit(name, found) for found in sorted(longest.values())]
        self.listed = False  # on one of the pack's `not_a_fact` lists
        self.exempt = False  # on an allergy or past-medication list: its rows need no fact

    def find(self, phrases: Sequence[str]) -> list[tuple[int, ...]]:
        """Where any of the phrases stands, as whole words."""
        found: set[tuple[int, ...]] = set()
        said = tuple(atom for atom, _ in self.stream)
        for phrase in phrases:
            wanted = _wanted(phrase)
            for n in range(len(said) - len(wanted) + 1 if wanted else 0):
                if said[n : n + len(wanted)] == wanted:
                    found.add(tuple(sorted({i for _, i in self.stream[n : n + len(wanted)]})))
        return sorted(found)

    def only(self, phrases: Sequence[str]) -> bool:
        """The segment is one of the phrases and nothing else."""
        said = tuple(atom for atom, _ in self.stream)
        return any(said == _wanted(phrase) for phrase in phrases)

    def named(self, name: str) -> list[_Hit]:
        return [h for h in self.hits if h.name == name]


def _lines(words: Sequence[PageWord], at: Sequence[int]) -> list[list[int]]:
    """A run of words in no occurrence, cut by printed line; a word with no box stays with the one before it, up to
    `_LOOSE_WORDS`."""
    on = dates.line_numbers([(words[i].word_id, words[i].polygon or ()) for i in at])
    out: list[list[int]] = []
    boxed = None  # the line of the last word that had a box
    for i in at:
        line = on[words[i].word_id] if words[i].polygon else None
        if not out or len(out[-1]) >= _LOOSE_WORDS or (line is not None and boxed is not None and line != boxed):
            out.append([])
        out[-1].append(i)
        boxed = line if line is not None else boxed
    return out


def _segments(words: Sequence[PageWord], occurrences: Sequence[Occurrence], rules: SweepRules) -> list[_Segment]:
    position = {w.word_id: i for i, w in enumerate(words)}
    taken: set[int] = set()
    parts: list[tuple[list[int], Occurrence | None]] = []
    for occurrence in occurrences:
        at = sorted(position[w] for w in occurrence.word_ids if w in position and position[w] not in taken)
        taken.update(at)
        parts.append((at, occurrence))
    loose: list[int] = []
    for i in [*range(len(words)), len(words)]:
        if i < len(words) and i not in taken:
            loose.append(i)
        elif loose:
            parts += [(line, None) for line in _lines(words, loose)]
            loose = []
    live = [([i for i in at if not words[i].struck], occurrence) for at, occurrence in parts]
    return [_Segment(words, at, o, rules) for at, o in sorted((p for p in live if p[0]), key=lambda p: p[0][0])]


def _mark_listed(segments: Sequence[_Segment], rules: SweepRules) -> None:
    """A segment is listed when it holds a list phrase, or it names a drug under a list's heading: the nearest
    segment before it that names none, and that is the list's phrase alone."""
    lists = rules.sweep["not_a_fact"]
    every = [p for phrases in lists.values() for p in phrases]
    headed = [p for name in _LISTS for p in lists.get(name, ())]
    heading = False
    for segment in segments:
        drug = bool(segment.named("drug"))
        segment.exempt = bool(segment.find(headed)) or (drug and heading)
        segment.listed = bool(segment.find(every)) or segment.exempt
        if not drug:
            heading = segment.only(headed)


def _numbers(words: Sequence[PageWord], segment: _Segment, dated: set[int]) -> list[int]:
    """Positions in the segment's atom stream of numbers that are not part of a date."""
    return [n for n, (atom, i) in enumerate(segment.stream) if atom[-1] in "0123456789%" and i not in dated]


def _numbers_with_unit(words: Sequence[PageWord], segment: _Segment, dated: set[int]) -> list[tuple[int, str]]:
    """`(word position, unit class)` of each number followed by a unit, a flag or a range."""
    found: list[tuple[int, str]] = []
    order = {i: n for n, i in enumerate(segment.at)}
    for n in _numbers(words, segment, dated):
        atom, i = segment.stream[n]
        after = segment.stream[n + 1][1] if n + 1 < len(segment.stream) else None
        unit = next(
            (name for name in _UNIT_CLASSES for h in segment.named(name) if after is not None and h.at[0] == after),
            None,
        )
        following = " ".join(words[j].text for j in segment.at[order[i] + 1 : order[i] + 4])
        if unit is None and (atom.endswith("%") or _RANGE.match(following)):
            unit = _RESULT_CLASSES[0]
        if unit is not None:
            found.append((i, unit))
    return found


def _in_ranges(words: Sequence[PageWord], segment: _Segment) -> set[int]:
    """The words that print a range."""
    spans: list[tuple[int, int, int]] = []
    text = ""
    for i in segment.at:
        start = len(text) + bool(text)
        text = f"{text} {words[i].text}" if text else words[i].text
        spans.append((i, start, len(text)))
    return {i for m in _SPAN.finditer(text) for i, a, b in spans if a < m.end() and b > m.start()}


def _prescription_like(words: Sequence[PageWord], segment: _Segment, dated: set[int]) -> list[_Hit]:
    """The drug matches with a dose number and a frequency near them, counted along the segment."""
    order = {i: n for n, i in enumerate(segment.at)}
    numbers = [segment.stream[n][1] for n in _numbers(words, segment, dated)]
    return [
        drug
        for drug in segment.named("drug")
        if any(abs(order[i] - order[drug.at[0]]) <= _NEAR for i in numbers)
        and any(abs(order[h.at[0]] - order[drug.at[0]]) <= _NEAR for h in segment.named("frequency"))
    ]


def _names_a_month(word: str, pack: MergedPack) -> bool:
    """Read as a month of a made-up date: a word for a stretch of time ("min", "day") gives another day."""
    clean = word.strip(".,;:()[]")
    read = dates.read_date(f"13 {clean} 2000", pack) if clean.isalpha() else None
    return read is not None and (read.day, read.year) == (13, 2000)


def _month_dates(words: Sequence[PageWord], pack: MergedPack) -> list[tuple[int, ...]]:
    """Dates `dates.find` does not read: a month's name before a four-digit year, or between a day and a two-digit
    year. The names are the pack language's."""
    said = [w.text for w in words]
    found: list[tuple[int, ...]] = []
    for i in range(len(words) - 1):
        day = i > 0 and bool(_DAY_FIRST.match(said[i - 1]))
        year = bool(_FULL_YEAR.match(said[i + 1])) or (day and bool(_SHORT_YEAR.match(said[i + 1])))
        if year and _names_a_month(said[i], pack):
            found.append(tuple(range(i - day, i + 2)))
    return found


def _is_marked_heading(words: Sequence[PageWord], segment: _Segment) -> bool:
    """A heading by its colon or its capitals."""
    said = [words[i].text for i in segment.at]
    letters = [c for text in said for c in text if c.isalpha()]
    return said[-1].endswith(":") or (len(letters) >= 3 and all(c.isupper() for c in letters))


def _is_heading(words: Sequence[PageWord], segment: _Segment) -> bool:
    said = [words[i].text for i in segment.at]
    letters = [c for text in said for c in text if c.isalpha()]
    if _is_marked_heading(words, segment):
        return True
    return (  # a short line in title case, naming nothing the detectors know
        len(said) <= _HEADING_WORDS
        and len(letters) >= 3
        and all(text[0].isupper() and text.replace("-", "").isalpha() for text in said)
        and not segment.hits
    )


def _clauses(words: Sequence[PageWord], segment: _Segment, rules: SweepRules) -> list[set[int]]:
    """The segment cut at the pack's splitters: a word splitter starts a clause, a mark ends one."""
    starts = {h[0] for h in segment.find(rules.clause_splitters)}
    marks = tuple(s for s in rules.clause_splitters if not _wanted(s))
    found: list[set[int]] = [set()]
    for i in segment.at:
        if i in starts:
            found.append(set())
        found[-1].add(i)
        if marks and words[i].text.endswith(marks):
            found.append(set())
    return [clause for clause in found if clause]


def _said(segment: _Segment, values: Mapping[str, Sequence[str]], within: set[int]) -> str | None:
    return next((v for v in sorted(values) if any(set(h) <= within for h in segment.find(values[v]))), None)


def _carried(
    words: Sequence[PageWord], segments: Sequence[_Segment], rules: SweepRules
) -> dict[_Segment, dict[str, str]]:
    """What the heading above each segment says of it. A marked heading, a cue on its own or a line with a colon
    ends the one before (a title-case line may be a list item, and does not); a colon part-way along a line is a
    label with its value, which says nothing of the lines below."""
    cues = [p for f in _CARRIED for phrases in rules.context.get(f, {}).values() for p in phrases]
    found: dict[_Segment, dict[str, str]] = {}
    under: dict[str, str] = {}
    for segment in segments:
        found[segment] = under
        colon = any(words[i].text.endswith(":") for i in segment.at)
        if colon and not words[segment.at[-1]].text.endswith(":"):
            under = {}
        elif colon or segment.only(cues) or _is_marked_heading(words, segment):
            said = {f: _said(segment, rules.context.get(f, {}), set(segment.at)) for f in _CARRIED}
            under = {f: v for f, v in said.items() if v is not None}
    return found


def _context(
    words: Sequence[PageWord], region: _Region, carried: Mapping[str, str], rules: SweepRules
) -> dict[str, str]:
    """What the region's own clauses say, else its heading. A feature nothing says, or that its clauses disagree
    about, takes the default and is named under `defaulted`."""
    segment, at = region.segment, set(region.at)
    focus = {h.at[0] for h in segment.hits if set(h.at) <= at} or at
    clauses = [c for c in _clauses(words, segment, rules) if c & focus]
    found = dict(_DEFAULTS)
    unsaid = set(_DEFAULTS)
    for feature, values in rules.context.items():
        if feature == "action_status" and region.status_in is not None:
            said = {_said(segment, values, region.status_in)}
        else:
            said = {_said(segment, values, clause) for clause in clauses}
        value = said.pop() if len(said) == 1 else None
        value = value or (carried.get(feature) if not said else None)
        if value is not None:
            found[feature] = value
            unsaid.discard(feature)
    if unsaid:
        found["defaulted"] = ",".join(sorted(unsaid))
    return found


def _kinds(rules: SweepRules, *classes: str) -> set[str]:
    return {kind for name in classes for kind in rules.sweep["kinds"].get(name, ())}


@dataclass
class _Region:
    segment: _Segment
    at: tuple[int, ...]
    classes: set[str]
    kinds: set[str]
    check: str | None = None
    status_in: set[int] | None = None
    suffix: str = "r"


def _detected(
    words: Sequence[PageWord],
    segment: _Segment,
    cited: set[int],
    dated_spans: Sequence[tuple[int, ...]],
    rules: SweepRules,
) -> tuple[set[str], set[str]]:
    """The detector classes the segment's uncited words raise, and the kinds they may signal."""
    classes: set[str] = set()
    kinds: set[str] = set()
    inside = set(segment.at)
    dated = {i for span in dated_spans for i in span}
    if any(set(span) & inside - cited for span in dated_spans):
        classes.add("date")
    for hit in segment.hits:
        if not set(hit.at) <= cited:
            classes.add(hit.name)
            kinds |= _kinds(rules, hit.name)
    for i, unit in _numbers_with_unit(words, segment, dated):
        if i not in cited:
            classes.add("number_unit")
            kinds |= _kinds(rules, unit)
    if any(drug.at[0] not in cited for drug in _prescription_like(words, segment, dated)):
        classes.add("prescription_like")
        kinds |= _kinds(rules, "drug")
    for i in segment.at:
        word = words[i]
        unsure = word.handwritten or (word.confidence is not None and word.confidence < LOW_CONFIDENCE)
        if unsure and i not in cited:
            classes.add("low_confidence")
    colon = next((n for n, i in enumerate(segment.at) if words[i].text.endswith(":")), None)
    if colon is not None and set(segment.at[colon + 1 :]) - cited:
        classes.add("heading_value")
    return classes, kinds


def _table_rows(
    segments: Sequence[_Segment], cited: set[int], facts: Sequence[tuple[PointedFact, set[int]]]
) -> dict[_Segment, set[str]]:
    """For each uncited row of a table (a run of rows) with a cited sibling: the kinds its siblings were given."""
    found: dict[_Segment, set[str]] = {}
    table: list[_Segment] = []
    for segment in [*segments, None]:
        if segment is not None and segment.kind == "row":
            table.append(segment)
            continue
        inside = {i for row in table for i in row.at}
        kinds = {fact.kind for fact, at in facts if at & inside}
        if inside & cited:
            found.update({row: kinds for row in table if not set(row.at) & cited})
        table = []
    return found


def _row_checks(
    words: Sequence[PageWord],
    segments: Sequence[_Segment],
    facts: Sequence[tuple[PointedFact, set[int]]],
    dated: set[int],
    rules: SweepRules,
) -> list[tuple[_Segment, str, set[str]]]:
    failed: list[tuple[_Segment, str, set[str]]] = []
    results, drugs = _kinds(rules, *_RESULT_CLASSES), _kinds(rules, "drug")
    for segment in segments:
        inside = set(segment.at)
        figures = {i for i, unit in _numbers_with_unit(words, segment, dated) if unit in _RESULT_CLASSES}
        figures = figures - _in_ranges(words, segment) or figures  # a reference range is not a result of its own
        not_names = {i for name in _UNIT_CLASSES for h in segment.named(name) for i in h.at}
        names = {i for atom, i in segment.stream if atom.isalpha()} - not_names - figures
        if figures and segment.kind != "clause":
            tied = all(
                any(fact.kind in results and figure in at and at & names for fact, at in facts) for figure in figures
            )
            if not tied:
                failed.append((segment, "result_row_without_fact", results))
        if _prescription_like(words, segment, dated):
            for fact, at in facts:
                missing = set(rules.mandatory_fields.get(fact.kind, ())) - set(fact.fields)
                if fact.kind in drugs and at & inside and (missing or fact.incomplete):
                    failed.append((segment, "prescription_row_incomplete", {fact.kind}))
                    break
    return failed


def _medication_list_checks(
    words: Sequence[PageWord],
    segments: Sequence[_Segment],
    facts: Sequence[tuple[PointedFact, set[int]]],
    dated: set[int],
    rules: SweepRules,
) -> list[tuple[_Segment, str, set[str]]]:
    """A list is two or more segments in a row that name a drug; a row with a number in it needs its fact."""
    drugs = _kinds(rules, "drug")
    failed: list[tuple[_Segment, str, set[str]]] = []
    block: list[_Segment] = []
    for segment in [*segments, None]:
        if segment is not None and segment.named("drug"):
            block.append(segment)
            continue
        for row in block if len(block) > 1 else []:
            named = {i for h in row.named("drug") for i in h.at}
            if not row.exempt and _numbers(words, row, dated):
                if not any(fact.kind in drugs and at & named for fact, at in facts):
                    failed.append((row, "medication_row_without_fact", drugs))
        block = []
    return failed


def _pairs(
    words: Sequence[PageWord], segment: _Segment, rules: SweepRules
) -> list[tuple[_Hit, tuple[int, ...], set[int]]]:
    """Each action with a target: the action, the words of the pair, and the words its status may be said in."""
    actions = segment.named("action")
    stops = {h[0] for h in segment.find(rules.clause_splitters)}
    marks = [s for s in rules.clause_splitters if not atoms(s)]
    found: list[tuple[_Hit, tuple[int, ...], set[int]]] = []
    before = 0
    for action in sorted(actions, key=lambda h: h.at):
        pair = list(action.at)
        for i in (i for i in segment.at if i > action.at[-1]):
            if i in stops or any(i == other.at[0] for other in actions):
                break
            pair.append(i)
            if any(mark in words[i].text for mark in marks):
                break
        if any(atoms(words[i].text) for i in pair if i not in action.at):
            found.append((action, tuple(pair), {i for i in segment.at if before <= i <= pair[-1]}))
        before = pair[-1] + 1
    return found


def _uncovered_pairs(
    words: Sequence[PageWord],
    segments: Sequence[_Segment],
    facts: Sequence[tuple[PointedFact, set[int]]],
    rules: SweepRules,
) -> list[_Region]:
    """The pairs with no action fact of their own, on a page with several distinct pairs. A fact that cites more
    than one pair (a whole paragraph) counts for one of them only."""
    every = [(segment, pair) for segment in segments for pair in _pairs(words, segment, rules)]
    keys = [tuple(atom for i in pair for atom in atoms(words[i].text)) for _, (_, pair, _) in every]
    if len(set(keys)) < 2:
        return []
    kinds = set(rules.action_kinds) | _kinds(rules, "action")
    reach = [
        [n for n, (_, (action, _, _)) in enumerate(every) if set(action.at) <= at]
        for fact, at in facts
        if fact.kind in kinds
    ]
    covered: set[tuple[str, ...]] = set()
    for pairs in sorted(reach, key=lambda p: (len(p), p)):  # the narrowest citations claim theirs first
        free = next((n for n in pairs if keys[n] not in covered), None)
        if free is not None:
            covered.add(keys[free])
    return [
        _Region(segment, pair, {"action"}, kinds, "action_pair_without_fact", status_in, "a")
        for (segment, (_, pair, status_in)), key in zip(every, keys, strict=True)
        if key not in covered
    ]


def _rank(region: _Region) -> float:
    segment = region.segment
    if region.check:
        rank = _CHECK_RANK
    else:
        low = _LOW_NEAR_RANK if segment.hits else _LOW_FAR_RANK
        rank = max(low if c == "low_confidence" else _RANKS.get(c, _TERM_RANK) for c in region.classes)
    return rank * _NOT_A_FACT_RANK if segment.listed else rank


def candidates(
    words: Sequence[PageWord],
    occurrences: Sequence[Occurrence],
    facts: Sequence[PointedFact],
    pack: MergedPack,
    rules: SweepRules,
) -> tuple[Candidate, ...]:
    """The page's candidate regions, highest rank first, then in reading order."""
    position = {w.word_id: i for i, w in enumerate(words)}
    placed: list[tuple[PointedFact, set[int]]] = []
    for fact in facts:
        ids = [*fact.word_ids]
        for value in fact.fields.values():
            ids += [*value.word_ids, *(w for other in value.alternates for w in other)]
        placed.append((fact, {position[w] for w in ids if w in position}))
    cited = {i for _, at in placed for i in at}
    segments = _segments(words, occurrences, rules)
    _mark_listed(segments, rules)
    dated_spans = [
        tuple(position[w] for w in printed.word_ids)
        for printed in dates.find([(w.word_id, w.text) for w in words if not w.struck], pack)
    ]
    live = [i for i, w in enumerate(words) if not w.struck]
    for span in _month_dates([words[i] for i in live], pack):
        at = tuple(live[n] for n in span)
        if not any(set(at) & set(other) for other in dated_spans):
            dated_spans.append(at)
    dated = {i for span in dated_spans for i in span}

    found: dict[_Segment, _Region] = {}

    def region(segment: _Segment) -> _Region:
        uncited = tuple(i for i in segment.at if i not in cited)
        return found.setdefault(segment, _Region(segment, uncited, set(), set()))

    for segment in segments:
        classes, kinds = _detected(words, segment, cited, dated_spans, rules)
        if classes:
            region(segment).classes.update(classes)
            region(segment).kinds.update(kinds)
    for segment, kinds in _table_rows(segments, cited, placed).items():
        region(segment).classes.add("table_row")
        region(segment).kinds.update(kinds)
    for heading, under in zip(segments, segments[1:], strict=False):
        if _is_heading(words, heading) and set(under.at) - cited:
            region(under).classes.add("heading_value")
    checks = _row_checks(words, segments, placed, dated, rules)
    checks += _medication_list_checks(words, segments, placed, dated, rules)
    for segment, check, kinds in checks:
        raised = region(segment)
        raised.at = segment.at
        if not raised.classes:
            raised.classes.add(check)
        raised.kinds.update(kinds)
        raised.check = raised.check or check
    pairs = _uncovered_pairs(words, segments, placed, rules)
    paired: dict[_Segment, set[int]] = {}
    for pair in pairs:
        paired.setdefault(pair.segment, set()).update(pair.at)

    def told_by_pairs(segment: _Segment, r: _Region) -> bool:
        """Its pairs hold every uncited action: the segment's own region would only say them again."""
        uncited = [set(h.at) for h in segment.named("action") if not set(h.at) <= cited]
        return not r.check and r.classes <= {"action"} and all(h <= paired.get(segment, set()) for h in uncited)

    regions = [r for s, r in found.items() if r.at and not (s in paired and told_by_pairs(s, r))] + pairs
    carried = _carried(words, segments, rules)

    out = [
        (
            Candidate(
                candidate_id=f"{words[r.at[0]].word_id}:{r.suffix}",
                classes=tuple(sorted(r.classes)),
                kinds=tuple(sorted(r.kinds)),
                word_ids=tuple(words[i].word_id for i in r.at),
                occurrence_id=r.segment.occurrence_id,
                context=_context(words, r, carried[r.segment], rules),
                check=r.check,
                rank=_rank(r),
            ),
            r.at[0],
        )
        for r in regions
    ]
    return tuple(c for c, _ in sorted(out, key=lambda p: (-p[0].rank, p[1], p[0].candidate_id)))


def batches(found: Sequence[Candidate], size: int = SWEEP_BATCH_REGIONS) -> tuple[tuple[Candidate, ...], ...]:
    """The candidates in order, `size` to a question: every one is in some batch."""
    return tuple(tuple(found[n : n + size]) for n in range(0, len(found), max(1, size)))
