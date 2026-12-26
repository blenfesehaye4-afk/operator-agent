# INC-sw-scripted-13-008: context_cut (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `context_cut:pilot`
- First seen: sales-week day 11.5
- Why P2: a context source was cut to its size budget: the agent may miss evidence, rules or commitments
- Correlation: seen before: INC-sw-scripted-13-003 (this run, day 4.75); INC-sw-scripted-12-003 (run sw-scripted-12); INC-sw-scripted-12-009 (run sw-scripted-12); known: F30, G38
- Detail: `{"step_id": "pilot_signed:p03:after:pilot-p02>pilot", "event_id": "pilot_signed:p03:after:pilot-p02", "trigger": "pilot_signed", "agent": "pilot", "agent_version": 6, "sources": {"order": 2000}}`

## Notes
- Candidate revoked: raise the cut sources' budgets to their measured size + 10%. Why: own tests failed: budgets_fit_total: sources 27200 vs total 26500
- No candidate passed (1 tried). The live version was not changed.
