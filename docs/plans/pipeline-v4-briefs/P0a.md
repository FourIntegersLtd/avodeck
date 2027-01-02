# P0a. Miss profile

Branch `slice/0-miss-profile`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Find out why the recorded 900-page evaluation run ends with fewer facts than `expected/facts.json` holds, by cause and by fact kind. Then work out which of decision 0049's escalation signals would have fired for each missing fact, and write both to `evals/miss-profile.md`.

## Read first
- `docs/chatgpt-audit-review.md`: "Step 0. Measure and diagnose", "Part 2. Cheap first, escalate on evidence", "Part 3. The recall sweep", and the router observability row in "B9. Evaluation and gates".
- `docs/decisions/0049-escalation-by-verification.md`: "2. Cheap first, escalate on verification", "3. The recall sweep".
- `docs/plans/pipeline-v4-build.md`: "Settled before dispatch", item 1.
- `evals/README.md`: the Mrs A section. `evals/generator/recordings.py`: the module docstring and `t07b_output`.

## Know this before you start
The recorded answers are written by `evals/generator/recordings.py` from the expected facts. No model wrote them. A direct comparison found 4,207 of 4,272 expected facts present in the recordings, so most misses arise after the answer: in our own code, or in how the score matches facts. The earlier figure is 3,499 found and 773 missing. Measure it again and report the number you get, even if it differs. Do not tune anything to reach 773.

Say at the top of `evals/miss-profile.md` that this set measures losses in our pipeline and cannot show what a live model misses. Mark a cause the recordings cannot show, such as truncated output, "not measurable on recordings". Do not enter it as zero.

## Files you may change
- new `api/app/evals/recorded_run.py`, `api/app/evals/miss_profile.py`
- new `api/tests/unit/test_foundation_miss_profile*.py`
- new `evals/miss-profile.md`

Every other path is off limits. In particular do not touch `api/app/evals/run.py` (another session has it), pipeline code, or the committed `expected/` files and fixtures.

## Build
1. `make eval-data` builds the bundle and recordings, which are not committed. Afterwards `git status` must show no change to committed files. If it does, stop and report it.
2. `recorded_run.py`: process the 900 pages once with recorded OCR and answers, using the harness in `api/tests/repository/test_pipeline_support.py` the way `api/app/evals/extraction_live.py` does and `test_pipeline_acceptance.py` shows. Save a JSON file outside the repo: `{"pages": 900, "facts": [{"page", "kind", "value", "lane"}]}`, with `lane` null today. Also save what the profile needs to assign a cause: rejected facts, second answers, copies set aside, struck words.
3. `miss_profile.py`: pure functions over that file, the recordings and the expected facts. Give each miss exactly one cause: absent from the recording; rejected by provenance; dropped as struck; replaced by a later answer; lost in the coverage retry; page skipped as a copy; merged with another fact as a duplicate; found but not matched by the score; other (with a count). Separately, for each miss: is there a fact-like token on the page, and is the page one of a cluster of near-identical layouts.
4. Signals, each scored yes or no for every miss: provenance rejection; coverage below the floor; a refusal on a region that holds a fact; the expected words cited by nothing; the words cited by the wrong fact or field; a filled result or medication row with no fact; a narrative-class candidate; a high-stakes kind visible in the page words; handwriting or low OCR confidence. Take vocabularies and kinds from the packs, never from constants in code (rule 11). If a signal needs pack data that does not exist yet, say so and report it as not computable.
5. `evals/miss-profile.md`: the total; causes by kind; signals by cause and by kind; router observability overall and per kind (misses where at least one signal fires, over all misses less annotation errors, listing what you counted as an annotation error and why); lane-0 share from recorded word counts (blank, cover and separator pages, with the rule you used); the five largest causes with the code location of each (`path:line`); what cannot be measured here. Counts, kinds and page numbers only, never page text or values.

## Tests to write first
In `api/tests/unit/test_foundation_miss_profile.py`:
- `test_each_cause_is_assigned_from_a_made_up_example` (one case per cause)
- `test_every_miss_has_exactly_one_cause_and_the_causes_add_up`
- `test_each_signal_fires_and_stays_quiet` (one pair per signal)
- `test_router_observability_leaves_out_annotation_errors`
- `test_the_report_holds_no_page_text_or_values`

## Acceptance check (B9)
"Router observability: recorded misses that would trigger at least one escalation signal, over all adjudicated misses (step 0.1). Reported per kind; mandatory before run 3 is approved." The profile is reproducible: give the exact commands in the file.

## AGENTS.md rules that matter most here
2 (provenance), 5 (home region), 6 (no patient text in logs or output), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above, created from `origin/main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(foundation): …`. Then write the smallest code that passes and commit as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `main` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
