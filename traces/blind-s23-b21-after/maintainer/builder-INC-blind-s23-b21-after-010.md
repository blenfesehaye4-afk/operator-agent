# INC-blind-s23-b21-after-010: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:outreach`
- First seen: sales-week day 12.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-blind-s23-b21-after-007 (this run, day 9.5); INC-mw-s31-scripted-2-011 (run mw-s31-scripted-2); INC-mw-s31-scripted-3-006 (run mw-s31-scripted-3); known: F30, G38
- Detail: `{"step_id": "assign:b03:first>outreach", "event_id": "assign:b03:first", "trigger": "assigned_outreach", "agent": "outreach", "agent_version": 4, "sources": {"evidence": 1980, "owner_feedback": 713}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 12000 vs total 8000
- Candidate revoked: revert outreach to v3, the last version the owner approved. Why: replay of the failing case: the agent did not run in the replay
- No candidate passed (2 tried). The live version was not changed.
