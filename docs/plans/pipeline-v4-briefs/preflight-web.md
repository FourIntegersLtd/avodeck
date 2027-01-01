# Pipeline v4 preflight: CI web and red-then-green

Run 2027-01-01, base `origin/main` d5e80ae3. No live model calls.

**Latest result, on `build/pipeline-v4` at 3d677637 (with P2a and P2c merged): both parts pass.** The branch moved
during the first run (at ff641404), so everything was run again; the second run is below the first.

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

## Part 2: red-then-green: passes, nothing rejected

`poetry -P api run python scripts/check_red_green.py origin/main` with CI's environment variables, a local
Supabase (CLI 2.121.0, Docker Hub images), clamd and Node 20: **exit 0, "Red-then-green check passed for 16
feat commits."** It took 8 minutes.

- 12 commits were run: each one's tests failed before it and passed at it. No pytest run reported a skipped test.
- 4 were skipped because they are already in the script's `EXCUSED` list (not edited here):
  `146ccc5095ea2f9f8809a3edb9f37e81586fd80d`, `d86e863622b8a3a33605e11e87c71590ea63a57b`,
  `5d9d2fd2a9dee57342bd9f6e06080ad6b9a3a844`, `1271ec21ccc81c50d290d3f471e10825f7b68f12`.
- No rejections, so there is no commit to re-pair.

Differences from CI: the embedder and reranker model files could not be fetched (huggingface.co is blocked
here); no test run by this check skipped for it. The script ran on the branch head, not on a pull request's
merge commit. 

## Second run, at 3d677637 (web on Node 20.20.2)

| Check | Result |
|---|---|
| lint, typecheck, timeline test, build, host check | pass |
| `make api-client`, no difference in the client or `openapi.json` | pass |
| Unit shards 1–4 | 917 + 840 + 781 + 972 = 3510 passed |
| `check_web_tests_ran.py`, merged coverage | pass: 381 files, 3564/3564 |
| Playwright (Chromium 1243, as above) | 170 passed, 10 skipped |
| `check_red_green.py origin/main` | pass: "19 feat commits", 4 of them the `EXCUSED` ones above, so 15 run; no rejections |

`pnpm audit` was not run again (not blocking).
