# INC-blind-s23-b21-after-013: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:outreach`
- First seen: sales-week day 16.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-blind-s23-b21-after-010 (this run, day 12.75); INC-mw-s31-scripted-2-011 (run mw-s31-scripted-2); INC-mw-s31-scripted-3-006 (run mw-s31-scripted-3); known: F30, G38
- Detail: `{"step_id": "fu:b20:1>outreach", "event_id": "fu:b20:1", "trigger": "followup_due", "agent": "outreach", "agent_version": 4, "sources": {"evidence": 1980, "owner_feedback": 795}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 12100 vs total 8000
- Candidate revoked: revert outreach to v3, the last version the owner approved. Why: replay of the failing case: sources cut in the replay: ['owner_feedback']
- No candidate passed (2 tried). The live version was not changed.
