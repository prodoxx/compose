---
title: "New infrastructure is never a compose ruling, even in planning"
author: Reggie
date: 2026-12-07
branch: main
cost: { minutes: 5, tokens: 88057 }
id: l-f887e9d0
scope: repo
status: active
src: agent
touches:
  - tests/test_decide.py
  - bin/fc_decide.py
  - SKILL.md
---

## Decided
- A ruling (`compose decide --ruling`) never covers new infrastructure the team would run or pay for: a hosted datastore, table, queue, bucket, cache cluster or cloud service, a hosted third-party service, an IAM role, or the infra-as-code stack that creates one.
  It goes to the product owner as one needs-user line with the recommendation, even when nothing is deployed yet.
- The bug: a planning session on JOB-749 ruled D19 (a DynamoDB table for the selector cache) and D29 (its CloudFormation stack and IAM role) as compose's own calls, and the engineering manager later cited the table as settled.
  "Easily reversible" was read as "nothing deployed yet", but undoing infrastructure later costs the team, not only compose.

## Watch out
- The CLI gate is a word list (fc_decide.INFRA): service names plus `new <kind>`. It cannot see a vendor it does not name, so the prose rule (SKILL.md "Rule, do not stall", 0b, 0h, 3b, 8) is what covers the rest.
- A ruling that only mentions infrastructure the project already runs (say, an existing DynamoDB table) is refused too; that stall is accepted over the silent new-infra ruling.
- Words kept rulable on purpose: SQLite, in-memory and browser storage, `lambda` alone, `new stack` (compose's branch stacks), `new server action`.

In the code: bin/fc_decide.py INFRA and irreversible(); tests/test_decide.py test_a_ruling_on_new_infrastructure_*.
