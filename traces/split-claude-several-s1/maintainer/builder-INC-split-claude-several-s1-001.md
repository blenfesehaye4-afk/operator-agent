# INC-split-claude-several-s1-001: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:outreach:send_message:learned`
- First seen: sales-week day 0.5
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: new
- Detail: `{"step_id": "assign:p28:first>outreach", "event_id": "assign:p28:first", "trigger": "assigned_outreach", "agent": "outreach", "agent_version": 4, "tool": "send_message", "rules": ["learned"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["learned", "learned rule L5 (confirmed, min_notice, source st-tomas): promises a start within 0 days; the learned notice is 5 working days (the sentence: \"How do you decide today which backlog items are clear enough to start on?\")"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
