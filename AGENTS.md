# Avodeck

Avodeck is a records-review engine for expert witnesses. Its launch configuration (packs) is England and Wales, clinical negligence breach of duty, general practice. An expert uploads an unsorted bundle of medical records (1,000–4,000 pages). Avodeck numbers every page, reads it, finds dates, results, consultations and prescriptions, and links every fact back to the exact words on the page. The expert reads the records that matter to the issues in the case (they are sorted into piles; nothing is hidden), checks each fact when they cite it, and writes a court-compliant report in their own words; the report states what was and was not reviewed (decision 0039, behind flags until switched on). Avodeck then supports the court stage: written questions, expert meetings, re-paginated court bundles, and the witness box. Everything specific to a country, case type or specialty comes from packs.

Before starting, read the parts of your slice brief (`docs/slices/`) and of `docs/architecture.md` that your task touches: find them by heading, and don't read either from start to end. The rules below always apply.

## Non-negotiable rules

These are enforced by tests in `api/tests/guards/` and `web/src/foundation/guards/`. Never weaken them. If a task seems to need breaking one, stop and ask.

1. **The AI never writes opinion.** No prompt asks for a conclusion, an opinion or rewritten prose. AI output holds no free prose except short `reason` labels; copying handwriting word for word is allowed.
2. **Every fact has provenance.** Every extracted value cites OCR `word_ids` on a numbered page; the server rejects a value not found in those words (after normalising case, spacing and number format). A report can cite only facts the expert has verified, or edited (an edit counts as verifying), on pages the named expert has read.
3. **Blind read is enforced by the server.** For the named expert, and any other case role in the case type's `blind_read_duties`, `GET /cases/{id}/pages/{n}/facts` returns 423 until that person's `POST /cases/{id}/pages/{n}/read` is recorded (ADR 0034). Never rely on the frontend to hide suggestions.
4. **The browser talks only to FastAPI.** No Supabase, Azure or AWS calls, keys or direct storage links in the frontend, and no product logic in the browser. Only three things live on the device: drawing the signature (sent to FastAPI as an image), the offline witness-box search (`S25-Lookup`), and the record that lets an interrupted upload resume (`uploadStore.ts`: never a file name, contents or token).
5. **Data stays in the home region.** Each region is a separate cell. UK: Supabase London, Bedrock London **in-region** model IDs only (never `global.*` or `eu.*` profiles), Azure UK South; compute on Railway, Amsterdam, holding no data at rest (ADR 0021). Endpoints and model IDs come from the cell config, never from code. One temporary exception, for synthetic data only: `AI_PRIMARY_PROVIDER=anthropic` (ADR 0036). It is off by default, nothing stops a production cell starting with it, and it must be removed before the first real bundle.
6. **No patient text in logs.** Never log page text, OCR output, prompts, AI responses, names, identifier numbers or dates of birth. This includes Sentry, Railway logs and test output.
7. **Identifiers out before AI.** Text goes through `app/core/ai/pii.py` before every Claude call. A page picture goes only as a `MaskedImage` from `app/core/ai/mask.py`, with identifiers painted out, and is not sent if the masking is unsure.
8. **Served reports are locked.** A served `report_versions` row is immutable (409 on change). Corrections and changes of opinion go through the supplementary report flow (screen 21b).
9. **Access check on every case route.** Every `/cases/{case_id}/…` route calls `require_case_access(action)`; `docs/spec/permissions.md` says who may do what, including support under a grant and records custodians. 404 if the person can't see the case, 403 if they can see it but not do that. Only the named expert writes opinions, signs and serves; verifying is theirs too unless the pack's `verification_duties` adds a role. Row-level security repeats the check: FastAPI connects as a restricted role with `SET LOCAL app.person_id` per request, never as the service role (ADR 0013).
10. **Step-up for risky actions.** Sign, send, export, delete and retention changes require MFA completed in the last 10 minutes (`aal2`).
11. **No country, case type or specialty is hard-coded.** Anything that varies by country, case type or specialty (rules, wording, deadlines, vocabulary, formats, calendars, workflow steps, fact kinds, checks, report sections, AI prompt context and schemas) comes from the case's packs via `app/core/packs.py`. Never write the forbidden words in `docs/architecture.md` 3.5 in slice code, prompts or enums. Every interface string uses an i18n key. Core tests run under the fixture packs (`packs/_fixtures/`) to prove it.

## Stack

React + TypeScript on Vercel, with a typed client generated from OpenAPI. FastAPI (Python 3.12) and its workers on Railway, fed by Postgres job queues. Supabase for Postgres and Auth, S3 for case files, Claude through Bedrock, Azure for OCR and dictation, Resend for email (patient-free content only). Details: `docs/architecture.md` section 2.

## How we work

### Test-first is mandatory

1. **Red:** write tests from the slice brief. Run them. Confirm they fail for the right reason. Commit as `test(<slice>): …`.
2. **Green:** write the smallest code that makes them pass. Do not edit tests in this step. Commit as `feat(<slice>): …`.
3. **Refactor:** tidy with tests green. Commit as `refactor(<slice>): …`.

If a test looks wrong, stop and explain why. Never change a test to make code pass. Use the `tdd-feature` skill for every feature.

### Slices and ownership

- Work happens in vertical slices (foundation, A–I, O). Each slice owns its screens, endpoints, tables, AI tasks and tests end to end. See `docs/architecture.md` section 8.4.
- A slice writes only its own tables and code (`api/app/features/<feature>/`, `web/src/capabilities/<feature>/`, its migration range). It reads other slices' data through their endpoints or the shared contracts in `api/app/core/contracts/`.
- **Foundation-owned (change only with approval):** `api/app/core/`, `web/src/foundation/ui/`, `web/src/foundation/platform-client/`, this file, area AGENTS.md files, `.claude/`, `.agents/`, `.github/`.
- Contracts only grow. Endpoints may gain fields; never remove or rename one that another slice uses.

### Who does what

- Each slice has one owner agent in `.claude/agents/`. `.claude/OWNERS.md` lists the owners and the paths each may change. Hand slice work to that owner, or follow its brief.
- Owners change only their own paths. For anything foundation-owned, or packs, ask `foundation-owner`.
- `slice-owner` is a general owner on trial (`docs/spikes/slice-owner-trial.md`); use it only when asked.
- Hooks freeze the tests while you write code, including changes made through Bash, and run the changed slices' tests once when you finish (`.claude/hooks/`).
- Run the `verify-slice` skill before calling work done.

### Migration ranges

Foundation 0000–0099 (and 9000–9099, run last: 9000 rewrites SELECT policies to the once-per-query form) · A 0100–0199 · B 0200–0299 · C 0300–0399 · D 0400–0499 · E 0500–0599 · F 0600–0699 · G 0700–0799 · H 0800–0899 · I 0900–0999 · O 1000–1099. Use the `add-migration` skill.

### Branches and commits

- One slice per git worktree and branch: `slice/<letter>-<short-name>`.
- Small pull requests, merged to `main` often, behind a feature flag if unfinished.
- Commit prefixes: `test`, `feat`, `refactor`, `fix`, `chore`, `docs`. CI checks that every `feat` makes a failing `test` pass: the test commit just before it, else the nearest earlier one of the same scope, or the one named in a `Tests: <sha>` line of the message.

### Definition of done

- [ ] Tests written first, now green; coverage floor for the slice met
- [ ] OpenAPI regenerated and frontend client updated (`make api-client`)
- [ ] Screen matches its canvas board; copy uses `docs/spec/glossary.md`
- [ ] Accessibility checks pass (WCAG AA, buttons ≥ 52px, body text ≥ 17px)
- [ ] No rule in this file broken; reviewer session has checked the PR against it
- [ ] Behaviour questions answered (`.claude/skills/slice-brief/SKILL.md`); every rule in architecture section 10 for this slice has a test
- [ ] New tables in section 4, `docs/spec/data-dictionary.md` and `docs/spec/behaviour-index.md`; new statuses in `state-machines.md`; new actions in `permissions.md`
- [ ] `python scripts/check_spec.py` passes
- [ ] PR description carries the ticked `docs/spec/reviewer-checklist.md`
- [ ] Slice brief updated if scope changed

## Commands

Local secrets: **`api/.env` only** (from `api/.env.example`). `make -C api start` and `make -C api worker` load it. CI uses `scripts/local_api_env.sh` for ephemeral local Supabase.

```
make dev            # run API, worker, frontend and local Supabase
make test           # all tests
make test-slice S=pipeline # one slice's tests (api + web)
make api-client     # regenerate OpenAPI + typed frontend client
make eval           # nightly live AI evaluation (real models, synthetic bundles)
make lint           # ruff, mypy, eslint, tsc
make check-spec     # documents agree with each other (tables, endpoints, states, behaviour)
```

## Environment facts

- Python deps via Poetry on 3.12, never uv. Apply migrations with `supabase migration up --db-url "postgresql://postgres:postgres@127.0.0.1:<port>/postgres?sslmode=disable" --include-all`, never `--local`. Tests read `TEST_DATABASE_ADMIN_URL`, `TEST_DATABASE_URL` (`app_api:app_api_local`) and `TEST_DATABASE_URL_DIRECT` (`app_worker:app_worker_local`).
- Never commit `supabase/config.toml`; never force push; never read `.env` files or secrets.
- On the founder's Mac, DB ports 55322 and 56322 are the app and founder databases: never run tests against them.
- Test against recorded answers. Ask the founder before any paid live model run.

## Where things are

- `docs/architecture.md`: the build specification. Rules (1), system shape (2), packs (3), data model (4), API (5), AI (6), pipeline (7), build plan (8), security (9), **behaviour rules (10)**
- `docs/spec/`: glossary, permissions, state machines (the only allowed status changes), failure modes (each row needs a test), scenarios, non-functional requirements, data dictionary, behaviour index
- `docs/slices/`: owner briefs. `docs/design/`: every screen as a picture and an HTML mock-up. `evals/`: synthetic bundles and expected facts
- `docs/decisions/`: read before proposing a change; `deferred.md` lists what we chose not to build yet. `docs/spikes/`: experiment results, which override assumptions elsewhere
- `docs/security/threat-model.md`: read before adding a data flow, external service or sharing feature
- `docs/compliance/intended-purpose.md`: never build a feature that breaks it without a decision record
- `docs/research/background.md`: **don't read it unless the task is about vendors, cost, compliance or the market**

## Writing for experts

Our users are GPs aged roughly 50–60, not very computer-confident. Use the plain-language glossary in `docs/spec/glossary.md`. Large type, one main action per screen, no jargon (say "Pages you've read", not "coverage").
