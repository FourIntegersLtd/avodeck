# Slice C (setup): pending

## Open
- [ ] 2026-10-17 PR #6: check_red_green fails on 6 historical commits (rebase leftovers, fixed later on the branch); squash-merge, or approve a history rewrite (checked 2026-10-18: founder decision on history)
- [ ] 2026-10-17 Founder: running the official check_red_green.py from worktree C reset the main "avodeck" local database (55322) at about 15:07; local test data only, cannot be undone — scripts/check_red_green.py reset_db (checked 2026-10-18: script fixed (aefb2e1, check_red_green.py:71) but the lost data cannot be restored; founder to acknowledge)
- [ ] 2026-10-17 Founder: an early C test run wrote stray rows into the 55322 database (another project); not cleaned — local Supabase project avodeck (checked 2026-10-18: founder cleanup)
- [ ] 2026-10-17 Withdraw cancels no deadlines (deadlines_cancelled always 0; slice G). Retention: H's 0802 handles withdrawn cases — api/app/features/setup/routes_conflicts.py (checked 2026-10-18: slice G)
- [ ] 2026-10-17 assumptions text and instructing-party name/firm/email stored plain (like questions contract); confirm against data dictionary — supabase/migrations/0310,0330 (checked 2026-10-18: founder decision)
- [ ] 2026-10-17 Staging run: test expert completes profile and reaches confirmed questions on the fixture letter (needs cloud accounts; real Bedrock/Azure) (checked 2026-10-18: cloud)

- [ ] 2026-10-17 Foundation flake: test_foundation_jobs_queue ...keeps_failing failed twice, passed 6 reruns — api/tests/repository/test_foundation_jobs_queue.py (checked 2026-10-18: no fix found; still open)

## Done
- [x] 2026-10-18 (raised 2026-10-17) make lint: 36 mypy errors in slice H's features/close (also on origin/main) (fc071a8)
- [x] 2026-10-18 (raised 2026-10-17) Hold sets cases.on_hold only; no reminder or job code reads it yet — api/app/features/setup/routes_case.py (7980747: core/case_hold.py, jobs.py:15)
- [x] 2026-10-18 (raised 2026-10-17) Members list returns person ids only (people RLS shows own row) — names need a foundation contract — routes_case.py members (core/contracts/members.py:17 case_member_names)
- [x] 2026-10-18 (raised 2026-10-17) No prefill (T-04) eval row; template.docx has no expected output — evals/gb-eaw/clin-neg-breach/general-practice/expected/ (c439489)
- [x] 2026-10-18 (raised 2026-10-17) Drawn signature not covered by Vitest (jsdom has no canvas); canvas board match checked by eye only — web/src/capabilities/setup/ (d3ccece)
- [x] 2026-10-18 (raised 2026-10-17) Due-date check in prefill uses core's private pii._known_dates — api/app/features/setup/jobs.py (setup/jobs.py:300 uses public pii.known_dates)
- [x] 2026-10-18 (raised 2026-10-17) (founder audit) T-DICT end to end (Azure Speech kit) untested beyond the DictationBox in S04 — web/src/capabilities/setup/NewCase.tsx (0a9e1cf mocked socket test; live Azure Speech still needs cloud)
- [x] 2026-10-17 Founder decision done (PR slice/C-decisions): parties can be added after serving; edit and removal stay 409
- 2026-10-17 setup.conflicts.question.* replaced by the pack's words in NoteItem.label (rule 11)
- 2026-10-17 H requests: instructing-party contacts and requests via core/contracts/instructing_parties.py
- 2026-10-17 verify-slice, full suites, Playwright run; PR #6 opened (https://github.com/FourIntegersLtd/avodeck/pull/6)
- 2026-10-17 Mention-in-PR items carried in PR #6
- [x] 2026-10-17 Founder decision done (PR slice/C-decisions): a link needs access to both cases, else 404; RLS tightened (0390)
- 2026-10-17 87397f3 note and held-keys behaviour carried in PR #6
- 2026-10-17 i18n: test_setup_i18n_keys fails on a missing setup.* key; conflict questions use pack words (NoteItem.label)
- 2026-10-17 Joint expert: every draft topic, declare and withdraw tested to go to both current parties
- 2026-10-17 Subject-status test confirmed under fixture packs (zz-test seeds)
- 2026-10-17 Brief boxes ticked (hold left open) and rebase notes added
- 2026-10-17 Review findings 1-14 fixed or documented (decision 0014 for T-02 sync); red-green cause was tests falling back to 55322
- 2026-10-17 Foundation hooks for C (actions case.hold, conflict.declare, case.change_jurisdiction; question lock contract; pack data; wiring; fixtures)
- 2026-10-17 Profile and case setup APIs, conflicts/withdraw, prefill T-04, questions T-06, Today items, T-02, screens S02/S04/S05/S06 with Playwright + axe, profile link
