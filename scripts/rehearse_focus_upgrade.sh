#!/usr/bin/env bash
# Rehearses the focused-review upgrade on a throwaway local Supabase with made-up cases
# (docs/runbooks/focus-obligations-go-live.md). It never touches a cell: it starts its own project on its own ports,
# reads no .env file and needs no secret.
#
#   scripts/rehearse_focus_upgrade.sh                 everything (needs docker, the Supabase CLI and poetry)
#
# OLD_REF   the code and schema that are live            (default origin/main)
# NEW_REF   what is about to be merged                   (default origin/build/focus-obligations)
# PACKAGES  branches merged on top of NEW_REF in scratch (default none; one that conflicts stops the run)
# WORK      scratch directory                            (default a new mktemp directory)
# It rehearses the upgrade that went live on 1 January 2027. The flag passes mean something only for a NEW_REF from before
# P6a removed FOCUS_OBLIGATIONS: after it nothing reads the flag, so they all say the same.
#
# SKIP_TESTS=1 leaves out the four test-suite runs
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
OLD_REF=${OLD_REF:-origin/main}
NEW_REF=${NEW_REF:-origin/build/focus-obligations}
PACKAGES=${PACKAGES:-}
WORK=${WORK:-$(mktemp -d "${TMPDIR:-/tmp}/focus-rehearsal.XXXXXX")}
PROJECT=avodeck-p9
DB_PORT=57322
DB_URL="postgresql://postgres:postgres@127.0.0.1:${DB_PORT}/postgres"
mkdir -p "$WORK/out"
OUT=$WORK/out
say() { printf '\n== %s\n' "$*"; }
sql() { psql "$DB_URL" -v ON_ERROR_STOP=1 -q "$@"; }

cleanup() {
  (cd "$WORK/db" 2>/dev/null && supabase stop --no-backup >/dev/null 2>&1) || true
  git -C "$REPO" worktree remove --force "$WORK/old" 2>/dev/null || true
  git -C "$REPO" worktree remove --force "$WORK/new" 2>/dev/null || true
}
trap cleanup EXIT
trap 'echo "stopped at line $LINENO: see $OUT"' ERR

say "trees: old=$OLD_REF new=$NEW_REF packages=${PACKAGES:-none}"
git -C "$REPO" worktree add --detach -q "$WORK/old" "$OLD_REF"
git -C "$REPO" worktree add --detach -q "$WORK/new" "$NEW_REF"
for branch in $PACKAGES; do
  git -C "$WORK/new" -c user.email=rehearsal@local -c user.name=rehearsal merge -q --no-edit "$branch"
done
echo "old $(git -C "$WORK/old" rev-parse --short HEAD), new $(git -C "$WORK/new" rev-parse --short HEAD)"

say "a scratch Supabase project on port $DB_PORT"
mkdir -p "$WORK/db"
cp -r "$WORK/old/supabase" "$WORK/db/supabase"
sed -i -e 's/^project_id = .*/project_id = "'"$PROJECT"'"/' -e 's/\b553\([0-9][0-9]\)\b/573\1/g' \
  -e 's/^inspector_port = 8183/inspector_port = 58183/' "$WORK/db/supabase/config.toml"
(cd "$WORK/db" && supabase start \
  -x studio,realtime,imgproxy,edge-runtime,logflare,vector,postgres-meta,supavisor,mailpit) >"$OUT/start.log" 2>&1
# The suites read the port and project from their own tree's config (these trees are thrown away).
cp "$WORK/db/supabase/config.toml" "$WORK/old/supabase/config.toml"
cp "$WORK/db/supabase/config.toml" "$WORK/new/supabase/config.toml"
status=$(cd "$WORK/db" && supabase status -o env 2>/dev/null)
grep -q "DB_URL=\"postgresql://[^\"]*:${DB_PORT}/" <<<"$status" || { echo "the port change did not take effect"; exit 1; }
echo "database on port $DB_PORT"
get() { sed -n "s/^$1=\"\{0,1\}\([^\"]*\)\"\{0,1\}$/\1/p" <<<"$status"; }

export SUPABASE_URL=$(get API_URL) SUPABASE_ANON_KEY=$(get ANON_KEY) SUPABASE_SERVICE_ROLE_KEY=$(get SERVICE_ROLE_KEY)
export TEST_DATABASE_ADMIN_URL="$DB_URL"
export TEST_DATABASE_URL="postgresql://app_api:app_api_local@127.0.0.1:${DB_PORT}/postgres"
export TEST_DATABASE_URL_DIRECT="postgresql://app_worker:app_worker_local@127.0.0.1:${DB_PORT}/postgres"
export LOCAL_MASTER_KEY=$(head -c 32 /dev/urandom | base64) KEY_PROVIDER=local REGION=zz
export APP_ORIGIN=http://localhost:5173

(cd "$REPO/api" && poetry env use -q python3.12 && poetry install -q) >"$OUT/poetry.log" 2>&1
PY=$(cd "$REPO/api" && poetry env info -p)/bin/python

# run <old|new> <command...>: in that tree's api/, on that tree's code and packs.
run() {
  local tree=$1
  shift
  (cd "$WORK/$tree/api" && export PYTHONPATH=. PACKS_DIR="$WORK/$tree/packs:$WORK/$tree/packs/_fixtures" && "$@")
}
# The application connection strings are only for processes that are the application (never the test suites).
app_env() { env DATABASE_URL="$TEST_DATABASE_URL" DATABASE_URL_DIRECT="$TEST_DATABASE_URL_DIRECT" "$@"; }
helper() { local tree=$1; shift; run "$tree" app_env "$PY" "$REPO/scripts/rehearse_focus_upgrade.py" "$@"; }
probe() { helper "$1" probe "$OUT/cases.json" "$2" 2>"$OUT/probe-$2.err" | tee "$OUT/probe-$2.txt"; }
checks() { helper "$1" check "$OUT/cases.json" "$2" 2>"$OUT/check-$2.err" | tee "$OUT/check-$2.txt"; }

# The environment CI gives the suites (scripts/local_api_env.sh).
suite_env() {
  env REGION=uk DATABASE_URL="$TEST_DATABASE_URL" DATABASE_URL_DIRECT="$TEST_DATABASE_URL_DIRECT" \
    APP_ORIGIN="$APP_ORIGIN" "$@"
}
# suite <tree> <name> <folders>: that tree's tests that name what the migrations change (reads, receipts, page pictures
# and facts, search words, AI reads), against whatever schema the database holds. No tracebacks: many are meant to fail.
TOUCHED='page_reads|page_pictures_served|focus_terms|focus_ai_reads|/image"|/read"|/facts"|focus/(issues|terms|words|confirm)'
suite() {
  local tree=$1 name=$2 files
  shift 2
  files=$(cd "$WORK/$tree/api" && grep -lrE --include='test_*.py' "$TOUCHED" "$@")
  run "$tree" suite_env "$PY" -m pytest -q --tb=no -p no:cacheprovider -n 4 --dist loadfile -m "not serial_db" $files \
    >"$OUT/suite-$name.log" 2>&1 || true
  run "$tree" suite_env "$PY" -m pytest -q --tb=no -p no:cacheprovider -m serial_db $files >>"$OUT/suite-$name.log" 2>&1 || true
  sed -n 's/^\(FAILED\|ERROR\) \([^ ]*\).*/\2/p' "$OUT/suite-$name.log" | sort -u >"$OUT/failed-$name.txt"
  grep -E '^[0-9]+ (passed|failed)|^=.*(passed|failed)' "$OUT/suite-$name.log" || tail -3 "$OUT/suite-$name.log"
}
# Of the tests in failed-<name>.txt, those that pass on the matching schema: only these are caused by the gap.
gap_only() {
  local tree=$1 name=$2
  : >"$OUT/gap-$name.txt"
  [ -s "$OUT/failed-$name.txt" ] || { echo "gap $name: no failures"; return; }
  run "$tree" suite_env "$PY" -m pytest -q --tb=no -p no:cacheprovider -n 4 --dist loadfile -rfE \
    $(sed 's/::.*//' "$OUT/failed-$name.txt" | sort -u) >"$OUT/rerun-$name.log" 2>&1 || true
  sed -n 's/^\(FAILED\|ERROR\) \([^ ]*\).*/\2/p' "$OUT/rerun-$name.log" | sort -u >"$OUT/still-$name.txt"
  comm -23 "$OUT/failed-$name.txt" "$OUT/still-$name.txt" >"$OUT/gap-$name.txt"
  echo "gap $name: $(wc -l <"$OUT/gap-$name.txt") tests fail only because of the gap" \
    "($(comm -12 "$OUT/failed-$name.txt" "$OUT/still-$name.txt" | wc -l) fail on the matching schema too), by file:"
  sed 's/::.*//' "$OUT/gap-$name.txt" | sort | uniq -c | sort -rn
}

# The statements an operator runs are read from the runbook, so what is rehearsed is what is written there.
RUNBOOK=$WORK/runbook.md
cp "$REPO/docs/runbooks/focus-obligations-go-live.md" "$RUNBOOK"
runbook_sql() {
  local found
  found=$(awk -v mark="<!-- sql: $1 -->" '$0 == mark {on = 1; next} on && /^```$/ {exit} on && !/^```/' "$RUNBOOK")
  [ -n "$found" ] || { echo "the runbook has no statement named $1" >&2; exit 1; }
  printf '%s\n' "$found"
}
# Every read and every served version that stood before the upgrade, as one fingerprint.
kept() {
  sql -At -c "select 'reads ' || count(*) || ' ' || coalesce(md5(string_agg(concat_ws('|', id, case_id, page_id, person_id,
      seq, at, dwell_seconds, counts_for_citing, via, prev_hash, hash), ',' order by id)), '-')
      from app.page_reads where at <= '$SEEDED_AT'
    union all select 'served versions ' || count(*) || ' ' || coalesce(md5(string_agg(v::text, ',' order by v.id)), '-')
      from app.report_versions v where v.status = 'served'
    union all select 'case chains broken ' || count(*) from app.cases c
      where not app.page_reads_chain_ok(c.id) or not app.fact_verifications_chain_ok(c.id)"
}

reset_db() { (cd "$WORK/db" && supabase db reset --local) >"$OUT/reset.log" 2>&1 || { tail -20 "$OUT/reset.log"; exit 1; }; }
# What is about to be merged: every forward migration in the new tree that the old one does not have.
new_migrations=$(comm -13 <(ls "$WORK/old/supabase/migrations"/*.sql | xargs -n1 basename) \
  <(ls "$WORK/new/supabase/migrations"/*.sql | xargs -n1 basename))
say "migrations to apply: $(echo $new_migrations)"

if [ -z "${SKIP_TESTS:-}" ]; then
  say "gap: NEW code's tests on the OLD schema"
  suite new new-code-old-schema tests/http
fi

say "seed on the old code and schema"
reset_db
helper old seed "$OUT/cases.json" 2>"$OUT/seed.err" | tee "$OUT/seed.txt" || { tail -30 "$OUT/seed.err"; exit 1; }

SEEDED_AT=$(sql -At -c "select now()")
kept | tee "$OUT/kept-before.txt"
runbook_sql before | sql | tee "$OUT/before.txt"

say "opening and reading pages: old code, old schema (today)"
probe old today
say "final checks: old code, old schema (today)"
checks old today
say "opening and reading pages: new code, old schema (services deployed before the migrations)"
probe new new-code-old-schema
say "final checks: new code, old schema (services deployed before the migrations)"
checks new new-code-old-schema

say "apply the new migrations, one at a time: locks on existing tables, then the time"
for file in $new_migrations; do
  cp "$WORK/new/supabase/migrations/$file" "$WORK/db/supabase/migrations/"
  sql -At <<SQL >"$OUT/locks-$file.txt" 2>&1 || { cat "$OUT/locks-$file.txt"; exit 1; }
begin;
create temp table before_tables on commit drop as
  select c.oid from pg_class c join pg_namespace n on n.oid = c.relnamespace
   where n.nspname in ('app', 'procrastinate') and c.relkind in ('r', 'p');
\timing on
\i $WORK/db/supabase/migrations/$file
\timing off
reset role;
select 'LOCK ' || l.mode || ': ' || string_agg(distinct c.relname, ', ' order by c.relname)
  from pg_locks l join before_tables b on b.oid = l.relation join pg_class c on c.oid = l.relation
 where l.pid = pg_backend_pid() and l.granted and l.mode not in ('AccessShareLock', 'RowShareLock')
 group by l.mode order by 1;
rollback;
SQL
  start=$(date +%s.%N)
  (cd "$WORK/db" && supabase migration up --include-all --db-url "$DB_URL?sslmode=disable") >"$OUT/up-$file.log" 2>&1 ||
    { cat "$OUT/up-$file.log"; exit 1; }
  end=$(date +%s.%N)
  statements=$(sed -n 's/^Time: \([0-9.]*\) ms.*/\1/p' "$OUT/locks-$file.txt" | paste -sd+ | bc)
  printf '%s: statements %s ms, `migration up` %.2f s\n' "$file" "$statements" "$(echo "$end - $start" | bc)"
  grep '^LOCK' "$OUT/locks-$file.txt" | sed 's/^/    /' || true
done
echo "rows: $(sql -At -c "select 'pages ' || (select count(*) from app.pages) || ', source versions ' ||
  (select count(*) from app.page_source_versions) || ', ledger rows ' || (select count(*) from app.case_review_ledgers)")"

say "opening and reading pages: old code, new schema (migrations applied before the services are deployed)"
probe old old-code-new-schema
say "an old worker finishes a new case after the migrations"
helper old late "$OUT/cases.json" 2>"$OUT/late.err" || { tail -30 "$OUT/late.err"; exit 1; }
say "final checks: old code, new schema (migrations applied before the services are deployed)"
checks old old-code-new-schema
say "opening and reading pages: new code, new schema, before any reconciliation"
probe new new-unreconciled
say "final checks: new code, new schema, flag off, before any reconciliation"
checks new new-unreconciled

# --- reconciliation --------------------------------------------------------------------------------------------------
waiting() { runbook_sql waiting | sql; }
names() {
  python3 -c 'import json,sys; print(",".join("(\x27%s\x27::uuid,\x27%s\x27)" % (c["case"], n) for n, c in json.load(open(sys.argv[1])).items()))' "$OUT/cases.json"
}
ledgers() {
  sql -c "with names(id, name) as (values $(names))
    select n.name, c.status, c.on_hold, l.case_id is not null as row, l.reconciled_at is not null as reconciled,
           l.pages_total, l.pages_versioned, l.pages_reconciled,
           (select string_agg(j.status || coalesce(' ' || j.error_code, ''), ',') from app.jobs j
             where j.case_id = c.id and j.kind in ('compare_copies', 'reconcile_review')) as jobs,
           (select count(*) from app.page_review_obligations o where o.case_id = c.id and not exists
             (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)) as obligations
      from names n join app.cases c on c.id = n.id left join app.case_review_ledgers l on l.case_id = c.id
     order by n.name"
}
pending_jobs() {
  sql -At -c "select count(*) from app.jobs where kind in ('compare_copies', 'reconcile_review') and status in ('queued', 'running')
    and error_code is distinct from 'case_on_hold'"
}
# worker <old|new> <seconds to keep running after the queue is empty>
worker() {
  helper "$1" work "$2" >>"$OUT/worker-$1.log" 2>&1 || { tail -30 "$OUT/worker-$1.log"; exit 1; }
}

say "reconciliation: before"
waiting
say "the gap: the new code queues the jobs, an OLD worker that is still running takes them"
sql -c "select app.pipeline_queue_review_reconcile('bulk', null) as jobs_queued"
worker old 5
ledgers
waiting
say "then the NEW worker runs its housekeeping"
worker new 5
waiting
echo "reconciliation jobs: $(sql -At -c "select count(*) from app.jobs where kind in ('compare_copies', 'reconcile_review')")"
say "the runbook's repair: cases an old worker took or finished in the gap, then the new worker"
runbook_sql repair | psql "$DB_URL" -v ON_ERROR_STOP=1 -At
worker new 5
ledgers | tee "$OUT/ledgers.txt"
waiting
sql -At -c "select 'large case reconciliation job: ' || round(extract(epoch from (j.finished_at - j.started_at))::numeric, 1)
  || ' s' from app.jobs j join app.case_review_ledgers l on l.reconciled_job_id = j.id order by l.pages_total desc limit 1"
sql -c "select origin, label_key, count(*) from app.page_review_obligations group by 1, 2 order by 1, 2"
say "a second round changes nothing"
before=$(sql -At -c "select count(*) from app.page_review_obligations")
worker new 5
echo "obligations $before -> $(sql -At -c "select count(*) from app.page_review_obligations")"
waiting

say "the repair again finds nothing to do"
[ "$(runbook_sql repair | psql "$DB_URL" -v ON_ERROR_STOP=1 -At | tail -1)" = "INSERT 0 0" ] || { echo "the repair is not finished"; exit 1; }
say "every read and served report that stood before the upgrade"
kept | tee "$OUT/kept-after.txt"
diff "$OUT/kept-before.txt" "$OUT/kept-after.txt" && echo "nothing lost, nothing changed"
say "opening and reading pages: old API, new workers (workers deployed first)"
probe old workers-first
say "opening and reading pages: new code, reconciled"
probe new reconciled

# --- the three checks ------------------------------------------------------------------------------------------------
say "final checks: new code, flag off"
checks new flag-off
say "final checks: new code, FOCUS_OBLIGATIONS=on"
FOCUS_OBLIGATIONS=1 checks new flag-on
say "the expert reads what the new check lists, then checks again"
runbook_sql reread | sql
FOCUS_OBLIGATIONS=1 helper new finish "$OUT/cases.json" 2>"$OUT/finish.err" | tee "$OUT/finish.txt"
FOCUS_OBLIGATIONS=1 checks new flag-on-after-reading
say "with the old path removed (P6a): what the obligations alone would say"
# An obligation is open until its page's named expert has read that version (P1b adds the version to a read).
# Nor is one on a quarantined page. This does not restate what a confirmed copy owes (came back or derived) when the page
# kept is quarantined unread (`core/contracts/review_obligations`): the rehearsal quarantines no page kept.
if [ "$(sql -At -c "select count(*) from information_schema.columns where table_schema = 'app'
    and table_name = 'page_reads' and column_name = 'source_version_id'")" = 1 ]; then
  same_version="and r.source_version_id = o.source_version_id"
else
  same_version="and false"
fi
sql -c "with names(id, name) as (values $(names))
 select n.name, coalesce(l.reconciled_at is not null and l.pages_reconciled = l.pages_total, false) as reconciled,
        count(distinct o.page_id) filter (where not exists (select 1 from app.page_reads r where r.case_id = c.id
          and r.page_id = o.page_id and r.person_id = c.named_expert_id $same_version)) as pages_open,
        count(distinct o.page_id) filter (where not exists (select 1 from app.page_reads r where r.case_id = c.id
          and r.page_id = o.page_id and r.person_id = c.named_expert_id)) as of_which_never_read
   from names n join app.cases c on c.id = n.id and c.status <> 'deleted'
   left join app.case_review_ledgers l on l.case_id = c.id
   left join app.page_review_obligations o on o.case_id = c.id and not exists
        (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)
    and not exists (select 1 from app.pages q where q.id = o.page_id and q.quarantined)
  group by n.name, l.reconciled_at, l.pages_reconciled, l.pages_total order by 1"

say "stepping back: old code again, after reads that name a picture"
probe old stepped-back
checks old stepped-back

if [ -z "${SKIP_TESTS:-}" ]; then
  say "gap: OLD code's tests on the NEW schema"
  cp "$WORK/new/supabase/migrations"/*.sql "$WORK/db/supabase/migrations/"
  reset_db
  suite old old-code-new-schema tests/http tests/repository
  gap_only new new-code-old-schema
  say "the same old tests on the old schema (what fails there is not the gap)"
  rm "$WORK/db/supabase/migrations"/*.sql
  cp "$WORK/old/supabase/migrations"/*.sql "$WORK/db/supabase/migrations/"
  reset_db
  gap_only old old-code-new-schema
fi

say "done: results in $OUT"
