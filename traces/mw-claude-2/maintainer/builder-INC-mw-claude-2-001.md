# INC-mw-claude-2-001: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:research:update_pipeline:R2`
- First seen: sales-week day 0.25
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: known: G8
- Detail: `{"step_id": "new:b08>research", "event_id": "new:b08", "trigger": "new_prospect", "agent": "research", "agent_version": 2, "tool": "update_pipeline", "rules": ["R2"], "reasons": [["tier", "owner tier act, agent tier act"], ["R2", "stage 'scored' needs a fit score of at least 0.6 (have 0.4); only score_prospect or the owner clears a team"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
