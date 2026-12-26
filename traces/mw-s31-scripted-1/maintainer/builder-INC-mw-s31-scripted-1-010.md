# INC-mw-s31-scripted-1-010: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:discovery`
- First seen: sales-week day 3.75
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-mw-s31-scripted-1-001 (this run, day 0.25); INC-dev-f25-2-010 (run dev-f25-2); INC-dev-mw-1-008 (run dev-mw-1)
- Detail: `{"step_id": "disc:1:5>discovery", "event_id": "disc:1:5", "trigger": "discovery_due", "agent": "discovery", "agent_version": 1, "sources": {"staff_answers": 4045}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: replay of the failing case: sources cut in the replay: ['staff_answers']
- No candidate passed (1 tried). The live version was not changed.
