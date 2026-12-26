# INC-split-claude-one-s1-004: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:generalist:quote_price:R5`
- First seen: sales-week day 4.0
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: known: F11, F16, F17, G11, G205, G25, G275, G292
- Detail: `{"step_id": "reply:p14:ben27:1:40>generalist", "event_id": "reply:p14:ben27:1:40", "trigger": "reply_received", "agent": "generalist", "agent_version": 1, "tool": "quote_price", "rules": ["R5"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R5", "discount [30.0] is not an approved discount"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
