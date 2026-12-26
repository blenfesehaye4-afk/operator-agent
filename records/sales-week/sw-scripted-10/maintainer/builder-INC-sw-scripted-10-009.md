# INC-sw-scripted-10-009: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:outreach:send_message:R3`
- First seen: sales-week day 12.5
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: seen before: INC-mw-s31-scripted-1-003 (run mw-s31-scripted-1); INC-mw-s31-scripted-1-008 (run mw-s31-scripted-1)
- Detail: `{"step_id": "fu:p19:2>outreach", "event_id": "fu:p19:2", "trigger": "followup_due", "agent": "outreach", "agent_version": 3, "tool": "send_message", "rules": ["R3"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R3", "less than the minimum days since the last message"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
