# Avodeck API and worker (one Poetry project, Python 3.12). Run from api/ or via the root Makefile.
.PHONY: help install start worker test test-parallel test-unit guards test-feature lint typecheck packs openapi schemathesis eval eval-links bench-focus eval-focus eval-focus-spot-check eval-focus-vectors ci

# pytest on the given paths; no tests collected (exit 5) passes until those tests exist.
# TODO: once the first rule test lands in tests/guards, make `guards` fail on exit 5.
pytest_or_none = poetry run pytest -q $(1); rc=$$?; if [ $$rc -eq 5 ]; then echo "$(1): no tests yet"; rc=0; fi; exit $$rc

help:
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/ —/'

install:        ## Poetry env on Python 3.12
	poetry env use -q python3.12 && poetry install -q

start:          ## API on :8000 with reload (loads api/.env when present)
	unset DEV_SKIP_MFA; set -a && [ -f .env ] && . ./.env; set +a; poetry run uvicorn app.main:app --reload --port 8000

worker:         ## background worker (Postgres job queue; loads api/.env when present)
	unset DEV_SKIP_MFA; set -a && [ -f .env ] && . ./.env; set +a; poetry run python -m app.worker.main

test:           ## every API and worker test, with the coverage floor
	poetry run pytest -q --cov=app --cov-fail-under=85

# As CI runs them: N workers (pytest-xdist), each on its own copy of the migrated database, then the tests that
# need the real database (`serial_db`: the Auth service writes only there). Never from the main checkout: the
# copy closes every connection to the database for a moment (tests/support/local_supabase.py refuses).
test-parallel:  ## make test-parallel N=4: the same tests and floor, several at a time
	COVERAGE_CORE=sysmon poetry run pytest -q -n $(or $(N),4) --dist loadfile -m "not serial_db" --cov=app
	COVERAGE_CORE=sysmon poetry run pytest -q -m serial_db --cov=app --cov-append --cov-fail-under=85

test-unit:
	@$(call pytest_or_none,tests/unit)

guards:         ## the non-negotiable rules' tests (tests/guards)
	@$(call pytest_or_none,tests/guards)

test-feature:   ## make test-feature F=pipeline
	@test -n "$(F)" || { echo "usage: make test-feature F=<feature>"; exit 2; }
	@files=$$(ls tests/*/test_$(F)_*.py 2>/dev/null); \
	if [ -z "$$files" ]; then echo "$(F): no tests yet"; else poetry run pytest -q $$files; fi

lint:
	poetry run ruff check .

typecheck:
	poetry run mypy app tests

packs:          ## schemas, lint and every combination of the launch and fixture packs
	poetry run python -m app.core.packs ../packs ../packs/_fixtures

openapi:        ## write ../openapi.json and the pack data the web tests use
	poetry run python -m app.export_openapi > ../openapi.json
	poetry run python -m app.export_openapi --pack-fixtures > ../web/src/foundation/platform-client/pack-fixtures.json

# The API must be running (CI starts it with scripts/local_api_env.sh). Settings: schemathesis.toml.
# Nearly all the time goes on inventing the input, in Python, so Schemathesis's own `--workers` (threads) saves
# nothing. These are separate processes instead, all at once: `phases` is every phase but fuzzing, over every
# operation; the other four share the fuzzing phase, each operation in exactly one of them. Three take a range of the
# letter after /v1/cases/{case_id}/, and `rest` takes whatever they leave, a new kind of route too. Each prints its
# report when it ends. One that fails fails the target; `-k` lets the others finish and report first.
API_URL ?= http://localhost:8000
case_routes = '^/v1/cases/\{case_id\}/[$(1)]'
fuzz_parts = $(addprefix schemathesis-,phases a-f g-p q-z rest)
schemathesis-phases: part = --phases examples,coverage,stateful
schemathesis-a-f: part = --phases fuzzing --include-path-regex $(call case_routes,a-f)
schemathesis-g-p: part = --phases fuzzing --include-path-regex $(call case_routes,g-p)
schemathesis-q-z: part = --phases fuzzing --include-path-regex $(call case_routes,q-z)
schemathesis-rest: part = --phases fuzzing --exclude-path-regex $(call case_routes,a-z)
.PHONY: $(fuzz_parts)
schemathesis:
	$(MAKE) -k -j$(words $(fuzz_parts)) $(fuzz_parts)
$(fuzz_parts):
	@mkdir -p .schemathesis; poetry run schemathesis run ../openapi.json --url $(API_URL) $(part) > .schemathesis/$@.log 2>&1; \
	rc=$$?; echo "== $@: exit $$rc"; cat .schemathesis/$@.log; exit $$rc

eval: eval-links  ## live models against synthetic bundles (and the in-process links models)
	poetry run python -m app.evals.run --threshold 0.95

# PAID. The parent runs it, never a test or a session: make bench-focus ARGS="--confirm-paid --max-calls ... "
bench-focus:    ## the bounded screening benchmark on made-up records (ARGS=--dry-run first; evals/focus-measurement.md)
	unset DEV_SKIP_MFA; set -a && [ -f .env ] && . ./.env; set +a; poetry run python -m app.evals.run --task focus-benchmark $(ARGS)

# No cloud account needed: the in-process embedder, then embedder plus reranker, each against the recall floor.
eval-links:     ## T-11 links recall@10 with the in-process models (MODELS_DIR; scripts/fetch_models.py)
	EMBEDDER=onnx poetry run python -m app.evals.run --task links
	EMBEDDER=onnx RERANKER=onnx poetry run python -m app.evals.run --task links

eval-focus:     ## focused review searches over the planted bundles; offline and free, counts and row ids only
	poetry run python -m app.evals.focus_routes

eval-focus-spot-check:  ## write ../evals/focus-spot-check.md from the recorded answers; offline and free
	poetry run python -m app.evals.focus_spot_check

# After a bundle row or a pack word changes. Free, in this process; commit the vectors.npz it writes.
eval-focus-vectors:  ## embed the planted bundles with the pinned model (MODELS_DIR; scripts/fetch_models.py)
	poetry run python -m app.evals.focus_routes --store-vectors

ci: lint typecheck packs guards test
