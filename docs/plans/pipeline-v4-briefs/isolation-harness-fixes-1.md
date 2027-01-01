# Isolation harness: first round of review findings

Branch `fix/v4-isolation-harness`, base `build/pipeline-v4`. What is there is sound; three gaps are left. Paths you may
change: `api/tests/support/isolation_http.py`, `api/tests/support/isolation_world.py`, and a new test file under
`api/tests/` if you need one. Every other path is off limits, product code above all: if a route turns out to leak, stop
and report it, do not fix it here. Never widen an accepted status, add a skip or an exemption, or change an assertion.
Commit as `test(foundation): …`.

1. **`POST …/late-facts/acknowledge` has no `_own` builder** (`isolation_http.py:690-716`). The owner sends
   `result_hash: "zz"`, which the request schema refuses with 422, so the handler never runs for its owner. Seed what the
   handler needs (a late fact on page 1, the page marked read by the named expert, the real hash) and send a valid body,
   so the owner gets a success.
2. **`_FOREIGN_VALUE` lacks `region_id`, `region_ids` and `other_fact_id`.** `foreign_body_fields` silently drops names it
   does not know, so no victim's region or fact is ever sent in a body. Add all three, with whatever other fields each
   body needs to reach the lookup (`other_fact_id` needs `item`, `choice` and `other_result_version`). The answer for a
   victim's ID must be the same as for a made-up one: if it is not, that is a leak; report it with the route and both
   answers. Also make `foreign_body_fields` fail loudly, or list in the PR, any body field ending in `_id` or `_ids` that
   has no foreign value.
3. **`_REVIEW_ROUTE` leaves out `/reading-state`**, so its owner only gets the `enabled: false` stub. Include it.
   Correct the docstring near line 669: the review GET leaves page 1's read mark in the shared world.

Prove each: for items 1 to 3, break the product code locally (remove the page limit in `review_repo.in_page`, make the
acknowledge handler answer 404), see the isolation test fail, then put the code back. Put the results in the PR. Do not
commit the broken code.

Checks before you finish: ruff, mypy, every `tests/**/test_*isolation*`, `tests/guards`, and the page-review route tests.
Open a draft PR (base `build/pipeline-v4`) with the results and the mutation table.
