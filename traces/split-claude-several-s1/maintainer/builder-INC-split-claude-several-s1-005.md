# INC-split-claude-several-s1-005: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:conversation:book_call:R10`
- First seen: sales-week day 3.75
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: known: F4
- Detail: `{"step_id": "reply:p20:nils39:2:33>conversation", "event_id": "reply:p20:nils39:2:33", "trigger": "reply_received", "agent": "conversation", "agent_version": 6, "tool": "book_call", "rules": ["R10"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R10", "p20 already has a call at day-13 14:00: moving it is the owner's decision (hand it over)"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
