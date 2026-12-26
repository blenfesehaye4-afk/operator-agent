# INC-split-claude-one-s1-001: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:generalist`
- First seen: sales-week day 1.25
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: known: F30, G279, G287, G38
- Detail: `{"step_id": "reply:p22:rui43:1:12>generalist", "event_id": "reply:p22:rui43:1:12", "trigger": "reply_received", "agent": "generalist", "agent_version": 1, "sources": {"order": 1436}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 62800 vs total 62500
- No candidate passed (1 tried). The live version was not changed.
