# 0048 Focused review: read a core in full, then search five ways

Date: 2026-12-23 · Status: accepted, being built (all flags stay off) · Decided by: the founder, recorded by foundation-owner · Amends: ADR 0039 (its reading of rule 1, its 95 percent gate and its five-entry spot check) · Builds on: ADR 0004 (the AI never writes opinion), ADR 0021 (hosting), architecture rules 1, 2, 3, 7, 9 and 11 · Flags, all off: `focus_filter` above everything; `focus_codes`, `focus_meaning`, `focus_rules` and `focus_ai_read` beneath it (migration 0091; `focus_meaning` swaps the whole-page meaning search for the one of each entry)

**Context.** Focused review (ADR 0039) is built and merged with its flags off. The evidence review (`reports/Focused records review evidence.md`, notes in `research_notes/`) found that it misses ordinary clinical wording. On 24 invented entries for one topic the word list matched 4, and the page meaning score added 5 more. It also found that:

- a word match overwrites the "always shown" reason, so nobody can tell which records had to be read;
- a failed meaning search is only logged, so the expert is never told it did not run;
- five entries in the spot check tell the expert almost nothing;
- the 95 percent recall test runs on hand-written rows, so its number says nothing about real records;
- ADR 0039 refused any AI reading on evidence it had misread. The evidence justifies refusing to let AI leave a record out. It does not justify refusing to let AI point one out.

**What does not change.** Nothing is hidden. Page order and search stay one tap away. Facts stay 423 until the page is read (rule 3). A fact is checked when it is cited. The report says what was and was not opened. A case without focused review reads every page as before.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep word lists and a page score, and only lengthen the lists | Lists miss synonyms, drugs that imply a problem, results with no comment and codes. Longer lists alone do not close that gap |
| Let the AI sort records into relevant and not relevant | A record the AI marks down is a record the expert may never open. No study of medico-legal bundles supports it |
| Learn the miss rate from bundles labelled by clinicians, then publish it | The founder decided to go ahead without labelled bundles. Without them no such number can honestly be given, so none is |
| **A core read in full, then five independent searches that can only move a record up (chosen)** | The strongest protection does not depend on any search. Each search covers misses the others make, and none can undo another |

## The decision

1. **A must-read core.** The expert sets a period (a start and an end date). The core is every entry inside the period, every entry with no date, and the kinds and sources of record the pack always shows. Each core entry is stored with its reason: `period`, `undated`, `kind` or `source`. The core is kept apart from the piles, so a word match no longer hides why an entry must be read. An unread core entry stops the report being signed.
   A page whose entries could not be listed is must-read too: it has no entry to be in the core, so signing waits until the named expert has read it in this case.
2. **Five routes, each of which can only raise an entry.** No route can lower an entry, hide it or remove another route's raise.

   | Route | What it does |
   |---|---|
   | `words` | The expert's and the pack's words, with every occurrence kept |
   | `codes` | Clinical codes printed in the record, compared with a licensed list in the pack. With no licensed list it is recorded as not run |
   | `meaning` | Each entry (not each page) compared with short questions from the pack. The closest entries by rank are raised; there is no score cut-off |
   | `rules` | Pack rules over results, prescriptions, referrals and missed appointments |
   | `ai_read` | An AI read of each readable entry outside the core that no other route raised (task T-07d) |

3. **A mention that something was absent, in the past or in the family still raises.** It carries a label and is never ranked lower for it.
4. **One stored row per entry and route for each raise**, with the reason key and the word ids. Ids and keys only, never the words (rule 6).
5. **Every route writes a run record** for each sort: `ran`, `partial`, `failed` or `off`. A route that did not run fully is stated on the screen and in the report. It does not stop signing, because the report says so.
6. **Each confirmed version freezes its settings**: the period, the pack version, the number of the rule set and the routes that were on. A later change of pack or flag does not change what an earlier version says.
7. **A spot check of 100 entries**, or the whole pile when it is smaller. It opens only when every enabled route has finished or is recorded as not run. The result for every version is kept and reported, so a find is never replaced by a cleaner sample.
8. **The appendix states facts only**: the core dates, what was opened and not opened, which searches ran and which did not, the sample size and result for every version, what a sample does not show, and that a computer ordered the reading.
9. **No recall figure.** No screen, report, log or marketing text gives a percentage of relevant records found, or says it is safe to stop.
10. **Proof is by planted cases.** Synthetic bundles hold planted hard cases, frozen before the routes are built and not written by whoever writes the word lists. A route merges only when it raises every planted entry assigned to it and loses no raise that existed. Results are lists of raises and misses, never a percentage.

## How the AI read sits with the rules

ADR 0039 read rule 1 as letting a model suggest search words and nothing more. This record allows one more thing, within these limits. Rule 1 itself is unchanged.

- **Rule 1.** T-07d returns, for each entry, a graded label from a fixed list, a reason key from the pack's closed list and word ids. It has no free-text field. The reason keys name a subject (such as a kind of symptom or result). They never describe the care given, and there is no key for a view on it. It returns no prose and no opinion.
- **It can only raise.** The two upper labels raise an entry. The lowest label is stored for audit, is never shown, and changes nothing about the entry's place.
- **Rule 2.** The server checks the word ids against the entry's own words. An answer that cites words outside the entry is refused. One retry, then the entry is listed as one this search did not cover.
- **Rule 3.** Before the page is read the expert sees only the route's name and their own words. AI reason keys, highlighted words and mention labels appear after the read is recorded.
- **Rule 5.** It uses the in-region model named in the cell config.
- **Rules 6 and 7.** Identifiers are stripped first, and nothing it reads or answers is logged.
- **Rule 11.** Reason keys, questions, codes and rules are pack data.

## Existing cases

Nothing is deleted and no earlier version is sorted again on its own. A version confirmed before this record has no period: it is read as the days either side of its index date that the pack already gives, or as no period when there is no index date. An open case under the old rules asks the expert to set a period and confirm again. A finished five-entry check does not satisfy the new check, and its result is still reported. Served reports stay locked (rule 8).

## Not decided here

- **Any paid AI run.** The AI read is built with recorded answers and stays off. A priced request comes first.
- **The code list licence.** Until it is confirmed the code route records that it did not run.
- **The Expert Witness Institute's model declarations** (published December 2026). The text has not been obtained. No declaration wording is written until it has been read; the task is in `docs/pending/focus-filter-and-verify-at-cite.md`.

## Residual risks (stated, not solved)

- **Records can still be missed, and we cannot say how many.** The founder chose to go ahead without clinician-labelled bundles and without counsel's review. Planted cases show that known kinds of miss are caught; they say nothing about the unknown kinds.
- **The appendix wording has not been reviewed by counsel.** It is kept to facts the system can show.
- **A clean sample of 100 is not proof.** It can miss a small number of relevant entries, and the report says so.
- **Order steers the reader.** An expert may give less attention to what was not raised. The core and rule 3 reduce this; they do not remove it.
- **A correct quotation does not show a correct label.** Checking word ids stops invention, not misjudgement. This is why a label can only raise.

## Evidence

`reports/Focused records review evidence.md` gives the sources, and marks which were read at source and which were not.

## Consequences

- Foundation: `focus_settings.period_start` and `period_end` (migration 9019), and the shared types and readers in `api/app/core/contracts/focus.py`. Pipeline: tables for raises and route runs, and the core columns on `entry_focus_scores`. The database removes a raise in one case only: a card is split and the words the raise cites leave the entry (rule 2, migration 0157). That is not a search lowering an entry: the evidence is no longer on it. The entry and its pieces are searched again, and an entry in the core stays in it. Sorting a version again otherwise only adds, because today's packs are not the ones it froze; the run record then says that the rules changed. Setup: the period. Reader: the 100-entry check. Report: the core check and the appendix. Each lands in its own pull request, test first.
- `scoring_status` follows the newest run of the sort, so a sort that is running or has failed never reads as ready, even when an earlier run left scores.
- Rollback is the flags.
