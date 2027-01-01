# P6a. Remove the old coverage path and the flag

Branch `slice/f-remove-coverage`, created from `origin/build/focus-obligations` once P1d, P3b and P5b are on it, or from the stacked branch the dispatch prompt names. Act as report-owner (`.claude/agents/report-owner.md`), and as foundation-owner for the flag and the shared contracts.

**This is a founder gate.** Open the PR as a draft to `build/focus-obligations`, title it "HOLD: founder gate", and never merge it. A review parent may review it but does not merge it either.

## Goal
One way of deciding what must be read. The coverage check and its flag go, with everything that only they used.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch", "P6a" and "Founder gates".
- `docs/focus-filter-ninth-review.md`: section 4 and 7.4.
- `api/app/features/report/{checks,scope_unread,scope_facts}.py`, `api/app/core/contracts/focus.py`, `api/app/core/config.py` (`focus_obligations_on`).

## Know this before you start
- Known callers of `entry_bands`, `core_entries` and `entry_raises`: `api/app/evals/entries.py`, `core/contracts/focus.py`, `reader/focus_routes.py`, `reader/reading_order.py`, `setup/routes_focus.py`, `report/{scope_unread,checks,scope_facts}.py`. Search again: earlier packages will have moved some.
- Delete only what has no caller left. A function the reader, setup or the evals still use stays.
- The not-reconciled state used to fall back to today's check. With that check gone, a case that is not reconciled must block signing and say "Still checking the pages". It must never pass.
- Every case that existed before this work needs a ledger row before the old path can go. State in the PR which job or migration gives it one, and what happens to a case that has none.
- "Contracts only grow" protects fields another slice reads. This package is the agreed removal: list every removed response field in the PR, with the search that shows nothing reads it.
- A removed check needs its tests removed in the same commit. A regression test about behaviour that still holds is kept, and moved to the new path if it named the old one. List each deleted test and why in the PR.
- No applied migration is edited or removed.

## Files you may change
- `api/app/features/report/{checks,scope_unread,scope_facts,assemble,routes_final_check,words}.py`
- `api/app/features/pipeline/coverage.py`, only if nothing uses it
- `api/app/core/config.py`: the flag. `api/app/core/contracts/focus.py`, `api/app/features/reader/{focus_routes,focus_schemas,reading_order}.py`: the fields and functions P3b left for removal
- `web/src/capabilities/{report,reader}/` files that read the old fields, and their tests
- the tests of what is removed
- generated: `openapi.json`, `web/src/foundation/platform-client/schema.ts`
- `docs/spec/**`, `docs/architecture.md` section 10, `api/.env.example`: only the rows that name the old path or the flag

Do not write in `docs/decisions/`: the main parent writes the closing note.

## Build
1. Failing tests first: with no flag set, an open obligation blocks signing, and a case that is not reconciled blocks signing.
2. Remove the flag and every branch on it. The new check is the only path.
3. Remove the old check, its helpers, its words and its screen parts.
4. Remove the response fields P3b listed as superseded, and regenerate the client.
5. Search the repository for every removed name, and report that none is left.

## Tests to write first
The two in step 1, for both fixture pack combinations, plus: a case with no ledger row blocks; a case with every obligation satisfied signs.

## Acceptance check
One path and no flag. Every regression test for behaviour that still holds passes. `make test`, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
3, 8, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(report): …`. Then the smallest code that passes, as `feat(report): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
