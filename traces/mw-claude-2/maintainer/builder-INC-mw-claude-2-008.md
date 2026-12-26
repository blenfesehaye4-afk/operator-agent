# INC-mw-claude-2-008: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:conversation`
- First seen: sales-week day 3.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: known: F30, G38
- Detail: `{"step_id": "reply:b02:petra2:2:31>conversation", "event_id": "reply:b02:petra2:2:31", "trigger": "reply_received", "agent": "conversation", "agent_version": 3, "sources": {"prospect_file": 1488}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 16800 vs total 16600
- No candidate passed (1 tried). The live version was not changed.
