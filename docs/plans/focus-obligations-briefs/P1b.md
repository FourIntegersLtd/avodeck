# P1b. Version-bound reads

Branch `slice/b-version-reads`, created from `origin/slice/a-page-versions` (P1a, still in review: this package is stacked on it). Act as reader-owner (`.claude/agents/reader-owner.md`), and as foundation-owner for the foundation files named below only.

## Goal
A read records which picture the person was shown. The server writes a receipt before it sends a page picture, and refuses a read of a picture it never sent to that person.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P1b".
- `docs/focus-filter-ninth-review.md`: 1.2, 3.1 to 3.4, 4.1, 4.2, and 7.4 rows (m) to (r) and (u).
- P1a's `page_versions.py` and its migrations on your branch.
- `api/app/features/reader/router.py` (the image route and the read route), the reader `repo.py`, migration `0202` (read hash chain), every `create table` or `alter table` of `page_pictures_served` and `page_reads`.

## Know this before you start
- P1a's migrations will be renumbered from `0168`, `0169`, `0170` to `0180`, `0181`, `0182` when it merges, because another programme holds the old numbers. Refer to its tables, never to its file numbers.
- Your migration is `0250_reader_version_reads.sql`. Numbers `0244` and `0245` are taken on another branch.
- `reading.py` (`require_page_read`, the 423 gate) belongs to P1c. You do not change it. Rows (o), (p) and the 423 half of (q) are P1c's tests.
- The receipt is in the request's transaction: no receipt, no picture (503). Thumbnails write no receipt.
- Receipts that exist today have no version. Carry them to the page's backfilled source version only if that is true of the picture that was served; otherwise drop them. Say which you did and why in the PR.
- Every other caller that inserts a `page_reads` row (tests' helpers, the trial slice, seeds) must keep working. Find them all first.

## Files you may change
- new `supabase/migrations/0250_reader_version_reads.sql` and its down file
- `api/app/features/reader/{router,repo,schemas,service}.py`
- new `api/tests/http/test_reader_version_reads*.py`, `api/tests/repository/test_reader_pictures_served*.py`
- existing tests and `api/tests/support/**` only where a call to the read route must now send `source_version_id`: mechanical, same assertions, listed in the PR
- `web/src/capabilities/reader/PageImage.tsx`, the reader's read call, its words and its tests
- generated: `openapi.json`, `web/src/foundation/platform-client/schema.ts` (`make api-client`)
- `docs/spec/glossary.md`, `docs/spec/data-dictionary.md`, `docs/spec/behaviour-index.md`, `docs/spec/failure-modes.md`, `docs/architecture.md` sections 4, 5 and 10: only the rows this changes

## Build
1. **Migration.** `page_reads.source_version_id` nullable with the composite FK `on delete restrict`. `page_pictures_served` rebuilt exactly as 3.1. New rows' hash chain includes the version id; old rows still verify. RLS and grants as the tables have today.
2. **Image route.** Insert the receipt before the response, in the request's transaction. Failure is 503 with no picture. `ETag` and `X-Avodeck-Page-Version` come from the current version row.
3. **Read route.** `source_version_id` required. The six steps of 3.2 in order, with their status codes. A superseded version returns 200 with `page_changed: true`.
4. **Web.** The reader sends the version from the picture it showed. On `page_changed` it reloads and says so; on 409 it says the page has not been shown yet and fetches the picture again. Neutral wording: nothing about an issue, origin or grade before the read.

## Tests to write first
Ninth review 7.4 rows (m), (n), (r), (u), one test for each clause, plus: a thumbnail writes no receipt; a legacy read keeps its null version; two people shown the same page have a receipt each.

## Acceptance check
Ninth review 3.1, 3.2 and 4.2 hold. `make test-slice S=reader`, `S=pipeline` and `S=report`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
3 (blind read on the server), 4 (no product logic in the browser), 6, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(reader): …`. Then the smallest code that passes, as `feat(reader): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
