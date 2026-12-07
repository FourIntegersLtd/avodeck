# Slice H (close): pending

## Open
- [ ] 2026-11-07 (founder test) After "Delete now" + step-up, the close screen only says "Saved" and the user is left on the page; nothing says the case is being deleted. Show a clear notice ("This case is being deleted. Nothing can be undone. A certificate of deletion will be emailed to you.") and take the user back to Today when GET /cases/{id} starts returning 404. Also on the staging run of 2026-11-07 the step-up code was rejected once (400) then accepted; the code box should say "That code didn't work, try the next one" rather than nothing. — web/src/capabilities/close/Close.tsx:296-313 (save("delete_now")), web/src/foundation/i18n/en-GB.json close.keep.*
- [ ] 2026-10-17 Export files methodology / page reads / invoice / instructing-party requests are `not_built_yet` until B, F, C provide contracts. (checked 2026-10-18: requests.csv, page-reads.csv, methodology.csv done (close/jobs.py:324-335); invoices wait for slice F)
- [ ] 2026-10-17 Download decrypts whole ZIP in memory (no streaming decrypt in CaseCrypto). (checked 2026-10-18: close/service.py:34 still holds the ZIP in memory)
- [ ] 2026-10-17 Staging run: export and fully delete a synthetic case with certificate (needs cloud accounts). (checked 2026-10-18: cloud)
- [ ] 2026-10-17 Resend live send and KMS deferred (no cloud accounts). (checked 2026-10-18: cloud (deferred.md:31))
- [ ] 2026-10-17 (founder audit) S26 Playwright runs against stubbed API data, not a live API — web/e2e/close/close.spec.ts (checked 2026-10-18: web/e2e/close/close.spec.ts:2 still stubs the API)

## Done
- [x] 2026-10-18 (raised 2026-10-17) Export stores full + admin ZIP; downloading one leaves the other until 7-day expiry — needs requester on export_case jobs (foundation); conflicts with test_an_organisation_admin_gets_the_administrative_copy_without_page_images. (7980747: close/repo.py:102, jobs.py:292)
- [x] 2026-10-18 (raised 2026-10-17) Certificate email only to the named expert; instructing-party contacts need slice C. (0804, 0ff295a)
- [x] 2026-10-18 (raised 2026-10-17) Certificate is JSON, not PDF — PDF library is foundation's. (7980747: close/certificate.py:13)
- [x] 2026-10-18 (raised 2026-10-17) Withdrawn date from an H trigger on app.cases; foundation `closed_at` column would be cleaner. (0803_close_closed_at.sql)
- [x] 2026-10-18 (raised 2026-10-17) (founder audit) No embeddings table exists yet (A has not created one); register it in case_tables.py when A or B adds it so deletion covers it — api/app/core/contracts/case_tables.py (case_tables.py:53; test_close_jobs.py:972)
- [x] 2026-10-18 (raised 2026-10-17) (founder audit) Audit rows are kept verbatim (ids and codes, chain intact); no pseudonymisation step as the brief asks. Founder: build it or amend the brief — supabase/migrations/0017, docs/slices/H-close.md (ADR 0015 (7980747))
- 2026-10-17 PRs #2 and #3 merged to main
- 2026-10-17 (fixed 2026-10-17) (founder audit) Chain-heads certificate test skips once app.page_reads exists; no fact_verifications test. Hand to B after merge — api/tests/.../test_close_jobs.py:360
- 2026-10-17 (fixed 2026-10-17) (founder audit) No deletion test for quarantined pages, superseded pages or exhibits (tables on slice/A-pipeline; covered only by storage prefix listing) — test_close_jobs.py
- 2026-10-17 (fixed 2026-10-17) (founder audit) No test that a backup-style ciphertext copy fails to decrypt after key destruction; only the destroyed-key path is tested — test_foundation_crypto.py
- 2026-10-17 (fixed 2026-10-17) (founder audit) Brief stale: all 16 built boxes unticked; tick them in a docs(close) commit — docs/slices/H-close.md
- 2026-10-17 Slice H built, reviewed, all checks green on its own database.
- 2026-10-17 PR #3 opened (lists the rule bends to acknowledge). S26 Playwright check on; deleted case shows certificate alone (decision in brief; xfail kept); red-green passed 26 commits.
