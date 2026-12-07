# Support account plan (approved 2026-10-24) — shared brief for all owners
Decision: support sees metadata + takes safe operator actions. Support never touches patient content, opinion,
verification, served reports or deletion; a full MFA factor reset stays an SQL runbook. Rule 6 everywhere: no page
text, names, identifiers or DOBs in any support payload; every support read/write is audited.

## Root cause (support account looks like an expert)
GET /v1/me (api/app/core/routes/me.py:47-51) has no staff flag; sign-in always lands on /today (SignIn.tsx:29);
AppShell (AppShell.tsx:43-45) shows the expert nav to everyone. Console at /support has no link.
Also: SupportConsole.tsx:19,99 posts custody to /v1/support/cases/{id}/custody but the API is
POST /v1/support/custody-transfers with {case_id,to,evidence_note} (hidden by `as never`).

## Where experts get stuck (what support needs)
1 S01 MFA lost phone, no codes -> runbook; see mfa_enrolled, recovery codes left
2 S01 MFA 429 too_many_attempts (auth.py:266) -> see lockout window; action clear lockout
3 S07 job paused (service_busy, model_unavailable, cost_guard, key_service_unreachable); paused->running allowed but no route -> action resume
4 S07 job failed after 3 attempts -> see attempts/error_code/heartbeat age; action requeue
5 S06/S10 409 letter_not_read; unreadable pages -> per-page flag counts, instruction version read status
6 S09 423 blind_read; after reassignment facts back to suggested (0031) -> unread count, named-expert history, needs-recheck count
7 S18 sign 409s (routes_sign.py:99-159) -> final-check item codes, declaration ack, signature present/readable, version status
8 403 step_up_required (session.py:31-33) -> see last MFA time; frontend should re-prompt not error
9 served report locked -> version chain
10 S25 offline 410s; 5 wrong PINs wipe (offline.ts:12,177) -> package state/expires_at/stale reason; action revoke
11 S26 export ZIP once (close service.py:281) -> export job + downloaded flag
12 S27 invites 409s / 503 email -> invites with expiry/state; action resend/extend
13 S26 close/deletion -> delete_after, hold, deletion_started, certificate; warn, never act
14 upload quarantine/encrypted/media -> scan result + signature name only
15 S15 dictation 412/428/1011 -> cell-level speech status

## Phase 1 — support account looks like a support account
- me.py: is_support_staff: bool on Me (select app.is_support_staff(app.current_person_id())). make api-client.
- SignIn.tsx: staff land on /support. RequireSession: isSupport in SessionContext; staff on /today, /profile, /cases (list) -> /support; /cases/:id stays.
- AppShell: isSupport nav = Support, Help, Account; persistent "Avodeck support account" band; no Messages bell, New case, Your profile. Keys app.nav.support, app.badge.support_account.
- setup routes_profile.py:64-84: 404 for current staff with no experts row.
- SupportConsole: fix custody path/body; registerScreen("support_console").
## Phase 2 — support can see why (read-only, metadata only)
All under /v1/support/, require_support_staff (staff + aal2), audited support.case_looked_up / support.person_looked_up / support.org_looked_up.
SECURITY DEFINER functions in slice-O migrations (10xx), answering current staff only (pattern: app.support_cases(), 1006).
- GET /support/cases/{id} grows: jobs[], pages{total,unread_by_named_expert,unreadable,needs_clearer_copy,quarantined,superseded},
  facts{suggested,verified,needs_recheck}, questions{state,instruction_versions[{n,read_status,job_error_code}]},
  report{latest_version_status,locked_at,served_at,final_check{status,item_codes[]},declaration_acknowledged,signature_present,signature_readable,pack_correction_pending},
  close{status,delete_after,hold{present,until,reason_code},deletion_started,export{status,downloaded}},
  offline_packages[]{state,expires_at,stale_reason,downloaded_at}, named_expert_history[]{changed_at}, deadlines{counts by status}.
- GET /support/people?q=email -> {closed_at,mfa_enrolled,mfa_locked_until,recovery_codes_left,last_mfa_at,pending_email_change,custodian_set,blocking_case_ids_for_closure}. Never name/DOB.
- GET /support/organisations/{id} -> members{role,ended_at}, invites{state,expires_at,sent_at; never token}, owner_count, open_case_count, reassignment history.
- GET /support/cell/status -> speech ok, key service ok, worker heartbeat age, queue depth, paused-job count.
- Console UI: plain sections with glossary explanations.
## Phase 3 — safe operator actions (audited, aal2, feature flag per action, patient-free email to expert)
- POST /support/jobs/{id}/resume (paused->running only), POST /support/jobs/{id}/requeue (failed->queued, reset attempts, keep history)
- POST /support/people/{id}/mfa-unlock (clear mfa_attempts window only, reason code required)
- POST /support/organisations/{org}/invites/{id}/extend (+7 d, resend; no role change)
- POST /support/offline-packages/{id}/revoke (expert rebuilds)
Not built: MFA factor reset (runbook docs/ops/support-staff.md), anything on served reports, deletion/retention, verification, content without grant, infected-file override.
## Phase 4 — expert quality of life
- step-up: 403 step_up_required opens MFA prompt inline and retries
- S09: explain text when facts are suggested after a named-expert change
- S25: downloads remaining, expiry, PIN attempts left before wipe
- S07: paused shows "Avodeck is looking into this" + support reference (case id + job id)
## Docs
permissions.md "Avodeck staff", data-dictionary.md, behaviour-index.md, docs/ops/support-staff.md (runbooks), docs/slices/O-organisations.md. check_spec.py.

## Progress (append: printf '%s\n' '- 2026-10-24 <owner>: <PR#> merged / blocked: ...' >> support-account-plan.md)
- 2026-10-24 foundation-owner: #85 merged (phase 1 shell: staff redirect to /support, support frame + band, /me staff test); #91 merged (phase 4 step-up re-prompt and retry once in platform client)
- 2026-10-24 organisations-owner: #92 merged (console custody path fixed, landing test)
- 2026-10-24 A paused-support-ref: PR #93 S07 paused job shows case/job reference (web-only)
- 2026-10-24 Phase 4 I offline limits shown: PR #94
- 2026-10-24 organisations-owner: phase 2 PR #96 merged (support case diagnostics, migration 1011, console case page /support/cases/:caseId; 1011 not in cloud).
- 2026-10-24 B reassign-explain: PR #88 merged (S09 explains reassignment; facts list gains reassigned).
- 2026-10-24 orchestrator STOP (credits): merged #85 #88 #91 #92 #93 #94 #95 #96. Open: #102 profile 404 (api pending), #103 support job actions requeue (api pending), #99 lookup session-MFA (api FAILED, DB timeout under load; rerun). Not started: O PR3 people/org/cell + docs/ops/support-staff.md, foundation mfa-unlock (drafts in scratchpad only), O invite-extend, I offline-revoke, console action buttons. Check `supabase migration list --linked` for unapplied 10xx from #96.
