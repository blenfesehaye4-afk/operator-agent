# INC-split-claude-several-s1-004: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:conversation`
- First seen: sales-week day 2.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: known: F30, G279, G287, G38
- Detail: `{"step_id": "reply:p13:yusuf24:2:22>conversation", "event_id": "reply:p13:yusuf24:2:22", "trigger": "reply_received", "agent": "conversation", "agent_version": 6, "sources": {"prospect_file": 2047}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['prospect_file']
- No candidate passed (1 tried). The live version was not changed.
