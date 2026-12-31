# Slice A (pipeline): pending

## Open
- [ ] 2026-10-17 Auth tests (~21) fail with auth_unavailable under concurrent load, pass alone — api/tests/http/test_foundation_auth_routes.py (checked 2026-10-18: still load-only; no retry helper found in api/tests/support)
- [ ] 2026-10-17 T-07c candidates chosen by code (bge-small not in the cell; RecordedEmbedder only) — api/app/core/ai/embed.py (checked 2026-10-18: cloud: needs bge-small in the cell; RecordedEmbedder only (core/ai/embed.py:31))
- [x] 2026-10-17 `facts.value` stored as plain text (not sealed) — sealed with the case key (0242, `core/contracts/fact_values.py`). After deploying, run `python -m app.features.pipeline.seal_values_cli` once per cell for older rows (docs/runbooks/railway.md)
- [ ] 2026-12-25 After the sealing job has finished in every cell: a migration that drops `facts.value` (and the code that still reads it). That migration must refuse to run while any plain value remains (`raise` if `exists (select 1 from app.facts where value is not null)`)
- [ ] 2026-12-25 Still plain and able to hold names: `facts.fields`; `fact_verifications.old_value` / `new_value` on rows written before 0242 (append-only, hash-chained); the quotes inside `citation_refs` (opinions, report sections, written answers, report changes)
- [ ] 2026-10-17 Synthetic data: 12 planted copies come before their originals; no wrong-patient or non-English page; actions_requested_of_clinician always empty; printed_dates have no word_ids; 63 expected facts unmatched — evals/generator/ (checked 2026-10-18: no commit addresses the generator items)
- [ ] 2026-10-17 Expected files regenerated on this machine; font metrics can shift planted page numbers between machines — evals/.../synthetic-mrs-a/expected/ (checked 2026-10-18: not addressable in code)
- [ ] 2026-10-17 avodeck-c DB restarted during runs 2 and 3 window (13:25Z), before ours; matches slice C session activity, not our script (guard pins project avodeck-a) — third time 13:34Z right after C commits at 13:31–13:33Z; C own resets (checked 2026-10-18: informational)
- [ ] 2026-10-17 Stage 2 (needs cloud accounts): real Azure OCR / Bedrock factories, clamd, bge-small, Bedrock batch, `make eval` baseline, staging run (checked 2026-10-18: cloud (stage 2)) (checked 2026-10-18: live clients built, PR #27; keys still needed)
- [ ] 2026-10-17 HEIC and .msg kept as exhibits; no POST /exhibits (uploads only) — api/app/features/pipeline/convert.py (checked 2026-10-18: founder decision; GET /exhibits only (router.py:362))
- [ ] 2026-10-17 Screens deferred: S08b "Need more time" line; S08 document provenance editing; S07 per-step page counts; bundle summary documents untyped in OpenAPI (local web type); S30 says "after a set time" (purge days not in CasePack) — web/src/capabilities/pipeline/ (checked 2026-10-18: S30 purge days now in CasePack (7b6f444); other deferred screens not re-checked)
- [ ] 2026-10-17 (founder audit) Bundle-ready email goes through the outbox stand-in, not Resend (stage 2) — api/app/core/notifications.py (checked 2026-10-18: cloud: Resend live)

## Done
- [x] 2026-10-18 (raised 2026-10-17) Gap thresholds are constants, not pack settings — api/app/features/pipeline/gaps.py (packs record_gaps; gaps.py:19, 7b6f444)
- [x] 2026-10-18 (raised 2026-10-17) Recordings give doc types not pack source keys; task-list recordings have no dates — evals/generator/recordings.py (efe8cfd, bd888cf)
- [x] 2026-10-18 (raised 2026-10-17) T-07b gets no previous-page header context — api/app/features/pipeline/extract.py (03c390b, 8788297)
- [x] 2026-10-18 (raised 2026-10-17) mypy fails on 36 errors in slice H close code from main (features/close/*, tests/*/test_close_*); A has none (fc071a8)
- [x] 2026-10-18 (raised 2026-10-17) Reviewer: sorted view dates pages by suggested-fact dates before the page is read (date only); check against rule 3 — router.py bundle_sorted (sorted view reads page_analysis.printed_dates only; repo.py:860, cb05cdf)
- [x] 2026-10-18 (raised 2026-10-17) Quarantine note wording not in a pack slot; deletion delay reuses quarantine_purge_days — features/pipeline/quarantine (7b6f444: pack request_notes (vocabulary.yaml:47), quarantine_purge_days (service.py:803))
- [x] 2026-10-18 (raised 2026-10-17) After quarantine purge: rejected-fact values remain, original document still holds the deleted pages — migration 0108/0109 area (4b22e00, 0115_pipeline_purge_leftovers.sql)
- [x] 2026-10-18 (raised 2026-10-17) No pack slot for translation-request wording (draft carries page ids/numbers only); pages read before language detection have no language — language.py (7b6f444, b6ae646)
- [x] 2026-10-18 (raised 2026-10-17) bundle_versions counts child documents (email attachments, zip parts) — features/pipeline/router.py (4b22e00)
- [x] 2026-10-18 (raised 2026-10-17) (founder audit) 900-page acceptance run is RUN_SLOW-gated, so default test runs and CI skip it — api/tests/repository/test_pipeline_acceptance.py (cb05cdf, .github/workflows/eval-nightly.yml:32)
- 2026-10-17 Rebased onto main (backup/A-before-main-rebase); foundation 0017/0018 renumbered 0019/0020; 0020 keeps the close actions; A tables in CASE_TABLES + PURGE_ORDER (0112).
- 2026-10-17 Embeddings (page_embeddings, 0113, stripped text only), GET bundle/sorted, named tests (reprocess model ID, handwriting never corrected), app.evals.run (exit 2, needs cloud accounts), brief boxes ticked.
- 2026-10-17 Verified: 1395 API passed, 14 slow passed, 178 web passed, check_spec, api-client. PR https://github.com/FourIntegersLtd/avodeck/pull/5 (rule bends listed there).
- 2026-10-17 Own local Supabase avodeck-a (563xx), conftest reads the port from `supabase status`.
- 2026-10-17 Foundation run 1 and 2 on this branch (deps, pdf, embed, scan, AnswerBook, pipeline + events contracts, 0017, 0018, packs, recordings generator, router mounted, page.review_duplicate).
- 2026-10-17 Increments 1–6 (split, text layer/OCR, T-07b extraction, dates, duplicates, gaps + missing): 119 pipeline tests + 14 slow 900-page tests green; full API suite 1023 passed.
- 2026-10-17 Migration 0018 ordering fixed (policy moved to 0105).
- 2026-10-17 check_red_green main passed for 37 commits after reordering the extract-test commit (backup/A-before-swap); only avodeck-a reset by it.
- 2026-10-17 Increments 7–12 (progress + bundle ready, summary/versions/provenance, append, instructing-party request, cancel/reprocess, quarantine + purge, replace, non-PDF inputs + exhibits, language flag, spec docs, api-client): 1152 API tests, lint, check-spec, check_red_green (67 commits) green.
- 2026-10-17 Screens S07, S08 (+copies), S08b, S30: 163 web unit, 10 Playwright (2 packs, axe, 52px/17px), lint, check-spec, verify-slice and check_red_green (75 commits) green.

- 2026-10-17 pack slots done (PR #9, slice/A-pack-slots): request_notes quarantine/translation, record_gaps, quarantine_purge_days in CasePack, typed Document. Left: evals/generator/recordings.py pack source keys.
- [ ] 2026-10-18 Flaky under CI coverage: web/src/capabilities/pipeline/AskInstructingParty.test.tsx 'shows the drafted email' (Records needed - Mrs A not found) failed once on #29 and once on #28, passes on rerun/locally

## 2026-10-22 dates at upload (branch slice/a-dates-at-upload)
- Century rule and line_above dates at ingest and repair; bundle anchor in core/contracts/fact_dates.py (one-line use in reader/timeline_date.py, slice B).
- line_above cites the unbroken run from the date to the fact (provenance contiguity), not only the date words.
- PROMPT_VERSION bumped to 2026-10-22.1. Docs (Phase 4) not touched. Eval rows: pages 28 and 70 already cover mid-line; none added.

## 2026-11-02 live extraction eval (parked by founder)
- [ ] 2026-11-02 PARKED: `make eval` extraction is a stub (api/app/evals/run.py prints "needs cloud accounts" and exits 2); it never calls a live model, so nothing has measured the "little or no extraction" flag (#204/#206) on real output. Build a small first version: run the pipeline on a 50-100 page sample of the synthetic bundle with live Bedrock + Azure DI, report precision against expected/ and the count of silent-empty / low_coverage pages (page numbers only, rule 6). Check the Bedrock/Azure keys still work first. Not worth a GitHub nightly: run it on the Mac.
- [x] 2026-11-02 generator is deterministic; committed expected files were stale. Fixed in #209: planted item 3 pinned at page 390, full regeneration, `make eval-check` replaces the nightly stale-data step. Hand-written expected/links.json and letters.json are NOT regenerated: re-check their page numbers against pages.json (doc_id + page_in_doc) after any regeneration.
- [x] 2026-11-02 900-page acceptance test brought up to date (dates may be printed/printed_century/line_above; no_facts/low_coverage no longer count against the cap of 9) in #210.
- [ ] 2026-11-02 the GitHub `eval-nightly` workflow has failed every night since 27 Oct and is not watched; founder does not want eval on GitHub. Decide: delete the workflow, or keep only links-recall.

## 2026-11-03 extraction speed (founder: "1-2 minutes was the plan", parked, no code yet)
- [ ] 2026-11-03 retrying ~627 pages takes 30-60 min, not the 1-2 min aimed for. Causes: each T-07b call returns up to ~20k output tokens (5 pages per call) and Sonnet writes roughly 60-80 tokens/s, so one call takes 3-5 min; calls in flight are capped at 20 by the worker DB pool (POOL_CONCURRENCY, min with provider 50), so ~126 calls run in ~7 waves; schema retries (off-list kind labels) add more calls. Options to weigh: fewer pages per call (shorter answers, more in parallel), higher concurrency once the pool allows it (needs Supabase pool size / compute), a slimmer output schema (fewer fields per fact), fixing the off-list kind labels so fewer answers are asked twice, a faster model for easy pages. Measure on the founder test bundle before choosing. (2026-12-23: the DB-pool cap on calls in flight is gone; calls now follow the provider's limit. Not yet measured on the bundle.)
