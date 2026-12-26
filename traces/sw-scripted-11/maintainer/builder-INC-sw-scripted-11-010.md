# INC-sw-scripted-11-010: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:discovery`
- First seen: sales-week day 14.0
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-sw-scripted-11-001 (this run, day 0.25); INC-mw-s31-scripted-3-001 (run mw-s31-scripted-3); INC-mw-s31-scripted-3-009 (run mw-s31-scripted-3)
- Detail: `{"step_id": "disc:1:4>discovery", "event_id": "disc:1:4", "trigger": "discovery_due", "agent": "discovery", "agent_version": 2, "sources": {"staff_answers": 4055}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['staff_answers', 'learned_rules']
- No candidate passed (1 tried). The live version was not changed.
