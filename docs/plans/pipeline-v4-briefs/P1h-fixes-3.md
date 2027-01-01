# P1h third round of review findings (PR #498)

Reviewed at aad41df7. No path over £20 and no way round the start guards was found. Paths you may change:
`api/app/evals/` and `api/tests/**/test_foundation_eval_lanes*`. Tests first (`test(evals): …`), each seen failing for
the right reason, then `fix(evals): …`. Do not change any existing test.

1. **Must fix.** `lanes_live.py` (about :1082, `_keep` about :535): a resume marks the old file as used before any work,
   and the old answers reach the new file only as each is asked for. Run A stops at £12; the resume into B fails at once
   (bad key); A is now refused, B holds a few answers, and resuming B pays for the rest again. Copy every answer and
   every charge from A into B, flushed to disk, before marking A. Test: resume, stop at once, resume again: no saved
   request is sent, and the spend carried is the same.
2. `live_score.py` (about :54, :63): the matcher is lenient in ways that flatter the score. "Amlodipine 5mg tablets"
   matched drug "Amlodipine 5mg" with dose "10mg"; a result matched on its value with no test name. Where a fact gives a
   field that contradicts the expected text, or omits the expected test or drug name, it is not a match. Report the
   strict figure as the headline and the lenient one beside it, labelled.
3. `lanes_live.py` (about :688, :1142): "never asked" is judged over both lanes together. Judge it per lane: a page whose
   lane 2 question was needed and never sent is "not finished", left out of the scores and counted by itself.
4. `lanes_live.py` (about :1073): on resume or replay a model's own refusal is charged twice. `lanes_report.py` (about
   :291): cost per 1,000 pages divides the spend by pages read; on a partial run divide by the pages the spend was for.
5. **Last.** Merge the newest `origin/slice/a-lane-wiring` and `origin/slice/a-router-share` (both are still moving: if
   the second has no commit starting `fix(pipeline)` after 08:25 UTC on 1 January 2027, go on without waiting and say so).
   Then run `--recorded` on all 900 pages, and once more with a stop and a resume, compare the two, and refresh the PR
   body: requests sent, pages reaching lane 2 with reasons, sweep questions, blind-sample pages, and the run's cost
   worked out from the real request sizes (system prompt, schema and pack context included; prompt caching counted only
   if the code asks for it). State plainly whether the whole run fits in £20, and what it would leave out if not.

Checks: ruff, mypy, check_spec, every `test_foundation_eval_lanes*`, `tests/guards`.
