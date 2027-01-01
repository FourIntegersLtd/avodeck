# P1f, fifth round of review findings (PR #495, `slice/a-lane-wiring`)

Goal, paths and session rules: `P1f.md`. Fix these; the only existing test you may change is the one named in item 1.
Every behaviour item starts with a failing test in a `test(pipeline):` commit, then a `fix(pipeline):` commit.

1. **Blocking. A new fact can be dropped silently** (`lane_extract.py`, `already_held`, the branch for a held fact that
   is not of this reading). `held_as.items() <= read_as.items()` also applies to rejected facts: a rejected
   prescription holding only `drug: Amlodipine` swallows a newly read "Amlodipine 5 mg daily", and no region opens
   because `page.facts` covers the words. A rejected date-only consultation swallows one with a clinician.
   Use the subset match only when the held fact is verified or edited; a rejected one must match exactly. Over all held
   facts, try exact matches first, then subsets, so a subset never uses up the place of an exact match.
   In `tests/unit/test_pipeline_lane_fourth_unit.py` the `rejected` case of
   `test_a_fact_whose_words_are_gone_matches_an_answer_that_only_adds_fields` asserts the behaviour being removed:
   change that case's expectation in the red commit and say so in the PR. Change no other assertion.
2. **Blocking. A fact whose words stand apart never moves on a re-read** (`service.py`, `_same_words`): it needs one
   unbroken run, so such a fact is flagged "Please check" even when the text is unchanged, and an edited one (printed
   5.9, changed to 5.8) gets a second fact stored beside it. Move each unbroken run (or each field) separately, keeping
   their order on the page, and accept the move only if every run is found and the value still passes the provenance
   check used for such facts. If any run is missing or the place is ambiguous, flag it as now.
3. `service.py`, `_moved_fields`: a word with no atoms of its own is dropped from its field ("<" beside "60" leaves the
   field citing only "60"; the same for "%"). Keep such words with the field that cited them.
4. `repo.py`, `linkable_pages`: a page whose previous page is now quarantined is skipped, so it keeps that page's
   anchor. List it, and give it its own anchor back. Check `previous_page_facts` treats a quarantined page as absent.
5. Missing tests: a rejected fact and an answer with an added field (stored, through the database path); an edited
   words-apart fact read again (moved, one fact); a separate sign word; item 4.
6. `test_pipeline_lane_fourth.py`, `test_a_pause_at_lane_2s_sweep…`: `pytest.raises(AssertionError)` needs
   `match="paused"`. This only tightens it.
7. `lane_extract.py`, about lines 448-457: compute `unsettled` once.
8. **The PR body was not updated in round 4.** Rewrite it for the final commit: what was built, rounds 1-5, checks with
   their real results, the reviewer checklist, tests changed and why, and this limit: an edited fact whose words were
   lost can block a new fact of the same kind on reused word IDs.

Run all `tests/*/test_pipeline_*.py`, `tests/guards`, ruff, mypy and check_spec before you finish.
