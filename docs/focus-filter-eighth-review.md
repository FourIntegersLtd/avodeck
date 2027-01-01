# Focused review: eighth-round corrections and the PR 1 plan

Second reviewer's reply to "Review of Claude's seventh-round response". Nothing in the repository was changed. No model was called. No tests were run. Every repository fact below was checked against the working tree on `main` at `d1ddfad3`.

The six corrections are accepted in full. Sections A to E give the corrected material the first reviewer asked for. Section F is the PR 1 plan, to be reviewed before anything is built.

---

## A. Corrected obligation and page-version schema

### A.1 What changed since round seven

| Round-seven text | Correction | Why |
|---|---|---|
| A read by the named expert *or* a `blind_read_duties` role satisfies an obligation | Only the named expert's read satisfies | `blind_read_duties` (packs.py:647) governs who is kept blind under rule 3. It says nothing about whose reading discharges the duty to review. The report is the named expert's. |
| Satisfaction by `page_reads.at` falling inside the version's `[from_at, superseded_at)` | Reads carry `page_content_version_id`; satisfaction is a join, not an interval test | Clock skew, long-open tabs and re-OCR during a read make the interval wrong in both directions. Legacy rows only keep the interval rule (B.4). |
| Obligations inserted by a step after `store_batch` | Inserted in the same transaction as the validated `clear` result | A crash between the two left an AI `clear` with no obligation. |
| Confirmed duplicate transfers its obligations to the kept page | Transfer only when the two pages' `words_hash` are equal | `phash` and `minhash` (migration 0100:31–32) are similarity signals. Equivalence needs the same words. |
| Split pages unaddressed | Parent obligations copy to every half at split time | `split_of_page_id` (0119) already records lineage. |

### A.2 `app.page_content_versions` (pipeline slice A)

One row per distinct content state of a page. A new row is inserted when OCR writes or rewrites the page's words, when the page is straightened or re-rendered, and when a page is split (the halves get their own first versions; the parent's current version is superseded).

```
id                     uuid primary key
case_id                uuid not null references app.cases(id) on delete cascade
page_id                uuid not null references app.pages(id) on delete cascade
words_hash             bytea not null        -- sha256 over ordered (n, text) of app.ocr_words; zero-length input hashes too
image_sha256           bytea                 -- null until a picture exists
straightened           boolean not null default false
split_of_page_id       uuid references app.pages(id)
from_at                timestamptz not null default now()
superseded_at          timestamptz           -- null = current
created_by_job         text not null         -- 'ocr', 'straighten', 'split', 'backfill'
unique (page_id, words_hash, image_sha256, straightened)  -- same content never gets two versions
create unique index page_content_versions_current on app.page_content_versions (page_id) where superseded_at is null
```

No `pages.current_version_id` column: the partial unique index is the pointer and avoids a circular foreign key. Workers (`app_worker`) insert; `app_api` reads only. Never updated except to set `superseded_at`.

`words_hash` is computed by the worker from `app.ocr_words` rows for the page, ordered by `n`, over `(n, text)` after the same normalisation the provenance check uses (case, spacing, number format). The hash is not patient text and may appear in logs; the words never do.

### A.3 `app.page_review_obligations` (pipeline slice A, append-only)

```
id                        uuid primary key
case_id                   uuid not null references app.cases(id) on delete cascade
page_id                   uuid not null references app.pages(id) on delete cascade
page_content_version_id   uuid not null references app.page_content_versions(id)
origin                    text not null check (origin in ('core','processing_exception','ai_positive'))
label_key                 text not null check (label_key ~ '^[a-z][a-z0-9_.]{0,79}$')   -- i18n key; never free text
source_run_id             uuid                                   -- focus_ai_reads run for ai_positive
entry_id                  uuid references app.record_entries(id) on delete set null
issue_id                  uuid                                   -- case issue for ai_positive; null otherwise
carried_from              uuid references app.page_review_obligations(id)
created_at                timestamptz not null default now()
```

Idempotency is enforced by the database, not by the caller:

```
create unique index page_review_obligations_once on app.page_review_obligations (
  page_content_version_id,
  origin,
  coalesce(issue_id, '00000000-0000-0000-0000-000000000000'),
  coalesce(entry_id, '00000000-0000-0000-0000-000000000000')
);
```

Inserts use `on conflict do nothing`. A rerun of the AI read, a retried batch or a repeated core classification cannot create a second obligation for the same version, origin, issue and entry. No update or delete grant on this table for `app_api` or `app_worker`; a trigger raises on update or delete, as the existing append-only tables do.

### A.4 `app.page_review_dispositions` (pipeline slice A, append-only)

An obligation is discharged by exactly one of: a qualifying read (B), or a disposition row.

```
id               uuid primary key
case_id          uuid not null
obligation_id    uuid not null references app.page_review_obligations(id)
kind             text not null check (kind in ('carried_to_new_version','carried_to_split','transferred_to_duplicate','page_removed'))
target_obligation_id uuid references app.page_review_obligations(id)   -- the row it was carried or transferred to
by_person_id     uuid references app.people(id)                          -- null when a worker did it
at               timestamptz not null default now()
unique (obligation_id)
```

Rules:

- `carried_to_new_version`: when a version is superseded, every open obligation on it is copied to the new version (with `carried_from`) and the old one gets this disposition, in the worker's transaction that inserts the version. Obligations already satisfied by a read of the old version are not carried: the expert read those words. If the new version's `words_hash` differs, the AI read runs again for the page and may add new `ai_positive` obligations; it never removes carried ones.
- `carried_to_split`: the parent's open obligations are copied to every half. Each half has to be read. The parent's version is superseded with no successor on the parent.
- `transferred_to_duplicate`: only when `duplicate_status = 'confirmed'` **and** the set-aside page's current `words_hash` equals the kept page's current `words_hash`. The obligation is copied to the kept page's current version. When the hashes differ the obligation stays where it is and surfaces in the report check as a set-aside page that still has to be read; the expert's remedy is to read it or to mark the page `kept` (undo the set-aside), both existing actions.
- `page_removed`: requires `aal2` (rule 10) and is recorded with the person. The report states the removal (decision 0039 wording).

### A.5 What slice B and slice F may do with these tables

Reader (B) reads obligations to decide the band "to read" versus "other pages" (neutral wording, round seven C). Report (F) reads the count of open obligations through a contract in `api/app/core/contracts/review_obligations.py` (foundation-owned; `foundation-owner` adds it). Neither slice writes these tables.

Open obligation, as one query, for reuse in B and F:

```sql
select o.*
from app.page_review_obligations o
left join app.page_review_dispositions d on d.obligation_id = o.id
where o.case_id = $1
  and d.id is null
  and not exists (
    select 1 from app.page_reads r
    where r.page_id = o.page_id
      and r.person_id = $2                      -- the case's named expert
      and r.counts_for_citing
      and (
        r.page_content_version_id = o.page_content_version_id
        or (r.page_content_version_id is null    -- legacy rows only, see B.4
            and r.at >= v.from_at and (v.superseded_at is null or r.at < v.superseded_at))
      )
  )
from ... join app.page_content_versions v on v.id = o.page_content_version_id
```

---

## B. Corrected page-read validation

### B.1 Serving carries the version

`GET /cases/{id}/pages/{n}/image` (reader router.py:212) already writes a served note (`repo.record_served`, router.py:251). It gains two response headers: `ETag: "<page_content_version_id>"` and `X-Avodeck-Page-Version: <page_content_version_id>`. The served note records the version id too (column added, B.3). The page metadata response the reader already uses gets the same id as a field so the frontend never has to parse a header.

### B.2 Marking read echoes the version

`POST /cases/{id}/pages/{n}/read` (router.py:258) body `ReadIn` gains `page_content_version_id: uuid`, required. Server checks, in order:

1. `require_case_access("page.read")` as now.
2. The page exists and is not pictureless-unreadable (409 as now, router.py:267).
3. The version id belongs to this page. Otherwise 422 with a patient-free message.
4. If the version is current: insert `page_reads` with the id. Response `ReadOut` gains `page_changed: false`.
5. If the version is superseded: still insert `page_reads` with the superseded id (the expert did read those words; the record is true), return `page_changed: true`, and the frontend reloads the page. This read discharges obligations on the superseded version only, which by A.4 have already been carried forward, so nothing current is satisfied. The expert reads the new version.

Rule 3's 423 on `GET .../facts` keeps its current test (`require_page_read`, router.py:285): any read by that person of any version of the page lifts the blind. The two concepts are now separate: the blind lifts on a read; the obligation is discharged by the named expert's read of the obligated version.

### B.3 `app.page_reads` change (reader slice B, migration 02xx)

```
alter table app.page_reads add column page_content_version_id uuid references app.page_content_versions(id);
create index on app.page_reads (page_content_version_id, person_id) where counts_for_citing;
```

Nullable, for the existing rows only (B.4). The API layer requires it on every new insert; a database check cannot distinguish new rows from legacy ones without a deploy timestamp, so the requirement is in `repo.record_read` plus a repository test, and the hash chain (`prev_hash`, `hash`, 0202) now includes the version id in the hashed material for new rows.

The served-note table gets the same nullable column.

### B.4 Legacy rows

Existing `page_reads` rows have no version. The backfill migration (A.2, `created_by_job = 'backfill'`) creates one version per existing page from its current words and picture, with `from_at` set to the page's OCR completion time where recorded, else the page's `created_at`. A legacy read satisfies an obligation only under the interval rule, against backfilled versions only. No new row ever uses the interval rule. This is the only place the round-seven interval logic survives, and a test pins it to `page_content_version_id is null`.

### B.5 Who satisfies

The join in A.5 uses the case's named expert's `person_id`, taken from the case row, not from the caller. A support user under a grant, a custodian or a `blind_read_duties` role reading the page records a `page_reads` row as today (they may need the blind lifted for themselves) but discharges nothing.

---

## C. Corrected dense output schema

### C.1 Fixed shape, no `oneOf`

Every entry result has the same shape. Every issue result has the same shape. Conditional rules live in the server validator, not in the JSON schema.

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["results"],
  "properties": {
    "results": {
      "type": "array",
      "maxItems": 60,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["entry", "issue_results"],
        "properties": {
          "entry": { "type": "string", "pattern": "^e[1-9][0-9]?$" },
          "issue_results": {
            "type": "array",
            "maxItems": 10,
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["issue", "grade", "reason", "spans"],
              "properties": {
                "issue":  { "type": "string", "pattern": "^i[1-9][0-9]?$" },
                "grade":  { "type": "string", "enum": ["none", "may", "clear", "cannot_assess"] },
                "reason": { "type": ["string", "null"], "pattern": "^[a-z][a-z0-9_]{0,39}$" },
                "spans": {
                  "type": "array",
                  "maxItems": 2,
                  "items": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["from", "to"],
                    "properties": {
                      "from": { "type": "string", "pattern": "^p[0-9]{1,4}w[0-9]{1,4}$" },
                      "to":   { "type": "string", "pattern": "^p[0-9]{1,4}w[0-9]{1,4}$" }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
```

`maxItems` for `results` and `issue_results` are set per request to the actual K and N; the figures above are the ceilings. The word-id pattern matches the recorded OCR format (`p1w1`) and caps a bundle at 9,999 pages and a page at 9,999 words, both above any launch bundle; the server rejects, not truncates, a page outside the pattern before the request is built.

### C.2 Server validation (in `focus_read.py`, replacing the checks at lines 173–215)

Reject the whole batch response, and retry once as now, when any of these fails:

1. Every requested entry label appears exactly once in `results`; no unknown labels.
2. Every `issue_results` list contains every requested issue label exactly once.
3. `grade = none` or `cannot_assess` → `reason` null and `spans` empty.
4. `grade = may` or `clear` → `reason` in `pack.focus_raise_reasons()` (packs.py:742), `spans` length 1 or 2.
5. Each span's `from` and `to` are on the entry's own page, `from.n <= to.n`, both within `[first_n, last_n]` of the entry (the words `focus_text.words_of` gave the model, focus_text.py:34). Spans are expanded server-side to the word-id list that is stored; that list, not the spans, is what rule 2 cites.
6. Total expanded words across both spans ≤ 40, else the span set is rejected.

A batch that fails twice is stored as `not_read` for every entry in it, as today, and the page carries `processing_exception` obligations (round six C) so nothing is hidden.

### C.3 Token bound, recomputed

Measured on the schema above with 4-digit ids and 40-character reason keys (the bound), counting with the same tokenizer assumption as round seven (one token per 3.5 characters of JSON, rounded up).

| Row | Bound tokens |
|---|---|
| Issue result, `none` or `cannot_assess` | 20 |
| Issue result, positive, 1 span | 52 |
| Issue result, positive, 2 spans | 80 |
| Entry wrapper | 12 |

`o_max(N) = 12 + 80N`. Worst case is every entry positive on every issue with two spans, which never happens, but the cap must hold under it.

| Issues N | `o_max` | K at 8,192 | K at 16,384 | Requests for ≈4,530 eligible entries | Est. minutes at R=19, C=8, L=20s |
|---|---|---|---|---|---|
| 1 | 92 | 60 (cap) | 60 | 76 | 5.0 |
| 3 | 252 | 32 | 60 | 76 | 5.0 |
| 5 | 412 | 19 | 39 | 117 | 7.1 |
| 10 | 812 | 10 | 20 | 227 | 13.0 |

Request counts and minutes use the 16,384 column. Both caps are benchmark settings for PR 7, not production values. The production cap is chosen after the benchmark measures actual output length; the input bound (12,000 tokens per request, entries over 40,000 sent alone or `not_eligible(too_long)`) is unchanged from round seven D.

---

## D. Required migration and regression-test changes for PR 1

### D.1 Migrations

| Number | Slice | Content |
|---|---|---|
| 0168 | A pipeline | `app.page_content_versions` (A.2), grants, RLS select policy via `app.can_access_case(case_id, 'case.view')`, backfill one version per existing page (B.4). Must run before 0244. |
| 0169 | A pipeline | `app.page_review_obligations` and `app.page_review_dispositions` (A.3, A.4), idempotency index, append-only triggers, grants: worker insert; api select; api insert on dispositions for `page_removed` only, guarded by a policy on `app.can_access_case(case_id, 'page.remove')`. |
| 0170 | A pipeline | `not_eligible` reasons (`no_words`, `too_long`) on `app.focus_ai_reads.status` check (0156 allows `read`, `not_read` only) and a `processing_exception` obligation insert from `store_batch`. |
| 0244 | B reader | `page_reads.page_content_version_id` and the served-note column (B.3), index. |
| none | F report | Reads through the contract. No table. |
| 9000 range | Foundation | Only if 9000's SELECT policy rewrite must cover the three new tables; `foundation-owner` confirms. |

Next free numbers checked: pipeline 0167, reader 0243 are the latest present.

### D.2 Regression tests, red before any code

Database (`api/tests/repository/`, run on the ephemeral Supabase only, never ports 55322 or 56322):

- (a) Inserting the same `(version, origin, issue, entry)` obligation twice leaves one row.
- (b) Update or delete on obligations or dispositions raises.
- (c) Two current versions for one page is impossible (partial unique index).
- (d) Backfill creates exactly one version per existing page and every existing `page_reads` row has null version.
- (e) `app_api` cannot insert obligations; `app_worker` cannot insert `page_removed` dispositions.

Pipeline unit and job tests (`api/tests/unit/`, recorded answers only):

- (f) A wordless entry is stored `not_eligible(no_words)` and its page gets a `processing_exception` obligation in the same transaction; today it is dropped at `focus_read_job.py:227–236` and never recorded.
- (g) A validated `clear` inserts an `ai_positive` obligation in `store_batch`'s transaction; a simulated failure after the result insert rolls both back.
- (h) Rerunning the read on an unchanged version adds no obligation; on a new version it carries the open ones and may add new ones.
- (i) Split: parent's open obligations appear on every half; parent's version superseded.
- (j) Duplicate: transfer happens only with equal `words_hash`; with unequal hashes the obligation stays and the open-obligation query returns it.
- (k) Schema validator: each rule in C.2 has a failing recorded answer; a `none` with a reason, a `clear` with three spans, a span off the entry's range, a reason key not in the pack, an unknown entry label, a missing issue label.

Reader http tests (`api/tests/http/`):

- (l) `POST .../read` without `page_content_version_id` → 422; with another page's version → 422; with a superseded version → 200, `page_changed: true`, row stored with that id, current obligation still open.
- (m) Named expert's read of the current version closes the obligation; a `blind_read_duties` role's read, a support grant's read and a custodian's read do not, though each still lifts the 423 for that reader.
- (n) `GET .../image` returns `ETag` equal to the current version and the served note stores it.

Guards (`api/tests/guards/`):

- (o) No log line from the new code contains page text, word text or a name: the existing log-scrubbing guard extended to the new modules.
- (p) Forbidden-word guard (rule 11) covers `label_key` values used in code: they are i18n keys, never specialty words.

Report (`api/tests/http/` for slice F):

- (q) Report build with any open obligation for the case is blocked with the existing "pages you've not read" wording key; zero open → allowed. Uses a fixture pack.

Web (`web/src/capabilities/reader/`):

- (r) The reader sends the served version id on mark-read and, on `page_changed: true`, reloads and shows the neutral "this page was updated, please read it again" key, no issue or origin shown.

Every test runs under the fixture packs (`packs/_fixtures/`).

---

## E. Confirmation of the revised performance commitment

Confirmed as the first reviewer recorded it. The commitment is the four-part target from round seven E, not "the whole screen in five minutes":

1. `sorted_at`: every page numbered, read by OCR and placed in a band, with the core band complete.
2. `first_ai_answer_at`: the first AI-graded batch stored.
3. `screened_at`: every eligible entry graded or marked `not_eligible` with its page obligated.
4. `core_graded_at`: every core-band page's obligations in place.

The expert may start reading at mark 1. Marks 2 to 4 are progress, not gates. The estimates in C.3 are estimates from a batch model with assumed rate, concurrency and latency. They are not a promise until PR 7's benchmark measures them on recorded answers and a founder-approved live run. No figure from a planted bundle is reported as a recall percentage.

---

## F. PR 1 implementation plan (for review, not for building yet)

### F.1 Scope

PR 1 is the obligation ledger and version-bound reads. It makes nothing visible to the expert beyond one reload message, and it changes no model prompt or schema. The dense schema (C) is PR 2. Bands and the neutral pre-read interface are PR 5.

In: migrations 0168–0170 and 0244; version insert in the OCR, straighten and split workers; obligation inserts for `core`, `processing_exception` and (from the existing `clear` grade) `ai_positive`; the disposition rules in A.4; `ETag` on the image route; version id on mark-read; the open-obligation contract; the report check behind the existing decision 0039 flag.

Out: any change to `focus_read.py` prompts or output schema; any change to `focus_read_job` batch sizing; bands; interface wording beyond the one reload key; any retrieval technology; any pack schema change beyond nothing (no pack change is needed in PR 1).

### F.2 Feature flag

`FOCUS_OBLIGATIONS` (cell config, default off). Off: tables are written, reads carry versions, nothing is read back by the report. On: report check in F.6 blocks on open obligations. The flag is removed in PR 6 when the old coverage path is deleted.

### F.3 Owners and paths

| Step | Owner agent | Paths |
|---|---|---|
| Contract `review_obligations.py` (dataclass `OpenObligation`, query helper) | `foundation-owner` | `api/app/core/contracts/` |
| Migrations 0168, 0169, 0170; worker version and obligation writes; dispositions | `pipeline-owner` | `supabase/migrations/016x`, `api/app/features/pipeline/` |
| Migration 0244; image `ETag`; `ReadIn`/`ReadOut`; `record_read` requirement; hash chain | `reader-owner` | `supabase/migrations/0244`, `api/app/features/reader/` |
| Report check behind flag | `report-owner` | `api/app/features/report/` |
| Reader sends version id, handles `page_changed` | `reader-owner` | `web/src/capabilities/reader/` |
| `make api-client`, spec documents (section 4, data dictionary, behaviour index, state machines, permissions for `page.remove`) | each owner for their part; `check_spec` at the end | `docs/spec/`, `docs/architecture.md` |

Owner agents run on Sonnet per their frontmatter; `reviewer` and `quality-reviewer` check the finished diff. No `model` override is passed.

### F.4 Order of work, test-first

Each numbered step is one `test(<slice>): …` commit followed by one `feat(<slice>): …` commit, on branch `slice/a-obligations` for pipeline work and `slice/b-version-reads` for reader work, merged in this order because 0244 references 0168:

1. Foundation: contract module with a failing import test, then the module. Smallest step; unblocks both slices.
2. Pipeline: tests (a)–(e), then 0168 and 0169.
3. Pipeline: tests (f)–(h), then version inserts in the OCR worker and obligation inserts in `store_batch` and core classification, and 0170.
4. Pipeline: tests (i)–(j), then split and duplicate dispositions.
5. Reader: tests (l)–(n), then 0244, `ETag`, body field, `record_read`.
6. Report: test (q), then the flagged check.
7. Web: test (r), then the reader change; `make api-client` first.
8. Guards (o)–(p) added in the PR that introduces the code they cover.
9. `verify-slice` for A, B and F; `make check-spec`; `reviewer` and `quality-reviewer` on the full range; PR description with the ticked reviewer checklist.

### F.5 Rollout

Migrations apply with the backfill in one transaction per table; 0168's backfill over existing cases is the only data-heavy step and is a single insert-select. The workers deploy after the migrations. Existing in-flight cases get one backfilled version per page and no obligations until their next pipeline run, so the flag stays off for them until the founder turns it on per cell.

### F.6 Report check

With the flag on, report build and final check call the contract and, if any open obligation exists for the case, return the existing "pages you've not read" response with the count. With the flag off, the existing coverage check runs unchanged. Both paths are tested.

### F.7 Risks the review should weigh

- The backfill's `from_at` source: OCR completion time is recorded per job, not per page; if it cannot be derived per page, fall back to `pages.created_at`, which can wrongly satisfy a legacy read made before OCR finished. Bounded to legacy rows and to cases with no new pipeline run.
- `words_hash` normalisation must match the provenance normaliser exactly or identical pages get different hashes and duplicate transfer never fires. One shared function in `app/core/` is the only way to guarantee that; `foundation-owner` approves its location.
- `ReadIn` gaining a required field breaks any reader client built before `make api-client` is rerun. The web client is regenerated in the same PR; there is no other client.
- The served-note write is best-effort today (router.py:249–253 swallows errors). The `ETag` must come from the page row, not from the note, so a failed note never serves a stale version.

### F.8 What is not decided by this plan

Four founder decisions from round seven F stand: the production token cap after benchmark, the `clear_share_warning` threshold, whether `may` is ever shown pre-read (round seven C says no, pending confirmation), and the wording of the four progress marks. None blocks PR 1.
