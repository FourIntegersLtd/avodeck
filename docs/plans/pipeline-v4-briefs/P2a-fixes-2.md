# P2a fixes, second round

**Branch** `slice/a-streaming`, draft PR #494. **Paths and rules** as in `P2a.md` and `P2a-fixes.md`. Write a failing test first for each numbered behaviour (`test(pipeline): …`, see it fail for the stated reason), then the smallest fix (`fix(pipeline): …`). **Do not change any existing test.** Nothing may change while `PIPELINE_PROGRESSIVE_READY` is off. Line numbers are as at 1f4ae54c, in `api/app/features/pipeline/ingest.py` unless named.

The first round's items 1 to 5, 8 to 11 and 14 to 24 are settled. What is left:

1. **165, `_is_pdf` -> `convert.sniff`: a parser runs before the verdict.** A file starting `PK\x03\x04` opens `zipfile.ZipFile` in the worker, outside the sandbox, during the scan. A tiny zip with "version needed" 99 raises `NotImplementedError`, so that upload never gets a verdict and every retry fails, blocking the whole bundle. Before the verdict look only at the PDF magic bytes. After it, a zip that raises anything but `BadZipFile` (`NotImplementedError`, `RuntimeError`, …) is a refused archive, not a failed job.
2. **466-482, 652-658, charge at 199-201: memory exceeds the budget.** The charge is clamped to the limit, so a 300 MB zip charged 512 MB can hold 900 MB and the worker is killed, then killed again on retry. Charge what is really held: release the first copy before unpacking, take members one at a time, and send anything that cannot fit to a scratch file instead of clamping. Test with the real bytes held, not `budget.peak`.
3. **`repo.py:2947` `hide_pages`: infected pages can be shown again.** `DELETE …/quarantine` (`repo.py:2282`) sets `quarantined = false` without looking at the scan verdict. A page whose document's newest scan is not clean must stay hidden whatever quarantine row is ended. Test both orders: quarantined before the verdict, and quarantined by page id after it.
4. **750-753: a file whose every page fails to draw.** Failed rows make `has_pages` true, so `attention_needed` is never set and the case stays at `security_check`. Say so to the expert as the old path does.
5. **745, 206, 236: budget held while waiting.** Job A keeps the budget of files already scanned while it scans the rest, and job B, holding the turn, waits for all of A's scans; re-scans in `load` also run inside the turn. Let go of bytes between scan and cut when someone else is waiting, and re-scan outside the turn.
6. **498-502, two cases on one bundle.** The case locks differ. Test two workers on two cases sharing a bundle: a file's own reserved numbers must never count against it as `too_many_pages`. Fix only if the test fails.
7. **711-714.** A redraw that finds `Altered` marks an already processed document unreadable. Compare with the old path: an already processed document keeps its stored pages. Fix only if it differs.
8. **313-317.** An infected verdict is ignored when `record_scan` finds an existing clean row. The worse verdict wins.
9. Archive members share one `created_at`, so they are numbered in uuid order. Number them in archive order.
10. 0172's down file: add `lock_timeout`. Add a test for Stop during numbering. Add the second-scan virus case to the behaviour index.

## Done when
P2a's acceptance check holds, lint and `make check-spec` pass, the guards, every pipeline test and the sandbox and storage tests pass, and the PR description is rewritten: it still says three tests fail, warns against turning the flag off part-way, and calls unsupported attachments not clean. List every item of both rounds with the commit that settles it.
