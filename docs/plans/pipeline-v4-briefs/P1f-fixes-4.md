# P1f, fourth round of fixes

Branch `slice/a-lane-wiring`, PR #495, from tip `3f4cb8e4`. Act as pipeline-owner. Same paths and session rules as `P1f.md`. The router rule (`P1f-fixes-3.md`) is another session's work on `slice/a-router-share`: leave `lanes.py`, the `LaneOutcome(...)` call and ADR 0049 alone.

LE is `api/app/features/pipeline/lane_extract.py`; `repo.py` is beside it. Each item needs a test that fails first, in a `test(pipeline)` commit, in a new file. The fix commits touch no test.

1. **A checked fact can still be doubled** (LE:614-643, `repo.py:301-306`). `settle_facts` moves `word_ids` but not `field_word_ids`. Example: "Potassium 5.9 mmol" is verified, the page is retyped as "Serum Potassium 5.9 mmol 3.5-5.3", the new answer adds a range, and a second potassium is stored. Move each field's word IDs with the fact where its words still exist. Then match on kind plus the same cited value words: a new answer that only adds fields is the same fact. Never change the checked fact itself. Two different results on one page stay two facts.
2. **A link between pages can be lost** (LE:599-611). Linking overwrites the anchor that marks a continuation. Recognise the opening by something linking does not change (`occurrence_id`, as the reviewer suggests, or a stored flag), and relink from stored rows each time. Test: page 1 typed out after page 2 was linked; an entry over three one-page batches where page 3 finishes before page 1.
3. **A pause at lane 2 overturns what lane 1 settled** (LE:450-465). A region lane 1 answered `no_fact` must stay so when lane 2's sweep pauses. Apply the lane 3 fix (`_said_empty`) here too.
4. **Old regions survive a failed write** (LE:833-845, `repo.py:324-331`). Write regions in the same savepoint as the page's stage row, and have a new reading close old open regions even when the page has no stage row.
5. **Lock order** (`repo.py:332`). Call `lock_bundle_revisions` at the start of the re-read and reset transactions, before `store_words` or `settle_facts` touches a row. Correct the comment.
6. **Rewrite the PR body** for the code as it is now: all rounds, each finding with its commit, the `reading` number in the unique key (the function in `a8f61574` was dropped by `a88d5430`), known limits, and the checks run on the final commit.

Before you finish, run all `test_pipeline_*`, `tests/guards`, `serial_db`, ruff, mypy and check_spec on the final commit.
