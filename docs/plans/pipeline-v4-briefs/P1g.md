# P1g. Lane calls in the AI kit

Branch `slice/0-lane-calls`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal

Let a pipeline task ask a named model lane (0 none, 1, 2, 3) through `AiKit`, under that lane's own quota, shared by every worker process. Retire the overflow models, which the lanes replace. The pipeline wiring (P1f) is built on this at the same time by another session, so keep to the interface below exactly.

## Read first

- `docs/decisions/0049-escalation-by-verification.md`, rule 2 and Consequences.
- `docs/chatgpt-audit-review.md`, heading "B7. Capacity arithmetic after Part 1" (quota reservation) and "Part 2".
- `api/app/core/ai/kit.py`, `cell.py`, `bedrock.py`, `bedrock_live.py`, `anthropic_live.py`, `lane_quota.py`; `LaneConfig`, `LaneSettings`, `lane_settings`, `ANTHROPIC_DIRECT_MODELS` in `api/app/core/config.py`; migrations 0049, 0055, 0056, 0060.

## Files you may change

- `api/app/core/ai/**`, `api/app/core/config.py`, `api/.env.example`
- one new `supabase/migrations/00??_foundation_lane_slots.sql` (next free foundation number) and its `down/` file
- `api/tests/{unit,security,guards,repository,serial_db}/test_foundation_*`: new files, and the overflow tests named in step 5
- `docs/EXPERIENCE-GAPS.md`, `docs/spec/failure-modes.md`, `docs/spec/data-dictionary.md`: only the lines about overflow models or the new columns

Every other path is off limits.

## Build

1. **Interface (fixed).** A task chooses its lane by `AiTask.model`: `"lane1"`, `"lane2"` or `"lane3"`. Nothing else changes for the caller: it still calls `run_detached(...)` or, for lane 3, an image call. `cell.model_for(settings, "lane1")` returns the lane's model ID after the existing in-region check, and raises `ModelNotAllowed` when lanes are off or the lane is not configured. Export `lane_role(n: int) -> str` from `core/ai/lane_quota.py`.
2. **Lane 3 takes only a picture.** A lane 3 task without a genuine `MaskedImage` is refused before anything is sent. Add `run_image_detached` to the kit, the picture version of `run_detached` with the same masking checks as `run_image`.
3. **Thinking.** Carry `LaneConfig.thinking` to the request and to both live clients. "off" must send exactly what is sent today. A recording's key must not change for a request with thinking off.
4. **One shared quota.** `LaneQuota` counts one process only. Make the same rules hold across processes, in one SQL function over `app.ai_request_slots` (add the columns it needs): input tokens plus `max_tokens` reserved unweighted when the call starts, the weighted amount (`output_burndown`) settled when it ends, both inside the lane's window; calls a minute, calls in flight, burst, tokens a day, largest single reservation. Fair order across jobs stays as today. A call the lane could never admit raises a clear error at once: it must never wait for ever. A failed call releases its reservation; a timed-out call stays charged, because the provider may have charged it. A crashed worker's reservation expires as slots do today. Estimate input tokens from the text and the schema, rounding up, and settle with the true count. Keep `LaneQuota` as the plain-Python statement of the rules and test that both give the same answers on the same seeded sequence of calls.
5. **Retire `BEDROCK_OVERFLOW_MODEL_IDS`.** Remove the setting, `_try_overflow` and its tests (`tests/guards/test_foundation_ai_overflow_models.py`, the overflow cases in `tests/security/test_foundation_ai_provider.py`). An environment that still sets it starts normally with one warning. This is a removal the plan asks for, not a weakened test; say so in the commit. Keep every test that proves only in-region model IDs are used.
6. **The direct API** (synthetic data only, decision 0036). When `AI_PRIMARY_PROVIDER=anthropic`, lanes 1 and 2 map to the direct names `claude-haiku-5-5` and `claude-sonnet-4-6`, under the direct provider's own slots. Lane 3 has no direct model. `app.ai_calls` records the lane call's task, model and tokens as it does now.

## Tests to write first

- A lane task resolves to its model; off or unconfigured is refused; a non-London ID is refused.
- Lane 3 without a picture, or with a picture changed after masking, sends nothing.
- Two connections asking at once never pass the lane's token, request, concurrency or burst limit.
- Settle, release, time-out, crash expiry; a call that can never fit fails at once.
- SQL and `LaneQuota` agree on a seeded sequence.
- Thinking off leaves today's request and its recording key unchanged.
- With lanes off, `sonnet` and `opus` calls behave exactly as before.

## Acceptance check

From B9: identifiers sent to AI, zero (the lanes go through the same `pii.strip` and `MaskedImage` path). Reserved quota is never passed.

## AGENTS.md rules that matter most here

5 (London in-region IDs only), 6 (no patient text in logs), 7 (identifiers out before AI), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(ai): …`. Then write the smallest code that passes and commit as `feat(ai): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
- You can start a local Supabase yourself: `supabase start` with the ports changed in an uncommitted `supabase/config.toml`, then `supabase migration up --db-url "postgresql://postgres:postgres@127.0.0.1:<port>/postgres?sslmode=disable" --include-all`. Use it: the database tests are the ones that matter here. Stop only the stack you started.
