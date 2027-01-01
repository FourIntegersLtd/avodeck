# P1f fixes: review findings on lane wiring

**Branch** `slice/a-lane-wiring`. **Paths** as in P1f's brief, plus `api/tests/security/` for the audit test below. Everything else is off limits.

Two reviewers read 971f3bf1 and fffe9966. Fix what follows. Write a failing test first for each numbered behaviour (`test(pipeline): …`, run it, see it fail for the stated reason), then the smallest fix (`fix(pipeline): …`). **Do not change any existing test to make code pass**; if one looks wrong, leave it and say why in the PR. Test against recorded answers, never a live model call. No patient text in logs or test output. Nothing may change while `PIPELINE_LANES` is off. Line numbers are as at fffe9966; LE is `api/app/features/pipeline/lane_extract.py`.

## First
Merge `origin/build/pipeline-v4` (it now holds P1g) and `origin/slice/a-page-state-contract`. P1g's lane calls send `temperature: None`, which changes the whole-prompt recording key from `0.0`; check the recorded lane test still finds its answers.

## Blocking: facts lost or pages stuck
1. **LE:691-693, service.py:854, repo.py:294-310.** A re-read page loses its suggestions: `settle_facts` rejects the old ones and clears `extracted_at`, then `write` finds the old `extract` stage row, marks the page extracted and drops the new answer, already paid for. A page first stored with no words or a read failure is never extracted after a later good OCR. Tie the stage row to the reading (a re-read supersedes it), store no `extract` row for an unread page, and check before asking the model.
2. **LE:593-606, `repo.held_facts`.** Facts withdrawn by the machine (`withdrawn_reason='reread'`) count as held and block new ones. Exclude them; keep the expert's own refusals held.
3. **LE:776-786.** The page move is in the outer transaction and the write in a savepoint, so a page whose write raised stays `extracted` with no facts. After the savepoint rolls back, move it to `failed`.
4. **LE:794.** A page with no words never leaves `cut`/`words_available`, because `not stored` skips the move. Skip only on `read_failure` or a missing state. Test a truly blank page; the cover sheet with words does not cover this.

## Wrong escalation, flags or figures
5. **LE:381-392, 462.** The sweep after a lane 3 answer calls `run_detached` on lane 3 without a picture; the real kit refuses that with `TypeError`, which LE:395 swallows, so each region stays `not_asked`. Do no text sweep on lane 3; compute the open regions directly. Lane 3 still sends only a `MaskedImage`.
6. **LE:323-334, asking.py:41-58.** When a lone page's first ask fails and its second succeeds, `schema_invalid`, `refused` or `provider_failed` stays set and the good page escalates. Clear that lane's flags on success.
7. **lane_report.py `summarise`.** A blind sample whose lane 2 call failed must not count as "sampled, nothing more": drop it from the sample. Divide by pages that reached a model lane, not by lane 0 or unread pages. One row per page when both `extract_failed` and `extract` exist.
8. **LE:565-591, 628-629.** Cross-page continuation depends on which group finishes first. Link in one pass after all groups finish.
9. **LE:475.** `last_refused` resets to 0 when a lane gives no answer, losing the `not_in_words` reason. Overwrite it only when there is a result.
10. **LE:297-342, 844-866.** A pause mid-lane drops answers received but not judged, which are then paid for again. Judge and keep them before re-raising.
11. **Token counting.** `_USAGE`, `_count_usage` and `_timed` (LE:162-197) repeat `steplog.timed_step` and `tap_usage`, and lane tokens are counted in both the "sort" row and the lane rows. Use `timed_step`; the lane rows own the tokens.
12. **Check, and fix only if real:** after a stage version bump, `already_held` compares stored (checked) fields with raw pointed ones, so suggested facts may double; and a mandatory field dropped by `result_rows` after the merge may not set `incomplete`. Write the test for each; if it passes at once, keep it in a commit of its own and say so.

## Missing tests
13. The real kit, not `LaneKit`'s copy, now has lanes: where the fake hid a difference (5 above), drive the real `run_detached` with a fake client.
14. Lane 3: absent means no picture call; an unsure mask sends nothing; one full lane 3 flow. One two-page carry-over through `continued`. The blind sampler set to True, counted apart from risk escalation. A blind sample with a failed lane 2.
15. Point a field at a name and an abbreviated name and assert neither is stored: today's script only points at result words, so the check would pass with no identifiers passed in.
16. test_pipeline_lane_wiring.py:404 accepts either of two reasons: add a test that asserts the exact one. Flag off: compare calls, rows and logs with the brief's list, not only "no T-07s call".
17. **The sweep's audit test.** P1c added model task `T-07s`, and `tests/security/test_pipeline_ai_other_tasks.py::test_T01_…` fails on the build branch, telling us to "give it an audit test and add it to this list". Write an audit test file for it beside `test_pipeline_ai_focus_read.py`, in the same style: hostile page text cannot change the answer's shape, ids outside the asked regions are refused, no extra keys, no prose, identifiers never sent. Only then add `T-07s` to T01's lists, its docstring and its name's count, in the same `test(pipeline):` commit. This is the one permitted edit to an existing test. Add T-07s to the AI task table in `docs/architecture.md` section 6.

## Tidy (`refactor(pipeline): …`)
- One `marked_heading(texts)` helper for LE:579-584 and `sweep._is_marked_heading`, keeping the three-letter minimum for capitals ("OE" is not a heading).
- `_LoadedPage` carries `plain`, `stripped`, `header` and `spans`, so `load` (LE:233-248) does not redo them.
- repo.py:969-998: one plain insert with empty values for the lane columns, if flag-off SQL results stay the same; otherwise a separate update for lane facts.
- Reuse `point`'s `text`; keep entries beside `page.answers`; drop the always-true `if page.report:`; have `read` return its answer id; define `PAGE_OUTPUT_TOKENS` once in `extract.py`.
- `lane_report.summarise` has no caller yet: P1h calls it. Say so in its docstring.

## Documents
`docs/spec/data-dictionary.md` (`page_stage_results.report`; stages lane1 to lane3 and sweep), failure modes and behaviour index rows from P1f's brief, and `docs/slices/A-pipeline.md:75`, which still says the pipeline does not move page states.

## Done when
P1f's acceptance check holds, `make check-spec` and lint pass, the guards and every pipeline test pass, and the draft PR's description lists each number above with the commit that settles it.
