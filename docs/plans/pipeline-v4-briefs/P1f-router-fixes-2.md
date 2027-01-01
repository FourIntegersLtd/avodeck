# P1f router share: second round of review findings (PR #500)

Branch `slice/a-router-share`, PR #500, base `slice/a-lane-wiring`. Items 1 to 5, 7 and 8 of round 1 are done. Paths you
may change: `api/app/features/pipeline/` (`lanes.py`, `lane_extract.py`, `point.py`, `sweep_ask.py`, and the docstring of
`_new_facts` in `service.py`), `api/app/evals/miss_profile.py`, `api/app/evals/recorded_run.py`, new tests,
`docs/decisions/0049-escalation-by-verification.md`. Every other path is off limits. Do not change any committed test.
Do not push to `slice/a-lane-wiring`.

Order: new tests first (`test(pipeline): …`), each seen failing for the right reason, then the code (`fix(pipeline): …`).

1. **A fact refused in the page answer and again in the sweep counts twice** (`lane_extract.py:468`). 4 sound and 1
   refused is (4, 1), accepted; the sweep re-points the same fact, it is refused again, and it becomes (4, 2), escalated.
   Count each fact once: a sweep fact that is the same fact as one already counted (same kind, and the same cited words
   or region) replaces it. If the sweep's version is sound, the fact is sound.
2. **A crossed-out fact with a refused field is not counted** (`point.py`, the `if not ids` branch). `crossed_whole`
   rises even when a field was refused: record crossed out, `test` cites it, `value` cites an unknown word gives (0, 0).
   Count it as refused, as `lose()` does. The reverse too: a fact that cites only crossed-out words, in a row with one
   live word, is counted faulted and should be left out.
3. **Sweep answers citing unknown words vanish** (`sweep_ask.py`, `_pointed`): they become `not_asked` before counting,
   with no code. Record their refusal code and count them as offered and faulted, subject to item 1.
4. **The miss profile does not give the router's own answer** (`miss_profile.py:341-352`). It reads `entry_share` and
   `open_regions`, which nothing writes: make `recorded_run.py` write both into its detail. `recorded_run.py:76` marks a
   fact struck if any cited word is crossed out; the router drops it only when every word is. Match the router. Best is to
   store the router's own numbers (sound, faulted, entry share, open regions) and call its function on them. Test with a
   detail that `recorded_run.py` itself produced, not one made by hand.
5. **Round 1 item 10:** count pages with no facts from the main call whose every region was answered "no fact", in the
   miss profile, if it is a few lines. If not, say so in the PR.
6. **A test that the lanes pass `from_lanes=True`** to `service._new_facts` (`lane_extract.py`, in `store`): through the
   lane path, a fact citing two words either side of a crossed-out one, dated by the line above, is stored citing its own
   words and never the crossed-out one. The code is already right, so prove the test by removing the argument locally,
   seeing it fail, and putting it back; say so in the PR.
7. `_new_facts`'s docstring overclaims: "its date never adds the words in between" holds only for a fact whose own words
   stand apart. Correct the sentence; do not change behaviour.
8. **The PR description is out of date.** It still asks for a decision on a test that is fixed. Rewrite it for the branch
   as it is: what changed, this round's test numbers, how the router recall figure changes on the recorded data, the
   share of recorded pages that escalate with the reasons, and any `refused_value` left in the repository.

Checks before you finish: merge the newest `origin/slice/a-lane-wiring`, then ruff, mypy, `python scripts/check_spec.py`,
every `tests/**/test_pipeline_lane*`, `test_pipeline_point*`, `test_pipeline_sweep*`, the miss profile's and recorded
run's tests, and `tests/guards`. One failure is known and is not yours:
`test_pipeline_lane_sixth.py::test_facts_of_words_read_again_meanwhile_are_not_stored`. Leave that test exactly as it is.
