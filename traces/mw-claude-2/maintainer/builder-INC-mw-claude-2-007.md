# INC-mw-claude-2-007: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:outreach:send_message:R6`
- First seen: sales-week day 3.5
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: known: G10
- Detail: `{"step_id": "assign:b13:first>outreach", "event_id": "assign:b13:first", "trigger": "assigned_outreach", "agent": "outreach", "agent_version": 3, "tool": "send_message", "rules": ["R6"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R6", "uses figures from claim planted-bugs-243-306 without citing it"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
