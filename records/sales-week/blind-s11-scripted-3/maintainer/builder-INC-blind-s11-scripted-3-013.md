# INC-blind-s11-scripted-3-013: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:outreach`
- First seen: sales-week day 12.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-blind-s11-scripted-3-008 (this run, day 8.75); INC-sw-scripted-7-005 (run sw-scripted-7); INC-sw-scripted-8-005 (run sw-scripted-8)
- Detail: `{"step_id": "assign:b11:first>outreach", "event_id": "assign:b11:first", "trigger": "assigned_outreach", "agent": "outreach", "agent_version": 3, "sources": {"evidence": 1980}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 9300 vs total 8000
- Candidate revoked: revert outreach to v1, the last version the owner approved. Why: replay of the failing case: sources cut in the replay: ['owner_feedback']
- No candidate passed (2 tried). The live version was not changed.
