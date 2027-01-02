# P3a. Term model

Branch `slice/c-term-model`, created from `build/focus-obligations`. Act as setup-owner (`.claude/agents/setup-owner.md`), and as foundation-owner for the pack and loader files named below only.

## Goal
Give every search word the attributes the packs need to grade a match later: one row per issue per topic, never a union across topics, with `auto`, `enabled_by_expert`, `strength`, `strength_conditions` and `guards`. The packs carry every value; code names none. Nothing about how the records are searched or sorted changes in this package: the expert sees the same words, ticks them the same way, and a confirm sorts the records exactly as before. One small addition on the screen: a plain sentence next to a word the expert typed, saying it counts for less on its own.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P3a".
- `docs/focus-filter-fourth-review.md` section B.3 (the term model: the table of attributes and the rules under it). This is the shape to build. Where `docs/focus-filter-third-review.md` C.3 differs (strength names, "higher strength once"), B.3 wins.
- `docs/focus-filter-fifth-review.md` section E row 4 (what this package is and is not: "no matching change").
- `docs/architecture.md`: heading "3" (packs) and "3.5" (forbidden words), heading "10" for the setup slice's behaviour rules.
- `supabase/migrations/0078_foundation_focus_terms.sql`, `0082_*`, `0384_*`, `0385_*`: the table as it stands, its guard trigger and its unique index.
- `api/app/features/setup/focus.py` (`pack_terms`, `pack_term_id`, `add_pack_terms`, `retire_pack_terms`) and `routes_focus.py` (`IssueTermOut`, `_term`, `_with_offered`, `_store_offered`, `add_term`, `tick_term`, `_snapshot`, `_confirm`).
- `api/app/core/packs.py` (`focus_topics`, `focus_topics_for`, `match_focus_topics`) and `packs/schema/focus_topics.schema.json`.
- `api/app/core/contracts/focus.py` around line 197 (how a version's snapshot terms are read back) and line 493.
- `web/src/capabilities/setup/Issues.tsx` (the word checkboxes, `AddWord`) and `Issues.test.tsx`.

## Know this before you start
- **A word under two topics is two rows.** Today `pack_terms` lists a shared word once, under the first topic, and the unique index is `(issue_id, lower(term))`. Both change: the index becomes `(issue_id, coalesce(pack_topic_key, ''), lower(term))`, and `pack_terms` returns every `(topic, word)` pair. Each row keeps its own topic's guards and strength. No code computes a strength across topics: not a max, not a min, not a merge.
- **Strength names** are `strong`, `moderate`, `weak` (fourth review B.3). Their meaning is the pack's. A term written as a bare string in a pack reads as `strength: moderate`, `auto: false`, no guards, no conditions, so the general-practice pack keeps validating unchanged: converting its words to the object form is data work for a later pack release, not this package.
- **`enabled_by_expert` is the tick.** It already exists as `status = 'accepted'` plus `chosen`. Do not add a second writable column that can drift: add a stored generated column `enabled_by_expert boolean generated always as (status = 'accepted') stored`, and expose it under that name in the API.
- **Ticking changes `enabled_by_expert` only.** A weak word stays weak when ticked. `strength`, `auto`, `guards`, `strength_conditions` and `pack_topic_key` are the pack's and never change after insert: extend the guard trigger's "a term keeps its words" list with them.
- **The expert's own words** (`origin = 'expert'`) are `weak`, `auto = false`, no guards, no conditions, until a pack release gives them more. When the expert types a word that one or more topics already offer on that issue, every such row is ticked (each keeps its topic and guards) and no expert row is added. When no topic offers it, one expert row is added as today.
- **Pack word ids.** `pack_term_id(issue_id, word)` is `uuid5(issue_id, lower(word))` and must stay unique per row, so for pack words it becomes `uuid5(issue_id, f"{topic_key}:{lower(word)}")`. Rows stored before this package keep their old ids; every lookup that pairs an offered word with a stored row must go by `(pack_topic_key, lower(term))`, never by id, so those rows are still found. A guard test proves it with a row inserted under the old id.
- **Snapshot stays one entry per distinct word per issue.** `_snapshot` (and so `focus_versions.snapshot.terms`, the pipeline's word search and every raise) keeps listing each ticked word once per issue, taking the row first in pack order, now with that row's `topic_key`, `strength`, `auto`, `guards` and `strength_conditions` copied in. Per-row raises are P3b and P5a. This is how "no matching change" is kept: prove it with a confirm test that compares the snapshot's words before and after a second topic is added for one of them.
- If `api/app/core/contracts/focus.py` rejects a snapshot term with unknown keys, add the new fields to its term dataclass as optional with defaults, as foundation-owner for that file only, and change nothing else in it.
- **Migration number: `0386_setup_focus_term_model.sql`.** The setup range has no free number above `0399`; `0386` to `0389` are free and run after every migration that shaped `focus_terms` (`0078`, `0082`, `0384`, `0385`). `supabase migration up … --include-all` applies it on a database that already ran `0390` to `0399` (AGENTS.md "Environment facts"). Write the matching `down/0386_setup_focus_term_model.sql`. Run `ls supabase/migrations | grep ^038` first; if `0386` is taken, take `0387` and say so in the PR.
- Rule 11 is the whole point: no term, topic key, strength value's meaning or guard phrase in code, prompts or tests outside the fixture packs. Tests run under `packs/_fixtures/`; add made-up words there, never real ones.

## Files you may change
- new `supabase/migrations/0386_setup_focus_term_model.sql` and `supabase/migrations/down/0386_setup_focus_term_model.sql`
- `api/app/features/setup/focus.py`, `api/app/features/setup/routes_focus.py`
- new tests `api/tests/repository/test_setup_focus_term_model.py`, `api/tests/http/test_setup_focus_term_model.py`; existing `api/tests/http/test_setup_focus_*.py` and `api/tests/unit/test_setup_focus_*.py` only where the new row shape makes an assertion wrong (say which, and why, in the PR; never loosen a check)
- Foundation files, as foundation-owner: `packs/schema/focus_topics.schema.json`; `packs/_fixtures/specialty/zz-specialty/focus_topics.yaml` (and `zz-coded` if its tests need the object form); `api/app/core/packs.py`, one normaliser only (below); new `api/tests/unit/test_foundation_packs_focus_terms.py`; `api/app/core/contracts/focus.py` only as the previous section allows
- `web/src/capabilities/setup/Issues.tsx`, new `web/src/capabilities/setup/Issues.strength.test.tsx`, the setup i18n file for the one new key, the generated client (`make api-client`)
- `docs/spec/data-dictionary.md` (the new columns), `docs/spec/behaviour-index.md`, `docs/architecture.md` section 4 (the `focus_terms` row), `docs/spec/glossary.md` only if the new sentence needs a term

Every other path is off limits. In particular: nothing under `api/app/features/pipeline/` or `api/app/features/reader/`, no prompt, no `ai_tasks.py`, no `90??` migration, no change to `packs/specialty/general-practice/focus_topics.yaml` or `packs/overlay/**`.

## Build
1. **Pack schema.** A `terms` item is a string (as today) or an object: `text` (required, `\S`), `strength` (`strong` | `moderate` | `weak`), `auto` (boolean), `variants` (array of `\S` strings), `guards` (object: `not_followed_by`, `not_preceded_by` arrays of `\S` strings, `exact_only` boolean), `strength_conditions` (object: `requires_nearby` array of `\S` strings, `requires_kind` array matching `^[a-z][a-z0-9_]*$`). `additionalProperties: false` at every level. `abbreviations`, `exact_abbreviations` and the rest are untouched.
2. **Loader.** In `api/app/core/packs.py` one function, `focus_terms_of(topic) -> list[dict]`, that returns every term of a topic in the object form with the defaults filled (`strength: moderate`, `auto: false`, `variants: []`, `guards: {}`, `strength_conditions: {}`), squashing spaces in `text`. Nothing else in the loader changes. `pack_terms` in `focus.py` uses it and returns `(topic_key, term_dict)` for every topic and every term, in pack order, a shared word once per topic.
3. **Fixture pack.** `zz-specialty/focus_topics.yaml`: give `zz_alpha_topic` at least one object-form term with `strength: strong`, `auto: true`, a guard and a condition; give `zz_beta_topic` the same word as one of alpha's with `strength: weak`; keep at least one bare-string term. Every made-up word.
4. **0386.** Columns on `app.focus_terms`: `auto boolean not null default false`, `strength text not null default 'moderate' check (strength in ('strong', 'moderate', 'weak'))`, `strength_conditions jsonb not null default '{}' check (jsonb_typeof(strength_conditions) = 'object')`, `guards jsonb not null default '{}' check (jsonb_typeof(guards) = 'object')`, `enabled_by_expert boolean generated always as (status = 'accepted') stored`. Expert rows backfilled to `strength = 'weak'`. Drop `focus_terms_issue_term`; create the unique index on `(issue_id, coalesce(pack_topic_key, ''), lower(term))`. Replace `app.focus_terms_guard()` so the five pack attributes join the list that cannot change after insert, and an insert with `origin = 'expert'` and anything but `weak`, `false`, `{}`, `{}` is refused. RLS and grants unchanged. Safe to run again.
5. **Writers.** `add_pack_terms` inserts one row per `(topic, word)` with the attributes, `on conflict` on the new index. `retire_pack_terms` keeps by `(topic, lower(word))`. `add_term`: find every row on the issue with that word; tick them all (each an audit row as today) or insert the expert row. `tick_term` unchanged except `_store_offered` storing by the new id scheme.
6. **Reads.** `IssueTermOut` gains `strength`, `auto`, `enabled_by_expert` (all required; the client regenerates). `_with_offered` keys offered and stored words by `(topic_key, lower(term))` and lists a shared word once per topic. `_snapshot` as the "Know this" section says. `GET /focus` etags and `seen` fingerprints must still change when a word's row set changes.
7. **Screen.** `Issues.tsx`: next to a word whose `origin` is `expert` and `strength` is `weak`, one sentence under a new i18n key (plain words; glossary; for example "On its own this word counts for less than the pack's words."). Nothing else on the screen changes. Checkbox size and body text stay at the accessibility floor.
8. Spec rows, `make api-client`, `make check-spec`.

## Tests to write first
Unit (`api/tests/unit/test_foundation_packs_focus_terms.py`), under the fixture packs:
- `test_bare_string_term_reads_as_moderate_not_auto_no_guards_no_conditions`
- `test_object_term_keeps_strength_auto_variants_guards_and_conditions`
- `test_unknown_strength_guard_key_or_condition_key_fails_the_schema`
- `test_every_shipped_pack_and_fixture_pack_validates`
- `test_pack_terms_lists_a_shared_word_once_per_topic_each_with_its_own_strength`
- `test_no_strength_is_computed_across_topics` (the weak and the strong row come back unchanged; no third value anywhere in the result)

Repository (`api/tests/repository/test_setup_focus_term_model.py`):
- `test_same_word_under_two_topics_is_two_rows`
- `test_same_word_same_topic_twice_is_one_row`
- `test_strength_outside_the_three_values_is_refused`
- `test_pack_attributes_cannot_change_after_insert`
- `test_expert_row_is_weak_not_auto_with_no_guards_and_anything_else_is_refused`
- `test_enabled_by_expert_follows_the_tick_and_only_the_tick`
- `test_row_stored_under_the_old_id_is_still_paired_with_its_offered_word`
- `test_down_migration_restores_the_old_index_and_drops_the_columns`

HTTP (`api/tests/http/test_setup_focus_term_model.py`):
- `test_get_focus_lists_a_shared_word_once_per_topic_with_strength_auto_and_enabled_by_expert`
- `test_ticking_a_weak_word_sets_enabled_by_expert_and_leaves_it_weak`
- `test_typing_a_word_two_topics_offer_ticks_both_rows_and_adds_no_third`
- `test_typing_a_word_no_topic_offers_adds_one_weak_expert_row`
- `test_confirm_snapshot_holds_each_word_once_per_issue_with_the_first_rows_attributes`
- `test_adding_a_second_topic_for_a_word_changes_no_searched_word_in_the_snapshot`
- `test_reword_retires_by_topic_row_and_rewording_back_restores_it`

Web (`Issues.strength.test.tsx`):
- a weak word the expert typed shows the sentence; a pack word, weak or not, shows nothing extra; the sentence comes from the i18n key.

Guards: `api/tests/guards/` and `web/src/foundation/guards/` must stay green; if the forbidden-words guard (architecture 3.5) fires on a test, the test is wrong, not the guard.

## Acceptance check
Fifth review E row 4: per-issue per-topic rows with `auto`, `enabled_by_expert`, `strength`, `strength_conditions`, `guards`; schema and fixture packs validate; no matching change. Fourth review B.3 rules: the tick changes `enabled_by_expert` only; a weak term stays weak when ticked; a word under two topics is two rows each with its own guards; no strength is computed across topics; expert words are weak with no guards and the screen says so. Rule 11: `grep` finds no strength value, topic key or term text in `api/app/**` or `web/src/**` outside i18n keys and the fixture packs. `make test-slice S=setup`, `make test-slice S=pipeline` (unchanged), the guards, `make lint` and `make check-spec` pass under the fixture packs.

## AGENTS.md rules that matter most here
11 (everything from packs; fixture packs prove it), 9 (RLS on `focus_terms` unchanged and still tested), 6 (no word text in logs or test output: the words are the case's own), 2 (provenance untouched: no raise changes).

## Rules for this session
- Work only on the branch named above, created from `build/focus-obligations`. Use the `tdd-feature` and `add-migration` skills.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(setup): …` (or `test(foundation): …` for the loader test). Then write the smallest code that passes and commit as `feat(setup): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
