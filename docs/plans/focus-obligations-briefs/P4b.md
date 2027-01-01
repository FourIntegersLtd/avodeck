# P4b. Batch sizer

Branch `slice/a-batch-sizer`, created from `origin/build/focus-obligations`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`), and as foundation-owner for the settings in `api/app/core/config.py` only.

## Goal
Pure functions that decide which entries and which issues go in each screening call, sized by counted tokens, so that no answer is cut short and no entry is ever truncated. Nothing calls them yet: P2c wires them.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P4a" (this is its second half).
- `docs/focus-filter-ninth-review.md` 6.1 to 6.5 and `docs/focus-filter-seventh-review.md` D.2 to D.4. The seventh review's D.1 figures are superseded by the ninth.
- `api/app/features/pipeline/batches.py` for the house style of a pure planner, and how `focus_read.py` and `focus_read_job.py` batch today.

## Know this before you start
- P2a and P2b are editing `focus_read*.py` now. You do not touch those files.
- Token counts are passed in by a counting function the caller gives you. Write no estimator of your own beyond what the tests need, and name none of its numbers as measured.
- There is no cap on issues per case. Eleven issues are two groups.

## Files you may change
- new `api/app/features/pipeline/focus_batches.py`
- `api/app/core/config.py`: the settings below, with the as-built defaults
- new `api/tests/unit/test_pipeline_focus_batches*.py`
- `docs/spec/behaviour-index.md`: one row

## Build
1. `o_max(N) = 14 + 80N`; the budget is the output cap less the 15% margin; `K = min(60, floor(budget / o_max(N)))`. The coefficients, margin, maximum K, input limit (12,000), single-entry ceiling (40,000), group size (10) and output cap are settings.
2. Issue groups of at most the group size, in a stable order.
3. Batches close at K entries or at the input limit, whichever comes first. Entry order is kept and every entry appears exactly once for each issue group.
4. An entry over the input limit goes alone, up to the ceiling. Above the ceiling it is returned as `too_long`, never cut.
5. `split(batch)` halves a batch whose answer was cut short. A batch of one that is cut short is returned as failed, for the caller to record an obligation.
6. A configuration in which K would be zero is refused with a clear error.

## Tests to write first
- K for N = 1, 3, 5, 10 is 60, 27, 16, 8 at 8,192 and 60, 54, 33, 17 at 16,384
- each bound at, just under and just over its limit
- a seeded property test: every entry is in exactly one batch for each group or is `too_long`; no batch passes either limit unless it holds one entry; the same input gives the same plan
- repeated splitting always ends
- zero entries, zero issues, one issue, ten, eleven and twenty-one

## Acceptance check
Ninth review 6.2's table is reproduced exactly. No behaviour changes anywhere. `make test-slice S=pipeline`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
6, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(pipeline): …`. Then the smallest code that passes, as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
