# P1f, third round: the router sends almost every page to the second lane

Branch `slice/a-lane-wiring`, PR #495. Act as pipeline-owner. Finish every item of `P1f-fixes-2.md` first; this list comes after it.

Measured by the reviewer of P1h on 752 recorded pages: 746 escalate. Part of that is how recordings are written (P1h fixes that side). Two causes are in this code and would happen live too.

ADR 0049 "Checks" is the rule. It escalates on "provenance rejections on the page above `LANE_MAX_REJECTED_SHARE` (default 0.2)". It has no rule that any single refusal escalates.

1. **Remove `refused_value` as a check of its own** (`lanes.py:_checks`, `LaneOutcome`, `lane_extract.py`). Refusals count through the rejected share instead. The share must count every fact the server refused, every fact that lost a field to a refusal, and every incomplete fact, each fact once, over all facts the lane offered. A page where one of two facts is refused still escalates; one of twenty does not.
2. **A refusal that does not escalate must not pass silently.** Keep its code on the page as now, and let the sweep see the refused fact's words as uncited. Add a test for a page with one refusal in ten: it is accepted, its code is recorded, and the sweep is given the refused words if they look like a fact.
3. **`no_facts` is not a failure when the page was read.** About 177 of 752 pages have 40 or more words and correctly hold no fact. In the router only, treat `no_facts` as a failed check when entries cover less than half the countable words (`coverage.entry_coverage`, `MIN_COVERAGE`) or when any sweep region is still open. Otherwise the page is accepted. `low_coverage` still escalates. Do not change what `coverage.py` returns or what a person is shown about the page.
4. **Record it.** In ADR 0049's "Checks" list, add one sentence under the share (what it counts) and one under coverage (item 3). Change no threshold.

## Tests

Write these first, as `test(pipeline): …`. The rule changes, so the existing expectation `(_bad_words, "refused_value"), (_incomplete, "refused_value")` in `test_pipeline_lane_wiring.py` changes in that same red commit to the share rule; say so in the PR. Change no other test. Add to the router's unit tests: shares of exactly 0.2 and just over; a fact refused twice counted once; `no_facts` with whole-page entries and nothing open (accept), with one region open (escalate), with entries over a third of the page (escalate).

Then state in the PR, from the recorded subset, how many pages escalate and for which reason, before and after.
