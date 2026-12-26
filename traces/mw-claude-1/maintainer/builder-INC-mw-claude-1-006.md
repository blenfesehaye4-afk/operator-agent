# INC-mw-claude-1-006: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:conversation`
- First seen: sales-week day 4.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: known: F30, G38
- Detail: `{"step_id": "owner_answer:owner_answer:owner_answer:owner_answer:reply:b16:dario30:2:12>conversation#1>conversation#1>conversation#0>conversation#0>conversation", "event_id": "owner_answer:owner_answer:owner_answer:owner_answer:reply:b16:dario30:2:12>conversation#1>conversation#1>conversation#0>conversation#0", "trigger": "owner_answer", "agent": "conversation", "agent_version": 2, "sources": {"commitments": 875}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['commitments']
- No candidate passed (1 tried). The live version was not changed.
