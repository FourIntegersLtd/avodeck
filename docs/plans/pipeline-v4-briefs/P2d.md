# P2d. Capacity simulation

Branch `slice/0-capacity-sim`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Build a repeatable simulation of the whole pipeline's clock, so that lane quotas and concurrency can be judged before streaming is switched on. It runs on made-up service times until paid run 3 supplies real ones, and its output says so.

## Read first
- `docs/chatgpt-audit-review.md`: "B7. Capacity arithmetic after Part 1 (modelled)", all of it, and "B9. Evaluation and gates".
- `docs/decisions/0049-escalation-by-verification.md`: "2. Cheap first, escalate on verification" (quota paragraph).
- `api/app/evals/run.py`, for how evaluation commands are laid out.

## Files you may change
- New `api/app/evals/capacity_sim.py`, `capacity_sim_report.py`
- New `evals/capacity/synthetic.yaml` (inputs), `evals/capacity-sim.md` (output)
- New `api/tests/unit/test_foundation_capacity_sim.py`

Every other path is off limits.

## Build
1. A seeded discrete-event simulation, standard library only, with these parts: page arrivals from OCR; lane 1 and lane 2 batching (5-page calls, a maximum wait, partial batches, retries, sweep questions); service times drawn from samples per lane; four correlated reasons to escalate (check failure, risk, sweep, QA); admission by quota, where a call reserves input plus `max_tokens` unweighted and settles at input plus cache writes plus output times the weight; and the rest of the clock (scan, split, render, saving, copies, gaps, missing documents).
2. Every input comes from the YAML file, each with a `source` of `measured`, `modelled` or `synthetic`. Unknown AWS quotas are scenarios (for example lane 1 at 5M, 10M and 20M weighted tokens a minute), never presented as fact. Costs need prices: read them from the input file, mark them, and leave cost out if the price is not in the repository.
3. Outputs for 1,000 and 4,000 pages: completion time P50, P90, P95 and P99; time to first page; queue wait per lane; peak calls in flight; peak reservation; throttles; retries; cost per 1,000 pages; pages unfinished at 300 s.
4. `evals/capacity-sim.md` is written by the command, opens with the line "Synthetic service times: not evidence that a target is met", and states for each B9 latency gate whether the modelled run is inside it.

## Tests to write first
`test_the_same_seed_gives_the_same_run`; `test_one_server_matches_a_queue_worked_by_hand`; `test_quota_is_never_passed` (many seeds); `test_a_five_page_haiku_call_reserves_19500_and_settles_at_62500`; `test_a_retry_reserves_again`; `test_every_page_finishes_or_is_counted_unfinished`; `test_more_quota_never_makes_the_median_slower`; `test_partial_batches_leave_after_the_maximum_wait`; `test_the_report_says_the_times_are_synthetic`.

## Acceptance check
From plan section B9: the simulation is run and reviewed before streaming (plan step 6) is switched on. Pages visible P95 at or under 90 s and all pages checked P95 under 300 s, at 1,000 and 4,000 pages, are reported as modelled.

## AGENTS.md rules that matter most here
5 (model IDs never in code: name lanes, not models), 6 (no patient text), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(foundation): …`. Then write the smallest code that passes and commit as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
