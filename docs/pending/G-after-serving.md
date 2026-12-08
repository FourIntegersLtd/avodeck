# G after serving (after-serving-owner)

Branch slice/g-after-serving (worktree .worktrees/G). PR open, not merged.

## Done (2026-10-18)
- API: deadlines/court directions/hearings (S29), written questions T-20a/b + step-up signing (S20), new pages since served + T-21a gated by blind read (S21), opposing reports: code check before T-21b/c/d (S21), report changes + T-21e dependents + supplementary report signed with step-up (S21b). Served version never touched.
- Daily reminders three days ahead (kind only); report_served handler makes pack deadlines; Today items S20/S21.
- Web screens S19, S20, S21, S21b, S29 (vitest 46 green). Playwright e2e spec written, not run (web server failed to start locally).

## Open
- [ ] C → G: cancel deadlines when a case is withdrawn (scan already skips withdrawn cases; deadlines keep done_at null)
- [ ] I → G: contracts for hearings, served written answers and report_changes.record (needs core/contracts; foundation)
- [ ] G → 0: job_kind_actions rows: find_dependents, build_supplementary → opinion.write
- [ ] G → 0: CasePack to expose written_question_classifications (S20 falls back to values the questions carry)
- [ ] G: documents list for S20/S21 (now ?document= in the URL) and a list of opposing reports
- [ ] G: run web/e2e/after-serving once the e2e web server starts

## 2026-10-18 follow-up on PR #29 (done)
- served_by on ReportServed; handler acts as it; 10-minute lookup dropped (0701)
- find_dependents / build_supplementary need opinion.write (0701)
- CasePack.written_question_classifications → S20; court_orders screen → S29
- Withdraw cancels open deadlines through CaseWithdrawn; C reports the count
- G Playwright specs pass locally (5/5); earlier failure was the local shell (no `timeout` command), not the app
- Still open: I → G contracts in core/contracts (hearings, served answers, report changes)
- 2026-10-18 reviewer fixes on #29: closed cases get no pack deadlines (route + 0702); cancelled deadlines frozen (409 cancelled, DB guard, directions skip them); T-21a skips rejected facts; opposing claims show read_first until the viewer has read our page; brief says `answers`
