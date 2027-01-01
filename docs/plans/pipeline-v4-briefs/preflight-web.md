# Pipeline v4 preflight: CI web and red-then-green

Run 2027-01-01 on `build/pipeline-v4` at ff641404 (base `origin/main` d5e80ae3). No live model calls.

## Part 1: ci-web.yml, run by hand: all blocking checks pass

| Check | Result | Counts |
|---|---|---|
| `pnpm audit --audit-level=high` | exit 1, not blocking (`continue-on-error`) | 40 advisories: 5 critical, 10 high, 22 moderate, 3 low |
| `pnpm lint` | pass | 0 warnings |
| `pnpm typecheck` | pass | |
| Timeline test on its own | pass | 54/54 |
| `pnpm build` | pass | chunk-size warning only |
| `check_frontend_hosts.sh web/dist` | pass | |
| `make api-client`, then git diff on the client and `openapi.json` | pass | no difference |
| Unit shards 1–4, with coverage | pass | 917 + 840 + 777 + 968 = 3502 |
| `check_web_tests_ran.py` | pass | 380 files, each once; 3556/3556 |
| Merged coverage | pass | floors met |
| Playwright (includes axe) | pass | 170 passed, 10 skipped |
| All vitest again on Node 20.20.2 (CI's version) | pass | 380 files, 3556/3556 |

Differences from CI: the checks above ran on Node 22 (except the last row). Playwright used the machine's
Chromium 1243, not the 1255 that CI installs, through a temporary config that was not committed.

No web failure, so no code changed.

## Part 2: red-then-green

In progress.
