# P7a. Spot check on recorded answers

Branch `slice/0-spot-check`, created from `origin/build/focus-obligations` once P2c is on it, or from the stacked branch the dispatch prompt names. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
A free, offline report of what the screening does with recorded answers over the planted bundles, and a plain statement of what that cannot show.

## Read first
- `docs/plans/focus-obligations-build.md`: "P7a" and "Founder gates".
- `api/app/evals/focus_routes.py` (its docstring sets the rules), `evals/README.md`, and `README.md` and `BASELINE.md` in `evals/gb-eaw/clin-neg-breach/general-practice/focus/`.
- `api/app/features/pipeline/focus_read.py` as P2c left it, and its hand-made answers.

## Know this before you start
- Recorded and hand-made answers only. No model call, no network, no database.
- If no recorded answers exist for a bundle, the report says "not run" and why. Never invent an answer to fill a row, and never present a hand-made answer as a model's.
- Counts and row ids only: no page text, no values, no percentages or shares.
- Product code may not import the evals (`tests/guards/test_foundation_evals_boundary.py`).

## Files you may change
- new `api/app/evals/focus_spot_check*.py`, new `api/tests/unit/test_foundation_focus_spot_check*.py`
- `api/Makefile`: one offline target
- new `evals/focus-spot-check.md`; one line in `evals/README.md`

## Build
1. For each bundle and issue: how many rows were graded `clear`, `may`, `none`, `cannot_assess` or not returned, with the row ids of `clear` and `may`. Mark which ids are planted.
2. Parse and check answers through the product's own code. Do not copy it.
3. The same input gives the same file, byte for byte.
4. `evals/focus-spot-check.md` holds the report, where each answer came from, and what recordings cannot show: accuracy on real records, speed, cost, or how a live model grades.

## Tests to write first
- counts and ids for a small made-up bundle with every grade
- a bundle with no answers is "not run", with its reason
- an answer that fails the product's checks is counted as failed, never as `none`
- the report holds no entry text and no percent sign
- two runs give the same bytes; no network or model client is created

## Acceptance check
The report regenerates offline from the one target. The evals boundary guard, `make test-core`, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
5, 6, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(foundation): …`. Then the smallest code that passes, as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
