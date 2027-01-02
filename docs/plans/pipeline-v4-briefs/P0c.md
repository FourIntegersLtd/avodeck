# P0c. Recall gate

Branch `slice/0-recall-gate`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Make the evaluation runner fail when fact recall is below 0.90; today only precision is checked. Report recall and precision per fact kind and per lane, and add a replay that merges recorded answers in different orders to show the result does not depend on order.

## Read first
- `docs/chatgpt-audit-review.md`: "B9. Evaluation and gates", "Part 4. Merge, never replace, and persist per page".
- `docs/decisions/0049-escalation-by-verification.md`: "4. Merge, never replace".
- `docs/plans/pipeline-v4-build.md`: "Settled before dispatch".
- `api/app/evals/run.py`, `api/app/evals/live_score.py`, and `precision` and `fact_key` in `api/tests/repository/test_pipeline_support.py`.

The founder has decided yes on enforcing the recall gate. It is expected to fail on today's recorded run. That is the right result: do not lower the threshold, mark it as an expected failure or leave it out.

## Files you may change
- `api/app/evals/run.py`, new `api/app/evals/recorded_score.py`
- new `api/tests/unit/test_foundation_recall_gate*.py`

Every other path is off limits. `api/app/evals/recorded_run.py` and `miss_profile.py` are being written by another session: do not create them. Reuse `live_score.match_facts` if its matching rule fits; do not write a third matcher without saying why in the PR.

## Build
1. A new task in `run.py`, `--task extraction-recorded --facts FILE`, free and offline. FILE is JSON: `{"pages": int, "facts": [{"page": int, "kind": str, "value": str, "lane": str or null}]}`. The other session's recorded run writes this format. A missing or malformed file exits 2 with a clear message.
2. Gates: recall `--recall-threshold`, default 0.90; precision `--threshold`, default 0.95, blended and for each lane present. A failed gate exits 1 and names the measure. Facts with no lane are reported as lane "none".
3. Recall per kind for every kind in the expected facts. Prescriptions, results and clinical actions are gated at 0.90 each. Which kinds count as "clinical actions" comes from the pack or a command-line option, never from a list in code (rule 11). If no pack slot says it, take the option, report it ungated when it is not given, and state that in the PR.
4. Merge replay, in `recorded_score.py`: takes the recorded answers for a page and a merge function passed in by the caller, applies them in several orders, and reports pages where the kept facts differ. Ship it with a simple union for its own tests; the real merge function arrives in package P1c.
5. Print counts and shares only, never values or page text.

## Tests to write first
In `api/tests/unit/test_foundation_recall_gate.py`:
- `test_recall_below_the_gate_exits_1_and_names_recall`
- `test_recall_exactly_at_the_gate_passes`
- `test_an_expected_fact_is_matched_once_only`
- `test_recall_and_precision_are_reported_per_kind_and_per_lane`
- `test_one_lane_below_precision_fails_even_when_the_blend_passes`
- `test_merge_replay_reports_a_page_whose_result_depends_on_order`
- `test_a_missing_or_malformed_facts_file_exits_2`
- `test_output_holds_no_values`

## Acceptance check (B9)
"Fact recall at or above 0.90. Fact precision, per lane and blended, at or above 0.95. Per-kind recall: prescriptions, results, clinical actions, each at or above 0.90." The gates are enforced by exit code. `make -C api guards`, `make lint` and the new tests pass.

## AGENTS.md rules that matter most here
2 (provenance), 6 (no patient text in output), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above, created from `origin/main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(foundation): …`. Then write the smallest code that passes and commit as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `main` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
