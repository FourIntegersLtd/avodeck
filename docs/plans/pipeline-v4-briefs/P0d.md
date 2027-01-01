# P0d. Scanner wake and worker sandbox

Branch `slice/0-scan-wake`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Wake the virus scanner when an upload starts, so its start-up time overlaps the upload and is not added after it. Let the worker's file-parsing pool be set separately from the API's, so the worker can keep a warm pool while the API starts its own only when needed.

## Read first
- `docs/chatgpt-audit-review.md`: "Part 5. One streaming pass and progressive readiness" (the warm scanner and warm sandbox points), "Step 1. Free changes" item 1.2.
- `docs/decisions/0050-progressive-case-readiness.md`: "1. The case opens at the first cut page".
- `api/app/core/scan.py`, whole file. `api/app/core/routes/uploads.py` and `uploads.py`: how an upload starts. `sandbox_settings` in `api/app/core/config.py`. `api/app/worker/main.py` and `api/app/features/pipeline/__init__.py`: how each process builds its pool.

## Files you may change
- `api/app/core/scan.py`, `uploads.py`, `routes/uploads.py`, `config.py`, `sandbox.py`, `api/app/main.py`, `api/app/worker/main.py`
- `api/tests/unit/test_foundation_*`, `api/tests/http/test_foundation_upload*` (new tests only; do not edit existing ones)
- `api/.env.example`

Every other path is off limits, including `api/app/features/pipeline/`. If the split cannot be done without changing `api/app/features/pipeline/__init__.py`, do the rest and say in the PR which lines need changing.

## Build
1. When an upload starts, connect to the scanner in the background using its existing ping and wake budget. The upload request neither waits for it nor fails because of it. Several uploads starting together share one wake. Cancel it cleanly at shutdown.
2. The virus scan itself does not change: no file is parsed before its clean verdict, and a wake that succeeded is never taken as a verdict.
3. Log the outcome of each wake and how long it took: a label and milliseconds only, no file name or case content.
4. Worker sandbox settings: `WORKER_SANDBOX_POOL_SIZE`, `WORKER_SANDBOX_LAZY` and `WORKER_SANDBOX_IDLE_SECONDS`, each falling back to the existing `SANDBOX_*` value when unset. With nothing set, both processes behave exactly as today. Do not change production values. List in the PR what the founder would set (plan: pool 2 to 4, not lazy, idle 0).

## Tests to write first
- `test_starting_an_upload_wakes_the_scanner_once`
- `test_a_scanner_that_never_wakes_does_not_delay_or_fail_the_upload`
- `test_uploads_starting_together_share_one_wake`
- `test_a_file_is_still_scanned_in_full_after_a_wake`
- `test_the_wake_log_line_has_only_an_outcome_and_milliseconds`
- `test_worker_sandbox_settings_override_the_shared_ones_for_the_worker_only`
- `test_with_no_worker_settings_both_processes_keep_todays_values`

## Acceptance check
This package has no B9 gate of its own. It supports "Time to first use: pages visible, P95 at or under 90 s at 1k and 4k pages". The foundation tests, `make -C api guards`, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
5 (home region; no data at rest on compute), 6 (no patient text in logs), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above, created from `origin/main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(foundation): …`. Then write the smallest code that passes and commit as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `main` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
