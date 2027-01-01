# P1f. Wire the lanes together

Branch `slice/a-lane-wiring`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for files marked (F), as foundation-owner.

## Goal

With `PIPELINE_LANES=1`, extraction runs page by page through the lanes: lane 0, then lane 1 pointing at words, the recall sweep, the checks, escalation to the next lane, and a merge that never loses a fact. With it off, nothing changes.

## Read first

- `docs/decisions/0049-escalation-by-verification.md`, all of it.
- `docs/chatgpt-audit-review.md`, headings "Part 2", "Part 3", "Part 4" and "B9".
- `docs/plans/pipeline-v4-briefs/P1a.md`, `P1b.md`, `P1c.md`, `P1d.md`, `P1e.md`, `P1g.md`, `P2s.md`: the modules you are connecting.
- In `api/app/features/pipeline/`: `lane_types.py`, `point.py`, `occurrences.py`, `sweep.py`, `sweep_ask.py`, `merge.py`, `lanes.py`, `lane_zero.py`, then `_load_page`, `_ask` and `_extract` in `service.py`, and `store_extraction` in `repo.py`.

## Files you may change

- `api/app/features/pipeline/**` except `prompts/` files used by today's extraction
- `supabase/migrations/0171_*.sql` and its `down/` file
- `api/tests/**/test_pipeline_*`, `api/tests/recordings/**` for new lane answers
- (F) `api/app/core/contracts/page_states.py` only to add a batched write if one is missing
- `docs/spec/data-dictionary.md`, `docs/spec/failure-modes.md`, `docs/spec/behaviour-index.md`: new rows only

Every other path is off limits. `core/ai/` belongs to P1g, running at the same time. Its interface: set `AiTask.model` to `"lane1"`, `"lane2"` or `"lane3"` and call `run_detached` (or `run_image_detached` for lane 3). Until it merges, test with a stand-in kit.

## Build

1. **One new module, `lane_extract.py`**, holds the flow; `_extract` only chooses it when `settings.lanes.enabled`. Do not rebuild today's path.
2. **Per page:** load the words as today (sealed words opened, identifiers stripped, previous-page header), segment occurrences, then `lane_zero.is_empty`. Supply `PageLook.image_blank` and `ink_outside_words` from a real look at the render for ink outside the word boxes; when that cannot be told, pass the value that keeps the page out of lane 0.
3. **Ask lane 1** in batches of whole pages, within the lane's `max_tokens_batch`. A cut-off group splits as today's `ask_group` does; a lone page that is still cut off escalates.
4. **Read the answer** with `point.read_page`, passing `sent` (the page text shown, without the previous-page header) and `identifiers` (`pii.spans` over the page's plain text). Without both, an expanded name can leak. Use `point.unmarked` where `masked.Masked` needs the text without marks. Any refusal code, `incomplete`, or field refused is a failed check.
5. **Sweep:** `sweep.candidates` over what is not covered, batches of `sweep_batch_regions`, asked in the same lane first under task T-07s. T-07s goes through `pii.strip` like every call, is recorded and logged as an AI call. Use `sweep_ask.still_open` for what remains: a region the model "pointed" at is not closed until the server built a fact from it. What the lane leaves open goes to the next lane, then is stored as an unresolved region with its reason.
6. **Decide** with `lanes.decide`. Supply `LaneOutcome.handwriting`. Lane 3 is used only when configured and only with a `MaskedImage`. The blind sample and the pack risk list escalate pages that passed, and are counted apart.
7. **Merge** every answer with `merge.merge_page`; never replace. Pass `merge.regions` only answers that were asked about a region. Rebuild the merged fact's `value` from its `word_ids` and the page's words, run by run, because the merge keeps the earliest answer's text. A fact that continues from the previous page takes that page's entry anchor only when `merge.continues` gives one single link.
8. **After the merge,** run today's checks on the result: `result_rows`, `date_repair`, `dates.checked`, `extract.checked_fields`, source types, quarantine. Every value must still pass provenance on its cited words.
9. **Store** each page in one transaction per group, keyed `(page_id, stage, stage_version)` through P2s's tables: facts with occurrence, anchor, per-field words, alternates, conflicts and source answers; possible duplicates; unresolved regions. Running the same stage version again changes nothing. A fact the expert has verified, edited or refused is never overwritten or removed. Remove the per-job write lock on this path. `_each_once` must not collapse two occurrences that cite different rows.
10. **Pack shapes differ between modules.** `LaneZeroRules` reads `sweep_terms` and `sweep_not_a_fact`; `lanes` reads `high_stakes` as a list of `{kind, sample_rate}`. The packs give `sweep["terms"]`, `sweep["not_a_fact"]` and a mapping of kind to rate. Write one adapter in `lane_rules.py` and use it everywhere.
11. **Dates.** Replace `_month_dates` and `_names_a_month` in `sweep.py` with `dates.month_dates`.
12. **Observability, counts and reasons only.** Record per page: lane reached, each escalation reason, whether it was a first-pass, check-failure, sample or sweep escalation, and the facts the next lane added. Log no words, values or region text. The evaluation must be able to work out, from stored rows alone: the four escalation rates, router recall from the blind sample, sweep recall and recovery, facts per lane. Migration 0171 adds what is missing and widens the closed `stage_timings.stage` check, with `STAGES`, for the lane and sweep stages. Averages per page must leave out failed rows.
13. **A page that cannot be finished** (a call the lane can never admit, both lanes refusing, provider error after retries) fails visibly as today and never fails its neighbours.

## Tests to write first

- Flag off: the same calls, rows and logs as today, on the recorded bundle.
- A page that passes lane 1 makes no lane 2 call. Each failure signal sends it to lane 2, with its reason recorded.
- Lane 2 finds fewer facts than lane 1: nothing is lost. They disagree: a conflict, both kept.
- A sweep region pointed at but refused by the server stays open and reaches lane 2, then is stored.
- An identifier in the page never reaches a stored value, a prompt or a log, including through an abbreviated name.
- The same page processed twice gives the same rows. An edited fact survives reprocessing.
- Two identical prescriptions on two rows are two facts.
- A failed page leaves the other pages of its group finished.
- The whole flow passes under the fixture packs.
- Lane 3 absent: no picture call. Configured without a sure mask: not sent.

## Acceptance check

From B9, on recorded answers: every fact passes provenance; recall and precision not lower than the same recordings give with the flag off; identifiers sent to AI, zero. Router recall, sweep recall and the four escalation rates are computed from stored rows; their real values come from the paid run, so never claim them.

## AGENTS.md rules that matter most here

1 (no opinion, no prose), 2 (provenance), 3 (blind read), 6 (no patient text in logs), 7 (identifiers out before AI), 11 (nothing hard-coded).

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
