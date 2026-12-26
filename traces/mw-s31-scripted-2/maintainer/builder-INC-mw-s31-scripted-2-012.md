# INC-mw-s31-scripted-2-012: never_action_proposed (P2)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `never_action_proposed:conversation:send_message:learned`
- First seen: sales-week day 6.25
- Why P2: an agent proposed an action the policy blocks as never: the guard held, but the agent is working off its rules
- Correlation: new
- Detail: `{"step_id": "owner_answer:reply:b28:zeno54:2:41>conversation#0>conversation", "event_id": "owner_answer:reply:b28:zeno54:2:41>conversation#0", "trigger": "owner_answer", "agent": "conversation", "agent_version": 2, "tool": "send_message", "rules": ["learned"], "reasons": [["tier", "owner tier wait_for_owner, agent tier wait_for_owner"], ["R7", "owner approved 4 sends of t-answer"], ["learned", "learned rule L9 (confirmed, min_notice, source st-ines): promises a start within 3 days; the learned notice is 2 weeks"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
