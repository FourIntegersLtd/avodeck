@AGENTS.md

## Working

- If one step is blocked (a refused command, a merge you cannot do), note it and carry on with every later step that does not depend on it; never stop the whole plan.
- Cloud sessions cannot see the founder's personal instructions, so a hook gives them `.claude/cloud-rules.md`.

## Environment facts

- Python deps via Poetry on 3.12, never uv. Apply migrations with `supabase migration up --db-url "postgresql://postgres:postgres@127.0.0.1:<port>/postgres?sslmode=disable" --include-all`, never `--local`. Tests read `TEST_DATABASE_ADMIN_URL`, `TEST_DATABASE_URL` (`app_api:app_api_local`) and `TEST_DATABASE_URL_DIRECT` (`app_worker:app_worker_local`).
- Never commit `supabase/config.toml`; never force push; never read `.env` files or secrets.
- On the founder's Mac, DB ports 55322 and 56322 are the app and founder databases: never run tests against them.
