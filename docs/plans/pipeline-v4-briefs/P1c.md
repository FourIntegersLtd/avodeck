# P1c. Merge, never replace

Branch `slice/a-merge-rules`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
Build the rules that combine several answers about one page without losing a proven field and without joining two different records.

## Read first
- `docs/decisions/0049-escalation-by-verification.md`: "4. Merge, never replace" (all eight rules and the test list in rule 1).
- `docs/chatgpt-audit-review.md`: "Part 4. Merge, never replace, and persist per page".
- `api/app/features/pipeline/service.py`: `_different_facts` and the second-ask code in `_extract`, to see what this replaces. `api/app/core/ai/provenance.py`.

## Files you may change
- New `api/app/features/pipeline/lane_types.py` (below), `merge.py`
- New `api/tests/unit/test_pipeline_merge.py`

Every other path is off limits. Another package (P2s) builds the database tables.

## Shared types
Four packages are built at the same time and share these shapes. Create `api/app/features/pipeline/lane_types.py` **exactly as below, byte for byte**, whether or not you use all of it. The other three branches create the same file, so any difference becomes a merge conflict.

```python
"""Shapes shared by the lane modules (decision 0049). Word IDs are those of one page."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

RegionReason = Literal["no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"]


@dataclass(frozen=True)
class PageWord:
    word_id: str
    text: str
    polygon: tuple[float, ...] | None = None
    confidence: float | None = None
    handwritten: bool = False
    struck: bool = False


@dataclass(frozen=True)
class Occurrence:
    """A table row, a line or a clause. `occurrence_id` is its first word's ID."""

    occurrence_id: str
    kind: Literal["row", "line", "clause"]
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class FieldValue:
    value: str | bool
    word_ids: tuple[str, ...]
    alternates: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class PointedFact:
    """A fact whose values the server built from the cited words."""

    kind: str
    entry_anchor: str
    occurrence_id: str
    fields: Mapping[str, FieldValue]
    value: str
    word_ids: tuple[str, ...]
    clinician_role: str | None = None
    answer_ids: tuple[str, ...] = ()
    incomplete: bool = False
    conflicts: Mapping[str, tuple[FieldValue, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    """A region that looks like a fact and is cited by none."""

    candidate_id: str
    classes: tuple[str, ...]
    kinds: tuple[str, ...]
    word_ids: tuple[str, ...]
    occurrence_id: str | None = None
    context: Mapping[str, str] = field(default_factory=dict)
    check: str | None = None
    rank: float = 0.0


@dataclass(frozen=True)
class UnresolvedRegion:
    word_ids: tuple[str, ...]
    reason: RegionReason
```

Pack rules come from `MergedPack.extraction_rules()`, built in package P1e (`docs/plans/pipeline-v4-briefs/P1e.md` gives every slot's name and shape). If `api/app/core/pack_extraction.py` is not on `build/pipeline-v4` yet, take the rules as a parameter typed with a small `Protocol` in your own module that names only the slots you use, and give the tests a plain stand-in. Do not create anything under `api/app/core/` for this.

Your module must be pure: no database, no model call, no clock, no logging of page text. A later package (P1f) connects it to `service.py`, so **do not touch `service.py`, `repo.py` or `extract.py`**.

## Build
1. `merge.merge_page(answers: Sequence[Sequence[PointedFact]], rules, word_order: Mapping[str, int]) -> MergedPage`, answers oldest first. `MergedPage` holds `facts: tuple[PointedFact, ...]` and `possible_duplicates: tuple[tuple[int, int], ...]` (positions in `facts`).
2. Same record: equal `kind`, equal `occurrence_id`, and equal normalised values for the pack's `identity_fields`. A field absent on both sides is not compared. A field on one side only gives a `possible_duplicate`, not a merge. A field on both sides with different values means two records. Where a kind has identity fields but neither side has any, compare the facts' own words: equal words are the same record, anything else is a `possible_duplicate`.
3. Within one record: equal values keep the earlier word IDs and store the other span in `alternates`; different values (of a field that is not an identity field) go in `conflicts`, both sides kept; a field only one side has is kept. `incomplete` clears when a later answer supplies the mandatory field. `answer_ids` is the union, in order.
4. Overlapping words only nominate pairs to compare. They never decide identity.
5. `merge.continues(previous_page_facts, page_facts, heading_between: bool)`: links a record across a page break under ADR 0049's continuation rule. It links records and never joins their text.
6. `merge.regions(answers_regions)`: a refusal (`no_fact`) stands only if every answer refused that region.
7. Merging the same answers twice changes nothing. Merging in two steps gives the same result as in one.

## Tests to write first
In `test_pipeline_merge.py`, one test for each pair, named for it:
restart and hold of one drug in one consultation; two results of one test; two prescriptions in one row differing only in dose; a wide and a narrow citation of one fact; one span covering two facts; the same drug by a different route; a diagnosis as history and as assessment, in two places and on one line; two identical regimens with different indications in one sentence; two specimens of one investigation with equal values; "repeat U&E today and in one week"; a prescription split over two OCR rows; an abbreviation against the full test name; a specimen date found by only one answer.
Some of these need fields the launch pack does not have yet (route, indication, specimen). Use a stand-in rules object that names those fields.
Also: `test_a_proven_field_is_never_dropped`; `test_equal_values_keep_the_earlier_words_and_the_other_span`; `test_different_values_are_a_conflict_with_both_spans`; `test_an_ocr_difference_is_never_corrected_to_force_a_match`; `test_a_refusal_stands_only_if_all_refused`; `test_merging_twice_changes_nothing`; `test_merging_in_steps_is_the_same_as_at_once`; `test_source_answers_are_recorded`; `test_a_record_continues_over_a_page_break_only_without_a_new_heading`.

## Acceptance check
From plan section B9: every fact passes provenance; recall on the recordings not lower than before (measured after P1f connects this module). Every pair in rule 4 is a passing test.

## AGENTS.md rules that matter most here
1 (no opinion; only fixed reason labels), 2 (every value comes from cited words), 5 (in-region models, IDs from config), 6 (no page text in logs, errors or test output), 7 (identifiers out before AI), 11 (no country, case type or specialty in code or prompts).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
