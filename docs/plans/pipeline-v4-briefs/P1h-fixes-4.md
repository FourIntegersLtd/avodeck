# P1h fourth round of review findings (PR #498)

Reviewed at 98f3aa40. Still no path over £20; items 1 to 4 of round 3 are otherwise right. Paths you may change:
`api/app/evals/` and `api/tests/**/test_foundation_eval_lanes*` (new tests in a new file). Tests first
(`test(evals): …`), each seen failing for the right reason, then `fix(evals): …`. Do not change any existing test.

1. **Must fix.** `lanes_live.py` (:509, :1079, :1096): a resumed file can never itself be resumed. `_carry` runs inside
   `MeteredClient.__init__`, before `execute` writes the header, so the new file's first line is an `answer`, and
   `--resume` reads the kind and page count from the first line. Write the header first, then carry. Test through
   `execute`, not the client alone: run A, resume into B which stops at once, resume B into C. C sends no saved request
   and carries the same spend.
2. **Must fix, with 1.** A crash part-way through the copy must not leave a B that is accepted with answers missing
   (they would be paid for again). Write a "carry complete" line after the last copied answer, before A is marked as
   used; refuse to resume a B whose header says it was carried and which has no such line, and say in the message to
   resume A instead. Test both.
3. `lanes_live.py` (:725): a sweep question (T-07s) never answered is counted but its page is not marked "not finished",
   so replaying a stopped run scores it as if the sweep found nothing. Mark its page.
4. `live_score.py` (:112): a dose starting with a figure is read as a different strength: "Amlodipine 5mg tablets" with
   dose "1 tablet once daily" or "2 puffs" must match; "10mg" must still not. A count is not a strength.
5. `lanes_report.py` (:128): label the headline figures strict, and give the lenient figure for clinical actions and for
   each lane beside them.
6. **Last, if an earlier session has not already pushed it:** item 5 of P1h-fixes-3.md (merge the newest
   `origin/slice/a-lane-wiring` and `origin/slice/a-router-share`; the `--recorded` 900-page run, whole and with a stop
   and a resume; the PR body with the cost from real request sizes). Say plainly whether the whole run fits in £20.

Checks: ruff, mypy, check_spec, every `test_foundation_eval_lanes*`, `tests/guards`.
