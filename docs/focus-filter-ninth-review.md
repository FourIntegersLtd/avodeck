# Focused review: ninth round, corrected PR 1 plan

Second reviewer's reply to "Review of Claude's eighth-round response". Nothing in the repository was changed. No model was called. No tests were run. Repository facts were checked on `main` at `d1ddfad3`.

All eight corrections are accepted. The arithmetic error in round eight was mine: round seven applied a 15% output margin and round eight dropped it. Two facts found this round change the design more than the corrections do: `app.pages` already has `content_sha256` (migration 0146, PV-07), and re-extraction physically deletes a page's entries (`pipeline/repo.py:846`). Both are used below.

Sections follow the requested return list.

---

## 1. Corrected relational schema and migration sequence

### 1.1 Two identities per page

The expert reads a picture. The AI reads words. These change independently, so they are versioned separately.

- **Source version**: the picture served to the expert. Fingerprint is the SHA-256 of the rendered picture file at `image_path`, plus `rotation` and `straightened`. A new source version is created at ingest, at straightening (the rendered file changes), at split (each half is a new page with its own first version), and when `content_sha256` of the page file no longer matches (PV-07 `altered`).
- **Text version**: the OCR words and everything derived from them. Fingerprint is over the stored words (1.5). A new text version is created every time `app.ocr_words` for the page is written, and it records the source version it was read from.

**Which changes require a new expert read:** only a new source version. An OCR correction on an unchanged picture does not. The expert saw the words on that picture; the AI's later reading of them does not undo that. Straightening counts as a new picture because the served file changes; it happens in the pipeline before reading, so in practice it costs nothing.

Review obligations bind to a **source version**. AI results bind to a **text version**. The facts endpoint (section 3) requires a read of the source version the current text version was read from.

### 1.2 `app.page_source_versions` (pipeline, 0168)

```
id                 uuid primary key
case_id            uuid not null
page_id            uuid not null
picture_sha256     bytea                    -- null for a page with no picture yet (then no read is possible)
rotation           smallint not null default 0
straightened       boolean not null default false
source_event       text not null            -- 'ingest:<job_id>', 'straighten:<job_id>', 'split:<job_id>', 'altered:<job_id>', 'backfill:0168'
legacy             boolean not null default false
from_at            timestamptz not null default now()
superseded_at      timestamptz
unique (id, page_id, case_id)                              -- target for composite foreign keys
unique (page_id, source_event)                             -- a repeated job cannot insert twice
foreign key (page_id, case_id) references app.pages (id, case_id)
create unique index page_source_versions_current on app.page_source_versions (page_id) where superseded_at is null
```

No uniqueness on the fingerprint. A → B → A gives three rows; the third has its own id and `from_at`. `unique (page_id, source_event)` gives idempotency instead.

`app.pages` gains `unique (id, case_id)` in the same migration so composite keys can reference it (precedent: `0136_pipeline_page_batches.sql:53`).

### 1.3 `app.page_text_versions` (pipeline, 0168)

```
id                 uuid primary key
case_id            uuid not null
page_id            uuid not null
source_version_id  uuid not null
words_fingerprint  bytea not null           -- 1.5; zero words hash too
word_count         integer not null check (word_count >= 0)
source_event       text not null            -- 'ocr:<job_id>', 'backfill:0168'
from_at            timestamptz not null default now()
superseded_at      timestamptz
unique (id, page_id, case_id)
unique (page_id, source_event)
foreign key (page_id, case_id) references app.pages (id, case_id)
foreign key (source_version_id, page_id, case_id) references app.page_source_versions (id, page_id, case_id)
create unique index page_text_versions_current on app.page_text_versions (page_id) where superseded_at is null
```

A text version cannot belong to another page's source version or another case.

### 1.4 Foreign-key actions and purge

All foreign keys on the new tables are `on delete restrict`, never cascade or set null. Case deletion runs through `app.case_purge_order()` (9xxx migrations); a 9023 migration adds the five new tables to that order, obligations' transfers before obligations, obligations before versions, versions before pages. Pages are never physically deleted today (no `delete from app.pages` in code or migrations), and purge already nulls their columns (0109, 0115), so restrict costs nothing there.

Entries **are** deleted on re-extraction (`repo.py:846`). An obligation therefore carries no foreign key to `record_entries`. It stores `entry_id` as a plain uuid and a snapshot of what the entry was (`entry_kind`, `entry_first_n`, `entry_last_n`, `text_version_id`). The historical obligation stays exact after the entry is gone.

### 1.5 Fingerprints and their protection

`words_fingerprint` is an HMAC-SHA256 under a key derived from the case data key (`app/core/crypto.py`, `DataKey`) over a deterministic serialization of every `app.ocr_words` row for the page ordered by `n`: `word_id`, `n`, `polygon` (eight floats as stored), `text` (the stored bytes, no normalisation), `handwritten`, `struck`. No lossy normaliser. The provenance normaliser stays where it is, for matching facts to words.

Because it is keyed per case, the fingerprint is pseudonymous case data: equal fingerprints mean equal content within one case and nothing across cases, which is all duplicate detection needs. It is classed with patient data for logging: never logged, never in Sentry, never in test output. Rule 6's log guard is extended to the column names. A destroyed case key (`CaseKeyDestroyed`) makes fingerprints unverifiable, which is correct for a purged case.

`picture_sha256` is a plain SHA-256 of the rendered file, the same class as the existing `content_sha256`; it is kept out of logs on the same rule.

### 1.6 Migration sequence

| Number | Slice | Content |
|---|---|---|
| 0168 | A | `pages unique (id, case_id)`; `page_source_versions`; `page_text_versions`; grants (worker insert and `superseded_at` update; api select); RLS select via `app.can_access_case(case_id, 'case.view')`; backfill (section 4). |
| 0169 | A | `page_review_obligations`, `page_review_obligation_transfers`, `page_review_dispositions` (section 2); append-only triggers; grants. |
| 0170 | A | `case_review_ledgers` (section 4.3). `focus_ai_reads.status` gains `not_eligible`, `stale` and `not_eligible_reason` check in (`no_words`, `too_long`); `text_version_id` column on `focus_ai_reads` and on `focus_ai_read_claims` (0164) for section 5. |
| 0244 | B | `page_reads.source_version_id` (nullable for legacy rows, composite FK to the page); `page_pictures_served` rebuilt as a receipt (section 3). |
| 9023 | Foundation | Purge order for the five new tables. |

Composite keys throughout: an obligation's `(page_id, case_id)` references `pages`; its `(source_version_id, page_id, case_id)` references `page_source_versions`; a read's `(source_version_id, page_id, case_id)` likewise; a transfer's `(from_obligation_id, case_id)` and `(to_obligation_id, case_id)` both reference `page_review_obligations (id, case_id)`, so a transfer across cases fails in the database.

---

## 2. Corrected obligation-transfer model

### 2.1 `app.page_review_obligations` (append-only)

```
id                 uuid primary key
case_id            uuid not null
page_id            uuid not null
source_version_id  uuid not null
origin             text not null check (origin in ('core','processing_exception','ai_positive'))
label_key          text not null check (label_key ~ '^[a-z][a-z0-9_.]{0,79}$')
issue_id           uuid                                  -- ai_positive only; PR 2 fills it
run_id             uuid                                  -- immutable run identity; PR 2
entry_id           uuid                                  -- no FK (1.4)
entry_kind         text
entry_first_n      integer
entry_last_n       integer
text_version_id    uuid                                  -- the words the origin was judged on, where any
created_at         timestamptz not null default now()
unique (id, case_id)
foreign key (page_id, case_id) references app.pages (id, case_id)
foreign key (source_version_id, page_id, case_id) references app.page_source_versions (id, page_id, case_id)
foreign key (text_version_id, page_id, case_id) references app.page_text_versions (id, page_id, case_id)
create unique index page_review_obligations_once on app.page_review_obligations
  (source_version_id, origin, coalesce(issue_id, uuid_nil()), coalesce(entry_id, uuid_nil()), coalesce(text_version_id, uuid_nil()));
```

Insert with `on conflict do nothing`. Update and delete raise from a trigger. `uuid_nil()` is spelt out as the literal zero uuid if the function is unavailable on the Supabase Postgres version.

### 2.2 `app.page_review_obligation_transfers` (append-only, one row per source→target)

```
id                    uuid primary key
case_id               uuid not null
from_obligation_id    uuid not null
to_obligation_id      uuid not null
kind                  text not null check (kind in ('carried_to_new_version','carried_to_split','transferred_to_duplicate'))
at                    timestamptz not null default now()
unique (to_obligation_id)                                  -- a new obligation has at most one parent
foreign key (from_obligation_id, case_id) references app.page_review_obligations (id, case_id)
foreign key (to_obligation_id, case_id) references app.page_review_obligations (id, case_id)
```

One source, many targets: a split to two halves is two transfer rows.

### 2.3 `app.page_review_dispositions` (append-only, one terminal row per obligation)

```
obligation_id   uuid primary key
case_id         uuid not null
kind            text not null check (kind in ('transferred','page_removed'))
by_person_id    uuid references app.people (id)             -- page_removed only
at              timestamptz not null default now()
foreign key (obligation_id, case_id) references app.page_review_obligations (id, case_id)
```

`transferred` is written in the same transaction as the transfer rows and only after at least one exists (the writer checks; a test enforces). `page_removed` needs `aal2` and a person, and the report states it.

### 2.4 Transfer rules

- **New source version** (straighten, altered file): every open obligation on the old version is copied to the new one, one transfer row each, old one disposed `transferred`. Obligations already satisfied by a read of the old version are not copied. Same transaction as the version insert.
- **Split**: parent's open obligations copied to every half's first source version; the parent's version is superseded with no successor.
- **Duplicate**: transfer only when `duplicate_status = 'confirmed'` **and** the set-aside page's current `picture_sha256` equals the kept page's current `picture_sha256` **and** their current `words_fingerprint`s are equal. Identical OCR over different scans is not equivalence; identical files are. Anything weaker keeps the obligation on the set-aside page, which the report check then shows as a set-aside page still to be read; the expert reads it or marks the page `kept`.
- **Text version change alone**: no transfer, because the obligation binds to the source version, which is unchanged. The AI reruns on the new words and may add `ai_positive` obligations (PR 2).

### 2.5 Open-obligation query (the shared contract)

```sql
with named as (
  select named_expert_id as person_id from app.cases where id = $1
)
select o.id, o.page_id, o.source_version_id, o.origin, o.label_key
from app.page_review_obligations o
where o.case_id = $1
  and not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)
  and not exists (
    select 1
    from app.page_reads r, named
    where r.case_id = o.case_id
      and r.page_id = o.page_id
      and r.person_id = named.person_id
      and r.counts_for_citing
      and r.source_version_id = o.source_version_id
  );
```

No interval clause. Legacy reads (`source_version_id is null`) never satisfy (section 4). The query is placed in `api/app/core/contracts/review_obligations.py` with a repository test that runs it against fixture data covering every branch: open, read by named expert, read by another role, disposed, transferred, legacy read.

---

## 3. Page-version and page-read contract

### 3.1 Served receipt, not a best-effort note

`app.page_pictures_served` (today `(page_id, person_id)`, written after the response is built and errors swallowed, router.py:249–253) becomes:

```
page_id, case_id, person_id, source_version_id, first_served_at
primary key (page_id, person_id, source_version_id)
foreign key (source_version_id, page_id, case_id) references app.page_source_versions (id, page_id, case_id)
```

The image route inserts the receipt **before** the response and inside the request's transaction. If the insert fails, the route returns 503 and no picture. The response carries `ETag` and `X-Avodeck-Page-Version` equal to `source_version_id`, taken from the current version row, not from the receipt. Thumbnails do not create receipts.

### 3.2 Mark read

`POST /pages/{n}/read` body gains `source_version_id` (required). In one transaction:

1. `require_case_access("page.read")`.
2. Page exists; 409 if pictureless (unchanged).
3. The version belongs to this page and case: enforced by the composite foreign key on insert, and checked first for a clean 422.
4. A receipt exists for `(page, caller, version)`, else 409 "This page has not been shown to you yet" (i18n key). The client cannot mark read a version it was never served.
5. Insert `page_reads` with the version. The hash chain (0202) includes the version id for new rows.
6. If the version is superseded: 200 with `page_changed: true`; the read stands as history and satisfies nothing current. The frontend reloads.

The receipt proves delivery of a specific picture to a specific person. It does not prove understanding, and the document says so where the rule is written (architecture section 10).

### 3.3 Blind read (rule 3)

`require_page_read` on `GET /pages/{n}/facts` changes from "any read by this person of this page" to: a `page_reads` row for this person whose `source_version_id` equals the `source_version_id` of the page's **current text version**. Facts are derived from the current text version; the expert must have seen the picture those words came from. A new picture hides the facts again until it is read. An OCR-only change does not, because the picture is the same.

Legacy reads (null version) keep lifting the 423 only while the page's current source version is the backfilled one and `legacy = true`; once the page gets a real new source version they no longer count. This is the one place a legacy read has any effect, and it reveals nothing that the legacy read did not already reveal.

### 3.4 Who satisfies

Only a `page_reads` row of the case's `named_expert_id` (cases, 0001:78) satisfies an obligation. Every other reader (support under grant, custodian, co-expert, `blind_read_duties` roles) gets receipts and reads for their own 423 and for the audit trail, and discharges nothing.

---

## 4. Backfill and rollout safeguards

### 4.1 Backfilled versions

0168 inserts, for every existing page: one source version (`source_event = 'backfill:0168'`, `legacy = true`, `from_at = now()` at migration time, `picture_sha256` computed by the first worker pass, null until then) and one text version from current words. `from_at` is the migration time, never `pages.created_at` or a job time. A legacy read with no version cannot satisfy any obligation (2.5 has no interval clause). For a case in flight, this means the named expert rereads pages that get obligations. It never certifies a read of content that may not have existed.

Regression test (repository): a page with a legacy read dated before the migration and an obligation created after it is returned by the open-obligation query.

### 4.2 No new-client dependency

`ReadIn.source_version_id` is required; the web client is regenerated in the same PR. A reader with a stale client gets 422 and a reload message, never a read recorded without a version.

### 4.3 Per-case ledger

```
app.case_review_ledgers
case_id                 uuid primary key references app.cases (id)
initialised_at          timestamptz                  -- every page has a current source version
reconciled_at           timestamptz                  -- core and processing_exception obligations built for every page and every page's current text version
pages_total             integer not null
pages_versioned         integer not null
pages_reconciled        integer not null
updated_at              timestamptz not null
```

Written only by the pipeline worker at the end of a reconciliation job that is queued for every case at 0170 and again after every pipeline run. The report check (slice F) is authoritative for a case only when `reconciled_at is not null and pages_reconciled = pages_total` **and** no pipeline run has finished since `reconciled_at`. Otherwise the existing coverage check runs, unchanged, and the report shows "Still checking the pages" (i18n key) in place of the new check. With `FOCUS_OBLIGATIONS` on, both checks run when both apply; the stricter wins. An empty ledger, or a missing ledger row, is "not reconciled", never "nothing to read".

---

## 5. Stale-result concurrency handling

A claim (`focus_ai_read_claims`, 0164) records `text_version_id` at the moment the job takes the entry. `store_batch` runs in one transaction:

1. `select ... for update` the claim rows of the batch.
2. For each entry, compare the claim's `text_version_id` with the page's current text version (partial unique index makes this one indexed lookup).
3. Equal: store the result as `read`, and in PR 2 insert any `ai_positive` obligation, `on conflict do nothing`.
4. Not equal: store the result with `status = 'stale'`, its words and grade kept for the run's history, no obligation, the try **not** consumed (0159 already resets tries when words change), and the entry re-queued for the current text version.

A result never attaches an obligation to anything but the current text version's source version, and a stale answer never protects, or fails to protect, the current words. The older carry logic is not involved, because a text change does not move obligations at all (2.4).

Deterministic test: two connections; connection A claims entries on text version 1; connection B inserts text version 2 and supersedes 1, commits; connection A stores the batch; assert every row is `stale`, no obligation exists, the claim is released, and a fresh claim on version 2 is accepted. Run on the ephemeral Supabase only.

---

## 6. Corrected batch-sizing and performance calculations

### 6.1 Output bound per row, counted as tokens

Counted as tokens, not characters, because identifiers and snake_case keys tokenise badly. Worst lengths: issue labels `i1`–`i20`, entry labels `e1`–`e60`, reason key 40 characters, word ids five digits each side (`^p[1-9][0-9]{0,4}w[1-9][0-9]{0,4}$`, matching `ocr.py:40` `f"p{page}w{n}"` with `n > 0` from 0100).

| Row | Structural JSON | Values | Bound tokens |
|---|---|---|---|
| Issue result `none` or `cannot_assess` | 22 | issue 2, grade 3, `null` 1 | 28 |
| Issue result positive, two spans | 26 | issue 2, grade 1, reason ≤14, four ids ≤28 | 71, rounded to 80 |
| Entry wrapper `{"entry":"e60","issue_results":[…]}` | 12 | label 2 | 14 |
| Document framing `{"results":[…]}` | 6 | | 6, absorbed by the margin |

`o_max(N) = 14 + 80N`. Expected, with nearly every issue `none`: `o_exp(N) ≈ 14 + 28N`.

### 6.2 Capacity, requests, time

Usable output budget after a 15% margin: 6,963 at 8,192 and 13,926 at 16,384. `K = min(60, ⌊budget / o_max⌋)`. Eligible entries E ≈ 4,530. `Q = ⌈E / K⌉`. Time `T = max(Q/19, Q×20/(60×8)) + 1` minutes at 19 requests per minute, 8 concurrent, 20 s latency, 1 minute retry allowance.

| N | `o_max` | K at 8,192 | K at 16,384 | Q at 16,384 | T (min) |
|---|---|---|---|---|---|
| 1 | 94 | 60 | 60 | 76 | 5.0 |
| 3 | 254 | 27 | 54 | 84 | 5.4 |
| 5 | 414 | 16 | 33 | 138 | 8.3 |
| 10 | 814 | 8 | 17 | 267 | 15.1 |

These match the first reviewer's corrected figures except K = 54 rather than 55 at N = 3, from the 14-token wrapper.

### 6.3 Tokens and quota (N = 10, 16,384 cap, worst case versus expected)

| | Worst case | Expected |
|---|---|---|
| Output tokens | 4,530 × 814 ≈ 3.69 M | 4,530 × 294 ≈ 1.33 M |
| Output at 10× burndown | 36.9 M | 13.3 M |
| Input tokens (≤ 12,000 per request × 267) | ≤ 3.2 M | ≈ 2.4 M (entries rarely fill the bound) |
| Quota tokens total | ≈ 40.1 M | ≈ 15.7 M |
| Over T = 15.1 min, per minute | ≈ 2.66 M TPM | ≈ 1.04 M TPM |

Conditional TPM floors for the worst case: N = 1 ≈ 1.0 M, N = 3 ≈ 2.3 M, N = 5 ≈ 2.5 M, N = 10 ≈ 2.7 M TPM. A 3 M TPM quota (unverified entitlement, round four) holds the worst case with under 15% headroom at N ≥ 3; the expected case uses about a third of it. The benchmark (PR 7) measures actual output length; production K is then set from measured `o_exp` with the worst-case bound as the hard cap the validator enforces. None of these numbers is a performance promise (section E of round eight stands).

### 6.4 Issues beyond ten

Ten is **not** an enforced product constraint. `T06B_MAX_ISSUES = 20` (`setup/ai_tasks.py:26`) is the most issues taken from one letter, and issues can be added by hand. Rule: issues are screened in groups of at most ten per request; an entry is `screened` only when every group has answered for it; `screened_at` waits for all groups. At N = 20 the worst case is two groups of ten: Q = 534, T ≈ 29 minutes, quota ≈ 80 M tokens. No issue is ever dropped. The founder may prefer a cap on issues per case (section 8).

### 6.5 Partial batch persistence

One malformed entry no longer discards 59 good ones. Validation has two levels:

- **Structural** (unparseable JSON, `results` missing, an entry label missing or unknown, duplicate labels): the whole batch fails and is retried once, as today.
- **Per entry** (an issue label missing or repeated, grade and reason or spans inconsistent, span off the entry's range, reason not in the pack, more than 40 words): only that entry fails. Valid entries are stored in the same `store_batch` transaction; failed entries keep their claim and are retried alone (an entry alone is within every bound), and after the second failure become `not_read` with a `processing_exception` obligation on their page.

---

## 7. Revised PR 1 scope and regression-test checklist

### 7.1 Scope

PR 1 builds the source and text versions, the receipt, version-bound reads and blind read, the obligation ledger with transfers and dispositions, `core` and `processing_exception` obligations, the per-case ledger, the open-obligation contract, and the flagged report check. It does **not** write `ai_positive` obligations, change any prompt, schema or batch size, or touch bands or wording beyond three i18n keys (reload, not shown yet, still checking).

Sequencing agreed with the first reviewer, no disagreement: the `ai_positive` writer arrives with the per-issue contract and run identity in PR 2, with its transaction, idempotency and stale-result tests. The current entry-level `clear` is never written as an issue-level obligation. The columns for it (`issue_id`, `run_id`, `text_version_id` on claims) are created in PR 1 so PR 2 adds no migration to the ledger.

Flag `FOCUS_OBLIGATIONS` (cell config, default off) gates only the report check; everything else is written from the first deploy.

### 7.2 Owners

| Work | Owner | Paths |
|---|---|---|
| Contract `review_obligations.py`; fingerprint helper in `app/core/` next to `crypto.py`; 9023 purge order | `foundation-owner` | `api/app/core/`, `supabase/migrations/9023` |
| 0168–0170; version writes in ingest, OCR, straighten, split workers; obligations for core and processing exceptions; transfers and dispositions; reconciliation job; stale handling in `store_batch` (without the obligation insert) | `pipeline-owner` | `supabase/migrations/016x`, `api/app/features/pipeline/` |
| 0244; receipt; `ETag`; `ReadIn`/`ReadOut`; `require_page_read` change; hash chain | `reader-owner` | `supabase/migrations/0244`, `api/app/features/reader/` |
| Flagged report check with ledger guard | `report-owner` | `api/app/features/report/` |
| Reader sends version, handles `page_changed` and "not shown yet" | `reader-owner` | `web/src/capabilities/reader/` |
| Spec documents, `make api-client`, `check_spec` | each owner for their part | `docs/spec/`, `docs/architecture.md` §4, §10 |

### 7.3 Order, test-first, branches `slice/a-page-versions` then `slice/b-version-reads`

1. Foundation: fingerprint helper and contract, with failing tests; then code.
2. Pipeline: tests (a)–(g), then 0168, 0169, 0170 and the version writers.
3. Pipeline: tests (h)–(l), then obligations, transfers, dispositions, reconciliation, stale handling.
4. Reader: tests (m)–(r), then 0244, receipt, routes, hash chain.
5. Report: tests (s)–(t), then the guarded check.
6. Web: test (u), then the reader change after `make api-client`.
7. Foundation: 9023 with test (v).
8. Guards (w)–(x) in the PR that adds the code they cover.
9. `verify-slice` A, B, F; `make check-spec`; `reviewer` and `quality-reviewer` over the range; ticked reviewer checklist in the PR.

### 7.4 Regression tests (red first, fixture packs, ephemeral Supabase only)

Database and repository:

- (a) Same `(page_id, source_event)` twice → one source version; same for text versions.
- (b) Two current source versions for one page → constraint error; same for text versions.
- (c) A → B → A content gives three source versions with distinct ids.
- (d) Text version referencing another page's source version → FK error; obligation referencing a version of another page or case → FK error; transfer across cases → FK error.
- (e) Update or delete on obligations, transfers, dispositions → trigger raises. Deleting a referenced entry succeeds (no FK) and the obligation row is unchanged with its snapshot intact. Deleting a referenced page or version → restrict error.
- (f) Same obligation `(version, origin, issue, entry, text_version)` twice → one row.
- (g) Backfill: one legacy source version and one text version per existing page; `from_at` equals migration time; every existing `page_reads` row has null version; a pre-migration read does not satisfy a post-migration obligation.
- (h) Wordless entry → `not_eligible(no_words)` and a `processing_exception` obligation on its page's current source version, same transaction.
- (i) Straighten: open obligations copied with one transfer row each; satisfied ones not copied; old ones disposed `transferred`.
- (j) Split into two: each open parent obligation has two transfer rows, one per half; parent version superseded.
- (k) Duplicate: transfer only when `picture_sha256` and `words_fingerprint` both match; same words on different pictures → no transfer, obligation still open.
- (l) Stale result interleaving (section 5): all rows `stale`, no obligation, claim released, try not consumed.
- (v) `case_purge_order()` lists the five tables in dependency order and a purge of a fixture case leaves no rows.

Reader http:

- (m) `GET .../image` writes a receipt before responding; `ETag` equals the current source version; a forced receipt failure → 503 and no picture body.
- (n) `POST .../read` without version → 422; another page's version → 422; a version never served to the caller → 409; served and current → 200, `page_changed: false`; served and superseded → 200, `page_changed: true`, row stored, current obligation still open.
- (o) Named expert's read of the current source version closes the obligation; reads by a `blind_read_duties` role, a support grant and a custodian do not.
- (p) `GET .../facts`: 423 until the named expert has read the source version of the current text version; after a new source version, 423 again; after an OCR-only change, still open.
- (q) Legacy read lifts 423 only while the current source version is the backfilled one.
- (r) Hash chain verification passes with the version id in new rows and still passes over the legacy rows.

Report:

- (s) Flag on, ledger reconciled, one open obligation → blocked with the "pages you've not read" key and count; none open → allowed.
- (t) Flag on, ledger missing or not reconciled or a run finished after `reconciled_at` → legacy check runs and "Still checking the pages" shown; an empty obligations table is not treated as complete.

Web:

- (u) Reader sends the served version; on `page_changed: true` reloads and shows the neutral key; on 409 shows "not shown yet" and refetches the picture; no issue or origin is rendered pre-read.

Guards:

- (w) Log guard covers the new modules and the fingerprint column names; no fingerprint, word text or name in any log line.
- (x) Forbidden-word guard covers `label_key` values and the three new i18n keys.

Pipeline unit (recorded answers):

- (y) Validator: structural failure fails the batch; each per-entry rule fails only its entry; valid entries in the same batch are stored; a failed entry is retried alone and, after the second failure, becomes `not_read` with a `processing_exception` obligation.
- (z) Word-id pattern accepts `p1w1` and `p99999w99999`, rejects `p0w1`, `p1w0`, `P1W1` and anything with more digits.

---

## 8. Remaining founder decisions

1. **Issues per case.** Screen in groups of ten with no cap (up to ~29 minutes worst case at twenty issues), or cap issues per case with a pack setting. Recommendation: no cap in PR 1; revisit after the benchmark.
2. **Straightening as a new picture.** Strict reading (new source version, reread required) as proposed, or treat a rotation-only change as the same picture. Recommendation: strict; it happens before reading.
3. **Production output cap and K** after PR 7's benchmark, from measured `o_exp`.
4. **`clear_share_warning` threshold** and whether `may` is ever shown before reading (round seven C says no). Neither blocks PR 1.

The approval criterion is met by the schema above: source page received (`pages.content_sha256`, PV-07), picture served (receipt with source version), named expert who read it (`page_reads` with version and composite key), obligation created (ledger with idempotency index), and the read or disposition that discharged it (2.5), all enforced by constraints; retries collapse on unique indexes; reruns only insert.
