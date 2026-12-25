# Slice D: Understand

Owner: Claude session, branch `slice/d-understand` · Phase: MVP (screen 12 basic) · Migrations 0400–0499

## Goal
The expert sees the whole story on a timeline, opens any consultation exactly as the clinician saw it on that day (later notes hidden, guidance in force shown), and works through a short list of "Things to look at" that code has found. They decide each one; the computer never decides.

## Screens
- 11 The timeline (`S11-Timeline`): lanes from the pack, each with the pack's icon word (`lanes.yaml` `icon`) in the source colour and the pack's subtitle (`lane_subtitle_one` / `lane_subtitle_other`, e.g. "4 visits and calls"), a "Question N only" chip while a question filter is on, range pill, status pills with counts, "as seen on" day, filters (date, question), links to questions. Version 2 (`docs/design/timeline-redesign-plan.html`): a ribbon of the whole record with a window whose ends are sliders and four presets; a board where each lane's entries on one day share a card, ranked (thing to look at, question link, please check, checked), packed into up to three rows, with the rest counted into "+n" marks; Board and List views (List under month headings); one side panel for any entry (page picture, status, questions, Read and the day as it was seen, earlier and later across lanes, `?entry=` in the address, Escape returns focus). Follow-ups (`docs/design/timeline-v2-followups.md`, all built): the ribbon reads `GET /timeline/overview` (counts per lane per month and pins) and the board waits for its window before asking for entries; gaps come from open findings on the server (`Timeline.gaps`, kinds from the check's rule or `records_quiet` when slice A's `record_gaps` overlap, through the `core/contracts/record_gaps` reader) in the server's words; a lane's pack `series` rule (launch: prescriptions by drug and dose, a new bar after 120 days, at least 2 issues) draws repeat entries as one bar with a tick per issue, while flagged or linked issues keep their cards; pointing at a question chip lights that question's entries and greys the rest at full contrast, with a toggle in the side panel for keyboard use and a spoken announcement; cards slide to their new place when the window changes (not with reduced motion). Not built: a preview band on the board while the window is dragged
- 12 One consultation, as the clinician saw it (`S12-Consultation`): label from the packs: "as the GP saw it" under gb-eaw/general-practice; author line (`Dr P · face to face`) from the kind's `author_field` and `visit_modes`; card titles `seen_title` / `unseen_title`; the entry highlighted and later entries on the same page blurred from `page_marks`
- 13 Things to look at (`S13-ThingsToLook`): findings titled and drawn from the pack (`finding_titles`, check `icon`), with evidence pages; decided ones fold into one-line rows (a decided finding no longer found stays listed, marked so); links to the questions (suggest, confirm, reject, add by hand, stale list); check settings (on/off and days allowed). Buttons follow `Case.allowed_actions`
- Today cards: registers "things to look at to decide"

UX audit (2026-12, U-007, U-038, U-052, U-075): the timeline opens as the list; "See it as a chart" shows the board (`?view=chart`). The window row keeps the count, Show and Question menus and "More" (presets, dates, ribbon, "as seen on" day). Entries dated before the subject's birth or after today are kept off the ruler and listed under "Dates we weren't sure of" (`Timeline.doubtful`). Same-day repeats of one series share a list row. A visit whose date a confirmed question names says "Q1 mentions this date" instead of "Not linked" (`Event.named_by_question_ids`, `Consultation.named_by_numbers`; a mention, never a link) and is left out of the "Not linked" count and filter. The results lane groups one test repeated on one day (pack `series` rule). S12 says when an entry's arrival day is not known.

Re-audit (2026-12-23): arrival days not yet written to `facts` are worked out on read, the same way the check run writes them (N-007). A visit on a page that is not the specialty's own record goes to that source's lane, or the lane for things that arrive, and its as-seen wording is neutral (`Consultation.own_record`, N-009). The timeline offers only confirmed questions (N-022) and, with nothing found and no records added, says to add them (N-047).

## Endpoints (architecture 5.2)
- `GET /v1/cases/{id}/timeline?from=&to=&status=&question_id=&only=&as_seen_on=` (`only` is `not_linked` or `things_to_look`; `as_seen_on` keeps what had arrived by that day; the reply carries the record's `range`, `as_seen_title` from the pack, and each lane's `colour` from its commonest source type, its pack `icon` word and its `subtitle`; the chip counts ignore the filters). The number of statements is fixed, whatever the case holds: the quiet spells are read once for all the gaps, and the links and the things to look at are looked up in a list read once, never joined entry by entry (ROUGH-019; `api/tests/http/test_understand_timeline_speed.py` counts both)
- `GET /v1/cases/{id}/consultations/{fact_id}/later-notes` (later entries of the same kind that arrived after the visit: date, page, whether the viewer has a note on them, never their words)
- `GET /v1/cases/{id}/fact-links`; `POST /v1/cases/{id}/fact-links/suggest` → 202; `PATCH /v1/cases/{id}/fact-links/{link_id}` (If-Match; a `stale` link gives 409 `stale_link`); `POST /v1/cases/{id}/fact-links` (confirmed questions only, through `confirmed_questions`)
- `GET /v1/cases/{id}/consultations/{fact_id}?as_seen=true&on=` (`on` shows the record as it stood on another day; the reply carries `guidance_changed`, `seen_title` / `unseen_title` from the pack, `entry.author_line`, and `page_marks`: `{fact_id, role: entry|later, box}` with the box a 0 to 1 share of the page, only for entries the person may see, on the visit's page, with a box)
- `PATCH /v1/cases/{id}/facts/{fact_id}/availability` `{available_at | unknown, reason}`
- `PUT /v1/cases/{id}/consultations/{fact_id}/note`
- `GET /v1/guidelines/in-force?code=&date=` (jurisdiction taken from the case or query; global table)
- `GET /v1/cases/{id}/findings` (each finding also carries the pack's `title` and `icon` for its check; none for a check the expert added); `PATCH /v1/cases/{id}/findings/{finding_id}` `{decision, reason}`
- `GET/PATCH /v1/me/checks`; `POST /v1/cases/{id}/findings/rerun` → 202
- `POST /v1/me/checks/custom` (the expert adds a check of their own: a name, the kind of entry it starts from, the kind that should follow, and the days; runs only for them)

## Tables owned
`fact_question_links`, `check_config`, `findings`, `consultation_notes`, `availability_overrides` (fact_id, available_at, unknown, reason, at; append-only), `check_runs` (one row per run of the checks), `case_guideline_versions` (the guideline version each case was shown). Guideline versions are read from the overlay pack's `guidelines.yaml` (`pack.guidelines()`) rather than a seeded `guideline_versions` table; a case records the version it was shown in `case_guideline_versions` (ADR 0016).

Writes on the contract table: `facts.available_at`, `facts.availability_basis`, computed by code.

## Code, not AI
- **Availability:** for each fact, `available_at` = the earliest `availability_evidence` date (received, filed, seen, sent to the clinician) from T-07b. Otherwise `unknown`. Never the event date of a letter, and never decided by the model.
- **As seen on a date:** visible = verified or suggested facts whose `available_at` ≤ the consultation date. Later entries are counted but hidden behind "Show what came later". Unknown is shown as unknown.
- **Guidance in force:** a version in the overlay pack's guideline table (ADR 0016) where `in_force_from` ≤ date < `in_force_to`. Show the version label and link only. **No guideline text goes to any AI** until the licence allows it (decision 0005).
- **Checks engine:** rules come from the packs (`checks.yaml` in the specialty pack, plus the expert's `check_config`). Each rule is code over facts: kinds, time windows, conditions. T-13a only labels the text spans a rule points at.

## AI tasks (architecture 6.3)
| Task | Model | Input | Output | Check |
|---|---|---|---|---|
| T-11 Link events to questions | bge-small → bge-reranker → Sonnet 5 | Confirmed questions + candidate verified facts | `{fact_id, question_id, relevant, reason}` | Suggested links only; the expert confirms. Runs only on verified facts |
| T-13a Action / safety-netting label | Sonnet 5 | The spans a rule found + the rule | `{label: action_taken\|no_action\|safety_netting\|none, word_ids}` | Value-in-span; the finding still needs the expert's decision |

## Contracts
- **In:** verified facts and `citable_facts()` (B), confirmed questions (C), `availability_evidence` (A), pack lanes, checks and guidelines (foundation). Stub B with `stub_facts.py` marked verified.
- **Out:** confirmed links (E's points and opinion workspace, G's T-21a), findings and decisions (F's final checks), `available_at` (E and F).

## Acceptance tests (write first)
- [x] Timeline lanes and their order come from the case's pack (`lanes.yaml`). Changing the pack fixture changes the lanes with no code change.
- [x] Facts show their status (Checked by you / Please check) and filter by status, date range and linked question.
- [x] Synthetic case: the consultation on page 118 (15 May 2024). The hospital letter dated 10 May but stamped received 22 May is hidden "as seen" and listed under "What came later". The blood result filed 14 May is visible.
- [x] A letter with no availability evidence shows "Not known when this arrived". It is never placed before the consultation automatically.
- [x] Overriding availability requires a reason, appends to `availability_overrides`, and is audited. The latest override wins.
- [x] `GET /guidelines/in-force?code=NG12&date=2024-05-15` returns the version in force on that date from the overlay pack's guideline table. A date before the first version returns `not_found`.
- [x] Recorded AI requests from this slice never contain guideline text beyond the code and title.
- [x] T-11 is refused for unverified facts and only suggests links. Confirming or rejecting is audited. Manual links can be added.
- [x] Planted case: an abnormal result (planted ferritin 9 µg/L on page 402) with no action within 14 days produces an `abnormal_result_no_action` finding with evidence pages.
- [x] Turning that check off in `/me/checks` affects only new runs. `rerun` recreates findings and keeps decisions on findings that still exist.
- [x] `gentle` checks use the softer wording keys from i18n.
- [x] A decision of `not_relevant` or `explained_elsewhere` requires a reason. Findings are never auto-closed.
- [x] Planted referral with no acknowledgement within 6 weeks produces `referral_acknowledged`. A planted out-of-hours contact that reached the clinician the next day produces no finding.
- [x] No slice code contains a clinician title, guidance body or a fixed lane list (core scan), and the timeline renders the fixture specialty's lanes unchanged.
- [ ] Screens 11, 12 and 13 pass Playwright + axe (axe passes in the component tests; on 2026-10-22 the understand Playwright suite passed locally against the production build with colour contrast, 52px buttons and 17px text) and match their canvas boards (S11's board predates version 2 and needs redrawing). The timeline renders 1,500 events in under 1 s.

## Behaviour rules this slice must build (architecture 10, 5.4)

These came out of the behaviour audit and are in scope. Each bullet is an acceptance test to write first. Permissions come from `docs/spec/permissions.md`; scenarios from `docs/spec/scenarios.md`.

**Extra tables owned:** `comments`.

**Extra endpoints:** `GET/POST /v1/cases/{id}/comments`, `PATCH /v1/cases/{id}/comments/{comment_id}`.

- [x] Any case member can comment on a page, fact or paragraph; comments never appear in a report; the screen warns they may be disclosable
- [x] Links whose fact is rejected, or whose question is removed, become `stale` and are shown for review (a removed question sets `question_id` to null and the row to `stale`; a link whose fact was later rejected reads as `stale` in `/fact-links` but its row stays `confirmed`, because slice D cannot react to slice B's fact changes; `core/contracts/fact_links.confirmed_links` returns `confirmed` rows only and should also keep to checked facts, raised with foundation on 2026-10-18)
- [x] A change to a cited guideline's table entry shows a notice on the case; the case records the table version used (`case_guideline_versions` with `entry_hash`; "Check again" takes the new list)

- [x] Audit step 14 (D-I1): consultation `Entry` and timeline `Event` carry `availability_basis` (`software_label`, `dated_evidence`, `not_known`, `expert_set`, `expert_unknown`); S11 and S12 say so in plain words when the day an entry arrived rests only on the software's page label (no confirmed-label source exists yet, so the label is always "software")
- [x] Audit step 14 (D-I2): `GET /cases/{id}/findings` returns `checks_run` (check key, whether it used labels, how many entries the software labelled as the action; stored in `check_runs.acted_on`, migration 0403); S13 names the checks that ran instead of a bare "nothing to look at"

## Rules that apply
1, 2, 4, 6, 7, 9, 11 from the root `AGENTS.md`.

## Flag `verify_at_cite`
With the flag on, a timeline event or one-consultation entry the expert has not checked yet is marked "Not checked yet" (board card, list row, side panel, consultation row). The API says so with `checked` on `Event` and `Entry` (`verified` and `edited` are checked); the browser never works it out. What is listed does not change. Flag off or unreadable: the screens are as before.

## Out of scope
Fact verification (B), the custom check builder T-13b (later), sorting points for and against (E), causation or condition-and-prognosis views (slice J).

## Definition of done
Root checklist, plus: on staging the synthetic case shows the two planted findings (and not the out-of-hours one), the page 118 "as seen" view is correct, and the expert can decide each finding.

## Dates to check

The timeline, consultation view, links and things to look at say "Please check this date on the page" beside a suggestion whose date is `please_check` (`date_to_check` in their responses). Once the expert has checked the entry the note goes.
