# Avodeck developer commands. The API and worker live in api/ (Poetry, Python 3.12); the web app in web/.
# make test-slice S=pipeline  (SLICE=pipeline also works; names are the folders in api/app/features)
SLICE ?=
S ?= $(SLICE)

# Run a command in web/ only once the web app has been set up.
in_web = if [ -f web/package.json ]; then cd web && $(1); else echo "web: not set up yet, skipped"; fi

.PHONY: install dev test test-core test-slice test-api test-web api-client schemathesis eval eval-focus \
	lint lint-api lint-web eval-data eval-check setup-fixtures check-spec

install:        ## Poetry env for api/ (and pnpm for web/ once it exists)
	$(MAKE) -C api install
	@$(call in_web,pnpm install --frozen-lockfile)

dev:            ## local Supabase, API, worker, and the landing page with the app on http://localhost:5173; secrets in api/.env
	supabase start
	$(MAKE) -C api start & \
	if [ -f api/app/worker/main.py ]; then $(MAKE) -C api worker & fi; \
	if [ -f web/package.json ]; then cd web && pnpm dev; else wait; fi

test: test-api test-web

test-core:      ## the non-negotiable rules' tests
	@$(MAKE) -s -C api guards
	@$(call in_web,pnpm vitest run src/foundation/guards --passWithNoTests)

test-slice:     ## make test-slice S=pipeline
	@test -n "$(S)" || { echo "usage: make test-slice S=<feature>"; exit 2; }
	@$(MAKE) -s -C api test-feature F=$(S)
	@$(call in_web,pnpm vitest run src/capabilities/$(subst _,-,$(S)) --passWithNoTests)

test-api:
	$(MAKE) -C api test

test-web:
	@$(call in_web,pnpm vitest run --coverage)

api-client:     ## regenerate openapi.json and the typed web client
	$(MAKE) -C api openapi
	@$(call in_web,pnpm exec openapi-typescript ../openapi.json -o src/foundation/platform-client/schema.ts)

schemathesis:
	$(MAKE) -C api schemathesis

eval:           ## live models against synthetic bundles
	$(MAKE) -C api eval

eval-focus:     ## focused review searches over the planted bundles; offline and free, counts and row ids only
	$(MAKE) -C api eval-focus

lint: lint-api lint-web

lint-api:
	$(MAKE) -C api lint typecheck

lint-web:
	@$(call in_web,pnpm lint && pnpm typecheck)

# Synthetic evaluation data (deterministic; PDFs are not committed)
eval-data:      ## synthetic bundles (not committed) and slice C's committed setup fixtures; deterministic
	poetry -P api run python evals/generator/build.py evals/gb-eaw/clin-neg-breach/general-practice
	poetry -P api run python evals/generator/extras.py evals/gb-eaw/clin-neg-breach/general-practice
	poetry -P api run python evals/generator/inputs.py evals/gb-eaw/clin-neg-breach/general-practice
	cd api && poetry run python ../evals/generator/recordings.py ../evals/gb-eaw/clin-neg-breach/general-practice \
		--fixtures tests/fixtures/ai/pipeline
	$(MAKE) setup-fixtures

eval-check:     ## are the committed eval answers and fixtures what eval-data builds today? run on a clean tree
	@test -z "$$(git status --porcelain -- evals/*/*/*/expected api/tests/fixtures/ai/pipeline api/tests/fixtures/setup)" || { echo 'commit or stash your eval changes first'; exit 1; }
	$(MAKE) eval-data > /dev/null
	@git diff --stat --exit-code -- 'evals/*/*/*/expected' api/tests/fixtures/ai/pipeline api/tests/fixtures/setup \
		&& echo 'eval data is current' \
		|| { echo 'STALE: the files above differ from a fresh make eval-data; review them, then commit them (hand-written links.json and letters.json keep their own page numbers: check them against pages.json)'; exit 1; }

setup-fixtures: ## letter-of-instruction.pdf and template.docx for slice C tests (api/tests/fixtures/setup/)
	poetry -P api run python evals/generator/extras.py --setup-fixtures api/tests/fixtures/setup evals/gb-eaw/clin-neg-breach/general-practice

check-spec:     ## documents agree with each other
	python3 scripts/check_spec.py
