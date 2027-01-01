# Pipeline plan v4: review of the ChatGPT audit, and the plan we now propose

Date: 31 December 2026. Status: proposed, for review. **No code has been changed.**

This document does three things. Part A checks the ChatGPT "Production pipeline audit"
(its reply to `docs/chatgpt-audit-prompt.md`) claim by claim against the code and the
vendors. Part B is the plan we now propose, which goes further than the audit: it changes
what the pipeline is, not only how fast it runs. Part C lists the open questions and the
decision records the plan needs (drafted as ADR 0049 and ADR 0050 in `docs/decisions/`).

Code facts were checked on branch `chore/sleep-when-idle`, 28 commits behind
`origin/main`. Where the two differ (`service.py`, `kit.py`, `asking.py`) the line numbers
are from `origin/main` and marked "om:". Paths are under `api/app/` unless stated.

Reviewers: everything in Part B is a proposal. Numbers marked **modelled** are estimates
from the 39-page production run of 22 December 2026 (ADR 0047) and vendor documents; they
are not measurements of the new design. We want to be told where the reasoning is weak.

---

# Part A. The audit, checked

## A1. Short verdict on the audit

- Its main point is right: **the limit at 1,000 to 10,000 pages is total model output
  tokens per minute, not the number of calls in flight.** Raising calls in flight to 50
  (PR 471) is necessary but not the principal fix.
- Its description of the pipeline is mostly correct. Of 33 code claims checked, 22 are
  true, 10 are partly true, one describes a fault already fixed, none is flatly wrong.
- Several of its "target design" items are **already in the code** (thumbnail from the
  rendered image, fail-closed scan, idempotent page cut, cost guard, per-call token
  accounting) or **already planned** (`docs/upload-speed-plan.md` steps 3.1 to 5.5).
- Four of its recommendations we **reject**: a Redis/Valkey token bucket, word ranges
  instead of word-ID arrays, copy detection before OCR, and 256-page or 2,000-page OCR
  requests. Reasons in A5.
- Confirmed vendor facts (model cards fetched 31 Dec 2026): Sonnet 4.6, Opus 4.6, Haiku
  5.5, Sonnet 5.5 and Sonnet 5 have **London in-region bare IDs**; Bedrock structured
  outputs are supported on all of them; 5x output burndown on the 4.x models, **10x on
  the 5.x models**; Azure 15 TPS is a transactions limit. **Refuted:** Haiku 4.5 in London
  (not in-region on `bedrock-runtime`, and the Mantle endpoint is not offered in London).
  Haiku 5.5's London list price is confirmed from the AWS price list for eu-west-2
  (A4). Unconfirmed: Supabase Large/2XL ceilings; Azure Layout UK price; Haiku 5.5's
  default London quota and the price our account actually pays (billed through AWS
  Marketplace, so check Cost Explorer after the first run).
- Evidence status, used throughout: **model card** or **price list** (vendor document,
  fetched and quoted); **own account** (visible in our console or bill); **measured**
  (a run on our corpus); **modelled** (arithmetic on assumptions). Anything not in the
  first three is an assumption, however precise the number looks.
- Its accuracy section is its strongest part, and its "diagnose the 773 missing facts from
  recorded data first" method is the first step of our plan.
- What it did not question, and we now do: that every page must pass through the largest
  model before the expert may open the case, and that the model must write each value out.

## A2. Code claims: upload, scan, split

Verdicts: TRUE, PARTLY (true with a correction that matters).

| # | ChatGPT claim | Verdict | Evidence |
|---|---|---|---|
| 1 | Azure is called one page per request, new client per call, polled at 1 s | TRUE | `core/ai/azure_ocr.py:83,90,61,124`; `features/pipeline/service.py:885`. `max_wait=300`, `retries=4`, `base_delay=2.0`. |
| 2 | Azure limiter 12 TPS, 30 in flight | TRUE | `core/config.py:553-554`, env `AZURE_OCR_TPS`, `AZURE_OCR_CONCURRENCY`; 1 s window `:628-633`. |
| 3 | Postgres rate limiter: one global advisory lock, many round trips | PARTLY | Lock is **per provider** (`SLOT_LOCK:{provider}`), `core/ai/kit.py:801-929`, `core/db.py:362-378`. A grant is 9 round trips, release 3, so **12 per page**; each failed re-poll is 6 or 7 and also writes `jobs.step`. Poll sleep `min(1.0, window/2)`: 0.5 s Azure, 1.0 s Bedrock (`kit.py:269,787`). |
| 4 | Text layer rejected by image cover / character rules | TRUE | `features/pipeline/words.py:47-55`: single image > 0.5 of page, no characters, or letters+digits share < 0.6. Sandbox fault also sends to OCR (`service.py:866-872`). |
| 5 | Browser pre-hashes the whole file; server hashes each part and again at finalize | TRUE | `web/src/foundation/lib/chunkedUpload.ts:22,24,221`; `core/routes/uploads.py:48,243-305`; `core/uploads.py:79-100` (re-reads every part, max 2 verifies per process `:43`). |
| 6 | ClamAV is a sleeping service, fail closed, streamed | TRUE | `service.py:136-156`; `core/scan.py`; `CLAMD_WAKE_S` 120, `CLAMD_TIMEOUT_S` 60 (`core/config.py:804,815`); `repo.clean_unsplit` joins `document_scans` (`repo.py:84-92`). |
| 7 | Six full-file downloads before page files exist | PARTLY | **Four**: finalize verify (`core/uploads.py:79`), scan (`service.py:144`), count (`:464`), cut (`:372`). The other two "passes" are the browser hash and the upload itself. Each page is cut twice (damage check `parsing.py:47-48`, real cut `:67`). |
| 8 | Parser sandbox pool of 1, lazy | PARTLY | Code default `pool_size=min(4,max(2,cpu))`, not lazy (`core/config.py:290-294`). The 1 / lazy / 600 s idle are **production env** (`docs/runbooks/railway.md:22`). |
| 9 | One encrypted row per word, one encrypt and one decrypt call per word | TRUE | `supabase/migrations/0100_pipeline_ingest.sql:42`; `service.py:924-928`, `:744-755`, `_load_page` `:1055-1075`; `repo.py:620,759`. |
| 10 | Page-file writes capped at 20, S3 pool 16 threads / 10 connections | TRUE | `service.py:110`; `core/storage.py:54,162` (botocore default pool 10). |
| 11 | 500 MB and 4,000 pages are hard caps | TRUE | `core/case_files.py:37`; `core/config.py:251-252`; `features/pipeline/convert.py:52,60-62`. Sizing comments assume 4,000 at `config.py:178`, `web/src/capabilities/reader/bundlePages.ts:1`, `PageStrip.tsx:2`, `features/reader/search_cache.py:3`. No CHECK in migrations. |
| 12 | No per-stage timing is stored | PARTLY | Per-step `end` lines with ms and slowest_ms exist (`features/pipeline/steplog.py:92-175`), Azure logs ms and polls, slot waits log `waited_s` (`kit.py:847`). **Log lines only**, nothing stored per stage. |
| 13 | Thumbnail is a second render | Already fixed | `features/pipeline/render.py:48-56` derives the thumbnail from the rendered image. |

## A3. Code claims: extraction, retries, checks

| # | ChatGPT claim | Verdict | Evidence |
|---|---|---|---|
| 14 | Steps run in sequence: split, OCR, sort, duplicates, missing; sort waits for all OCR | TRUE | `service.py` om:121 `STEPS`, om:1918 `_run_steps`; batch `_plan_sort` after all OCR children. |
| 15 | 3 pages per direct call, 10 per Bedrock call, 16,000 output tokens on Bedrock | TRUE | `core/config.py:546,548,597,763`; `features/pipeline/extract.py:61`. |
| 16 | 200 calls/min and 50 in flight are the app cap | PARTLY | **Production env** (`BEDROCK_RPM_LIMIT`, `BEDROCK_CONCURRENCY`; ADR 0047:97). Code defaults are 5 and 3 (`config.py:550,759`). On origin/main the pool no longer bounds calls (`_sort_calls` om:600-628). Fair order by oldest `jobs.last_granted_at` (`kit.py` om:960). |
| 17 | Empty results are re-asked, second answer replaces the first | TRUE | `core/ai/asking.py` (om): loop of 2, `found = got`, first kept only if second empty; empties split in halves. Truncated answers are split, not re-asked whole. |
| 18 | Per-page re-ask on low coverage; replaces the page only if strictly more facts | PARTLY | `features/pipeline/coverage.py:13-15` (40 words / 0.5 / 0.8 floor). Triggers: `no_facts`, `low_coverage`, `thin_entries` (`service.py` om:~1414). **Refusals alone do not trigger it.** Replace rule om:1429-1434: more facts, **or** thin entries and wider coverage with at least as many facts. |
| 19 | Model is asked for `printed_dates` | PARTLY | Asked (`extract.py:159`) but **never read**; the stored column is computed from OCR words (`dates.py:219`). |
| 20 | Prompt says "leave it out if unclear"; value text is repeated as well as word IDs | TRUE | `features/pipeline/prompts/t07b.txt` last line; `value` and `word_ids` both required for facts, references and actions. |
| 21 | 15 header words from the previous page as context | TRUE | `extract.py` `HEADER_WORDS=15`; `_load_page` om:1106. |
| 22 | Strict schema: 72 nullable fields, union cap 16, flat nulls off; Bedrock no strict mode | TRUE | `core/ai/strict.py:82`; `config.py:606`; `anthropic_live.py:125-137`; `bedrock_live.py:189-214`; ADR 0047:94. |
| 23 | Prompt caching | PARTLY | Direct API only (`anthropic_live.py:332,344`); **none on Bedrock**. |
| 24 | One asyncio lock serialises writes per job | TRUE | `service.py` om:1538, om:1489. |
| 25 | Cost guard 6x expected | PARTLY | Default **3x** (`AI_COST_GUARD_MULTIPLE`), 4,000 tokens/page, floor 100 pages; production sets 6. Checked before the call and after the slot grant (`kit.py` om:433-468,673). |
| 26 | Missing-document check: one call per reference, 3 pages at once | TRUE | `service.py` om:1698-1773; `missing.py` `CANDIDATES=40`. |
| 27 | Copies found after sort, by thumbnail phash and word MinHash | TRUE | `duplicates.py`; LIKELY 0.6, IDENTICAL 0.95. ADR 0047:101,120. |
| 28 | Embeddings block readiness | TRUE (nuance) | **Page** embeddings (`service.py` om:1781, before `_ready` om:1925), `core/ai/embed.py:60` BATCH=32. Entry embeddings are filled later by `score_focus`. |
| 29 | Batch mode off by default, barrier kept | TRUE | `config.py:230-240` `PIPELINE_BATCH_PAGES=0`. |
| 30 | Whole fact dropped if any cited word is crossed out | TRUE | In `extract.py:sort_facts`, not `provenance.py`. |
| 31 | Eval corpus 900 pages / 4,272 facts; 90% recall is a gate | PARTLY | Corpus TRUE (`evals/README.md:13`). 90% is a **spec target** (`docs/spec/non-functional-requirements.md:53`), not a code gate; gates are `evals/run.py --threshold` 0.95 precision and `live_score.compare()` "no metric lower than before". |
| 32 | Bedrock model IDs | No IDs in code | `config.py:510,514` env `BEDROCK_SONNET_MODEL_ID`, regex refuses `eu.`, `global.` and ARNs; `BEDROCK_OVERFLOW_MODEL_IDS` `:738`. Direct uses `claude-sonnet-4-6`. |
| 33 | Token usage is recorded per call | TRUE | `kit.py` om:998 inserts `app.ai_calls`; `evals/extraction_live.py:520-525`. |

## A4. Vendor facts, checked on the web

| Claim | Verdict | Source and note |
|---|---|---|
| Sonnet 4.6 output tokens count 5x against Bedrock TPM quota | CONFIRMED | Claude up to 4.7: 5x. **Claude 4.8: 15x. Claude 5-series: 10x.** Cache reads do not count; cache writes 1x. Applies on `bedrock-runtime` only. Unset `max_tokens` reserves quota up front. https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-token-burndown.html |
| Azure DI 15 TPS is an Analyze-transactions limit, raisable by support | CONFIRMED | https://learn.microsoft.com/en-us/azure/ai-services/document-intelligence/service-limits . S0 request 500 MB; 2,000 pages per request on the v4.0 page, verify. |
| Bedrock structured outputs | CONFIRMED, with limits | Converse `outputConfig.textFormat`, InvokeModel `output_config.format`, strict tools `strict: true`. **Supported on Sonnet 4.6, Opus 4.6 and Haiku 4.5** (each model card says Yes; our v2 note that Sonnet 4.6 was not listed was wrong). Limits: every object `additionalProperties: false`; at most 12 optional and 16 union-typed properties per schema (our strict schema has 72 nullable fields, `core/ai/strict.py:82`); not usable with citations; first compile up to 90 s, cached 24 h; truncation at `max_tokens` still yields incomplete JSON. https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html |
| Sonnet 4.6 in-region in eu-west-2 | **CONFIRMED** | Model card (fetched 31 Dec 2026): `bedrock-runtime` In-Region **Yes** for eu-west-2, bare ID `anthropic.claude-sonnet-4-6`; London is the only in-region row. Geo `eu.` and `global.` profiles exist and are refused by rule 5. Image input yes; explicit prompt caching yes (1,024-token minimum checkpoint); 5x burndown. Launched 17 Feb 2026, EOL no sooner than 17 Feb 2027. |
| Opus 4.6 in-region in eu-west-2 | **CONFIRMED** | Model card: `bedrock-runtime` In-Region **Yes** for eu-west-2, bare ID `anthropic.claude-opus-4-6-v1`. Image input yes; caching yes (4,096 minimum); 5x burndown. Launched 5 Feb 2026, EOL no sooner than 5 Feb 2027. |
| Haiku 4.5 in London (ChatGPT v2 review: "via the Mantle endpoint") | **REFUTED** | Model card: on `bedrock-runtime` the bare ID is **N/A** ("requires a geo or global inference profile ID"); eu-west-2 In-Region **No**, Geo Yes, Global Yes. The `bedrock-mantle` endpoint (bare ID `anthropic.claude-haiku-4-5`, Messages API only, separate token quotas) lists us-east-1, us-east-2, us-west-2, us-gov-west-1, **eu-north-1 Stockholm, eu-west-1 Ireland**, ap-northeast-1, ap-southeast-4. **London is not listed.** Ireland is a different cell under rule 5. Also: launched 16 Oct 2025, "EOL no sooner than 16 Oct 2026" has passed, lifecycle still Active. **No rule-5-compliant Haiku 4.5 exists in London.** |
| A cheap model with a London in-region ID | **CONFIRMED: Haiku 5.5** | Model card: `anthropic.claude-haiku-5-5`, "In-Region inference with the bare model ID is available only in eu-west-2". Launched 7 Oct 2026, EOL no sooner than 7 Oct 2027. Structured outputs yes. **Output burndown 10x**, so it is cheaper in money but costs twice Sonnet 4.6's weighted quota per output token, on its own quota. The card also says: **adaptive thinking is on by default** (effort medium) and can be turned off, so each lane must pin its thinking setting or the output-token estimate is meaningless; service tier Standard only (no Priority, Flex or Reserved), **no batch inference**; prompts over 100,000 tokens are billed at a higher long-context rate (our 5-page calls are far below it); billed through **AWS Marketplace**, so it appears under the model provider in Cost Explorer, not under Bedrock. **Price (AWS price list, eu-west-2, fetched 31 Dec 2026):** $0.11 in, $0.55 out, cache write $0.1375 (5 min) or $0.22 (1 h), cache read $0.011 per million; Sonnet 4.6 regional $3.30 / $16.50, cache write $4.125 / $6.60, cache read $0.33. Regional endpoints carry a 10% premium over global ones, which we cannot use (rule 5). Default London quota: founder check C1. Also in-region in London: `anthropic.claude-sonnet-5-5`, `anthropic.claude-sonnet-5` (both 10x). Claude 3 Haiku reached EOL 10 Sep 2026. Caveat: the Sonnet 4.6, Sonnet 5 and Opus 4.6 cards say Yes in the regional table but N/A for the in-region endpoint URL; the Haiku 5.5 and Sonnet 5.5 cards are consistent. Confirm all five with `aws bedrock list-foundation-models --region eu-west-2` and one real call each before any ID enters the cell config. |
| AWS default Sonnet 4.6 quota 3M TPM | NOT CHECKED | Moot: AWS agreed 20M tokens / 40,000 requests a minute on 9 Nov. Open: is it **weighted**? |
| Supabase ceilings 160 (Large) / 380 (2XL) | UNCONFIRMED | Only Nano/Micro found. https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits |
| Azure Layout about $10 per 1,000 pages | UNCONFIRMED | `docs/research/background.md`: £7.63 Layout vs £1.14 Read per 1,000. |
| Bedrock Provisioned Throughput (model units) for Sonnet 4.6 or Haiku 5.5 | Not offered: the supported-models list names no current Anthropic model in any region, and none in London (checked 31 Dec 2026; agrees with ADR 0047) | Rules out "buy model units" as the fix. |
| Bedrock **Reserved** service tier (a different product: reserved input and output TPM, minimum 100k in / 10k out, 1- or 3-month term, overflow to Standard, enabled at account level by the AWS account team) | The Sonnet 4.6 card lists it as supported; the Haiku 5.5 card lists Standard only. Neither card says whether it applies to the London bare ID. (Checked 31 Dec 2026, raised by ChatGPT's v4 review.) | A possible capacity floor for lane 2 only, if AWS confirms it for London and our account. Not for lane 1. Added to C1. |

## A5. The audit's recommendations we reject, and why

| Recommendation | Why not |
|---|---|
| Redis/Valkey token bucket for rate limiting | A new stateful service on compute that ADR 0021 says holds no data at rest. The Postgres limiter's cost is 12 round trips per page (claim 3); one SQL function that locks, counts, grants and records in a single statement removes most of it. |
| Word ranges instead of word-ID arrays | Ranges cross columns and table cells and break rule 2. Arrays stay. |
| Copy detection before OCR by raster hash | A skipped page has no words to cite. Phash after render may flag candidates; confirmation and skipping happen after OCR. |
| 256-page OCR chunks, 2,000-page Azure requests | Delays the first extraction by minutes, the opposite of the audit's own event-driven goal. 16 to 32 pages per request, if multi-page requests at all. |
| Raise Bedrock concurrency further as the main lever | Quota is the limit; concurrency only matters once output tokens per page fall. |
| 10-page Bedrock batches | About 23,000 output tokens at about 87 tokens/s is about 268 s, longer than the whole budget. |

---

# Part B. The plan we propose

## B1. Principle

**The model points, the server reads, and the expensive model is called only when cheaper
evidence says it is needed. The expert opens the case while reading continues.**

Four consequences:

1. No page waits for every other page. The pipeline is a stream of page events.
2. No model writes a value. It names a fact kind, a field key and the word IDs; the server
   builds the value from the OCR words it already holds, which is also how rule 2 is
   verified today.
3. No human decides which pages are hard. A cheap model goes first; server-side checks
   decide which pages escalate.
4. Recall is closed-loop. A deterministic sweep finds plausible facts nobody cited and asks
   a short targeted question about them, on every page, template-free.

Nothing here needs a layout, a practice system or a hospital template to be known in
advance. Every mechanism works on a page nobody has seen before.

## B2. Targets (4,000-page bundle, one at a time, London)

| Milestone | Today (ADR 0047, scaled) | `upload-speed-plan.md` as written | This plan |
|---|---|---|---|
| Expert can open the case and turn pages | hours | 15 to 20 min | **target**: P95 at or under 90 s at 1k and 4k pages; reported at 10k |
| First facts visible | hours | 15 to 20 min | **modelled**: about 2 min |
| Every page extracted and checked | hours | 15 to 20 min | **target**: P95 under 300 s at 1k and 4k pages, one bundle, and at 5 concurrent 4k bundles; at 50 concurrent bundles (spec C3) the queue and wait estimate of ADR 0037 apply and the time is reported; 10k is outside the 4,000-page cap (spec C1) and is reported only |
| Cost per 1,000 pages | about £45 | about £28 | **modelled**: about £16 at 30% escalation, £23 at 70% (B8) |
| Fact recall (eval corpus) | 81.9% (measured) | 90% gate | **target** 95%, gate 90% |
| Precision | not established | 95% gate | gate 95%, measured per lane |

Every "this plan" figure is a **target** or **modelled**; none is a measurement. Section
B9 says how each is measured, and each number carries its label where it stands, not only
here. The spec's own requirement is looser: P2 is 4,000 pages in 75 minutes at P90.

## B3. The six parts

### Part 1. Point, don't write

**Today.** The schema asks for `value` ("the shortest run of the page's own words, copied
exactly") and `word_ids` for every fact, reference and action (claim 20). The server then
rebuilds the value from the words to check they match (rule 2). The written value is
roughly half the output tokens, and on Bedrock output is weighted 5x against quota.

**Change.** The model returns a **fact** as `{kind, entry_anchor, fields: [{field, word_ids}]}`
plus a `record_anchor` and the short `reason` labels already allowed. Nothing else
changes in the shape: a prescription is still one fact with drug, dose, frequency and
date as fields, each field with its own word IDs. Two anchors tie it to the page: the
`entry_anchor` (first word ID of the consultation or document entry it belongs to) and
the `record_anchor` (first word ID of the row, line or sentence this particular
occurrence sits in). Where the OCR layout gives rows or lines, the server offers their
first word IDs as the candidate anchors and the model picks one, so the same occurrence
gets the same anchor from any lane. What goes is the written `value`. The server builds each field's value
from its `word_ids` with the same normalisation it uses today to verify. Exceptions, kept
as `value`: handwriting (the prompt already allows word-for-word copying), and any field
whose pack definition says the value is not a span (today none).

Grouping is kept on purpose. Pointing at the right words is only half the task; attaching
the dose to the right drug and the result to the right test is the other half, and that is
where ungrouped word pointers would lose exactly what a records expert needs.

**Why it is safe for rule 2.** Provenance becomes stricter: there is no written value that
could disagree with the cited words. The refusal path that today rejects a value not found
in the words becomes a rejection of word IDs that do not form a plausible span for the
field type (a date field whose words are not date-like, a dose with no number), which the
pack's field types already describe. A field-type check proves the span is **well formed**,
not that it is the **right** span: the wrong date on the page is still a date. Clinical
correctness is measured only by the eval corpus and by the expert's verification, as
today.

**Risk.** The repetition may be helping the model: writing the value may make it pick the
word IDs more carefully. This is measured as a three-arm ablation on the eval corpus
(B9, run 2): (a) today's `value` plus `word_ids`; (b) `word_ids` only; (c) `word_ids` plus
an optional short normalised value the server ignores. Scored on fact recall, precision and
**field association** (right field attached to the right fact), per fact kind. If (b)
loses on a kind, that kind keeps `value` (or takes (c)); the decision is per kind, not
all-or-nothing.

**Expected effect (modelled).** Output tokens per page from about 2,300 to about 1,100.
Weighted quota per 4,000 pages from about 46M to about 22M. Longest call halves.

### Part 2. Cheap first, escalate on evidence

**Today.** Every page goes to Sonnet (direct) or to the one Bedrock model, 3 or 10 pages
per call. The only routing is the per-page re-ask on thin coverage (claim 18).

**Change.** A lane router, driven only by server-side verification results:

| Lane | Model (London in-region bare ID, A4) | Who goes there | Bedrock quota | Burndown |
|---|---|---|---|---|
| 0 | none: deterministic blank, cover and separator-sheet detector (word count, image cover, pack cover-sheet vocabulary) | every page, first; a page it marks as empty is shown as such and goes to no model | none | none |
| 1 | **Haiku 5.5**, `anthropic.claude-haiku-5-5` | every other page, first | its own | 10x |
| 2 | **Sonnet 4.6**, `anthropic.claude-sonnet-4-6` | pages whose lane-1 answer fails a check; the blind sample | its own | 5x |
| 3 | **Opus 4.6**, `anthropic.claude-opus-4-6-v1`, **page picture** | handwriting pages whose lane-2 answer fails a check, **only with a `MaskedImage`** (rule 7); absent until the visual redaction is proven on handwriting | its own | 5x |

Lane 3 is conditional for a reason ChatGPT's review put well: sending the **same OCR
text** to a bigger model cannot recover handwriting the OCR already lost. Only a picture
can, and a picture goes to a model only through `mask.py` with identifiers painted out, and
is not sent if the masking is unsure. Until that is shown to work on handwritten pages,
lane 3 does not exist and handwriting pages that fail lane 2 are shown to the expert as
unresolved.

Checks that fail a page out of a lane (all exist today or are in Part 4):
provenance rejection rate above a threshold; coverage below the floor (`coverage.py`);
refusals on a page the sweep says has candidate regions; the sweep leaving candidates the
lane could not resolve; truncated output; schema violations; and a **risk list** from the
pack: a page whose cited facts, **or whose sweep candidates** (Part 3), include kinds the
pack marks as high-stakes (prescriptions, abnormal results, referrals, clinical actions)
is escalated for a second look even when every check passes, at a rate tuned in run 3.
The risk signal reads the page's words as well as the lane's answer, so a prescription the
lane missed entirely can still trip it. No check looks at layout, practice system or
document type.

**Quality assurance of the cheap lane.** An independent, stratified random sample of
lane-1 pages that **passed** every check (stratified by fact kind and by page type as the
sweep sees it, with rare high-stakes kinds over-sampled) is re-run blind on lane 2.
Disagreement marks a page for **adjudication**, it is not itself the verdict: Sonnet is
not ground truth and both models can share a mistake, so lane 1's silent error rate is
estimated from an expert-labelled sample of the disagreements and of a slice of the
agreements. The sample rate is configurable with a minimum size per kind and a stated
confidence interval (ADR 0049). A kind whose adjudicated error exceeds the per-lane
precision gate is added to the risk list, so the router learns from evidence, not from
assumptions about which pages are easy.

**Why.** Separate quotas instead of one (the config already has
`BEDROCK_OVERFLOW_MODEL_IDS` for the plumbing, claim 32); Haiku 5.5 is cheaper per token
and faster; Sonnet's quota is spent only on pages that proved hard. If lane 1's recall on
this task turns out poor, the router sends more pages up and the design degrades to
today's, not below it. If Haiku 5.5 fails run 3, lane 1 becomes Sonnet 4.6 and lane 2
Opus 4.6 (text), and Part 1 alone still halves quota.

**Rule 5.** All IDs are London in-region bare IDs, validated by the existing regex that
refuses `eu.`, `global.` and ARNs. The Mantle endpoint and Ireland are not options (A4).

**Model lifecycle.** Haiku 5.5's stated earliest EOL is Oct 2027, Sonnet 4.6's Feb 2027,
Opus 4.6's Feb 2027. Each lane's ID is config, each lane has its own eval row, and a model
change is a config change plus a re-run of run 3 for that lane. A 5.x replacement for a
4.x lane doubles that lane's weighted quota (B7). Because Sonnet 4.6's earliest EOL is
only weeks after this plan's step 6, **Sonnet 5.5** (London in-region, A4) is evaluated
as the lane-2 replacement in parallel with run 3, through the same eval and capacity
tests, since its price and 10x weighting differ.

**Risk.** Pages that pass lane 1's checks with a wrong but well-cited fact. Precision is
therefore measured per lane (B9), the precision gate applies to each lane, not to the
blend, and the blind sample above is the instrument. The larger risk is the **silent
miss**: lane 1 extracts nine of ten results on a page, every one well cited, coverage
healthy, the tenth's words swallowed into a neighbour's citation. No check fires and
Sonnet never sees the page. The blind sample estimates how often this happens; it does not
prevent it. Whether the router can see the misses this corpus actually produces is
measured before run 3, from recorded data (step 0.1, **router observability**).

### Part 3. The recall sweep

**Today.** Recall is 81.9% on the eval corpus. A missed fact is silent unless coverage on
the whole page is thin.

**Change.** After any lane answers a page, a deterministic sweep (no model) lists
**candidate regions**: runs of words that look like facts and are cited by nothing. The
classes, all generic and all fed by the pack (rule 11):

- date-like tokens in any pack calendar format;
- numbers with a unit, a reference range or a flag such as high or low (result rows);
- runs matching the pack's drug, investigation and procedure vocabularies;
- prescription-like runs: a vocabulary match near a dose number and a frequency token;
- clinical action phrases from the pack's verb list (refer, review, repeat, stop, start);
- referral and correspondence markers (a specialty or department word near a date);
- measurements (a number with a body-measurement unit);
- allergy and alert markers from the pack vocabulary;
- lines whose OCR confidence is low or that the text layer flags as handwriting;
- table rows where siblings were cited and this row was not (a column omission);
- and, because many facts that matter to a breach-of-duty question carry no number, date
  or drug name, **narrative classes** matched by pack vocabulary and sentence-level
  patterns: symptoms and presenting complaints; diagnoses and problems (working,
  confirmed, differential, comorbidity); examination findings, including negatives ("no
  focal deficit"); history (family, smoking, alcohol, previous episodes); treatment
  decisions (started, stopped, declined, contraindicated, changed); safety-netting and
  return advice; consent, preferences and capacity statements; hospital events
  (admission reason, discharge diagnosis, operation, complication); pathology,
  microbiology, radiology and ECG conclusions; follow-up and outstanding items (pending
  result, review booked, result needing action).

The main sources of false candidates, in the order we expect them: date-like and numeric
tokens that are administrative (telephone and reference numbers, postcodes, appointment
times, ages, page numbers); drug names in a historical list, an allergy record or a
discussion rather than a prescription; a flood of low-confidence words on a poor scan,
so low-confidence regions count only when they sit near clinical vocabulary; action verbs
in ordinary narrative; and headings and table furniture (labels, totals, repeated
headers, empty cells). The miss profile (step 0) ranks these for real. Narrative
vocabulary is the worst of them: "pneumonia" appears negated, suspected, historical, in
a family history and confirmed today. The sweep suppresses none of these; it attaches
**context features** to each candidate (polarity: stated or negated; temporality:
current, historical or planned; attribution: the patient, a relative, a quoted third
party; and for actions: requested, done, declined, considered, not indicated), so that
the lane's question classifies the candidate instead of guessing, and the eval can slice
false candidates by feature.

**Cited is not captured.** A missed fact can leave no uncited words: the model cites a
whole result row but attaches the value to the wrong test, or extracts one of three
actions in a consultation and cites the paragraph. The sweep therefore also runs
**structural completeness checks**, deterministic and pack-driven: every populated result
row has a result fact with a test-to-value association; every prescription-like row has
its mandatory fields; a multi-item medication list has no populated row without a fact;
a consultation entry with several distinct **action-target pairs** has an action fact
for each (pairs, not verbs: "arrange bloods, review the result and contact the patient"
may be one plan or three actions, and the pack's action vocabulary decides); and the
medication-list check counts prescription rows only, never allergy or past-medication
rows. A failed check is a candidate region like any other.

Candidates are **ranked** by field-type confidence and sent in **bounded batches**, best
first, as one short question per page to the model that answered the page: "for each
region, is there a fact here; if so, kind, fields and word IDs". The batch size is a
threshold, not a silent cap: if candidates remain after the batch and the lane's
disagreement rate on that page is high, the page escalates (Part 2) and the next lane sees
the remaining candidates. Nothing is dropped unseen; what the last lane could not resolve
becomes the page's **`unresolved_regions`**: word IDs and a reason label only (rule 1).
The reader wording is decided in ADR 0050 with one expert and is not "could not read";
the working phrase is "parts of this page to check yourself".

**Why it is template-free.** The classes are generic; the vocabularies, calendars and
verb lists come from the pack. Nothing knows a layout.

**Cost.** A few hundred output tokens per page that had candidates, not a re-run.

**How it is measured.** On a **frozen, adjudicated miss set**: the 773 recorded misses,
re-checked against the gold fixtures first, with annotation errors removed before
anything is counted. Sweep recall = misses the sweep flagged as a candidate over all
misses. **Detector precision** = candidates an adjudicator confirms as real facts over
candidates evaluated, and separately the **model confirmation rate** = candidates the
lane confirmed over candidates asked, because a model confirming its own candidate is not
evidence that the candidate was real. **Sweep recovery** = misses that ended as correct,
provenance-passing facts, matched on gold identity and field association (not word
overlap) and **attributed to the sweep call that produced them** (a fact an unrelated
retry found does not count), over all misses: flagging 60% of misses and recovering half
of those is a 30-point gain, not 60. Also reported: unresolved regions per 1,000 pages,
split into regions that yielded a fact, regions closed as no fact, illegible, duplicate or
struck, and regions left as a disclosed limitation, because a recall gain that hands the
expert 150 extra things to inspect per bundle is not a gain. All per fact kind. No recall
claim rests on sweep recall alone.

**Expected effect.** Unknown until step 0 says how many of the 773 misses have a candidate
on the page. If most do, this is the biggest accuracy lever we have.

### Part 4. Merge, never replace, and persist per page

**Today.** A re-ask replaces the first answer (claims 17, 18), with a "wider entries"
exception that lets entry coverage stand in for fact coverage. Writes are one transaction
per `_extract` run (claim 24).

**Change.** Merge rules, written as tests on recorded answers first:

1. **Identity is structural, not an overlap score.** The server first segments each page
   deterministically into **occurrences**: a table row, a line, or a clause of a
   sentence, each with an `occurrence_id` and its first word ID as the `record_anchor`.
   The model picks an occurrence from the offered list and never invents one; a sentence
   holding two instructions ("morphine 10 mg for breakthrough pain, and morphine 10 mg
   before dressing") is two occurrences. Two facts are the same record when their kind
   matches, their occurrence is the same (the `entry_anchor` alone is **not** enough,
   because one consultation can hold "restart apixaban" and "hold apixaban" or two HbA1c
   results; a whole row or sentence is not enough either, for the reason just given),
   and their **identity-defining fields** have equal server-built normalised values. The
   pack names the identity-defining fields per kind, separately from the fields a fact
   needs to be complete. Starting lists, for the pack to fix (ADR 0049 open question 7):
   prescription: drug, strength, route, dose, frequency, date or status, indication where
   stated, and new, repeat or restarted; result: investigation, value, unit, specimen
   date, and specimen or site and sequence number where the report gives them; action:
   action, target, occurrence, due or timing, and new or continuing; diagnosis:
   diagnosis, entry, date, and status (current or historical, confirmed or suspected);
   examination finding: system, finding, occurrence; hospital event: event type, date,
   sequence. A field absent on both sides is not compared; one present on both must be
   equal. Word-ID overlap is used only to **find candidates** for
   comparison, never to decide identity. If an identity-defining field is missing on
   either side, the two are **not** merged: they are kept as a `possible_duplicate` pair
   for the expert, never collapsed. OCR differences are never "corrected" to force a
   match. A record that continues across a page break is linked by a continuation rule
   (same entry anchor on the previous page, no new entry heading between), not split or
   merged by anchor alone. (ChatGPT's v2 review gave the counter-examples that broke the
   overlap rule; its v3 review gave the ones that break an entry-level anchor: two
   medication events in one entry, two results of one test, same drug with a different
   route, a diagnosis recorded as history and as assessment; and the ones that split one
   fact: paragraph versus sentence anchors, wrapped table rows, a mandatory field found
   only on the retry. Its v4 review added the pairs that break a row-level anchor without
   occurrences and status fields: two identical regimens with different indications in
   one sentence, two specimens of one investigation with equal values, "repeat U&E today
   and in one week", a condition recorded as history and as current assessment on one
   line; and the splits: a prescription over two OCR rows, an abbreviation against a full
   test name, a specimen date found by only one answer. Each is a test on recorded answers
   in step 4.1.)
2. Same record from two answers: keep the fields that pass provenance; where both pass
   with equal values, keep the earlier answer's word IDs and **retain the other span as
   alternate evidence** on the field; where both pass with **different** values, keep
   both as a **conflict** on the record, shown to the expert, never silently resolved,
   not citable until the expert resolves it, and the resolution recorded as an event.
3. A field that passed provenance is never dropped because a later answer lacked it.
4. Records with different identity are both kept, even if their words overlap.
5. Entry coverage never counts as fact coverage; the exception goes.
6. Refusals merge as refusals only if every answer refused the region.
7. A struck-through word drops the field it is in, not the whole fact (claim 30). If the
   struck field is mandatory for the kind, the fact is marked **incomplete** and is not
   citable until the expert resolves it.
8. Every merge is recorded with its source answer IDs for the eval to replay.

Persist per page in one transaction per OCR chunk with idempotent keys
`(page_id, stage, stage_version)`. The per-job asyncio lock goes.

### Part 5. One streaming pass and progressive readiness

**Today.** Four full-file downloads before page files exist; pages cut twice; three page
files written in sequence; steps strictly in order; the case opens after embeddings
(claims 7, 9, 14, 28).

**Change.**

- **The virus scan is the one barrier before parsing.** The file is downloaded once and
  streamed to ClamAV; nothing parses a byte until the verdict is clean. The stream is held
  in a bounded RAM buffer when the file fits, else re-read from S3 once (a second read of
  one object, not a second full pass of the pipeline). This is a security property and is
  not traded for speed. Four safeguards go with it:
  - *Same bytes.* The re-read must be the object that was scanned: the completed upload
    is immutable, the read pins the S3 version where versioning is on, and the re-read
    is checked against the whole-file SHA-256 and byte count recorded during the scan
    (never the ETag alone, which is not a SHA-256 for multipart uploads). A mismatch
    rejects the file and scans again.
  - *Archives and e-mails.* ClamAV inspects archive contents and attachments within set
    recursion and decompression limits. An encrypted archive, an unsupported attachment
    or an archive over the limits is **not** clean; a nested object the scanner did not
    inspect is scanned on its own before any parser opens it.
  - *Memory.* Buffers are bounded by the worker's actual memory, not by the 500 MB cap
    (ten 500 MB buffers are 5 GB); concurrent buffers are limited to what fits; patient
    content never spills to worker disk, and swap and core dumps are off on workers.
  - *Warm scanner.* ClamAV is woken when the upload **starts**, so its wake (the
    configured allowance is 120 s, `CLAMD_WAKE_S`; the real warm-up time and its success
    rate are unmeasured) overlaps the upload, not the scan; the alternative, keeping it warm, is the
    fallback if the pre-warm's success rate is poor. Opening the case early cannot
    overlap the wake, because nothing opens before the clean verdict. The 90-s target in
    B2 is measured from upload complete with the scanner warm, and the cold case is
    reported separately.
- After the clean verdict, one pass: cut, render, derive thumbnail, encrypt and write the
  three files concurrently, per 16-page window, with a warm sandbox pool on the worker
  (worker env split from the API's; pool 2 to 4, not lazy: a proposed setting until the
  Y5 CPU and memory measurement).
- Pages appear in the reader as they are cut: numbered, thumbnailed, text-layer searchable.
- Typed-layer pages go to the lanes as soon as the **copy decision** for the page is made;
  scanned pages go as each Azure result lands and the copy decision is made. The copy
  decision is deterministic (phash on the render, MinHash on the words, as today) and runs
  before AI dispatch so a confirmed copy never costs a model call. Rejected in A5 was
  copy detection **before OCR**; detection before **AI** is right.
- "Ready" becomes a per-page state (`cut`, `read`, `extracted`, `checked`) and the case
  opens at the first `cut` page. The reader shows pages still being read as such. Blind
  read (rule 3) already hides a page's facts until the expert has read it, so facts
  arriving behind the expert changes nothing the expert can see early (ADR 0047 made the
  same observation).
- The case carries a **richer internal state** for progress and operations (uploading,
  security check, pages available, reading, extracting, checking, ready, attention
  needed) while each page shows **one plain state** to the expert. "Ready" at case level
  means every page is `checked` or `failed` **and** the copies, gaps and missing-document
  checks have finished; the final check (S17) refuses to sign before that (ADR 0050).
- Embeddings run behind, and the pile sort refines as they land.
- The slot limiter collapses to one SQL function; polling every 2 s.
- Page-level encrypted word blob (one row per page) replaces one row per word, keyed
  `(page_id, index)` so `word_ids` stay stable. ADR needed; falls after Parts 1 to 4.

### Part 6. Layout learning within a bundle (accelerator, optional)

Not authored templates. Pages from the same printout within one bundle share line
geometry. Cluster pages by the shape of their OCR lines; extract the first page of a
cluster through the lanes; try the resulting field positions on the cluster's siblings
and keep only what passes provenance and the sweep. Anything that fails goes through the
lanes as normal. Learned per bundle, discarded with it, zero human work. If it never
matches, nothing is lost. **Deferred**: build last, only if step 0 shows many pages are
cluster siblings, and only ever to reuse **geometry** (where a field tends to sit), never
values. Every reused position still goes through provenance and the sweep like any other
answer.

### Long bet (not in this plan's scope). Our own in-region extraction model

When the adjudicated corpus reaches about 20,000 facts, fine-tune an open-weights model on
"point, don't write" and run it on a London GPU, memory only, with Claude lanes as the
escalation. No quota, pence per page. Needs its own spike and ADR. Recorded here so that
the corpus (B9) is built in a form that makes it possible.

## B4. How the audit's recommendations land in this plan

| Audit recommendation | Where |
|---|---|
| Page-event-driven pipeline, extraction as OCR returns | Part 5 |
| RAM-spool once for AV, digest, parse | Part 5 |
| Warm ClamAV, warm parser pool | Part 5: ClamAV is woken when the upload **starts**, so its wake overlaps the upload rather than the scan; nothing can open before the clean verdict, so "open early overlaps the wake" (v3) was wrong |
| Render once, thumbnail from render | already in code |
| Copy detection before AI | Part 5, after OCR |
| Multi-page Azure requests | Part 5, 16 to 32 pages, only if Y4 quota is refused |
| Previous-page context with page and word IDs | Part 4 input: 15 header words with IDs |
| Page-level encrypted word payload | Part 5, ADR first |
| Bulk writes, remove per-job lock, idempotent keys | Part 4 |
| Stage-specific worker pools | Part 5 |
| Redis token bucket | rejected; one SQL function instead |
| Per-bundle weighted fair scheduling | exists (oldest first); weighting deferred |
| Adaptive 3 to 5 pages per call, about 12,000 tokens | Part 2 (per lane); with Part 1 it is 5 pages comfortably |
| Compact generic schema, pack keys | Part 1 |
| Drop `printed_dates` | Part 1 (and step 1 now, free) |
| Drop repeated value text | Part 1, taken further |
| Explicit word-ID arrays | kept |
| Bedrock structured outputs | deferred: supported on all three 4.6/4.5 models (A4), but the 12-optional and 16-union property limits do not fit the 72-nullable-field strict schema, and truncation still breaks JSON. Revisit once Part 1 shrinks the schema |
| 10-step verification order | Parts 2 to 4 |
| Batch missing-document resolution, deterministic first | step 3 below |
| Merge rules, per-page persist, entry vs fact coverage, `uncertain_regions`, row geometry, field-level strike-through, short-page flag | Parts 3 and 4 |
| Fact-opportunity detector | Part 3, made into the sweep |
| Diagnose the 773 misses first | step 0 |
| Evaluation at 20 bundles / 20,000 facts, bootstrap by bundle, 7 gates | B9 |

## B5. What this plan deliberately does not do

- Authored layout templates per practice system or hospital: impossible to cover every
  letter in the country; Part 6 learns within a bundle instead and depends on nothing.
- Bedrock batch inference: half price, hours of latency.
- Provisioned Throughput (model units): not offered for these models anywhere (ADR 0047,
  A4). The Reserved service tier is a separate product, listed on the Sonnet 4.6 card but
  not Haiku 5.5's; it is a C1 question for AWS, not a plan assumption.
- Cross-region or direct API for real data: rule 5.
- A second model voting on every page: doubles cost for a small gain; the sweep is the
  targeted form of a second look.
- Product logic in the browser (pre-splitting, pre-OCR): rule 4.

## B6. Order of work

The first three deliverables, in this order, decide whether the rest is worth building:
**(1) the 773-miss diagnosis with the router-observability matrix** (step 0.1), **(2) the
point-only ablation** (step 5, run 2),
**(3) the cheap-lane routing proof** (step 5, run 3, with per-lane precision and the
escalation rate). Nothing in steps 6 and 7 starts before all three have numbers.

### Step 0. Measure and diagnose (no model spend, this week)

1. **Classify the 773 missed facts** on the recorded 900-page run. For each: the model never
   named it; named it but failed provenance; dropped by strike-through; replaced by a
   later answer; dropped by the coverage retry; page skipped as a copy; truncated output;
   and, separately, **whether a fact-like token for it exists on the page** (would the
   sweep have found it) and **whether the page is a cluster sibling** (would Part 6 have
   helped). Output: `evals/miss-profile.md` with counts.
   Then, for each miss, **would the v4 router have seen it?** Score every escalation
   signal against the recorded answer: provenance rejection; coverage below the floor; a
   refusal on a region the gold says holds a fact; the expected words cited by nothing
   (sweep); the words cited but attached to the wrong fact or field (wrong association);
   a populated result or medication row without a fact (structural check); a
   narrative-class candidate; a high-stakes kind visible in the page words (risk list);
   handwriting or low OCR confidence. The matrix in `evals/miss-profile.md` gives, per
   miss category and per fact kind, the count and whether any signal fires. **Router
   observability** = adjudicated misses that would trigger at least one escalation
   signal, over all adjudicated misses (annotation errors removed first). If the share is
   low, a better lane-1 model does not fix it, and the router changes before run 3 is
   approved. This deliverable is **mandatory before run 3** and costs nothing; it says
   whether the architecture can see the errors the current extraction already makes, not
   how Haiku 5.5 will perform.
2. **Measure the lane-0 share**: blank, cover and separator pages in the corpus, from the
   recorded word counts, so B7's lane-1 load can be scaled by it.
3. **Store per-stage timings** (job, stage, pages, ms, calls, tokens) rather than log lines.
4. **Founder Y2 and Y5**: the 39-page bundle on production with timings; worker CPU, memory
   and pool during it.

### Step 1. Free changes (this week)

- 1.1 PR 471 as is.
- 1.2 Worker sandbox env split from the API's: pool 2 to 4, not lazy, idle 0.
- 1.3 Drop `printed_dates` from the schema.
- 1.4 Bedrock pages per call 10 to 5, max output 16,000 to 12,000.
- 1.5 Cost guard multiple back toward 3 once 1.3 and 1.4 shrink variance.

### Step 2. Founder checks and vendor asks (parallel with 1)

C1 to C5 in Part C.

### Step 3. Small plumbing (weeks 2 to 3)

Reuse the Azure client; **Azure requests of 16 to 32 pages as the primary path** (one
Analyze transaction per window instead of per page; this is the lever against the 15 TPS
limit, and the quota ask in C1 is the backstop, not the other way round); write the three
page files concurrently and raise the S3 pool; identifiers off the main loop; cut once;
download once; browser lanes 3 to 6; references several pages at once with a deterministic
pre-pass; the limiter as one SQL function.

### Step 4. Point, sweep, merge, on recorded data (weeks 2 to 4, no spend)

- 4.1 Merge rules as tests on recorded answers; remove the "wider entries" exception.
- 4.2 The sweep's deterministic half, measured against the miss profile: how many of the
  773 would it have flagged.
- 4.3 Server-side value building from `word_ids` with pack field types, tested against the
  recorded values.
- 4.4 Previous-page header words sent with IDs and page number.
- 4.5 Bedrock prompt caching for system prompt and pack context.

### Step 5. Paid runs, each approved (weeks 4 to 6)

- Run 1: baseline on the current prompt, Sonnet, to refresh the 81.9%.
- Run 2: the three-arm Part 1 ablation on Sonnet. Gate: recall, precision and field
  association not lower than run 1, per kind.
- Run 3: Part 1 schema on the lane-1 model, same corpus, thinking setting and
  `max_tokens` pinned. Reports four rates separately: first-pass success, mandatory
  escalation (a check failed), QA escalation (risk list and blind sample) and sweep
  escalation, plus total lane-2 load; per-lane precision; tokens per second and P50/P95
  latency per lane for the B7 simulation. The blind stratified sample of lane-1 passes
  is re-run on lane 2, and the disagreements are **adjudicated against the gold corpus**,
  since Sonnet is not ground truth and both models can make the same mistake.
- Run 4: Parts 1 to 3 together (schema, lanes, sweep). Gate: recall at or above 90%,
  precision at or above 95% per lane.

### Step 6. Streaming pipeline and progressive readiness (weeks 5 to 10)

Part 5, behind a flag. ADR 0050 decided first. Measured by the stage timings on the
39-page and a 1,000-page synthetic bundle.

### Step 7. Word blob, layout learning, corpus growth (after)

ADR for the blob; Part 6 if the miss profile supports it; corpus to 5,000 then 20,000
facts; recall gate in `evals/run.py`.

## B7. Capacity arithmetic after Part 1 (modelled)

Inputs: about 1,100 output tokens per page after Part 1 (half of the measured 2,300),
about 1,500 input tokens per page, 3 minutes of model time, 5 pages per call, about 87
output tokens per second per call, 30% escalation. **Lane 1 sees every non-empty page**;
the 30% is the share that then gets a second, lane-2 call. (v3 of this document wrongly
gave lane 1 only 70% of the pages, confusing the pass rate with the workload; corrected
after ChatGPT's v3 review, Part D.) The lane-0 bypass share is unmeasured and taken as 0;
once measured, lane 1's figures scale by one minus that share and the escalation share is
taken of the pages lane 1 actually saw.

Raw tokens per minute, by lane:

| Pages | Lane 1 (100%) input / output | Lane 2 (30%) input / output |
|---|---|---|
| 1,000 | 0.50M / 0.37M | 0.15M / 0.11M |
| 4,000 | 2.0M / 1.47M | 0.6M / 0.44M |
| 10,000 | 5.0M / 3.67M | 1.5M / 1.1M |

Weighted against each lane's own TPM quota (Haiku 5.5 **10x**, Sonnet 4.6 5x); the
"with headroom" column adds 20%:

| Pages | Lane 1 weighted / min | Lane 1 with headroom | Lane 2 weighted / min | Sonnet-only (no lane 1) |
|---|---|---|---|---|
| 1,000 | 4.2M | 5.0M | 0.7M | 2.3M |
| 4,000 | 16.7M | 20.0M | 2.8M | 9.3M |
| 10,000 | 41.7M | 50.0M | 7.0M | 23.3M |

The two lanes draw on separate quota pools, so the columns are not added for any AWS
limit; added, they show that the design burns about twice the weighted tokens of
Sonnet-only (48.7M against 23.3M at 10,000 pages). That is the price of the 10x
burndown: the cheap lane buys **money and Sonnet's quota**, not total quota. Lane 2 is
far inside 20M at every size. **Lane 1 needs about 17M weighted a minute at 4,000 pages,
20M with headroom**, so even the supported bundle size depends on Haiku 5.5's London
quota, which is unknown (C1); the 20M TPM and 40,000 RPM agreed on 9 Nov are Sonnet's
and cannot be assumed to cover Haiku. The 10,000-page row is a scope change (the hard
cap is 4,000, claim 11, spec C1) and is here only to show the ceiling.

Requests per minute at 5 pages per call: lane 1 67 / 267 / 667, lane 2 20 / 80 / 200.

**Concurrency, two stages (corrected after ChatGPT's v4 review).** A 5-page call writes
about 5,500 output tokens, about 63 s at the assumed 87 tokens/s (a Sonnet direct-API
measurement from ADR 0047, not a Haiku 5.5 Bedrock figure). Lane 1 alone, 10,000 pages
in 180 s, is 2,000 calls times 63 s over 180 s, about **700 in flight on average** (280
at 4,000 pages). That is Little's law: an average, not a deadline. A call issued evenly
across the window and started at 170 s finishes at 233 s. The figures v3 gave for the
dependent case (1,080 lane-1 and 325 lane-2 calls in flight, each lane given 117 s) were
wrong: with 1,080 in flight and a 63-s service time, the second wave of lane-1 calls ends
at about 126 s, too late for a 63-s lane-2 call to finish by 180 s, and lane 2 cannot
spread its calls over 117 s when its work only arrives as lane 1 finishes. The one closed
form is the **simultaneous-dispatch bound**: every lane-1 call in flight at once (2,000 at
10,000 pages, 800 at 4,000) finishing at about 63 s, then every lane-2 call at once (600,
or 240) finishing at about 126 s, model time only. That is an upper bound on concurrency
and a lower bound on time, not a plan. A page-event implementation overlaps the lanes and
needs less, but how much less depends on the arrival pattern of Azure results and on
**repackaging**: 30% escalation from 5-page calls is about 1.5 escalated pages per call,
so lane 2 either waits to fill a 5-page call or sends partial ones, and that wait rule is
itself a parameter. **Nothing in this paragraph is a capacity requirement.** Before step 6
is approved, B9 gains a **discrete-event simulation** that is specified, not just fed:

- *Service times* per lane, as empirical samples from run 3, not P50 and P95 alone: time
  to first token, total duration, output tokens per second, input and output tokens
  including thinking tokens, P50/P90/P95/P99, throttle and timeout rates.
- *Batching rules*: how 5-page calls form, the maximum wait for a full one, how escalated
  pages are collected into lane-2 calls, whether partial calls go at once, how truncated
  and failed pages are retried, and whether sweep questions share a call or take their own.
- *Arrivals*: recorded Azure completion times from a scan-heavy and a typed bundle, not an
  average pages-per-second.
- *Routing*: mandatory, risk, sweep and QA escalations as separate, correlated streams (a
  poor scan makes whole runs of pages hard together; pages are not independent).
- *Admission*: each lane's TPM, RPM, tokens per day where the model card lists one,
  concurrency, initial and in-flight reservations, retry reservations, `max_tokens` by
  call type, cache-write and cache-read treatment, burst admission.
- *The rest of the clock*: scan, split, render, Azure completion, persistence, copies,
  gaps and missing documents, so the simulation is of the bundle, not of inference.
- *Outputs*: completion P50/P90/P95/P99; queue wait by lane; peak calls in flight; peak
  initial reservation; throttles; retries; cost per 1,000 pages; pages unfinished at the
  deadline.

The simulation is validated against the timed runs of step 6 before any number from it
sizes the limiter, the workers, the connection pool (Part 5) or a quota request.

**Reservation, not only average.** Bedrock reserves input tokens plus `max_tokens`
against TPM when a request starts, **unweighted**, and settles at the end to input plus
cache writes plus output times the burndown weight (A4). A 5-page Haiku call with 7,500
input tokens, 5,500 output tokens and `max_tokens` 12,000 reserves 19,500 at the start
and settles at 62,500: the weighting lands during and after generation, not at
admission. A generous `max_tokens` therefore throttles admission before a token is
produced, and the burndown page says so. The plan fixes, per lane and per call size:
`max_tokens`, the maximum initial reservation, the maximum aggregate in-flight
reservation, how a reservation is released on success, timeout and retry, the maximum
burst of admissions, the daily token quota where the model card lists one, and the
cache-write and cache-read shares. These are inputs to the simulation above, not a
separate configuration review. Each lane's thinking setting is pinned alongside its
prompt and schema (A4), or the 1,100-token estimate does not describe what the model
actually generates.

**Azure and the critical path.** 4,000 pages at 16 pages per request and 15 Analyze TPS
is 16.7 s of **submission**, not of reading: completion time, polling, result retrieval
and retries come on top. With 250 operations outstanding, polling each every 2 s is
125 Get requests a second, above the 50 TPS default, so polling honours `Retry-After`
and the 500 Get TPS ask in C1 stands. 16 and 32 pages per request are benchmarked
against each other, not chosen in advance: 32 halves the outstanding operations but
delays the first page event and widens the blast radius of a failed request. The
five-minute target needs a budget per stage, each a measured P95, which is the latency
deliverable in B9: scan; split and render; OCR **completion** per page; lane 1 queue
plus generation; lane 2 conditional completion; sweep; persistence and verification;
copies, gaps and missing documents. Pages visible is set by scan plus cut; all extracted
is set by whichever of Azure, lane 1 and lane 2 finishes last, so the three must be
sized together.

## B8. Cost (modelled, per 1,000 pages, UK prices as in `docs/research/background.md`)

| Item | Today | After Parts 1 to 3 |
|---|---|---|
| Azure Layout | about £7.60 | about £7.60 (Read at £1.14 if a paid trial shows reading order is not needed) |
| Model spend, lane 1 (Haiku 5.5, every page) | | about £0.60 |
| Model spend, lane 2 (Sonnet 4.6, escalated share) | | about £5.50 at 30%, £9.10 at 50%, £12.70 at 70% |
| Model spend, today's design (Sonnet, every page) | about £36 | |
| Sweep calls | 0 | about £1 |
| Other (S3, DB, compute) | about £1.50 | about £1 |
| Total | about £45 | **about £16 at 30% escalation, £19 at 50%, £23 at 70%; all unproven** |

The model lines use the London list prices confirmed in A4 (Haiku 5.5 $0.11 / $0.55,
Sonnet 4.6 regional $3.30 / $16.50 per million in and out), 1,500 in and 1,100 out per
page, every non-empty page through lane 1 and the escalated share through lane 2 as well
(escalated pages are paid **twice**, as ChatGPT's v2 review pointed out). Per 1,000 pages
that is about $0.77 for lane 1 plus $23.10 times the escalation share for lane 2: $7.70
at 30% (about £6), $12.30 at 50%, $16.90 at 70%. **The Sonnet escalation workload is the
main variable driver of model spend**; lane 1 is a rounding error. It is not the whole
bill: at 30% escalation Azure Layout (£7.60, an estimate until our UK South invoice
confirms it; Read at £1.14 likewise) costs more than Sonnet (£5.45), and the sweep (£1)
and infrastructure (£1) lines are an allowance and an allocation, not measurements. The
other drivers are the real output tokens on escalated pages (a dense results page is not
a cover sheet), sweep input and output, retries and partial calls, and the cache-read
share. So run 3 reports one number above the escalation rate: **Sonnet billed cost per
1,000 source pages**, including every mandatory, QA and sweep call and every retry,
alongside input, output, cache-write and cache-read tokens by lane; the three scenarios
are re-based on it. Three things the table leaves out until measured: the cache split (how many input tokens are
cache writes at $0.22 or $4.125 and how many reads at $0.011 or $0.33, which is why the
cache-write and cache-read shares are among the per-lane parameters in B7); the price our
account actually pays, which is only visible in Cost Explorer once a run has billed;
and thinking tokens, if a lane leaves adaptive thinking on (A4). Every "after" figure is
a model until run 3 reports real token counts. Read instead of Layout takes about £6.50
off every column. The 20M-fact long bet is what takes it under £5.

## B9. Evaluation and gates

Gates, all enforced in `evals/run.py` once decided (C4):

| Measure | Gate | Today |
|---|---|---|
| Fact recall | at or above 0.90 | 0.819, not gated |
| Fact precision, per lane and blended | at or above 0.95 | gated blended only |
| Source type | at or above 0.98 | gated |
| Provenance | every fact passes | gated |
| Unreadable pages | at most 5 points worse than before | gated |
| Per-kind recall: prescriptions, results, clinical actions | each at or above 0.90 | not measured per kind |
| Field association (right field on the right fact) | at or above 0.97 | not measured |
| Router recall: pages that needed escalation and got it | at or above 0.95, from the blind sample | not measured |
| Sweep recall on the gold misses | reported, target 0.60 after step 0 | not measured |
| Identifiers sent to AI (from `pii.py` audit fixtures) | zero | gated in core |
| Time to first use: pages visible | P95 at or under 90 s at 1k and 4k pages; reported at 10k | not measured |
| Time to complete: all pages `checked` | P95 under 300 s at 1k and 4k with one bundle and at 5 concurrent 4k bundles; reported at 50 concurrent (queue, ADR 0037) and at 10k (outside the cap) | not measured |
| Two-stage capacity simulation (B7) with measured per-lane latencies | run and reviewed before step 6 is approved | not built |
| Sweep recovery: gold misses that became verified facts, attributed to the sweep call, over all adjudicated gold misses | reported per kind; no recall claim rests on sweep recall alone | not measured |
| Router observability: recorded misses that would trigger at least one escalation signal, over all adjudicated misses (step 0.1) | reported per kind; **mandatory before run 3 is approved**; a low share changes the router before any paid run | not measured |
| Detector precision (adjudicated) and lane confirmation rate, reported separately | reported per kind | not measured |
| Sonnet billed cost per 1,000 source pages, every lane-2 call and retry included | reported from run 3; B8 re-based on it | modelled only |
| Unresolved regions per 1,000 pages, split by disposition (fact found, no fact, illegible, duplicate or struck, disclosed limitation) | reported; a ceiling set after run 4 | not measured |

Corpus: 900 pages / 4,272 facts today; to 5,000 pages before the first real bundle;
20,000 adjudicated facts before the long bet. Repeat runs (3) and bootstrap intervals
clustered by bundle once the corpus allows. Every paid run is approved by the founder
first (memory: no live eval spend in testing).

## B10. Risks

| Risk | Mitigation |
|---|---|
| Part 1 lowers recall because writing the value helped the model | Run 2 measures it before anything else depends on it; fallback keeps `value` for affected kinds |
| Haiku 5.5's recall is poor on this task | Router sends more to Sonnet; design degrades to today's, not below; if run 3 fails, lane 1 becomes Sonnet 4.6 and lane 2 Opus 4.6 |
| Haiku 5.5 passes checks with wrong, well-cited facts | Precision gated per lane; the blind stratified sample to lane 2 measures silent disagreement by kind and feeds the risk list |
| Haiku 5.5's London quota is small, or its 10x burndown makes lane 1 the bottleneck (about 17M weighted a minute at 4,000 pages, B7) | Lane 1's quota is its own; ask AWS for its TPM and RPM alongside Sonnet's (C1); Part 1 alone still halves Sonnet's load |
| Lane 1 misses a fact silently: the answer is well cited, coverage looks healthy, no check fires, Sonnet never sees the page | Router observability on the 773 recorded misses before run 3 (step 0.1); the risk list reads page words, not only extracted facts; structural completeness checks; the blind sample estimates what remains, it does not catch it |
| Haiku 5.5 is slower than the 87 tokens/s assumed from a Sonnet direct-API measurement, or its default thinking adds output tokens | Pin the thinking setting per lane (A4); measure tokens/s and latency samples in run 3; the B7 simulation uses measured service times |
| The escalated pages cannot finish inside the same window as lane 1 (two-stage latency, B7) | Simulation before step 6; the production RPM and concurrency limits are set from it, not from the single-stage figure |
| Escalation is far above 30% (checks, sweep, risk list, blind sample and retries add up) | Run 3 reports first-pass success, mandatory escalation, QA escalation and sweep escalation as four separate rates plus total lane-2 load |
| ClamAV is cold when the upload finishes | Pre-warm at upload start; keep-warm as fallback; cold and warm P95 both reported |
| A lane's model reaches end of life (Sonnet 4.6 and Opus 4.6 earliest Feb 2027, Haiku 5.5 Oct 2027) | IDs are config; per-lane eval rows; a replacement re-runs run 3 for that lane; a 5.x replacement doubles that lane's weighted quota (B7) |
| Bedrock, Azure or ClamAV is down or slow in London | Per-page `failed` state and retry, never a cross-region fallback (rule 5); the case stays open with the pages marked |
| Sweep floods the model with false regions | Ranked, bounded batches; tune on the miss profile; measure sweep precision in run 4 |
| The visual redaction for lane 3 cannot be proven safe on handwriting | Lane 3 stays absent; handwriting that fails lane 2 is shown as unresolved |
| Progressive readiness confuses a non-technical expert | ADR 0050 fixes the wording and the reader state; one state per page, plain words |
| Streaming pipeline is a large rewrite | Behind a flag; ships per part; old path remains |
| Word blob breaks the offline witness-box search | ADR before; `(page_id, index)` IDs are stable; search index rebuilt from the blob |

---

# Part C. Open questions and decisions

## C1. Founder checks

1. **Answered from the model cards (A4):** Sonnet 4.6, Opus 4.6 and Haiku 5.5 have London
   in-region bare IDs; Haiku 4.5 does not. Still to do: confirm with
   `aws bedrock list-foundation-models --region eu-west-2` and one real call per ID (the
   4.6 cards show N/A for the in-region endpoint URL). Read Haiku 5.5's London TPM and
   RPM from Service Quotas and ask AWS to raise them alongside Sonnet's if they are below
   the B7 need (about 17M weighted a minute at 4,000 pages). Its list price is confirmed
   (A4); what our account pays appears in Cost Explorer under the model provider after
   the first billed run.
2. Is the agreed 20M TPM weighted (after burndown) or raw, and is it Sonnet's alone? Also
   ask: tokens-per-day quotas per model, the burst (per-second) admission behaviour, and
   whether the Reserved service tier (A4) is available for Sonnet 4.6 on the London bare
   ID for our account, at what minimum and price. Reserved for Sonnet would floor lane 2;
   Haiku 5.5 has no such tier, so lane 1 stays on Standard regardless.
3. Azure: request 25 Analyze TPS and 500 Get TPS (Y4).
4. May `evals/run.py` gain a recall gate at 0.90 although it fails today?
5. How many paid runs for step 5 (four proposed), on which corpus size?
6. Supabase tier and `max_connections`; Railway plan.

## C2. Decision records drafted

- `docs/decisions/0049-escalation-by-verification.md`: the model policy. Point, don't
  write; cheap first, escalate on server-side checks; the recall sweep; merge rules.
- `docs/decisions/0050-progressive-case-readiness.md`: the product decision. The case
  opens when the first pages are cut; facts arrive behind the expert; per-page state and
  wording.

A third, for the page-level word blob, is written after step 4.

## C3. Questions for the reviewer of this document

1. Is there a reason the model writing the value out would help its word-ID selection
   enough to matter? Any published evidence either way?
2. Is a verification-driven router sound, or does it need a layout-blind classifier in
   front of lane 1 to avoid sending blank and cover pages to any model at all?
3. Is the sweep's region list (dates, numbers with units, vocabulary matches, heading
   runs) the right generic set, and what else should it hold for clinical records?
4. Merge rule 1 (same kind and more than half the word IDs overlap): where does it fail?
   **Answered in the v2 review** (Part D); the rule is replaced.
5. Is there a path to pence per page that does not go through our own model?

---

# Part D. ChatGPT's review of v2, and what changed

ChatGPT reviewed v2 of this document on 31 Dec 2026 and approved the direction but not the
implementation. Its vendor claims were checked against the AWS model cards (A4); its
amendments were taken or declined as follows.

## D1. Taken

| Its point | Where it landed |
|---|---|
| Keep fact grouping; per-field word IDs under a parent fact with an entry anchor; three-arm ablation; field-type checks prove shape, not clinical correctness | Part 1; ADR 0049 rule 1 |
| Blind stratified sample of lane-1 passes to lane 2, disagreement by kind; a pack risk list for high-stakes kinds | Part 2 |
| A text-only Opus lane cannot recover handwriting the OCR lost; make it conditional on a redacted page picture | Part 2 lane 3 |
| A deterministic blank and cover-page detector before any model | Part 2 lane 0 |
| Widen the sweep's classes; escalate unresolved candidates; ranked bounded batches, not a silent cap; rename to unresolved candidates with plainer reader wording; measure sweep recall on the gold misses | Part 3; ADR 0049 rule 3 |
| Replace the word-overlap identity rule with structural identity; keep conflicts as conflicts; a struck mandatory field makes the fact incomplete | Part 4; ADR 0049 rule 4 |
| ClamAV must finish before any parsing; copy decision before AI dispatch; case completion includes copies, gaps and missing documents; richer case states behind one plain state per page | Part 5; ADR 0050 |
| Defer Part 6; reuse geometry only | Part 6 |
| Separate input and output TPM, RPM at 5 pages per call, concurrency, two-stage latency, 10,000 pages is a scope change | B7 |
| v2 forgot escalated pages are paid twice; £19 was understated | B8 |
| Restore P95 under 300 s and the 1k/4k/10k and 1/5/50-bundle grid; separate time to first use; per-kind recall gates; field association; router recall; identifiers sent to AI zero | B2 and B9 |
| Multi-page Azure requests as the primary path, quota ask as backstop | B6 step 3 |
| Model lifecycle and endpoint failure as named risks | B10 |
| The 773 diagnosis, the ablation and the routing proof as the first three deliverables | B6 |

## D2. Declined or corrected

| Its point | Why not |
|---|---|
| "Haiku 4.5 can be used in London via the Mantle endpoint" | **False.** The Mantle endpoint is not offered in eu-west-2 and Haiku 4.5 has no in-region bare ID on `bedrock-runtime` (A4). The cheap lane is Haiku 5.5, which is in-region in London, at 10x burndown. |
| Ireland (eu-west-1) or an `eu.` profile as a fallback | Rule 5: another cell. Never. |
| Its cost check used Haiku 4.5 prices | Kept as the best available figure, marked unproven; Haiku 5.5 price is a founder check. |
| Redis token bucket, word ranges, copy detection before OCR, 256-page OCR chunks | Still rejected (A5). It did not re-raise them. |
| "Point, don't write" is a risk to be proven | Agreed, and it already was run 2; now a three-arm ablation per kind rather than a yes/no. |

---

# Part E. ChatGPT's review of v3, and what changed

ChatGPT reviewed v3 on 31 Dec 2026: architecture approved, implementation not yet, with
twelve amendments and a list of sixteen "assumptions dressed as facts". Its vendor claims
were checked against the Haiku 5.5 model card, the AWS price list for eu-west-2 and the
burndown page (A4, B8); its claims about our own documents were checked against the
files.

## E1. Taken

| Its point | Verified | Where it landed |
|---|---|---|
| B7 gave lane 1 only 70% of the pages; lane 1 sees 100%, so lane-1 load was understated by about 43% and 4,000 pages needs about 17M weighted a minute, 20M with headroom | True, our arithmetic error | B7 rebuilt; B10 risk; C1 |
| Two-stage latency: the escalated pages must finish inside the same window; the 700-in-flight figure was lane 1 alone; lane 2 at about 308 RPM exceeds the 200 RPM app limit; needs a simulation from measured latencies before approval | Arithmetic checked, holds under its stated worst case | B7, B9 |
| Bedrock reserves input plus `max_tokens` at request start; `max_tokens`, the reservation and cache shares must be per-lane parameters | Confirmed on the burndown page | B7; ADR 0049 |
| Haiku 5.5 has adaptive thinking on by default; pin it per lane | Confirmed on the model card | A4, B7, B10; ADR 0049 |
| Haiku 5.5 is Standard tier only, no batch, long-context tier over 100k, billed through AWS Marketplace | Confirmed on the model card | A4 |
| Haiku 5.5 price $0.11 / $0.55 and Sonnet 4.6 regional $3.30 / $16.50 with the cache rates; model spend about £6 per 1,000 pages at 30% escalation; cost is a function of escalation | Confirmed on the AWS price list for eu-west-2 (its "assets.claude.com rate card" URL did not resolve; the price list is the source we cite) | B8 |
| Entry-level identity merges distinct facts in one entry (two medication events, two results of one test); identity needs a record-occurrence anchor and pack-named identity fields; no merge on an incomplete identity; cross-page continuation rule; keep alternate spans | True of our v3 rule | Part 1, Part 4; ADR 0049 rules 1 and 4 |
| Conflicts need a UI and a resolution event, not only "shown to the expert" | Agreed | Part 4; ADR 0049; ADR 0050 |
| QA sample: Sonnet is not ground truth; disagreement marks a page for adjudication against expert labels; minimum sample size and confidence interval | Agreed | Part 2; ADR 0049 |
| Run 3 must report four escalation rates separately plus total Sonnet load | Agreed | B6 step 5 |
| Sweep: add narrative classes, structural completeness checks, a recovery metric (not only recall of flags), unresolved regions per 1,000 pages, a false-positive ranking | Agreed | Part 3; ADR 0049 rule 3 |
| ClamAV: opening early cannot overlap the wake, because nothing opens before the clean verdict; pre-warm at upload start; also TOCTOU on the S3 re-read, archive and attachment scanning, memory bounds, no disk spill | True, our logic error on the wake | Part 5, B4, B10; ADR 0050 |
| Azure: 16.7 s is submission time, not completion; polling at 250 outstanding exceeds 50 Get TPS; 16 vs 32 pages per request is a benchmark; the five-minute target needs a per-stage P95 budget | Agreed | B7, B9 |
| ADR 0050 contradicts itself on `failed` pages (sign blocked vs case ready); split processing-complete from report-signable; page state `read` collides with the expert's mark-as-read; late facts need an acknowledgement before citation; unresolved regions need a signing rule; failed pages need a terminal path; page numbers from the manifest | True of our text | ADR 0050 |
| Sonnet 4.6's EOL window is close to step 6; evaluate Sonnet 5.5 in parallel | Agreed | Part 2; ADR 0049 |
| Mark every unverified figure as such | Agreed | Evidence status in A1; "modelled" on B7 and B8 |

## E2. Declined or corrected

| Its point | Why not |
|---|---|
| "Your original specification required the five-minute P95 target across the requested bundle sizes", so 10,000 pages and 50 concurrent bundles must be **gated** at 300 s | Not what the spec says. `docs/spec/non-functional-requirements.md` P2 is 4,000 pages in **75 minutes** p90; C1 caps a bundle at 4,000 pages and 500 MB; C3 is 50 concurrent jobs per cell with the queue estimate of ADR 0037. The 300-s figure is this plan's own target, tighter than the spec by a factor of fifteen. 10,000 pages is outside the cap and is **reported**, not gated; 5 concurrent 4k bundles are gated; 50 concurrent is reported against the queue estimate (B2, B9). Raising the cap is the founder's scope decision, not a plan amendment. |
| `Status: proposed` with `Decided by: the founder` is contradictory | It is this repository's ADR header convention (see ADR 0047); "decided by" names who decides, and the status says they have not yet. Kept. |
| Keep ClamAV warm rather than pre-warm | The branch this plan sits on exists to let idle services sleep (cost). Pre-warm at upload start is tried first, with keep-warm as the fallback if the pre-warm's success rate is poor (Part 5). |
| Its "assets.claude.com Bedrock rate card of 2026-12-21" as the price source | The URL returns 404. The same numbers are on the AWS price list for eu-west-2, which is what A4 cites. Anthropic's first-party page shows Haiku 5.5 at $0.10 / $0.50 for global endpoints with a stated 10% regional premium, consistent with the London figures. |
| Treat "Bedrock reserves `max_tokens`" as unverified | Verified on the burndown page (A4); it is a documented fact, not an assumption. |

---

# Part F. ChatGPT's review of v4, verified and folded in

ChatGPT's fourth review approved the architecture and asked for B7 to be corrected before
approval, with four blockers: deadline-safe concurrency, occurrence identity, a router that
can see silent omissions, and an evidence trail for pages assessed by hand. Each claim was
checked against the three documents and, for the one new vendor claim, against the AWS
model cards on 31 Dec 2026.

## F1. Taken

| Amendment | Where it landed | Verified |
|---|---|---|
| The 700-in-flight figure is a Little's-law average, not a deadline-safe peak; the 1,080 and 325 worst-case figures were wrong because lane 2 cannot spread over 117 s when its work only arrives as lane 1 finishes | B7 rewritten: average named as such, old figures withdrawn with the reason, simultaneous-dispatch upper bound (200/60, 800/240, 2,000/600 at 1k/4k/10k) given as a bound not a plan, partial-batch repackaging named | Arithmetic re-done: 1,080 in flight at 63 s puts the second lane-1 wave at about 126 s, which leaves no 63-s lane-2 call room by 180 s |
| The simulation must be specified, not just fed | B7: service-time samples including thinking tokens and TTFT; batching and partial-flush rules; recorded Azure arrivals; correlated routing streams; admission with TPD, reservations and burst; the non-inference stages; the output list; validation against timed runs before any number sizes anything | n/a (plan content) |
| Lane 0 lowers the Haiku page count, not the first-pass success rate | Step 0 item 2 measures the lane-0 share from recorded word counts; B7 load is scaled by it | Agreed with the text of Part 2, which already defined lane 0 that way |
| Reservation is input plus unweighted `max_tokens` at admission; the weight lands at settlement | B7 reservation paragraph with the 19,500 versus 62,500 worked example; TPD, aggregate in-flight reservation, release on success, timeout and retry, burst limit added, and declared inputs to the simulation; same list in ADR 0049 quota policy | Burndown page (A4), checked in the v3 cycle |
| "Escalation decides the cost" is too strong: Azure exceeds Sonnet at 30% | B8 reworded to "main variable driver of model spend"; Azure, sweep and infrastructure lines labelled estimate or allowance; new run-3 metric: Sonnet billed cost per 1,000 source pages with tokens by lane; same in ADR 0049 Consequences | £7.60 Azure against £5.45 Sonnet at 30%, from the plan's own table |
| Identity needs an occurrence below the row or sentence, and more identity fields per kind | Part 4 rule 1 and ADR 0049 rules 1 and 4: deterministic server-side segmentation into occurrences with `occurrence_id`; the model picks one; identity field lists per kind extended (indication, new or repeat or restart, specimen or site, sequence number, due or timing, diagnosis status, exam system, event type); ChatGPT's test pairs added to step 4.1 | n/a (plan content) |
| Sweep candidates need polarity, temporality and attribution; action completeness by action-target pairs; medication lists exclude allergy rows; three separate measures on a frozen adjudicated miss set; attribution of recovery to the sweep call; the false-unresolved burden split by disposition | Part 3 and ADR 0049 rule 3 | n/a (plan content) |
| The router must detect silent misses from the page words, not only from extracted facts; measure router observability on the 773 misses before run 3 | Part 2 risk list reads page words and sweep candidates; step 0.1 gains the per-miss signal matrix and the router-observability metric, mandatory before run 3; B9 row; B10 risk; ADR 0049 rule 2 | n/a (plan content). The 773 misses and their recorded answers exist (ADR 0047) |
| Manual assessment of a failed page needs a recorded event, and a page checked by hand yields no citable facts without word IDs | ADR 0050 §4: assessment event (page, source hash, reviewer, time, scope, outcome, limitation text, references); the named expert must make it where the page is relied on; a page without verified OCR word IDs can be read and disclosed but not cited (rule 2 of AGENTS.md already says so; now stated for this path) | Consistent with AGENTS.md rule 2 and decision 0039 |
| The late-facts acknowledgement must be bound to the extraction revision and invalidated by later changes; regions need a disposition; signing needs a page manifest and an atomic check against an immutable processing revision | ADR 0050 §4 extended. The acknowledgement event and the per-region "looked at" record were **already in the v3 text** (§2 and open question 4); v4 adds the binding to a revision hash, the disposition vocabulary, the manifest and the atomic check | n/a (plan content) |
| Interface wording: drop "engine", separate OCR failure from extraction failure, plainer late-facts note, rename "assessed by hand", test with GPs | ADR 0050 §2 state table reworded; failure reason kept internally; Consequences names the glossary phrases to test | Checked against the glossary's plain-language rule; ChatGPT's own phrases were not used (F2) |
| Label every number inline as target, modelled, estimate or configured; 87 tokens/s is not a Haiku baseline | B2 rows and footer, B7 opening, B8, B10, Part 5 pool and `CLAMD_WAKE_S` lines | 87 tokens/s traced to ADR 0047: a Sonnet direct-API measurement |
| Reserved service tier may exist for Sonnet 4.6 in London | A4 gains a row distinguishing Reserved from Provisioned Throughput; B5 reworded; C1 item 2 asks AWS | Sonnet 4.6 card: Reserved supported, Standard only on Haiku 5.5, neither card region-specific; Provisioned Throughput list names no current Anthropic model |
| Per-lane TPD, initial reservation and burst limits | ADR 0049 rule 2 quota policy | Model cards list a tokens-per-day quota type; the account's values are a C1 check |

## F2. Declined or corrected

| ChatGPT said | Our position |
|---|---|
| Use "Waiting for text extraction" and "Items needing your review" in the interface | Substance taken, words not. "Text extraction" and "items" are jargon under the glossary's plain-language rule for GPs aged 50 to 60; ADR 0050 §2 uses "Waiting to be processed" and "Parts of this page to check yourself", to be tested with two or three GPs as ChatGPT also asked. |
| The ADR files were not supplied separately, so some ADR 0050 points may already exist | Correct, and several did: the acknowledgement event for late facts, the "Parts of this page to check yourself" state, the possible-duplicate resolution event and the per-region look record (open question 4) were in v3. F1 marks what v4 added to each. |
| Provisioned throughput "not offered in London" should say Reserved tier is supported | Half right. Provisioned Throughput (model units) is not offered for these models anywhere; that statement stands. The Reserved tier is a different product, listed for Sonnet 4.6 only, and the cards do not say which regions. Recorded as a C1 question, not as available capacity. |
| The 90-s target should not name 10k pages | Taken for the target itself (now 1k and 4k, reported at 10k), but the 10k column stays in B7 because it is a capacity exploration, labelled as such, not a commitment. |
| Treat the 20M TPM agreement as covering Haiku | Already an open C1 question in v3; unchanged. The plan assumes nothing about Haiku's quota until Service Quotas is read. |
| Consider Sonnet-only as the fallback if Haiku observability is poor | Already in B7 (Sonnet-only weighted figures) and B10. Router observability (step 0.1) is the trigger that would make it the plan, and that is now written down. |
