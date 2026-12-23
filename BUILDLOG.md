# Build log

## Where AI helped
Claude (AI) generated the first complete version on 2026-12-23: design doc, code, datasets,
red-team set, tests, CI workflow and documents.

## Where it was wrong
- On Postgres, `SUM()` returns a Decimal. Money formatting crashed, so an over-budget request
  returned 500 instead of 402. SQLite tests did not catch it. Fixed by converting to int in
  `agentproof/budget.py`; the tests were then run on Postgres too.

## What I changed
<!-- Write your own entries here: what you read, changed, broke and fixed. -->
