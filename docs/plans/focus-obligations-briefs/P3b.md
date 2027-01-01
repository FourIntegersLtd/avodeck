# P3b. Status model and what shows before a page is read

Branch `slice/0-status-bands`, created from `origin/build/focus-obligations` once P1d and P3a are on it, or from the stacked branch the dispatch prompt names. Act as foundation-owner for the contract and the shared route, and as reader-owner for the reader's endpoints and screen (`.claude/agents/`).

## Goal
Before the expert has read a page, the list says only where it is and whether it is to be read. After the read, it says everything. Nothing in the payload can influence the expert first.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P3b".
- `docs/focus-filter-seventh-review.md`: C.1, C.2 and C.3, as written.
- `api/app/core/contracts/focus.py` (`entry_bands`, `core_entries`, `entry_raises`), `api/app/core/contracts/review_obligations.py`, `api/app/core/routes/focus.py`.
- `api/app/features/reader/{focus_routes,focus_schemas,reading_order}.py`, `web/src/capabilities/reader/Piles*.tsx`.
- `docs/spec/glossary.md`, `.claude/skills/add-screen/SKILL.md`.

## Know this before you start
- Today `GET /entries` sends kind, date, pile, matched terms, must-read reason and search names for entries not yet read. Under C.1 all of those must go before the read. Hiding them on the screen is not enough (rule 3).
- An entry in the list because of an AI grade must look exactly like one there for any other reason.
- `entry_bands`, `core_entries` and `entry_raises` are also used by setup, report and the evals. Find every caller first. The contract only grows: add what you need beside them, and leave removal to P6a.
- The plan says the numeric score goes from the API and the screen. It may stay inside the server for ordering. The order must not become a way to tell why an entry is listed.
- Removing fields from a reader response is allowed here because C.1 requires it. List each removed field and every user of it in the PR.
- From P3a (PR #505): `focus_terms` holds one row per issue, topic and word, and a word two topics share is a row for each. A word the expert or the model had already added gets no pack row beside it, so it stays `weak`.
- P2c may not have merged. Build against the stored obligations; seed an `ai_positive` row in tests.

## Files you may change
- `api/app/core/contracts/focus.py`, `api/app/core/routes/focus.py`
- `api/app/features/reader/{focus_routes,focus_schemas,reading_order}.py`
- `web/src/capabilities/reader/Piles*.tsx`, their tests and the reader's i18n strings; the generated client through `make api-client`
- `web/src/capabilities/reader/ApplyWords.tsx` and its test: its summary line lists a ticked word that two topics share twice; show it once
- `packs/**` and `api/app/core/packs.py` only for the priority levels, if the pack does not hold them yet
- reader focus tests under `api/tests/`; `docs/spec/{glossary,behaviour-index}.md`, `docs/architecture.md`: only the rows this changes

## Build
1. **Before the read,** an entry carries: its id for navigation, page number and section position, "to read" or "other pages", a neutral sort order from 1 to 5, and read or unread. Nothing else: no origin, label, issue, search, grade, reason, word id, evidence, source type, entry kind or date.
2. **After this person's read** of the page's current picture, it also carries obligations with origin and label, issue links with their evidence, grades with spans, and processing state.
3. **Two lists:** "to read" comes from `open_obligations`; everything else is "other pages". Every entry is in exactly one. Nothing is hidden.
4. **Sign-off counts:** by origin over pages already read and still open. For a page still open, its number only.
5. **Levels** 1 to 5 come from the pack. No level is named in code.
6. **Screen:** the two lists, large type, one main action, plain words from the glossary, every string an i18n key.

## Tests to write first
- the payload before the read has exactly the allowed keys, checked on the whole response, including counts, `/entries/next` and `/entries` with one entry
- an entry with no listed reason and one with an `ai_positive` obligation give the same payload apart from id, page and position
- no filter, count or ordering lets a caller learn an unread entry's reason
- after the read, each field of C.2 is there; after the picture changes, the entry is locked again
- another role's read does not unlock it for the named expert
- every entry is in one list and the totals add up
- sign-off shows no issue for a page still open
- the score is in no response and on no screen
- screen: both lists, read and unread, empty, still sorting, and the accessibility checks

## Acceptance check
Seventh review C.1 to C.3 hold. The blind-read guards, `make test-core`, `make test-slice` for `reader`, `setup` and `report`, the web tests, `make lint` and `make check-spec` pass, and `make api-client` leaves no diff.

## AGENTS.md rules that matter most here
3, 4, 6, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(reader): …`. Then the smallest code that passes, as `feat(reader): …` (`foundation` for the contract). Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
