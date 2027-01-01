# P2b: second round of review findings (PR #497)

Branch `slice/b-page-states`. The goal, file list and session rules of `P2b.md` and `P2b-fixes.md` still apply. Fix every item. Write the new failing tests first (`test(reader): …`), then the code (`fix(reader): …`). Do not change any committed test except where an item below says so.

Checked on the merged tree: 2,802 API tests passed, web 3,552 of 3,552 passed, `tsc` and `eslint` clean. Failing: the two tests in item 1, and `mypy app tests` (item 2).

## Must fix

1. **The failing test is right; the code is wrong.** `test_two_fields_are_applied_together_after_the_last_answer` stays exactly as it is and must pass. From v4 the pipeline stores facts whose field words are apart on the page on purpose (`api/app/features/pipeline/point.py`, about lines 266-284: each unbroken run is checked, then the cited words are joined as the value). The reader refuses to mark such a fact Correct, so the expert could never verify it. In the reader slice only, for a value that is **unchanged** (Correct, check a set, recheck, `flag_unsupported`), accept either `provenance.supported` as now, or a value equal, after the same normalising, to all its cited words joined in page order with nothing left over. Put this in one helper and use it in all four places. Keep the unbroken-run rule for anything the expert types. Do not change `provenance.py`. New tests: a value with a word that is not among its cited words is still refused; a value that leaves out a cited word is still refused; the same words in another order are refused; `flag_unsupported` does not mark a good words-apart fact; a typed edit with words apart is still refused. Name this reading of AGENTS.md rule 2 in the PR description.
2. **`mypy app tests` fails** in `api/tests/http/test_reader_page_reviews_routes.py` at lines 508, 523, 527 (argument 3 to `settle`) and 695 (argument 2 to `own_eyes`). Correct the types only, no assertion. Run `mypy app tests`, not only `mypy app`.
3. **A swap is not checked against its words** (`review_routes.py:334-386`). Check the new value with the helper from item 1 before storing it, and refuse with `cannot_swap` when it does not hold. `docs/slices/B-reader.md` says a kept other reading goes through the same checks as a change typed by hand: make the sentence match what the code does.
4. **Unsorted lists the wrong pages** (`review_repo.py:87,103`). `scoring_status != "ready"` also covers a failed sort, an idle one, and a re-sort while the old order still shows. Then every page not set aside is listed as Unsorted, including finished failed pages. Unsorted means a page that has no place in the order now shown because it has not been sorted yet. Test each scoring status.
5. **A last answer of "keep first" can be refused** (`review_routes.py:286-288`). Once an earlier answer was `keep_other`, the last answer recomputes the swap; if a cited word was corrected in between, every last answer is refused and only "not right" gets out. Give the expert a way through: on that refusal nothing is recorded, and the answers already given for that item can be chosen again. Test it.
6. **The Unsorted pile goes stale** (`web/src/capabilities/reader/Piles.tsx:487`). `reload` never calls `states.reload`, and following stops once `complete` is true. Add it, with a test.
7. **About 8 seconds of real sleeping** in `ReaderPageFixes.test.tsx:91-112`. Use fake timers; keep every assertion. This is one of your own new tests, and this change to it is allowed.

## Also fix

8. `review_routes.py:327-333`: an unanswered field counts as staying, so with a shared word the order of answers changes whether the choice is refused. Decide `cannot_swap` the same way whichever field is answered first.
9. `progressive.tsx`: after a `changed` refusal the page reloads and, if the item has gone, the message is never shown. Show it.
10. `review_routes.py:450-453`: someone without `fact.verify` takes no page lock for an own look, so the picture could be replaced meanwhile. Take it for everyone, in the order `contracts/page_states.py` gives.
11. A `possible_duplicate` fact with no open pair gets no button though the API accepts an answer. Give it one, or say in the PR why it cannot occur.
12. `B-reader.md` leaves `other_result_version` out of the endpoint's shape.
13. Tidy: `Reader.tsx:309,329` (`reviewWantsWords` only mirrors `reviewing.needsWords`); dead reset in `progressive.tsx:138` and dead key at `Reader.tsx:1288`; `review_routes.py:51` copies `router.py`'s `_CHECKED`; `checked()` at `:509` also records a revision, so name it for that; `review_repo.counts` returns more than counts; the other-fact condition at `:230-268` is written three ways; server messages say "finding" in one place and "fact" in another (use the glossary's word); `testing.ts:224` still returns `new_information`; `test_the_other_answers_settle_too` should also check, for `both_stand`, the other fact and the closed pair (an added assertion is allowed).

Leave `useOnProgress` where it is (sharing it belongs to foundation) and `field_word_ids` after a swap (only the worker may write it).

## Finish

Merge the newest `origin/build/pipeline-v4`. Run `tests/guards`, every `test_reader*`, the page-state and page-review contract tests, `ruff check`, `mypy app tests`, `make check-spec`, `make api-client` (commit any change), and the reader web tests, `tsc` and `eslint`. Every one must pass. Update PR #497's description to match.
