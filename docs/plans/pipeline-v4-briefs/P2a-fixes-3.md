# P2a, third round of fixes

Branch `slice/a-streaming`, PR #494. Act as pipeline-owner. Same paths and session rules as `P2a.md`. Items 1, 3, 4, 5, 6, 7 and 9 of the second round are done. Paths: `ingest.py` and `repo.py` in `api/app/features/pipeline/`.

Each item needs a test that fails first, in a `test(pipeline)` commit. Put new tests in a new file. The fix commit touches no test.

1. **Pages of an infected file can become visible** (`ingest.py:843`, `repo.insert_page`). Two cases share a bundle. One worker draws window 2 of 10; the other's scan finds a virus and hides the pages already stored; the first then stores windows 3 to 10 as visible. In the transaction that stores a window, lock the document's row and check its scan is still clean; if not, stop that document and store nothing. Test both orders.
2. **A member is held after its charge is given back** (`ingest.py:525-530`, `566-571`). `_add_members` still refers to the previous part while the next loads. Drop it at the end of each loop. Test with two members that each fit alone but not together. Also (`:612-614`) charge a converted file's result before the parent holds it, using the child's reported size or the limit as the bound.
3. **Un-hiding races a bad verdict** (`repo.py:2279-2307`, `hide_pages`). The request reads the scan as clean, the worker marks it bad and skips the page because it is already hidden, then the request shows it. Both sides lock the same document row before they decide. After a bad verdict every page of the document is hidden, and none can be shown again.
4. **A charge can leak** (`ingest.py:272-277`, `609-610`): it is taken before `sandbox.MemoryFile()` is created, outside any `try`. Give it back if creation fails.
5. **`_sniffed` treats a passing system error as a bad archive** (`ingest.py:466-471`). Let `OSError` and `MemoryError` raise so the job retries; only real archive faults refuse the file.
6. **Lock order** (`ingest.py:842-850`): call `lock_bundle_revisions` first in the transaction that stores a window, before any page or document row. Items 1 and 3 add row locks: the order is always the revision lock, then the document row, then pages. Write the order in one comment beside the helper.
7. **Rewrite the PR body** to cover all three rounds: each finding with its commit, the use of scratch files (it still says nothing goes to disk), the checks run on the final commit, and that `7be6f356` edited a test file in a fix commit and added one test that was never seen failing.

Before you finish, run all `test_pipeline_*`, `tests/guards`, `serial_db`, ruff, mypy and check_spec on the final commit.
