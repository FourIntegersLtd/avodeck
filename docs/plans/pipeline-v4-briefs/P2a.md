# P2a. One pass from scan to page files

Branch `slice/a-streaming`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for files marked (F), as foundation-owner.

## Goal

With `PIPELINE_PROGRESSIVE_READY=1`, a clean scan is followed by one pass that cuts, renders, thumbnails, encrypts and stores pages in page order, and the case opens at its first cut page. P2e then reads and extracts those pages as they arrive. With the flag off, nothing changes.

## Read first

- `docs/decisions/0050-progressive-case-readiness.md`, all of it.
- `docs/chatgpt-audit-review.md`, heading "Part 5. One streaming pass and progressive readiness".
- `docs/plans/pipeline-v4-briefs/P2s.md` and `api/app/core/contracts/page_states.py`; `P0d.md` for the scanner wake and the worker sandbox settings.
- In `api/app/features/pipeline/service.py`: `scan_document`, `_split`, `_pictures`, `process_bundle`, `_ready`; `split.py`, `render.py`, `parser_calls.py`; `api/app/core/scan.py`, `uploads.py`, `storage.py`, `sandbox.py`.

## Files you may change

- `api/app/features/pipeline/**` except `lane_*.py`, `lanes.py`, `point.py`, `sweep*.py`, `merge.py` and `_extract` in `service.py`, which P1f is changing at the same time. Put new code in new modules (`ingest.py`) and keep edits to `service.py` small.
- `supabase/migrations/0172_*.sql` and its `down/` file
- `api/tests/**/test_pipeline_*`
- (F) `api/app/core/scan.py`, `uploads.py`, `storage.py`, `sandbox.py`, `config.py` (the flag), `api/.env.example`, `api/tests/**/test_foundation_*` for those files
- `docs/spec/state-machines.md`, `data-dictionary.md`, `failure-modes.md`, `behaviour-index.md`: the rows this changes

Every other path is off limits.

## Build

1. **The flag.** `PIPELINE_PROGRESSIVE_READY`, default off, read once in config. Only a case processed with it on has `processing_state` set.
2. **The scan stays the one barrier.** No parser opens a byte before a clean verdict. The file is downloaded once and streamed to the scanner while its SHA-256 and length are counted. It is held in memory only when it fits a limit taken from the worker's memory setting, shared by every job in the process; otherwise it is read once more after the verdict.
3. **Same bytes.** A second read pins the object version where there is one, and is checked against the SHA-256 and length from the scan. A mismatch refuses the file and scans again, once; then it fails visibly. Never trust the ETag.
4. **Not clean:** an encrypted archive, an unsupported attachment, an archive over the scanner's limits, or a nested object the scanner did not inspect (scan that on its own before opening it).
5. **Nothing on disk.** No patient bytes are written to the worker's disk on this path, including by libraries.
6. **Page numbers first.** They come from the upload manifest (file order and page counts), fixed before any rendering, so they never depend on which page finishes first.
7. **One pass** in windows of 16 pages: cut, render, thumbnail from that render, encrypt, then write the three files at the same time. Use the warm sandbox pool. The number of windows in memory is bounded. A page is `cut` only when all three files are stored, in the same transaction as its row.
8. **Open at the first cut page** through P2s's `set_processing_state` and `advance_page(s)`; use the batched, cheap revision. The case status machine is unchanged.
9. **Restart safe.** A job killed between windows carries on from the last stored window and leaves no orphan file unrecorded and no page twice. A page that cannot be rendered is `failed` with its reason and the rest carry on.
10. **Measured.** Stage timings record the time to the first `cut` page and the time to the last.

## Tests to write first

- Flag off: today's calls, rows and statuses, and `processing_state` stays null. Flag on for a case: it is set.
- The parser is never called before the verdict, or after a bad one.
- A file changed between scan and re-read is refused. So is a truncated one.
- Each of the four not-clean cases.
- A file over the memory limit is re-read and not buffered; two large files never pass the shared limit together.
- Numbers are the same whichever window finishes first. Two files keep their order.
- Killed after window 2 of 4: the restart makes the same pages as an unbroken run.
- The first page can be opened while later pages are still being cut, by someone with access, and is 404 for someone without.
- Nothing is written to disk.

## Acceptance check

From B9: pages visible P95 at or under 90 s at 1,000 and 4,000 pages, measured from upload complete with a warm scanner, and the cold case reported apart. Real timings come later on Railway; here report the single-pass time for the 1,000-page synthetic bundle on your machine, and call it that.

## AGENTS.md rules that matter most here

4 (browser talks only to FastAPI), 5 (no data at rest on the worker), 6 (no patient text in logs), 9 (access check), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
- You can start a local Supabase yourself: `supabase start` with the ports changed in an uncommitted `supabase/config.toml`, then `supabase migration up --db-url "postgresql://postgres:postgres@127.0.0.1:<port>/postgres?sslmode=disable" --include-all`. Use it: the database tests are the ones that matter here. Stop only the stack you started.
