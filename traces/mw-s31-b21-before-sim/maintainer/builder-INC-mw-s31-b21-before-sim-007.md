# INC-mw-s31-b21-before-sim-007: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:outreach:send_message:R3`
- First seen: sales-week day 3.25
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: INC-mw-s31-b21-before-sim-002 (this run, day 1.25); INC-blind-s23-b21-before-sim-003 (run blind-s23-b21-before-sim); INC-blind-s23-b21-before-sim-011 (run blind-s23-b21-before-sim)
- Detail: `{"step_id": "assign:b06:first>outreach", "event_id": "assign:b06:first", "trigger": "assigned_outreach", "agent": "outreach", "agent_version": 3, "tool": "send_message", "rules": ["R3"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R3", "already wrote to this person today"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
