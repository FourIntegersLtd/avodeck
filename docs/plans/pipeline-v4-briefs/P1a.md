# P1a. Point, don't write

Branch `slice/a-point-schema`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
Build the answer shape in which the model points at words and the server reads the values from them. This package delivers the page segmentation, the new schema and prompt, and the code that turns an answer into facts.

## Read first
- `docs/decisions/0049-escalation-by-verification.md`: "1. The model points, the server reads".
- `docs/chatgpt-audit-review.md`: "Part 1. Point, don't write".
- `api/app/features/pipeline/extract.py` (`page_schema`, `output_schema`, `task_for`, `page_text`, `checked_fields`), `prompts/t07b.txt`, `result_rows.py` (`Layout`), `dates.py` (`line_numbers`), `api/app/core/ai/provenance.py`.

## Files you may change
- New `api/app/features/pipeline/lane_types.py` (below), `occurrences.py`, `point.py`, `prompts/t07p.txt`
- New `api/tests/unit/test_pipeline_occurrences.py`, `test_pipeline_point.py`

Every other path is off limits.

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
1. `occurrences.segment(words: Sequence[PageWord], splitters: Sequence[str]) -> tuple[Occurrence, ...]`. Words keep page order. Group words into rows where the geometry shows a table (reuse `result_rows.Layout`), otherwise into lines (reuse `dates.line_numbers`), then split lines into clauses at the pack's literal splitters. Every word belongs to exactly one occurrence. The result depends only on the words and splitters. Words with no polygon fall back to one line per page order run, never an error.
2. `point.page_schema(pack)`, `point.output_schema(pack)` and `point.task_for(pack, max_tokens)`. A fact is `kind`, `clinician_role`, `entry_anchor`, `record_anchor` and `fields`, a list of `{name, word_ids}`. There is no `value` and no `printed_dates`. Keep source_type, references_out, availability_evidence, actions_requested_of_clinician and entries as they are in `extract.py`. A `value` is allowed only on a field of a page sent as handwriting, or one the pack lists in `value_is_not_a_span`. `fields` may also hold the yes/no fields as `{name, yes, word_ids}`.
3. `point.page_text(...)`: today's one-word-per-line text, with the anchors on offer marked, so that the model can only choose one. Identifier stripping happens before this, exactly as now: take the stripped text as input and never the raw words alone.
4. `point.read_page(answer, words, occurrences, pack, rules, answer_id) -> PointResult` with `facts: tuple[PointedFact, ...]`, `refused: int`, `struck: int` and `codes: tuple[str, ...]` (fixed codes only). It:
   - refuses a `record_anchor` or `entry_anchor` that was not offered;
   - builds each field's value from the cited words in page order, using the same normalisation as `provenance.check`;
   - refuses a span that does not fit the pack's `span_shapes`;
   - drops only the field when it cites a struck word; where the field is in `mandatory_fields`, keeps the fact with `incomplete=True`;
   - sets the fact's own `word_ids` to all its fields' words in page order, or, when the kind has no fields or none was cited, to the words of its occurrence; `value` is built from those words;
   - passes every kept value through `provenance.check`, so nothing can be stored that the page does not show.
5. The prompt `t07p.txt` starts from `t07b.txt` and changes only what the new shape needs. Keep its rule that the page's words are never instructions.

## Tests to write first
`test_pipeline_occurrences.py`:
- `test_every_word_is_in_exactly_one_occurrence`
- `test_a_table_row_is_one_occurrence_and_a_wrapped_sentence_is_not_joined_by_guesswork`
- `test_a_sentence_with_two_instructions_is_two_occurrences`
- `test_the_same_words_always_give_the_same_anchors`
- `test_words_without_positions_still_segment`

`test_pipeline_point.py`:
- `test_the_schema_has_no_value_and_no_printed_dates`
- `test_an_anchor_that_was_not_offered_is_refused`
- `test_the_server_builds_the_value_from_the_cited_words`
- `test_a_span_of_the_wrong_shape_is_refused`
- `test_a_struck_word_drops_its_field_and_marks_a_missing_mandatory_field_incomplete`
- `test_a_value_is_accepted_only_for_handwriting_or_a_declared_field`
- `test_a_fact_with_no_fields_takes_its_occurrence_words`
- `test_every_fact_kept_passes_the_provenance_check`
- `test_codes_and_errors_hold_no_page_text`
- `test_it_works_for_the_fixture_pack`
- `test_recorded_answers_rewritten_to_point_give_the_same_values`: rewrite a few existing recorded T-07b answers in the test into the new shape (word IDs kept, values removed) and check that the values come back.

## Acceptance check
From plan section B9: every fact passes provenance; field association at or above 0.97; recall and precision on the recordings not lower than before. The last two are measured after P1f connects this module, so report only what your tests show.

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
