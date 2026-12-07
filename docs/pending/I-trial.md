# I trial: what is left (2026-10-18, branch slice/i-trial)

- [ ] Wire G ports (trial/ports.py): hearings, served written answers, report_changes row on a changed position. Shapes now match G's (reviewer fix); wire adapters after #29 merges
- [x] S25 copy survives a page load: IndexedDB store (witnessBoxStore.ts), guard + eslint exception for that module only (founder decision via coordinator)
- [ ] E-signature provider for send-for-signature (now returns the prepared statement + signing reference; webhook mounted, provider not chosen)
- [ ] Live AI for T-22a/b/c, T-23, T-24 (recorded only; needs Bedrock keys via core/ai/clients.py live_or_recorded)
- [ ] Foundation review of the flagged foundation commits (see cross-slice.md)
- [x] S25 copy PIN-locked (PBKDF2 600k, 5 tries then wipe) and wiped on revoked/expired/404 by the online status check (reviewer fixes, PR #28)
- [x] signed_external only from draft (409 not_draft); webhook secret through core settings
