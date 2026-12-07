# Avodeck pending tasks (shared by every slice session)

Moved into git on 2026-12-07 (it used to live outside the repo). Edit it on a branch like any other doc.

## Files
- `<letter>-<slice>.md`: one per slice (e.g. `H-close.md`, `A-pipeline.md`, `0-foundation.md`). Only that slice's session edits it.
- `cross-slice.md`: requests from one slice to another (foundation changes, contracts, data another slice needs). Append only.

## Rules
- Write to your own slice file freely. Create it if missing, copying the layout of `H-close.md`.
- Never edit another slice's file. To ask another slice (or foundation) for something, append to `cross-slice.md` with a shell append, never by rewriting the file:
  `printf '%s\n' '- [ ] 2026-10-17 H → 0: <request> (why, file/test)' >> cross-slice.md`
- Close a cross-slice item by appending a line `- [x] <date> <to> done: <original request, short> (<commit>)`, not by editing the old line.
- Each item: `- [ ] YYYY-MM-DD <what> — <where: file/test/commit>`. Move finished items to `## Done` with the date.
- Read your slice file and `cross-slice.md` at the start of a session and before reporting done; update both before you stop.
- No patient data, names, keys or secrets here.

Status: 2026-10-18: B, D, E landed via PR #20; pre-F fixes on fix/pre-fgo; next slice F (report and sign), then G and O.

- 2026-10-18: #20 (B, D, E + audit fixes) and #21 (fix/pre-fgo: tracker fixes, F contracts) merged to main, CI green. Slice F in progress on slice/f-report.
- 2026-10-18: slice F PR #22 green on CI after review fixes (9 findings fixed; 0605 invoice_payments). Awaiting founder merge. Founder: invoice fee-independence wording, bank details, time estimate. Foundation follow-ups: email templates (invoice.sent, spot_check.code), mount /v1/spot-checks/{token} (must commit+return status on bad code), case_invoice_rows contract for H invoices.csv, report_named_expert contract, pack section labels, mount useTimeHeartbeat.
- 2026-10-18: PR #23 (F follow-ups, stacked on #22) open. Open before pilot: per-address rate limit on public spot-check routes. E: write route screen keys now points_against/opinion.
- 2026-10-18: #22 and #23 both CI green; merge #22 then #23.
Status: 2026-10-18: F complete on main (#22–#24); #25 spot-check limit in CI; G worktree ready (.worktrees/G); O next.
