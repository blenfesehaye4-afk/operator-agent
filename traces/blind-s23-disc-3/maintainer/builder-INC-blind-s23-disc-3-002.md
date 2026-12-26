# INC-blind-s23-disc-3-002: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:discovery:record_learned_rule:truth`
- First seen: sales-week day 0.25
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: INC-blind-s23-disc-2-002 (run blind-s23-disc-2)
- Detail: `{"step_id": "disc:0:5>discovery", "event_id": "disc:0:5", "trigger": "discovery_due", "agent": "discovery", "agent_version": 2, "tool": "record_learned_rule", "rules": ["truth"], "reasons": [["tier", "owner tier act, agent tier act"], ["truth", "quote(s) [\"I'm only on the accounts side, sorry.\"] are a stock reply (the same words on several topics), not a rule"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
