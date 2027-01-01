# Focused review: implementation-readiness corrections (second reviewer, seventh round)

Date: 1 January 2027. Basis: `main` at `d1ddfad3`. Design only: no code, pack, migration or configuration changed; no model called; no tests run. Labels **measured**, **estimated**, **unverified** as before. Sections A–F only.

Accepted without argument: an obligation must survive a rerun; one explicit grade per issue; the pre-read screen showed too much; the 35-token allowance was not a worst case; the five-minute promise has changed and needs the founder's word.

---

## A. Persistent review-obligation model

**A.1 One table, three origins, never deleted.** `page_review_obligations` (pipeline slice writes; report slice reads for the check): `id, case_id, page_id, page_content_hash, origin (core | processing_exception | ai_positive), label_key, source_run_id → focus_runs (null for core), entry_id, issue_id (both nullable, both hidden before the read), created_at, carried_from → page_review_obligations`. Rows are inserted and never updated or deleted; there is no status column. Whether an obligation is open is a projection: open unless a satisfying read or a disposition exists (A.3, A.4). Core and processing-exception origins live in the same table so `_core_read_in_full` and the new fix codes read one source, which is PR 1's accounting.

**A.2 Page content versions.** `page_content_versions` (append-only): `page_id, hash, from_at, words_hash, image_sha256, straightened, split_of_page_id`. `hash` covers the OCR word ids, texts and numbers, the image digest, straightening and split lineage; not confidence, not layout. Today `pages` has no version column and `page_reads` records no content version (**read**: migration 0202 stores page, person, time, dwell, hash chain only), so the version table is the missing link and is PR 1 work. A re-OCR, straightening or split writes a new version row in the same transaction that replaces the words.

**A.3 What satisfies an obligation.** Exactly one thing: a `page_reads` row for the named expert (or another role in the case type's `blind_read_duties`, as the pack says) whose `at` lies inside the interval of the obligation's content version, `[from_at, next from_at)`. Reads need no schema change. The check computes satisfaction and stores nothing; the sign-off appendix records, per obligation, the read that satisfied it (read id and time), so the record is auditable without a mutable column.

**A.4 Dispositions, the only other way to close.** `page_review_dispositions` (append-only): `obligation_id, kind, person_id, at, step_up_verified, replacement_obligation_id`. Kinds:

| Kind | Written by | Condition | Effect |
|---|---|---|---|
| `carried_to_new_version` | the pipeline, automatically, when a new content version is written | always; every open obligation on the old version is copied to the new one (`carried_from` set) in the same transaction | the old row is closed only because an identical open row now exists on the new version; nothing is lost |
| `page_set_aside_duplicate` | the expert's confirmation of a duplicate (existing flow) | the kept page receives a copy of every open obligation of the set-aside page | same as above, across pages |
| `page_removed` | the named expert, step-up (`aal2`) required, through the slice G records-withdrawn flow | only a page the court or the instructing party has removed from the bundle | closed; listed in the appendix with the disposition kind |

No model run, rerun, prompt change, pack change or fingerprint change ever writes a disposition. A new run may only insert. The "flagged by an earlier screening, not by the final one" appendix class from the sixth round is withdrawn; it is unnecessary once obligations persist.

**A.5 How a run interacts.** Run k computes its raises against the page content versions current at dispatch (the run record stores each page's hash). For every `clear` it inserts an `ai_positive` obligation for `(page, hash, issue)` unless an open or satisfied one already exists for that triple; `none` or `may` in run k on a page that run j < k made mandatory changes nothing. Processing-exception obligations behave the same way: a rerun that succeeds where an earlier run failed does not close the earlier exception obligation, because the page may hold something the failed run hid from the expert; it stays until read. That is deliberate and disclosed.

**A.6 The scenario in the review.** Run 1 `clear`, unread, OCR correction, run 2 `none`: the correction wrote a new content version and carried the open obligation to it; run 2 inserts nothing for that triple; the page is still mandatory; sign-off stays blocked until the expert opens it. If the correction changed the words materially, the carried obligation and any new one from run 2 both sit on the new version, and one read satisfies both.

**A.7 Tests that must fail first (PR 1).** (a) A rerun returning `none` leaves an earlier `ai_positive` obligation open and sign-off blocked. (b) A word replacement writes a version row and a `carried_to_new_version` disposition with a replacement row on the new version. (c) A read dated before the current version's `from_at` does not satisfy an obligation on the current version. (d) Confirming a duplicate copies open obligations to the kept page. (e) `page_removed` without `aal2` is refused. (f) Attempting to update or delete an obligation row fails at the database.

---

## B. Final per-issue AI contract

**B.1 Shape: dense, one result per confirmed issue.**

```json
{"entry": "e7",
 "issue_results": [
   {"issue": "i1", "grade": "none"},
   {"issue": "i2", "grade": "clear", "reason": "symptom", "spans": [{"from": "p12w40", "to": "p12w52"}]},
   {"issue": "i3", "grade": "cannot_assess"}
 ]}
```

Evidence is given as up to two word spans, each a first and last id on the entry's page, instead of a list of up to twelve ids. The server expands a span to every word whose `n` lies between the two, bounded to the entry's own range, and stores that set as `supporting_word_ids`; this is the same convention entries themselves use (`first_n..last_n`) and it fixes the output cost of a positive at a constant, which D depends on. `assessed_word_ids` is recorded server-side as before.

**B.2 Schema** (Bedrock structured output, enumerated per batch and case): `entry` enum `e1…eK`; `issue_results` `minItems: N, maxItems: N`; `issue` enum `i1…iN`; `grade` enum `none | may | clear | cannot_assess`; `reason` enum of the pack's `focus_raise_reasons` keys; `spans` 1 to 2 items of two strings. Conditional requirements (`reason` and `spans` present iff grade is `clear` or `may`) are expressed with `oneOf` branches per grade, since `if/then` support in constrained decoding is **unverified**. Uniqueness of `issue` within an entry is checked by the server, not the schema.

**B.3 Server checks, in order, per entry.** Failure at any step is `failed(schema)` for that entry, retried once in a later batch, then terminal and a `processing_exception` obligation for its page.

1. Entry label maps to this batch and appears once; a label absent from the response is `not_returned`.
2. `issue_results` has exactly N items and the set of `issue` values equals the confirmed set: no duplicate, none missing, none unknown.
3. `clear` and `may` carry a pack reason key and at least one span; `none` and `cannot_assess` carry neither.
4. Each span's two ids are words of this entry, `from.n ≤ to.n`, and the expanded set is non-empty.
5. `cannot_assess` is stored as a classification for that issue only; the entry's processing state is still `completed`. A page with any `cannot_assess` at run end gains a `processing_exception` obligation labelled "the screening could not assess this entry for one of your issues".

A response with `stop_reason = max_tokens`, or that fails to parse, makes every entry of the batch not already stored `not_returned`; the batch is split in two and re-dispatched; the truncation is counted in the run record. No partial response ever yields a `none`.

**B.4 Token cost, dense versus sparse** (**estimated** from JSON shape with a conservative 1 token per 2.5 characters for ids and 1 per JSON symbol; PR 2 measures on recorded answers):

| Row | Tokens |
|---|---|
| `none` row | 14 |
| `cannot_assess` row | 17 |
| positive row, one 2-id span | 46 |
| positive row, two spans (maximum) | 74 |
| positive row as a 12-id list (sixth-round schema, maximum) | ≈ 160 |
| entry framing, batch framing | 12 per entry, 6 per batch |

| N | Dense, expected (0.1 positive per issue) | Dense, maximum | Sparse + id list, expected | Sparse + id list, maximum |
|---|---|---|---|---|
| 1 | 29 | 86 | 22 | 175 |
| 3 | 63 | 234 | 36 | 495 |
| 5 | 97 | 382 | 50 | 815 |
| 10 | 182 | 752 | 85 | 1,615 |

Dense costs about twice the sparse expected output, roughly 1.8× the quota for the screening's output at ten issues, and is not prohibitive: the whole expected output at N = 10 for 4,510 entries is ≈ 0.8M tokens, ≈ 8M quota tokens. Its maximum is less than half the sparse maximum because of spans. Dense with spans is the contract.

---

## C. Pre-read and post-read interface contract

**C.1 Before the named expert's read is recorded** (and before any `blind_read_duties` role's read), the API returns for a page, and the screen shows, only:

- bundle page number, and its position in the bundle section;
- the mandatory tier as one neutral word pair from the glossary: "to read" (any open obligation) or "other pages";
- within "other pages", a priority band with a neutral label ("sort order" 1–5) and no name for what the band means;
- read / unread, and the navigation controls.

Not returned: origin, origin label, issue, route, grade, reason key, word ids, evidence items, source type of the page, entry kinds, dates extracted from the page. The 423 on the facts endpoint stands; this extends the same rule to the queue endpoints, which today return the pile name. A `nothing_listed` page and an `ai_positive` page look identical before the read. Queues are therefore two: "to read" in bundle order with open obligations first by creation time, and "other pages" in priority order. Reading "by issue" becomes a view over pages already read.

**C.2 After the read is recorded**, the page and its entries return everything: obligations with origin and label, issue links with evidence items (source, route, strength, reason key, words highlighted), AI grades per issue with `assessed_word_ids` and spans, processing states, run id. Editing or verifying a fact stays as today.

**C.3 Sign-off screen** counts by origin (core, processing exception, AI-found) over pages already read and still open; for still-open pages it shows page numbers only, never the issue, since the expert has not read them. The appendix, produced at serving, is the first place the issue for an unread `may` page appears in full.

Tests that must fail first (PR 5): pre-read queue payload contains no key from the forbidden list above; the payload is identical for a `nothing_listed` and an `ai_positive` page.

---

## D. Corrected worst-case batch-sizing table

**D.1 Output bound.** Per entry, dense schema with spans: `o_max(N) = 12 + 74N`, every issue positive with two spans. Batch framing 6. Cap at `MAX_TOKENS` less a 15 percent margin. The cap itself is a setting: actual output, not the cap, drives latency and quota, so raising the cap costs nothing on ordinary batches and only bounds a runaway response. Two rows are given, the as-built 8,192 and a proposed 16,384; whether 16,384 is accepted by the in-region Sonnet and Haiku models on Bedrock is **unverified** and is measured in the benchmark.

| N | `o_max` per entry | K at 8,192 (budget 6,963) | K at 16,384 (budget 13,926) | Requests for 4,510 entries at 16,384 |
|---|---|---|---|---|
| 1 | 86 | 60 (cap) | 60 (cap) | 76 |
| 3 | 234 | 29 | 59 | 77 |
| 5 | 382 | 18 | 36 | 126 |
| 10 | 752 | 9 | 18 | 251 |

For comparison, the sixth-round schema with 12-id lists at 8,192 gives K = 40, 14, 8, 4 and 1,128 requests at N = 10; that is why spans and the larger cap are in the contract, not a later tuning.

**D.2 Input bound.** A batch is closed by the cumulative measured token count of its entries, never by a mean: each entry's request text (stripped words with ids, kind, date) is counted with the same tokeniser estimate used for output, or with the Bedrock token-count call if the benchmark shows it is available in-region (**unverified**); PR 2 records the estimate against the billed input so the factor can be corrected. Input budget per batch: 12,000 tokens of entries plus the cached system prompt; 60 entries at the estimated 120 tokens each is 7,200, so the count, not the cap, closes the batch only on long entries.

**D.3 Oversize entries.** An entry whose own request text exceeds the batch input budget is dispatched alone with a batch of one, up to a hard per-request ceiling (40,000 input tokens, a cell setting). An entry above the ceiling is never truncated, because cutting its words would break provenance; it gets processing state `not_eligible(too_long)` and its page a `processing_exception` obligation labelled "pages with an entry too long for the screening". Expected frequency on the synthetic bundle: none (the longest page has ≈ 130 words, **measured** fourth round); real bundles with dense typed discharge summaries may produce some.

**D.4 Truncation and splitting.** As B.3: `max_tokens` stop or unparseable output → the batch's unstored entries become `not_returned`, the batch splits in two, each half re-dispatched once; a batch of one that truncates is `failed(batch)` and its page gains an obligation. Never a `none`.

---

## E. Final performance and progress-state wording

**E.1 Confirmed target.** The product target is, in this order: (1) deterministic sort complete within five minutes of ingest completing; (2) first AI-prioritised results within five minutes; (3) full non-core screening, every entry and every confirmed issue, completed as fast as capacity allows and reported when done; (4) optional core grading, non-gating. This replaces the earlier ambition of the whole screen finishing within five minutes for any bundle size. That ambition is not met by this design and would need Provisioned Throughput or a measured change in the inputs below; it is a founder decision to accept the replacement (F).

**E.2 Estimate for mark 3** with the dense contract at 16,384 cap, R = 19, C = 8, L = 20 s, one retry tail, one case alone, all **unverified**: N = 1 ≈ 5.0 min, N = 3 ≈ 5.1, N = 5 ≈ 7.6, N = 10 ≈ 14.2; at kit defaults (R = 5, C = 3) about 16, 16, 26 and 51 minutes; doubled per concurrent 4,000-page case. At the as-built 8,192 cap the N = 3 row is ≈ 9 min and N = 10 ≈ 27 min.

**E.3 Progress wording** (glossary keys to be added; plain words, large type):

| State | Line on screen |
|---|---|
| mark 1 reached, mark 2 not | "Your records are sorted. The extra check of every record is still running: it has looked at 0 of 4,510 records so far. Pages in 'To read' are ready now." |
| mark 2 reached, mark 3 not | "Your records are sorted. The extra check is still running: 1,380 of 4,510 records checked. More pages may be added to 'To read' as it goes." |
| mark 3, no exceptions | "The extra check has finished: every record was checked against your issues. 'To read' is complete." |
| mark 3 with exceptions | "The extra check has finished. 37 records could not be checked; their pages have been added to 'To read'." |
| sign-off, open obligations | "You have 12 pages still to read before you can sign. The extra check is [finished / still running]." |

"Sorted" is never shown alone once the check has started, and no line uses the word "complete" or "finished" before mark 3. The check's sign-off gate is mark 3 plus zero open obligations; while the check is running the sign button is disabled with the second line shown.

---

## F. Implementation readiness

**Ready to specify and start: PR 1** (page accounting, zero-word and zero-entry exceptions, `page_content_versions`, `page_review_obligations`, dispositions, the state-map guard) and **PR 2** (measurement). Both are deterministic, need no model, and every test in A.7, the sixth round's C.4 and the fifth round's E row 1 can be written now.

**Ready after PR 1: PRs 3, 4, 5** (run identity, term model, status model with the pre-read contract in C).

**Not ready until measured: PRs 7 and 8** (request shape, limiter, batch sizer, AI contract). They depend on the live benchmark for the 16,384 cap, the tokeniser factor, latency and 429 behaviour, and on the Sonnet 5.5 `thinking` field being per-model. The contract in B and the sizing in D are final in shape; their constants are not.

**Still unverified and carried forward:** every latency and token figure; the output cap accepted by the in-region models; whether a Bedrock token-count call exists in-region; whether constrained decoding honours `oneOf` branching at this schema size; whether re-OCR today re-extracts entries; whether limiter state is shared across worker processes; account quota values.

**Founder decisions still open:** (1) accept the replaced target in E.1; (2) policy B with `[clear]` mandatory and `may` disclosed, now with persistence per A; (3) approve the live benchmark; (4) who may write `page_removed` besides the named expert, if anyone.

With those four, the architecture is implementation-ready and the review cycle can stop. The next document should be the technical specification assembled from rounds five to seven, not another review.
