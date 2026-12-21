#!/usr/bin/env bash
# Prints the id of a pull request run that already tested exactly this code, or nothing.
#
# A run of `ci-api.yml` or `ci-web.yml` that passes leaves an artifact named after the git tree it tested. Anyone
# can upload an artifact of any name from a fork's pull request, so the name alone proves nothing: the run must
# have come from a branch of this repository, be a run of the named workflow, and have finished green.
#
# Usage: already_tested.sh <artifact name> <workflow file name>     (needs GH_TOKEN and REPO)
set -euo pipefail
marker=$1 workflow=$2
runs=$(gh api "repos/$REPO/actions/artifacts?name=$marker&per_page=100" --jq '.artifacts[]
  | select((.expired | not) and .workflow_run.head_repository_id == .workflow_run.repository_id) | .workflow_run.id')
for run in $runs; do
  if [ "$(gh api "repos/$REPO/actions/runs/$run" --jq '[.conclusion, .event, .path] | join(" ")')" = \
       "success pull_request .github/workflows/$workflow" ]; then
    echo "$run"
    exit 0
  fi
done
