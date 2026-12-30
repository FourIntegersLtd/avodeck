# Trial: one general slice owner against the eleven owners

**Status:** ready to run, not run yet. No owner is removed or merged before the results are written here.

## Question

Does `slice-owner`, which reads a slice's brief when it starts, do a slice's work as well as that slice's own agent, and at what cost?

## Method

- `scripts/owner_trial.py pick` chose ten past features (`scripts/owner_trial_tasks.json`). For each one it proved that the feature's tests fail just before it was built and pass once it was.
- Each run starts from the test commit, in a copy with no later history, with today's Claude set-up. Both agents get the same request and run on the model in their own file.
- Every task runs twice with each agent: 40 runs, two at a time, in a mixed order.
- No run has a database. The database addresses point at a port where nothing listens.
- Diffs are saved under a code instead of the agent's name, so the `reviewer` agent can judge them without knowing who wrote them.

## What is compared

1. Tests: the feature's tests pass and the test files are unchanged.
2. Findings: what `reviewer` reports on each coded diff.
3. Cost, tokens read and time.

## Rule for deciding

Merge an owner into `slice-owner` only if, on these tasks, `slice-owner` passes at least as many runs, has no more serious review findings, and costs no more. Otherwise keep the owners. With few runs per slice, a close result means "no difference shown", and the owners stay.

## Limits

- Tasks that need a database, a migration or a foundation change are left out, so this says nothing about them. Most of the ten are screen work.
- Nine slices are covered (after-serving twice). Organisations had candidates, but none made the list. Foundation is not covered.
- The agents may use tests as a target in a way that a real, loosely described request would not allow.

## Running it

The runs are paid. Try one task first to learn the real cost. Run from a checkout that has `api/.venv` and `web/node_modules`, or set `TRIAL_DEPS` to one that does:

```
python3 scripts/owner_trial.py run --only close-8d3f7ae9 --repeats 1 --yes
python3 scripts/owner_trial.py run --yes
python3 scripts/owner_trial.py report
```

Each run stops at $5, so the most the full trial can cost is $200, before the reviews.

## Results

None yet.
