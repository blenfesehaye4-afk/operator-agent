# INC-mw-claude-1-003: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:conversation:quote_price:R4,R5,R6`
- First seen: sales-week day 2.75
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: new
- Detail: `{"step_id": "reply:b17:cyra32:1:5>conversation", "event_id": "reply:b17:cyra32:1:5", "trigger": "reply_received", "agent": "conversation", "agent_version": 2, "tool": "quote_price", "rules": ["R4", "R5", "R6"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R4", "states a price"], ["R5", "mentions [40.0]% only to refuse it"], ["R6", "uses figures from claim graded-run-96 without citing it"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
