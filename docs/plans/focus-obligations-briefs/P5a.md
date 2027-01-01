# P5a. Pack settings for AI screening

Branch `slice/0-screening-pack`, created from `origin/build/focus-obligations`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
A pack can say which screening grades must be read before sign-off, and when to warn that a large share of pages was graded `clear`. This is the settings half only. The report appendix is P5b, later.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P5a".
- `docs/focus-filter-sixth-review.md` A.2 and A.5.
- `api/app/core/packs.py`, `packs/schema/README.md`, the schema and fixture files of the pack type you choose.

## Know this before you start
- The duty to read belongs to the kind of case, so the setting goes in the case-type pack's `pack.yaml`, unless the sixth review names another place.
- Parent decision: a pack with no `ai_screening` block gets the defaults. A block that is present and wrong (unknown grade, unknown key, share outside 0 to 1) fails to load with an error that names the file and key.
- `requires_read` defaults to `[clear]`. `clear_share_warning` is unset by default, which means no warning. Do not set a threshold in the launch packs: the founder has not chosen one.
- P3a (`origin/slice/c-term-model`) also edits `packs.py`. Keep your addition in its own function.

## Files you may change
- `packs/schema/**`, `packs/_fixtures/**` (one fixture with the block, one without), `packs/schema/README.md`
- `api/app/core/packs.py`
- new `api/tests/unit/test_foundation_packs_ai_screening*.py`
- `docs/architecture.md` section 3, `docs/spec/behaviour-index.md`: only the rows this adds

## Build
1. The schema block: `requires_read`, a non-empty list of unique grades from the grades in the plan's P2c; `clear_share_warning`, a number from 0 to 1 or absent.
2. A typed accessor on the merged pack that returns both settings with defaults applied. An overlay may change them the way overlays change other settings.
3. Nothing reads the accessor yet.

## Tests to write first
- defaults with no block; stated values with one; overlay behaviour
- each kind of wrong block fails with an error naming the file and key
- the launch packs and the fixture packs all still load and validate

## Acceptance check
Rule 11's guards pass. `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
1, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(foundation): …`. Then the smallest code that passes, as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
