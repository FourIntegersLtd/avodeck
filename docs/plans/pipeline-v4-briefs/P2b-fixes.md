# P2b fixes: review findings on `slice/b-page-states`

Branch `slice/b-page-states` (existing, no pull request yet: open one as a draft against `build/pipeline-v4`). First merge the newest `origin/build/pipeline-v4`.
Read `P2b.md` in this folder for the goal, the paths and the session rules; they all still apply. Paths also allowed here: `web/src/capabilities/reader/` in full, `api/tests/support/case_rows.py`, and migrations 0244, 0245 and 9026 (0244 and 9026 are not merged, so edit them in place).

Order of work: write failing tests for items 1 to 12 and commit them as `test(reader): …`; then fix and commit as `feat(reader): …` or `fix(reader): …`. Once a test is committed red, do not change it to make code pass. Checked before this list was written: the merged tree passes 4,016 API tests, all 3,540 web tests, lint and types, so a new failure is yours.

`routes` is `api/app/features/reader/review_routes.py`; `panel` is `web/src/capabilities/reader/progressive.tsx`.

## Blocking

1. **"Keep the other reading" always fails on a checked fact** (`routes` `resolve` and `_take`). The content changes while `conflict` is still open, and the 0170 guard refuses that (AV409). The same happens with two fields in conflict, or with another open item such as `late`. One rule for every fact, checked or not:
   - each answer is recorded as its event, with the chosen words, and changes nothing else;
   - when the last conflicting field is answered, clear `conflict` first, then apply every `keep_other` choice in one change, in the same transaction;
   - if a checked fact still has any other open item, refuse the last answer with a 409 and its own code, whose text tells the expert to deal with the other note first. Nothing is recorded in that case;
   - the refusals for a served fact and for words that cannot be swapped come at the moment of choosing, not at the end.
   Do not weaken the 0170 guard. Tests: a verified, unserved fact; two fields answered in either order; a checked fact that is also `late`.
2. **The swap changes only half of a measured result** (`_take`). `field="value"` leaves `fields["value"]` as it was, and another field leaves the top-level value. Example: 9 becomes 7 in the text while `fields.value` stays 9, and the fact can then be cited. Update both from the chosen words, or refuse with `cannot_swap` when that is not possible. Test with a fact that has `value` and `unit` in its fields. Use a fixture-pack kind; name no clinical kind in code.

## Also fix

3. **A note that can never be cleared.** If the system withdrew every fact on a page acknowledged earlier, the insert breaks `cardinality(fact_ids) > 0`. Allow an empty list; the result hash still binds the event.
4. **A settled field is offered again.** Leave out fields already answered at this `result_version`, and refuse a second answer to one with the "changed" 409.
5. **`complete` is true too early** (`routes` reading state). It is true only in the case state `ready` (ADR 0050 section 4), or for a case not processed progressively. It is never true because every page cut so far is finished, or because there are no pages.
6. **Own-eyes can record a replaced picture.** Read `image_path` again under the lock and answer `changed` if it differs from the picture that was hashed.
7. **One region looked at shows as the whole page checked.** `checked_by_you` counts only checks with no region. Show a region's check beside that region.
8. **The Unsorted pile.** The server says which pages are not sorted yet; the browser does not work it out from page states (rule 4). A page that is `extracted` but not sorted belongs there. A `failed` page that the sorting has finished with does not. Do not draw thousands of links at once: follow what the other piles do.
9. **Refresh while processing runs.** The case stream fires only when a job changes status, so counts go stale while one job moves many pages. Until `complete`, also refetch the reading state at the reader's existing polling interval (brief item 6), and the open page's review when its state or result changes. Stop when complete.
10. **Every 409 reads "This page changed…".** Use those words only for the code `changed`. For the others use the reader's own error wording, so that a served fact sends the expert to the supplementary report. Show the message beside the card or region that was pressed, not below the list.
11. **The conflict question** names the field with its pack label. Its buttons stay disabled until the words have loaded, and say so if they fail to load. A fact whose only open item is `late` says why on its card.
12. **Smaller guards.** Own-eyes refuses a superseded region with the same check as the disposition route. For a duplicate pair, a change to the other fact since the expert looked is refused as `changed`.

## Tidy (no new tests needed)

13. The chosen region answer must be visible, not only `aria-pressed`: give it the same style as `.rd-view .av-button[aria-pressed]`, or use `ChoiceCards`. The text box uses `av-textarea`, at 17px or more.
14. `_fields_settled` uses `app.fact_resolution_settled` if `app_api` may call it. Validate `choice`, `item` and `field` together in a `ResolveIn` validator, before any lock, keeping the 422. `before_check` takes the page id its callers already hold.
15. Use Reader's page words instead of fetching them a second time. Drop `AcknowledgeIn`, `WordId` and `Done.new_information` if nothing uses them. Build `OwnEyesOut` in one way. Reuse the existing "Page {{page}}" string.
16. Add the missing tests: `complete_as_is` and `both_stand` succeeding, both buttons in the web tests, and one 409 that is not `changed`.
17. `docs/spec/data-dictionary.md`: the blank line before "### pages and facts", and a row for `facts.result_version`. Update the other documents for anything that changes here.

## Checks before you finish

`ruff`, `mypy`, `check_spec.py`, the guards, every reader test (API and web), web types and lint, and the OpenAPI client regenerated. In the pull request list each item above with what you did, tick `docs/spec/reviewer-checklist.md`, and say which items you could not do and why.
