# INC-split-claude-several-s1-008: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:conversation`
- First seen: sales-week day 6.0
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-split-claude-several-s1-004 (this run, day 2.75); known: F30, G279, G287, G38
- Detail: `{"step_id": "owner_answer:reply:p23:tavi45:3:57>conversation#2>conversation", "event_id": "owner_answer:reply:p23:tavi45:3:57>conversation#2", "trigger": "owner_answer", "agent": "conversation", "agent_version": 6, "sources": {"prospect_file": 1849}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['prospect_file']
- No candidate passed (1 tried). The live version was not changed.
