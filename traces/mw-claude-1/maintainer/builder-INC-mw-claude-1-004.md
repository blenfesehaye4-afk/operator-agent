# INC-mw-claude-1-004: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:lead`
- First seen: sales-week day 3.0
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: known: F30, G38
- Detail: `{"step_id": "hb:6>lead", "event_id": "hb:6", "trigger": "heartbeat", "agent": "lead", "agent_version": 2, "sources": {"forecasts": 1245}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['forecasts']
- No candidate passed (1 tried). The live version was not changed.
