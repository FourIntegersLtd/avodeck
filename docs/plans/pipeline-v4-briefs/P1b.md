# P1b. The recall sweep

Branch `slice/a-recall-sweep`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
Find, without a model, the parts of a page that look like facts but that no fact cites. Then build the one short question that asks a model about them, and read its answer.

## Read first
- `docs/decisions/0049-escalation-by-verification.md`: "3. The recall sweep".
- `docs/chatgpt-audit-review.md`: "Part 3. The recall sweep".
- `api/app/features/pipeline/coverage.py`, `result_rows.py`, `dates.py`, `extract.py` (`task_for`, `page_text`), `api/app/core/ai/provenance.py`.

## Files you may change
- New `api/app/features/pipeline/lane_types.py` (below), `sweep.py`, `sweep_ask.py`, `prompts/t07s.txt`
- New `api/app/evals/sweep_metrics.py` (foundation-owned; this brief approves this one new file)
- New `api/tests/unit/test_pipeline_sweep.py`, `test_pipeline_sweep_ask.py`, `test_foundation_sweep_metrics.py`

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
1. `sweep.candidates(words, occurrences, facts, pack, rules) -> tuple[Candidate, ...]`, highest rank first. One detector for each class in ADR 0049 rule 3: dates in the pack's formats; a number followed by a unit, range or flag; each class in `sweep.terms`; a prescription-like run (a drug near a dose number and a frequency); low OCR confidence or handwriting; a table row whose sibling rows were cited; a heading followed by a value. Terms match whole words, ignoring case. Words already cited by a fact raise no candidate by themselves.
2. Structural checks, which also return candidates, with `check` set to one of `result_row_without_fact`, `prescription_row_incomplete`, `medication_row_without_fact`, `action_pair_without_fact`. Actions are counted as action-target pairs, not verbs.
3. `context` on every candidate, from the pack's `context` slot: polarity, temporality, attribution, action_status. A negated or historical candidate is kept and labelled, never suppressed.
4. Rank lowers, and never removes, a candidate that matches `sweep.not_a_fact`.
5. `sweep.batches(candidates, size)`, with `SWEEP_BATCH_REGIONS = 8` as the default. Every candidate lands in some batch.
6. `sweep_ask.task_for(pack, max_tokens)`, `question(batch, page_text)` and `read_answer(...)`. For each region the model returns its `candidate_id`, whether it holds a fact and, if so, the kind, `entry_anchor`, `record_anchor` and fields as `{name, word_ids}`. It returns no values. `page_text` arrives already stripped of identifiers. An answer about a region that was not asked is refused. The result splits into pointed answers and `UnresolvedRegion`s, each with a label from `RegionReason`.
7. `sweep_metrics.measure(...)`, pure, returning per kind: sweep recall, detector precision, lane confirmation rate and sweep recovery, as ADR 0049 defines them, plus unresolved regions per 1,000 pages by disposition. Detector precision is `None` where nobody has adjudicated. Never fill it with the confirmation rate.

## Tests to write first
`test_pipeline_sweep.py`: one test per candidate class and per structural check, each with a page that raises it and one that does not; `test_a_cited_region_is_not_a_candidate`; `test_a_negated_finding_is_kept_and_labelled`; `test_family_history_is_attributed_to_a_relative`; `test_three_actions_in_one_cited_paragraph_raise_the_missing_ones`; `test_an_allergy_list_is_ranked_down_but_not_dropped`; `test_every_candidate_is_in_a_batch`; `test_the_same_code_runs_under_the_fixture_pack`; `test_the_result_does_not_depend_on_term_order`.
`test_pipeline_sweep_ask.py`: `test_the_question_holds_only_stripped_text`; `test_an_answer_about_a_region_not_asked_is_refused`; `test_a_region_with_no_fact_gets_its_label`; `test_a_region_left_out_of_the_answer_is_not_asked_not_no_fact`; `test_the_answer_shape_has_no_free_text`.
`test_foundation_sweep_metrics.py`: each metric on a hand-made set; `test_confirmation_rate_is_never_reported_as_precision`.

## Acceptance check
From plan section B9: sweep recall reported, target 0.60; sweep recovery, detector precision and lane confirmation rate reported. Do not tune vocabularies against `evals/**/expected/`, the recordings or the generator's word lists.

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
