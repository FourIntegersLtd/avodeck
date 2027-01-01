# P2e. Read and extract pages as they arrive

Branch `slice/a-page-events`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for files marked (F), as foundation-owner.

## Goal

With `PIPELINE_PROGRESSIVE_READY=1`, each page moves on by itself: text read, copy decided, extracted in page order, checked. The whole-bundle steps (copies, gaps, missing documents, embeddings) run behind, and the case is ready only when they have finished. With the flag off, nothing changes.

## Read first

- `docs/decisions/0050-progressive-case-readiness.md`, all of it, and `docs/decisions/0038-*.md`.
- `docs/chatgpt-audit-review.md`, heading "Part 5. One streaming pass and progressive readiness".
- `docs/plans/pipeline-v4-briefs/P2s.md`, `P2a.md` and `P1f.md`, and the code they merged (`ingest.py`, `lane_extract.py`, `contracts/page_states.py`).
- In `api/app/features/pipeline/`: `_read_words`, `_plan_ocr`, `_plan_sort`, `_batch_mode`, `_tail`, `_ready`, `process_bundle`, `read_page_batch`, `retry_unread_pages`, `reprocess_case` in `service.py`; `batches.py`, `duplicates.py`, `gaps.py`, `missing.py`.

## Files you may change

- `api/app/features/pipeline/**`
- `supabase/migrations/0174_*.sql` and its `down/` file
- `api/tests/**/test_pipeline_*`
- (F) `api/app/core/contracts/page_states.py`: additions only
- `docs/spec/state-machines.md`, `data-dictionary.md`, `failure-modes.md`, `behaviour-index.md`: the rows this changes

Every other path is off limits.

## Build

1. **Words.** A page with a text layer is `words_available` as soon as it is cut. A scanned page is, when its own OCR result lands.
2. **Copy before AI.** For each page, in page order, decide whether it copies an earlier page (picture hash, then word hash, as today) before it is sent to a lane. A confirmed copy costs no model call and reaches `checked` by following its original; an undone copy is extracted. A page waits for this only on pages before it, so the decision never depends on arrival order.
3. **No sort barrier.** Extraction batches are planned as pages become ready, in page order, by one claim that two workers cannot both win. `_plan_sort` is not used on this path. What it did is done elsewhere: the language is named from the first pages with words, pages brought back from quarantine are queued, and the latest printed date, which needs the whole bundle, is applied in the tail.
4. **Checked** means the lanes and the sweep have finished for the page and its rows are stored. Move the page in that same transaction. A page that cannot be finished is `failed` with its reason; it never holds the others.
5. **Behind:** pile sorting refines as facts land, until when a page sits in the Unsorted pile; embeddings, copies, gaps and missing documents follow. `ready` is set once, when every page is `checked` or `failed` and copies, gaps and missing documents have finished. Retrying or reprocessing a page takes the case out of `ready` and back.
6. **Late facts.** P2s marks facts that arrive after a read. Use its contract; do not repeat its rule.
7. **Restart safe and fair.** A worker killed anywhere leaves work another can claim. One case cannot starve another.
8. **Lanes off, progressive on** must also work, with today's extraction on the same page events.
9. **Evaluation.** Report the time to the first `cut` and to the last `checked` for the recorded bundle.

## Tests to write first

- Flag off: today's steps, calls and rows.
- Page 1 is checked while the last page is still at OCR.
- OCR results landing in reverse give the same facts, copies and piles as in order.
- A confirmed copy makes no model call; undoing it extracts the page.
- Two workers never extract the same page.
- One failed page: the rest are checked, and the case is ready with that page `failed`.
- Not ready while the gaps or missing-document step is unfinished, or has failed.
- Killed between words and extraction, and between extraction and the tail: the restart finishes with no duplicate fact.
- A fact stored after the expert read the page follows the late rule, and facts are still 423 before the read.
- Retry and reprocess leave and return to `ready`.

## Acceptance check

From B9: all pages checked P95 under 300 s at 1,000 and 4,000 pages. That is measured on Railway later; do not claim it. Here: the recorded bundle gives the same facts with the flag on as off, and blind-read guards pass.

## AGENTS.md rules that matter most here

2 (provenance), 3 (blind read), 6 (no patient text in logs), 8 (served reports locked), 9 (access check), 11 (nothing hard-coded).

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
