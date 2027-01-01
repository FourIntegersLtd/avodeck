# 0050 Progressive case readiness: the case opens while the bundle is still being read

Date: 2026-12-31 · Status: proposed · Decided by: the founder · Builds on: ADR 0034 (blind read), ADR 0038 (page-batch jobs), ADR 0047 (pipeline speed), rules 2, 3, 6 and 9 · Plan: `docs/chatgpt-audit-review.md` Part B, Part 5

## Problem

A case opens to the expert only when every page has been cut, read, extracted, embedded,
checked for copies and sorted into piles. For a 4,000-page bundle that is hours today and,
with every speed fix in `docs/upload-speed-plan.md`, still 15 to 20 minutes. The expert
waits on a screen that says the bundle is being prepared.

Two facts make the wait unnecessary:

- Pages exist long before facts do. Cutting, numbering and rendering 4,000 pages is about
  a minute of work with a warm sandbox pool; extraction is the slow part.
- Blind read (ADR 0034, rule 3) already hides a page's facts from the named expert until
  that expert has read the page. Facts that arrive after the expert opened the case but
  before they reach a page change nothing the expert can see.

ADR 0047 noted that "ready to read in about 2 minutes, facts arriving behind" is reachable
on both providers. This record makes it the product's behaviour.

## Decision

### 1. The case opens at the first cut page

As soon as the virus scan is clean and the first pages are cut, numbered and rendered, the
case is open. The expert can turn pages, search any text layer that exists, and mark pages
as read. The upload screen (S07) hands over to the reader (S09) at that point, not at the
end of the pipeline.

The virus scan stays a hard barrier: no byte of the file is parsed, cut or rendered before
ClamAV returns clean. Early opening buys time after the scan, never before it. Because
nothing opens before the verdict, the scanner's wake (up to two minutes when it has been
sleeping) cannot be hidden behind the open: ClamAV is woken when the upload **starts**, so
the wake overlaps the upload. Keeping it warm is the fallback if the pre-warm often fails.

Page numbers are assigned from the upload manifest (file order, then page order within
each file) before any page is rendered, so numbering is deterministic and independent
of the order in which pages finish. A page is shown at its number the moment it is cut.

### 2. Every page has one visible state

Each page carries one state, shown in the reader and the page strip in plain words:

| State | Meaning | Shown as |
|---|---|---|
| `cut` | numbered and rendered; no words yet | "Waiting to be processed" |
| `words_available` | words exist (text layer or OCR); search works on the page | "Text found; facts still to come" |
| `extracted` | facts exist and passed the server's checks | nothing extra |
| `checked` | sweep done; `unresolved_regions` and any `conflict` known | nothing extra; the regions appear on the page as "Parts of this page to check yourself" |
| `failed` | OCR or extraction failed after retries; the reason (`ocr_failed`, `extraction_failed`) is stored, logged as a count, and shown to support, not to the expert | "Could not be processed automatically. Please check this page yourself" |

These are the system's states; the interface never says "engine". The expert's own
mark-as-read (ADR 0034) is a separate event and is never called "read" in the same
sentence as a system state: the former `read` state was renamed `words_available` so that
"Pages read: 1,240 of 4,000" can only ever mean pages the expert has read. The phrases
above are proposals under the glossary's plain-language rule, to be tested with two or
three GPs before the flag goes on (open question 1).

The case also carries an internal state for progress and operations: `uploading`,
`security_check`, `pages_available`, `reading`, `extracting`, `checking`, `ready`,
`attention_needed`. It drives the progress line and alerts; the expert sees the per-page
states and the counts, not this list.

A page in `cut` or `words_available` is never hidden. The expert may read it and mark it
as read; when facts arrive they appear in the normal blind-read way for the pages the
expert has not yet opened, and for a page the expert has already read they appear with a
note "New information found since you read this page. Please check it before using it".
The expert's **acknowledgement** of that note is recorded as an event bound to the page,
the extraction revision and result-set hash that produced the new facts, the fact IDs,
the reviewer and the time. A later change to the page's facts (a re-run, a merge, a
conflict resolution that adds a fact) invalidates the acknowledgement and the note
returns. A fact that arrived after the page was read cannot be verified, and so cannot be
cited (rule 2), until a current acknowledgement exists. The note and the acknowledgement
are the new reader behaviour this record introduces.

The same page can carry a `conflict` (two provenances for one field, ADR 0049 rule 4) or
a `possible_duplicate` pair. Both are shown with every provenance, neither is citable
until the expert resolves it, and the resolution is an event with the expert, the time
and the choice.

### 3. Case-level progress is a count, not a gate

The case shows "Pages you've read: 1,240 of 4,000", "Pages processed: 3,900 of 4,000"
and "Facts found on 980 pages" as counts.
There is no "preparing" state after the first page. The piles (S08) fill as pages are
sorted; a page not yet sorted sits in an "Unsorted" pile that empties as the pipeline runs.

### 4. What still gates

- **Blind read is unchanged.** `GET /cases/{id}/pages/{n}/facts` returns 423 until that
  person's read is recorded, for every role in `blind_read_duties`.
- **Processing complete** is the engine's condition: every page is `checked` or `failed`
  **and** the copies, gaps and missing-document checks have finished. It is the internal
  case state `ready` and nothing more: it does not mean the report may be signed.
- **Report signable** is a stricter condition, owned by the final check (S17): processing
  is complete; no page is `failed` (a failed page is re-run, or the expert checks the
  page image themselves and the check is recorded, which the report discloses under
  decision 0039); every `conflict` and `possible_duplicate` on a cited page is resolved;
  every late-facts note on a page the expert read carries a current acknowledgement; and
  every `unresolved_regions` entry on a cited page has a **disposition**. A report may
  cite only verified facts on pages the named expert has read (rule 2); nothing changes
  there. Until these hold, the final check lists what is still running or still open,
  instead of a disabled button.
- **A page checked by the expert's own eyes** ("Page image checked by you") is an event:
  case and page, the hash of the source page image, the reviewer, the time, the scope
  (whole page or a named region), the outcome (legible, partly legible, illegible, no
  relevant information), any limitation in the expert's words, and the fact or region IDs
  it refers to. Where the page is relied on in the report, the named expert must make the
  event; a delegate's check is recorded but does not satisfy signability. Such a page
  yields **no citable fact**: rule 2 requires verified OCR word IDs, and a page without
  them is read and disclosed, not cited. If the expert needs a fact from it, OCR and
  extraction are retried on the page or region first; if that still fails, the report
  states the limitation.
- **Region dispositions.** Each `unresolved_regions` entry on a cited page ends in one of:
  fact extracted (a later lane or the sweep resolved it), no fact, illegible, duplicate
  or struck, or unresolved and disclosed. The expert's look at a region is recorded with
  its disposition; a disclosure the expert did not act on is weaker in cross-examination
  than a recorded look (open question 4, resolved here).
- **The page manifest.** The signable check is computed from a case-wide manifest, one
  row per page: system outcome and state, read status per role in `blind_read_duties`,
  fact counts, late facts and their acknowledgement, open conflicts and duplicates,
  region dispositions, any expert's-own-eyes event, and whether the page is relied on,
  excluded, or carried as a limitation. The decision 0039 statement of what was and was
  not reviewed is generated from this manifest, not written separately. The check runs
  atomically against an immutable **processing revision** of the manifest; signing
  records the revision, and a signature against a revision that is no longer current is
  refused (409), so a page that changed between the check and the signature cannot slip
  through.
- **Copies and missing documents.** The copy decision for a page is made before any model
  sees it, so a confirmed copy costs no model call; it is marked as such in place and is
  never removed from the expert's numbering. The missing-document and gap checks run
  behind.

### 5. Ordering of work behind the expert

Within one bundle the pipeline extracts in page order, so the expert reading from the
front stays ahead of nothing for long. A later record may add "extract the pages the
expert is looking at first"; it is not part of this decision.

## Consequences

**For the expert.** The wait after upload falls to about a minute (modelled, with the
scanner warm; measured in plan step 6, warm and cold reported separately). The screen is
never blank. New phrases enter the glossary, as proposals until tested with two or three
GPs: "Waiting to be processed", "Text found; facts still to come", "Could not be
processed automatically. Please check this page yourself", "New information found since
you read this page. Please check it before using it", "Parts of this page to check
yourself" and "Page image checked by you". Copy in `docs/spec/glossary.md`.

**For the engine.** `ready` as a job outcome is replaced by per-page state transitions
recorded in `app.pages` (new column `state`, allowed transitions added to
`docs/spec/state-machines.md`). The split step emits pages as they are cut; OCR and
extraction consume page events; embeddings, copies and missing documents are background
steps. The split barrier `_plan_sort` goes.

**For slice ownership.** Pipeline (A) owns the page states and events; reader (B) owns the
display of state, the late-facts note and its revision-bound acknowledgement, conflict
and duplicate resolution, region dispositions and the expert's-own-eyes event; report (F)
owns the page manifest, the processing revision, the atomic signable check and the
generated decision-0039 statement. The manifest is read through pipeline (A) and reader
(B) endpoints, never their tables. Each is
a slice-local change behind a flag (`PIPELINE_PROGRESSIVE_READY`, default off) until the
reader copy is in place.

**For rule 3.** Unchanged and relied on: it is what makes early opening safe.

**For rule 6.** Page states are logged as counts only.

**For the eval.** `evals/` gains a latency measure: time to first `cut` page and time to
last `checked` page on the 1,000-page synthetic bundle, gated in plan B9.

## What was considered and rejected

- **Open the case only when the first N pages are extracted**, so the expert never sees a
  page without facts. Rejected: blind read already hides facts until the page is read, so
  the expert sees no difference, and it adds a wait for nothing.
- **Hide pages that are not yet read.** Rejected: "nothing is hidden" is the product's
  promise, and a hidden page cannot be numbered consistently.
- **Allow signing with pages still unread by the engine, with a disclaimer.** Rejected:
  decision 0039 says the report states what was and was not reviewed; an engine-unread page
  is not a reviewed page.

## Open questions

1. The wording of the new phrases in §2 and the Consequences (not "could not read", which
   overstates what the system knows; not "text extraction" or "items", which are jargon).
   To be tested with two or three GPs before the flag goes on.
2. Whether a page the expert has read before its facts arrived should be re-counted as
   unread for the report's coverage statement. Proposed: no, the read stands; the
   recorded acknowledgement of the "facts added" note is what makes those facts
   verifiable, and the report can show the acknowledgement time where it matters.
3. Resolved above: a `failed` page blocks signing until re-run or checked by the expert's
   own eyes, that check is an event, and such a page is disclosed and never cited.
4. Resolved above (§4, region dispositions): every unresolved region on a cited page needs
   a recorded disposition, not only a mention in the report.
5. The shape of the processing revision: a hash over the manifest rows, or a monotonically
   increasing revision number per case bumped by every page-state, fact or event change.
   Proposed: both, the number for the 409 check and the hash for the audit trail.
