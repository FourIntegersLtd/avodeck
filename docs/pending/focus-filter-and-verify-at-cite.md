# Focused review and check-when-you-cite: manual test (written 2026-11-17)

Decisions: `docs/decisions/0039-focused-review-and-verify-at-citation.md`, amended by `docs/decisions/0048-focused-review-union-of-routes.md` (2026-12-23). The rebuild under 0048 is built: a must-read core with a period, five searches that can only raise a record, and a 100-entry spot check. **Keep every flag off for real cases until the manual test below is done and the founder switches them on.**

The code for 0039 is merged on main (PRs #323, #324, #326, #336 to #341). Migrations 0077-0082, 0148, 0231, 0233, 0611, 0612, 9012, 9013 are already on the dev cloud DB (checked 2026-11-17: remote and local lists match).

## Flags (all seeded OFF, global, migration 0080)
- `verify_at_cite`: findings are checked when cited, not line by line at reading time.
- `focus_filter`: issues in play, piles, spot check, report scope appendix.
- `focus_ai_terms`: model suggests extra search words for an issue the pack does not cover (needs `focus_filter`).

New searches (decision 0048), all seeded OFF, global, migration 0091. Each works only while `focus_filter` is on, and only in versions confirmed after it was switched on:
- `focus_codes`: codes printed in the records.
- `focus_meaning`: the meaning search compares each entry, not each whole page.
- `focus_rules`: pack rules over results, prescriptions, referrals and missed appointments.
- `focus_ai_read`: the AI read. Leave off until a priced run is approved.

Turn on for ONE person (the named expert) only: insert a row in `app.feature_flags` with scope `person`, scope_id = that person's id, enabled true. Staff can also do it per organisation. The worker and API both read the flag for the case's NAMED EXPERT (migrations 0081, 0612), so turn it on for the expert, not a member. Test on the founder database, never on a real case.

## Steps
1. Flag off: upload the 104-page bundle, confirm nothing looks different (page-by-page read, all_pages_read final check).
2. Turn on `focus_filter`. New case: after the instruction letter is read, an "Issues in this case" step appears. Check each issue quotes the letter's own words. Accept, edit, add and remove issues and related words. Confirm.
3. Reader: piles (match, possible, always shown, could not be read, no match). Nothing hidden; page order is one tap away. Matched words are highlighted with the word named.
4. Read one entry: all its pages are recorded as read in one action.
5. Spot check: a hundred entries from the "no match" pile, or the whole pile when it is smaller. Mark one "relevant" and add a word; the words wait until every entry is answered, then the piles re-score on their own (no refresh).
6. Turn on `verify_at_cite`: findings show as highlights; the timeline marks unchecked ones "Not checked yet". In the writing step, cite an unchecked finding: "Check and cite" shows the value beside the page; confirming verifies then cites.
7. Report: the "What I reviewed" appendix lists pages read in full, read via an entry, opened but not read, not opened, could not be read, the issues and words used, the spot check, and the AI-use statement. Final check shows review-scope and spot-check items instead of all_pages_read.
8. Turn `focus_filter` off again: the report falls back to all_pages_read (no stale scope).

## Known caveats
- The old recall test (95% of expected entries outside "no match") passes at exactly 0.950 per issue, on hand-written rows. It says nothing about real records and is superseded by 0048 (planted hard cases, no percentage). Never quote it. Real embeddings and real records are untested.
- Each search records whether it ran, ran in part, failed or was off, and the expert is told. A search that failed does not lock the piles.
- Sorting a confirmed version again uses the packs loaded that day, not the frozen ones. It only adds, and the run says when the rules changed since the focus was confirmed (`rules_changed`); the report does not state it yet.
- Topic and drug-class lists are hand-curated pack data; a dm+d / SNOMED import is in `docs/decisions/deferred.md`.
- A cited fact still has to be verified by the named expert and sit on a page recorded as read; server rules (facts 423 until page read, value found in OCR words) are unchanged.

## To do
- [ ] **Placeholder: obtain the Expert Witness Institute's model declarations on AI use (December 2026)** and read them before any declaration wording is written or changed. The text could not be obtained during the evidence review: https://www.ewi.org.uk/News/interim-advice-on-disclosing-the-use-of-ai-for-preparing-expert-evidence. Do not draft or guess the wording. Until then the appendix states facts only.
