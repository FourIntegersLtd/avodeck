# What to look closely at, by package

For the review parents. `REVIEW.md` says how to review; this file says what each package is most likely to have got wrong. Read only your package's section and "Every package".

## Every package

- The package's brief is `docs/plans/focus-obligations-briefs/<package>.md`. Point 12 of `docs/plans/focus-obligations-build.md` says what to rerun when the build branch moves.
- Where a branch is stacked, review only its own diff. Start at once and merge only after every package under it is merged.
- The builder may still be pushing. Fetch often, and never force push.
- If there is no PR when you are ready to merge, open it to `build/focus-obligations` with the ticked `docs/spec/reviewer-checklist.md`, ending `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- CI on the last commit is the full run. Locally run only this package's own tests, the guards, lint and `make check-spec`. If a CI job fails, fix it without waiting for the others.
- List in the PR each existing test that was changed, and why it is still as strict.
- No country, case type or specialty words in core code. No page text, word ids or fingerprints in a log or an error. No paid model run.
- If you cannot merge a PR from your session, do everything else, push, and say exactly what is left.

## P1d, the report check (stacked on P1c)

- With `FOCUS_OBLIGATIONS` off, the final check, signing and the report are exactly as today. With it on, `obligations_read` replaces the old check and never adds to it.
- It calls `open_obligations` and `ledger_state` and has no query of its own on the obligation tables.
- A case not reconciled blocks signing and says it is still checking the pages. It never says everything is read.
- The server refuses to sign, not only the screen. A page that becomes owed between the final check and signing is caught inside the signing transaction.
- What the screen lists: page numbers and plain reasons by label key, in words from the glossary, each opening that page.

## P3b, status model and pre-read bands (stacked on P1d)

- The five levels and their order come from the pack, and the fixture pack proves it with other values.
- A band is an order, never a promise: nothing says a page does not matter, and nothing is hidden.
- It does not edit `FinalCheck.tsx` or the report checks.
- Before a page is read, the screen shows no fact or finding from it (blind read). Check that the response itself holds none, not only the screen.
- From P3a: `ApplyWords.tsx` lists a word shared by two topics twice. It should list it once and untick it in both.

## P5b, the screening in the appendix (stacked on P2c and P3b)

- A served report is never changed. An old served version still renders as it was served.
- The counts come from the run the report names, so a later run cannot change them.
- The text says what was not read and why, and claims nothing about what those pages hold.
- Its contract functions sit at the end of `review_obligations.py`, and its sign-off lines come after P1d's.
- All wording comes from the pack or i18n keys.

## P7a, spot check on recorded answers (stacked on P2c)

- It uses P2c's parser and has none of its own.
- It reports only what the recorded answers support. Anything it cannot measure is marked so, never given as zero.
- It calls no model, and prints counts and labels only.

## P8, the benchmark command (stacked on P2c)

- This command spends real money once, so its bounds matter most. Without `--confirm-paid` it makes no call. It refuses to start without both `--max-calls` and `--max-usd`. Before each call it reserves that call's worst case, counting calls in flight, retries and the burst, so the limit cannot be passed by several calls at once.
- Prices come from configuration or the dated source the brief names, and an unknown model is refused, never priced at zero.
- It sends the same request the job sends: the same prompt, schema, cap, grouping and identifier stripping. Synthetic bundles only, and it refuses a real case.
- `--dry-run` prints the number of calls and the worst-case cost for each arm.
- A run stopped part way still writes what it measured, and says it is partial.
- It works through Bedrock London with an in-region model id, and says plainly which provider it used. Say in the PR which variables it needs, by name only.

## P9, upgrade rehearsal and go-live steps (needs P1a, P1b, P1c and P2b)

- The rehearsal runs on a scratch local database only, and refuses any other host and ports 55322 and 56322.
- It starts from `main`'s schema with made-up cases of every state: read, part read, signed, served, with and without an AI run. It then applies every new migration in order and reconciles.
- After it: no read is lost, no served report changes, every case has a ledger row, and a second run changes nothing.
- The runbook says what breaks between the migrations and the new code, in both orders, and how long each migration holds a lock at 40,000 pages.
- Each step has a check with an expected answer, a way back, and no secret value printed. It says how to switch the flag on for every service that reads it, and how to see that every case is reconciled.

## P6a, removing the old path (stacked on P1d, P3b and P5b). Do not merge it

- The PR stays a draft titled "HOLD: founder gate". Review it, fix it, get CI green, then stop and report. The main parent merges it after the new check is seen working live.
- Removing the flag must leave the same behaviour as having it on.
- A case not reconciled blocks signing and says so.
- Old served reports still open, and nothing they need is dropped.
- No migration drops a table or column that the release before it still uses.
