# P1h. The one paid run, ready to go

Branch `slice/0-lane-run`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal

Make one command that runs the finished pipeline over the whole synthetic corpus on the direct Anthropic API, stops at a money limit, and saves every figure section B9 asks for. It is run once, so prove it end to end on recorded answers first. You never make a live call.

## Read first

- `docs/plans/pipeline-v4-build.md`, heading "Phase 3: founder gates".
- `docs/chatgpt-audit-review.md`, headings "B8" and "B9"; `docs/decisions/0049-escalation-by-verification.md`, Consequences.
- `api/app/evals/extraction_live.py`, `run.py`, `recorded_score.py`, `recorded_run.py`, `sweep_metrics.py`, `miss_profile.py`; `docs/plans/pipeline-v4-briefs/P1f.md` and `P1g.md` and the code they merged.

## Files you may change

- `api/app/evals/**`, `evals/**` except the bundles' expected facts
- `api/tests/**/test_foundation_*` for those files

Every other path is off limits.

## Build

1. `python -m app.evals.run --task lanes-live --max-pounds 20 --out FILE --scratch-dir DIR --confirm-paid`, and the same command with `--recorded` in place of `--confirm-paid`, which answers from recordings and can never reach the network. Without either, it refuses to start. Lanes, sweep and progressive readiness are on; OCR is recorded.
2. **The money limit is checked before each request** against the real token counts so far plus the most this request and every open one could cost (input plus `max_tokens`, at list price for its model, from a dated table in the file, with the exchange rate stated). At the limit it stops sending, lets paid calls finish, and saves. Only known task IDs may be sent, and only to the direct Anthropic API.
3. **Save as it goes.** Every answer is stored as soon as it arrives, in a recording format the same command can replay, so a crash or a limit loses nothing and later tuning needs no new call. These are synthetic records; print counts only.
4. **A first-call check:** the first request for each model goes alone; if the model, schema or thinking setting is refused, stop at once having spent almost nothing.
5. **Report:** recall and precision per kind, per lane and blended; recall for prescriptions, results and clinical actions; source type; field association; provenance; router recall from the blind sample; router observability on this run's own misses; sweep recall, recovery and detector precision; the four escalation rates; tokens, cost, calls and latency per lane; cost per 1,000 source pages; pages failed and why. Each figure shows its count and its B9 gate, and "not measured" when it has no data. Never show a bare percentage of nothing.
6. **Replay** scores the saved answers again with different thresholds, at no cost, for tuning.

## Tests to write first

- Refuses with neither flag, with both, on a non-scratch database, with a Bedrock provider, or if the out file exists.
- The limit holds with many calls open at once; a call that could pass it is not sent.
- A stop at the limit, a crash and a refused first call each leave a usable saved file.
- The full recorded command runs to the end and fills every figure or says "not measured".
- Replaying a saved run gives the same scores.
- No page text, value or key is printed or logged.

## Acceptance check

The `--recorded` command passes end to end over every synthetic page. State its result, and that recorded answers say nothing about a live model's accuracy.

## AGENTS.md rules that matter most here

5 (the direct API is for synthetic data only), 6 (no patient text in logs), 7 (identifiers out before AI).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(evals): …`. Then write the smallest code that passes and commit as `feat(evals): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, never pass `--confirm-paid` and never ask for a key.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
- You can start a local Supabase yourself: `supabase start` with the ports changed in an uncommitted `supabase/config.toml`, then `supabase migration up --db-url "postgresql://postgres:postgres@127.0.0.1:<port>/postgres?sslmode=disable" --include-all`. Use it: the database tests are the ones that matter here. Stop only the stack you started.
