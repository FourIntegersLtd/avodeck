# Bundle upload and processing: full map, for performance analysis

> Out of date since pull request 471 went live on 31 December 2026: AI calls at once are now 50, not 4 (E3, sections 6 to 8). Use [chatgpt-audit-prompt.md](chatgpt-audit-prompt.md), which has the current pathway.

## 0. What we want from you

Our users upload a bundle of medical records (PDFs, images, zips, emails), typically 1,000 to 4,000 pages, at most 500 MB per file. From choosing the file to "bundle ready" it takes far too long. Please:

1. Rank the causes of slowness by expected time saved.
2. Say which constraints and default values below are not sensible, and give better values with the reasoning.
3. Propose changes to the architecture (overlap, parallelism, fewer passes over the data), keeping the constraints in section 2.
4. Say what we should measure first, and how.

You do not have the code. Everything here was read from it. "Fact" means read in code or config. "Estimate" means arithmetic on assumptions; we have not timed the live system for this document.

## 1. Architecture

- Browser: React/TypeScript, static files on Vercel.
- API: FastAPI (Python 3.12) on Railway, Amsterdam (europe-west4). The deploy files say 2 replicas x 2 uvicorn processes, but see section 8: they are not connected to the live services.
- Workers: the same Docker image, a separate Railway service consuming a Postgres job queue (Procrastinate).
- Database: Supabase Postgres, London.
- File storage: AWS S3 (boto3).
- OCR: Azure Document Intelligence, Layout model, UK South.
- LLM: Claude through AWS Bedrock in London, in-region model IDs only (currently Claude Sonnet 4.6, on demand). There is also a temporary switch to the direct Anthropic API for synthetic data only.
- Virus scan: ClamAV (clamd) as a private Railway service that may sleep when idle.
- All case data, including every file part, page image and every single OCR word, is encrypted in application code with a per-case key before it is stored.

So compute is in Amsterdam, while the database, storage and AI are in London: every query and every object request crosses that link.

## 2. Constraints a proposal must respect

- The browser talks only to our API. No direct or presigned S3 uploads, and no cloud SDKs in the browser. (We are interested if you think this is the main cost, but it is a deliberate security rule.)
- Data is stored and processed by AI in the UK only. No `global.*` or `eu.*` Bedrock inference profiles. Compute in Amsterdam holds no data at rest.
- Identifiers (name, date of birth, health number) are stripped before any LLM call.
- Every extracted fact must cite OCR word IDs on a numbered page, and the server rejects a value not found in those words.
- Page numbers are assigned once and never change. Duplicate pages are set aside, never deleted. Handwriting is never auto-corrected.
- No patient text in logs. Files must be virus scanned before they are processed.
- Jobs must be safe to retry (idempotent per step and per page).

## 3. The process, step by step

### Phase A: browser

A1. The user picks files. Several files are uploaded **one after another** (a `for` loop with `await`), never in parallel.

A2. For each file, a web worker computes the **SHA-256 of the whole file in a separate streaming pass** (8 MiB slices). **Nothing is sent until this finishes.**

A3. `POST /v1/cases/{case_id}/uploads` with `{filename, kind, sha256, size, append}` and an Idempotency-Key. The server checks access, a 500 MB size limit (500 x 1024 x 1024 bytes), a filename of at most 255 characters, and at most 20 open uploads per person.

A4. The file is cut into **8 MiB parts**, sent by **3 parallel lanes**. For each part the browser slices it, computes its SHA-256, and sends `PUT /v1/uploads/{id}/chunks/{n}` as `application/octet-stream` with an `X-Chunk-SHA256` header. A resume record (ids, size, hash, keys; no name or contents) is kept in localStorage.

A5. Retries: exponential back-off from 500 ms to 30 s with full jitter; give up after 5 minutes per operation; up to 3 "reopens".

### Phase B: API handling each part (fact)

B1. A short transaction: load the upload, check access, get the case key, then release the database connection.
B2. Read the **whole 8 MiB body into memory**, check its length and hash, encrypt it.
B3. **Put it to S3 (London) inside the request**, under `cases/{case}/uploads/{upload}/{n}`. The browser gets no answer until this finishes, so each lane waits for browser to Amsterdam, then Amsterdam to London, in series.
B4. A second transaction: load again, take a per-upload advisory lock, load a third time, append to the received-parts array and a JSON map of part hashes (rewriting a growing row each time).

### Phase C: completion and verification

C1. `POST /v1/uploads/{id}/complete {sha256}` checks all parts are there, queues a `finalize_upload` job and returns 202.
C2. The browser then waits on a server-sent-events stream for the job to move (timeout up to 5 minutes). The progress bar is capped at 99% until the server confirms.
C3. `finalize_upload` (interactive queue; **at most 2 verifications at once per worker process**) **downloads every part from S3 again, one at a time**, decrypts it, and re-hashes each part and the whole file.
C4. It inserts the document row, writes the audit log, and publishes an event that queues `scan_document` in the same transaction.

### Phase D: virus scan

D1. `scan_document` handles each unscanned document in turn. It **downloads and decrypts the whole file again**, one part at a time with no prefetch (each part has its own database transaction), and streams it to ClamAV.
D2. If ClamAV is asleep, the worker retries the connection with back-off for up to **120 s** (scan timeout 60 s).
D3. It then queues `process_bundle`.

### Phase E: `process_bundle`

By default this is **one job** running these stages **strictly one after another**, holding a per-case lock. No stage starts until the previous one has finished for every page.

**E1. Split**
- Only **1 split at a time per worker process**.
- The **whole document is downloaded and decrypted again** to a temp file, and its hash checked.
- The sandbox (a separate parser process) counts pages, converts non-PDFs and unpacks zips and emails. Page rows are inserted.
- To cut pages the **document is downloaded once more**. Pages are cut in windows of 16 per sandbox call, under a per-document lock (cutting one document is serial).
- Per page: render a **150 dpi JPEG (quality 80)** and a 200 px thumbnail in the sandbox; encrypt the page PDF, image and thumbnail; make **3 S3 PUTs one after another**; save the row. Up to 20 pages are in flight, but the sandbox pool limits actual rendering.

**E2. OCR** (per page, width 30)
- Read state (transaction), fetch the page PDF from S3, decrypt.
- Try the embedded text layer; if it is usable, no OCR.
- Otherwise take an **account-wide rate-limit slot** (global database advisory lock, polled every 0.5 s when waiting), then call Azure with **one page per request**.
- The Azure client **creates a new HTTP client per page** (new TCP and TLS handshake), submits, then **polls**, first after the `Retry-After` value or 1 s.
- If a scanned page is rotated, render and upload the pictures again.
- **Encrypt every word individually** and insert the word rows.
- Then a pass over all pages for name handling (width 6).

**E3. Extraction (LLM)**
- Starts only **after all OCR has finished**.
- Each page load decrypts every word one by one, then strips identifiers.
- **10 pages per call** on Bedrock (hard maximum 10), 16,000 maximum output tokens. Direct Anthropic: 3 pages per call, 32,000 tokens.
- Calls in flight: **3 on Bedrock**. On direct Anthropic the provider cap is 50, but the job can only reach **8** (database pool 10 minus 2 reserved).
- Every call first waits for a slot under a **requests-per-minute limit: default 5 for Bedrock**, 1,000 for Anthropic. The job shows "waiting for capacity".
- A page whose answer has no facts, low coverage or thin entries (floor 0.8) is **sent again on its own**: a second full call for that page.
- Truncated or empty answers split the batch and retry.
- **All writes are serialised by one lock.**
- Busy service: exponential back-off, then the job pauses and resumes later (pause delays grow, about 2 h in total).
- Calls are non-streaming `converse` run in a thread. We found **no prompt-cache marker in the Bedrock client** (the direct Anthropic client has one).

**E4. Sort and quarantine suggestions.** Decrypts all words of all pages again (width 6).

**E5. Duplicates.** Per page: fetch the thumbnail from S3, decrypt all words again, hash the picture in the sandbox; then compare likely pairs, loading words again.

**E6. Gaps** (code only) and **missing items**: for each page that refers to something elsewhere, **one LLM call per reference**, one after another within a page, 3 pages at a time. These share the same requests-per-minute limit.

**E7. Embeddings** for search: decrypts all words again; local model in batches of 32, run one batch after another.

**E8. Ready.** Only now is the case activated and the expert notified. The user can't use the bundle before every stage, including embeddings, is done. Relevance scoring is queued afterwards.

### Optional page batching (off by default)

`PIPELINE_BATCH_PAGES` defaults to **0 (off)**. When on, the parent splits, then child jobs of N pages do OCR, then (second phase) extraction and embedding; the parent then runs the sort, duplicates and missing items. `PIPELINE_BATCH_WINDOW` defaults to 2 batches at once, and each batch-mode job is capped at `(WORKER_DB_POOL_MAX - 2) // WORKER_CONCURRENCY` = **2** concurrent items. Our own notes say a single bundle is then slower per page (about 4 OCR pages in flight against about 8) unless the pool grows. Splitting is still one job, and there is still a barrier between the OCR and extraction phases.

## 4. Passes over the same data (fact)

One uploaded file is read in full about **6 times before page processing really starts**:

1. Browser hash pass
2. Upload (API reads each part and writes it to S3)
3. Finalize: download all parts and re-hash
4. Virus scan: download all parts and stream to ClamAV
5. Split: download the whole file
6. Page cutting: download the whole file again

Items 3 to 6 are each a full download plus decryption from London. Later, each page's words are decrypted up to about 4 or 5 times (extraction, sort/quarantine, duplicates, compare, embeddings).

## 5. All limits and defaults

These are the defaults in code. **Section 8 gives the live values, which override several of them.**

| Setting | Default | What it limits |
|---|---|---|
| Upload part size | 8 MiB | browser and API |
| Parallel part uploads | 3 | per file |
| Files uploaded at once | 1 | sequential loop |
| Maximum file size | 500 MB | |
| Maximum pages per document / bundle | 4,000 / 4,000 | |
| Maximum image pixels / frames | 100 M / 2,000 | |
| Maximum conversion input | 100 MiB | |
| Finalize verifications at once | 2 | per worker process |
| API rate limit | 600 per minute | per person per endpoint |
| `API_DB_POOL_MAX` | 10 (deploy file: 8) | per API process |
| API DB acquire timeout / max waiting / statement timeout | 2 s / 50 / 5 s | |
| `WORKER_CONCURRENCY` | 4 | jobs per worker process |
| `WORKER_DB_POOL_MAX` | 10 | worker database pool |
| `WORKER_QUEUE_POOL_MAX` | 4 | queue library pool |
| Queue pickup | polling every 1 s (LISTEN/NOTIFY off) | each job hop |
| Job heartbeat / stalled / attempts / retry wait | 10 s / 60 s / 3 / 5 s | |
| Job time limit | bulk 6 h, interactive 1 h | |
| S3 thread pool | **16 threads**, shared by all S3 calls in a process | |
| S3 connection pool | **botocore default, 10** (not overridden) | real S3 parallelism |
| S3 retries / connect / read timeout | 3 attempts / 10 s / 120 s | |
| Pipeline: general width (`CONCURRENCY`) | 3 | missing items, retries in a batch |
| Pipeline: `OCR_CONCURRENCY` | 30 | pages in OCR |
| Pipeline: `STORAGE_CONCURRENCY` | 20 | above the S3 pool of 10 to 16 |
| Pipeline: `DB_CONCURRENCY` | 6 | |
| Pipeline: CPU threads | min(8, cores) | |
| Splits at once | **1** | per worker process |
| Pages per cut window | 16 | |
| `SANDBOX_POOL_SIZE` | min(4, max(2, cores)) | parser processes: rendering, text layer, cutting |
| Sandbox timeout / memory / recycle | 120 s / 3,072 MB / every 500 uses | |
| `PIPELINE_BATCH_PAGES` | **0 (off)** | |
| `PIPELINE_BATCH_WINDOW` | 2 | |
| `BEDROCK_RPM_LIMIT` | **5** | model calls per minute, whole account, all cases |
| `BEDROCK_CONCURRENCY` | **3** | model calls in flight, whole account |
| `BEDROCK_MAX_OUTPUT_TOKENS` | 16,000 | |
| `AI_EXTRACTION_BATCH_SIZE` | 10 | pages per extraction call |
| `AI_ENTRY_COVERAGE_FLOOR` | 0.8 | triggers single-page re-asks |
| Bedrock connect / read timeout | 10 s / 300 s | |
| Cost guard | 3 x expected (4,000 tokens per page, minimum 100 pages) | |
| Direct Anthropic limits (if switched on) | 1,000 rpm, 50 in flight, 3 pages per call, 32,000 max tokens | |
| `AZURE_OCR_TPS` / `AZURE_OCR_CONCURRENCY` | 12 per second / 30 | our limiter; Azure's quota is taken to be 15 per second |
| Azure HTTP timeout / poll interval | 60 s / 1 s | |
| `CLAMD_TIMEOUT_S` / `CLAMD_WAKE_S` | 60 s / 120 s | |

## 6. Worked estimate: a 4,000-page, 500 MB scanned bundle (estimates)

- **Upload:** 63 parts. At a 20 Mbit/s uplink the transfer alone is about 3.5 minutes, plus the hashing pass, plus an S3 round trip in every part request.
- **Finalize, scan, two split downloads:** four more sequential reads of 500 MB, 63 parts each. At 0.3 to 1 s per part, that is about 1.5 to 4 minutes in total.
- **Split and render:** 12,000 S3 PUTs, three in series per page, and one parser process live. At 0.5 to 2 pages per second (assumed), 33 to 133 minutes.
- **OCR:** the limiter allows 4,000 pages in 5.6 minutes at best. With about 30 in flight at 5 to 10 s each, more like 11 to 22 minutes.
- **Extraction, live settings (direct Anthropic):** 3 pages per call, so 4,000 / 3 = **1,334 calls minimum**, with only **4 in flight** (database pool 6 minus 2). At 30 to 90 s per call (assumed) that is **2.8 to 8.3 hours**. For 1,000 pages (334 calls), 42 to 125 minutes. Re-asks add to this.
- **Extraction, if on Bedrock with code defaults:** 400 calls at 5 per minute = at least 80 minutes.
- **Missing items:** one call per reference, sharing the same 4 or fewer slots.
- **Sort, duplicates, embeddings:** unmeasured, several full passes.

Our targets are 1,000 pages in 20 minutes (p90) and 4,000 pages in 75 minutes (p90). On the live settings, extraction alone is likely to miss both.

## 7. Our suspects (please check, challenge and reorder)

1. **Only 4 LLM calls in flight, at 3 pages each** (live). The provider allows 50 and 1,000 per minute, but the job is capped by a database pool of 6. When we return to Bedrock, its limits (5 per minute by default, 200 and 50 set live, real granted quota unconfirmed) matter instead.
2. **Single-page re-asks**, which can multiply call count several times over.
3. **Strict stage barriers:** no overlap between split, OCR and extraction, though pages are independent until sort and duplicates.
4. **Small sandbox pool** (1 in the low-memory set-up) and one split at a time.
5. **Repeated full downloads** (section 4).
6. **Serial S3 work:** 3 PUTs per page in series, parts read one at a time, a connection pool of 10.
7. **Database pool of 10** capping effective parallelism, and one write lock in extraction.
8. **One OCR request per page with a new TLS connection**, plus a polling delay.
9. **Word-level encryption and repeated decryption** (perhaps 1 to 2 million words per bundle, estimated).
10. **Upload:** hash before send, 3 lanes, 8 MiB parts, sequential files, S3 write inside the request.
11. **"Ready" waits for everything**, including embeddings and missing items. Could pages be usable earlier?

## 8. Live settings (read from the Railway production dashboard)

| Setting | `worker` | `worker-interactive` | `api` |
|---|---|---|---|
| Replicas | 1 | 1 | 1 (sleeps when idle) |
| `WORKER_QUEUES` | interactive,bulk | interactive | |
| `WORKER_CONCURRENCY` | 4 | 2 | 4 (unused) |
| `WORKER_DB_POOL_MAX` / queue pool | 6 / 2 | **2** / 2 | API pool unset (10) |
| `SANDBOX_POOL_SIZE` / lazy / idle | **1** / on / 600 s | unset (default) | 1 / on / 600 s |

On all three: `AI_PRIMARY_PROVIDER=anthropic` (direct Anthropic API, synthetic data only, temporary), `BEDROCK_RPM_LIMIT=200`, `BEDROCK_CONCURRENCY=50`, `AI_COST_GUARD_MULTIPLE=6`. `PIPELINE_BATCH_PAGES`, `AI_EXTRACTION_BATCH_SIZE` and the Azure OCR limits are unset, so code defaults apply (batching off). The API runs one uvicorn process. ClamAV sleeps when idle, so the first scan waits for it to wake; the API also sleeps, so the first request is a cold start.

So live: direct Anthropic limits apply (1,000 per minute, 50 in flight, 3 pages per call, 32,000 max tokens), not the Bedrock ones. The deploy files in the repository do not match these services.

Still unknown: container CPU and memory, and any measured timing per stage.

## 9. Questions for you

1. Which three changes would you make first, and what speed-up do you expect from each for 1,000 and 4,000 pages?
2. How would you restructure processing into a streaming pipeline (page N can be extracted while page N+500 is still being split) while keeping retry safety, fixed page numbers and per-case ordering?
3. How can we keep one integrity check, one virus scan and one split while reading the file as few times as possible?
4. Is our database-polled global slot scheduler for the request-rate limit sensible? Would a token-aware limiter be better?
5. What instrumentation would you add to confirm where the time goes before changing anything?
