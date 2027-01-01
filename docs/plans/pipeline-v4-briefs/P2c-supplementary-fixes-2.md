# P2c-supplementary, PR #499: second round of review findings

Round 1 is done and checked (3,272 API tests and 3,568 web tests pass). Three things are left. Write failing tests
first, commit them as `test(after-serving): …`, then fix as `fix(after-serving): …`. Do not change any committed
test's assertions. Paths: `api/app/features/after_serving/`, `web/src/capabilities/after-serving/`, the
`test_after_serving_supplementary_gate*` tests and this slice's brief and `docs/spec/failure-modes.md` F121.

1. **Open questions on a cited page do not stop the signature** (`after_serving/signing.py`, `_pages_not_signable`).
   The first report refuses when a page it relies on has an open conflict, a possible duplicate, an incomplete fact,
   or late facts not acknowledged (`report/manifest.py`, `signable`). The supplementary report and written answers
   must refuse the same way for the pages they cite, with the same codes and the same counting: `open_conflict`,
   `open_duplicate`, `open_incomplete`, `late_facts_unacknowledged` (for a page the named expert has read:
   `late_facts` non-empty or `acknowledgement_current is False`, counted `max(late_facts, 1)`). `page_reviews` is
   already loaded there. Tests: each code refuses on a cited page for both routes, and does not refuse when the same
   problem is on a page that is not cited. Each code needs plain words on both screens, through i18n keys, with a web
   test, in the glossary's language.
2. **A cited page set aside after it was cited** (quarantined, replaced, or a confirmed copy) must give
   `citation_problems`, not `not_signable`: `signable` does not wait for pages set aside. Leave such pages out of
   `_pages_not_signable`, reusing the rule in `_UNUSABLE` rather than writing it twice. Test: a cited page that failed
   and was then quarantined.
3. **The PR description is out of date.** It says the refusal is `citation_problems`, that there is no screen change
   and that the web checks were not run. Rewrite it to match the branch.

Run the after-serving and report API tests, the guards, ruff, mypy, `make check-spec`, and the web type check, lint
and tests. Regenerate the OpenAPI client if the schema changes.
