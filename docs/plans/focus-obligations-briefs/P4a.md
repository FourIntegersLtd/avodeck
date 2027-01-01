# P4a. Request shape and token-aware limiter

Branch `slice/0-request-shape`, created from `origin/build/focus-obligations`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Each in-region model gets the request shape it accepts, an unknown model is refused before anything is sent, and a limiter admits calls by tokens, requests and concurrency without ever passing the configured quota.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P4a".
- `docs/focus-filter-ninth-review.md` 6.1 to 6.3, `docs/focus-filter-seventh-review.md` section D.
- `api/app/core/ai/{bedrock,bedrock_live,cell,kit}.py`, `api/app/core/config.py` (the AI settings), and the existing slot limits that the comment near `config.py:618` and `pipeline/service.py` `primary_limits` describe.
- `git show origin/build/pipeline-v4:api/app/core/ai/lane_quota.py`, and that branch's diff of `bedrock.py`, `bedrock_live.py` and `cell.py`.

## Know this before you start
- Another programme (`build/pipeline-v4`) already has a per-lane quota and a `thinking` field on `ModelRequest`. Both branches will reach `main`. Use the same admission rules and the same field name, type and default (`thinking: str = "off"`, left out of the recording key when off), so the later merge is simple. Do not copy its lanes, its database functions or its settings.
- Existing recordings must still match: a request that does not use the new shape produces the same recording key as today.
- Model ids come from cell config. The shape table is keyed by a model family read from the id or by a setting, never by a full id in code.
- The thinking values in the plan (`between_tools`, `disabled`) come from a review. Check them against the provider's documentation if you can reach it. If you cannot, build the setting, keep today's behaviour as the default and say so in the PR.
- Production values wait for the benchmark. Every number is a setting with today's behaviour as its default.

## Files you may change
- new `api/app/core/ai/request_shape.py`, `api/app/core/ai/limiter.py`
- `api/app/core/ai/{bedrock,bedrock_live}.py`, `api/app/core/config.py`: the smallest hook each needs
- new `api/tests/unit/test_foundation_request_shape*.py`, `test_foundation_token_limiter*.py`
- `docs/architecture.md` section 6, `docs/spec/behaviour-index.md`: only the rows this changes

## Build
1. **`request_shape.py`:** a pure function from model and request to the thinking, temperature and tool-choice fields. Unknown model: a clear refusal naming no content.
2. **`limiter.py`:** pure accounting with the clock passed in. A call reserves input plus maximum output, and settles at input plus output times the output weight (setting, default 10). It enforces tokens a minute, requests a minute and calls in flight. It returns a reservation or how long to wait, and says at once when a call could never be admitted. A timed-out call keeps its reservation until the window passes.
3. Say in the module's docstring that it counts one process, and in the PR how it should meet the other programme's limiter.
4. Do not switch the focus job over to it. P2c and the sizer wire it.

## Tests to write first
- the shape for each configured family, and the unchanged recording key for today's requests
- an unknown model is refused before the client is called
- each limit at, just under and just over its bound
- a seeded simulation with mixed sizes, failures and timeouts never passes any quota in any sixty-second window, and every admissible call is eventually admitted
- a call larger than the quota is refused at once and never waits for ever
- no log line holds prompt or answer text

## Acceptance check
Nothing changes for any existing AI task. `make test-core`, `make test-slice S=pipeline`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
5 (in-region ids from config only), 6, 7, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(foundation): …`. Then the smallest code that passes, as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
