# INC-sw-scripted-12-002: opt_out_not_recorded (P1)

For the builder (a person). Written by the maintainer harness; nothing here was switched in.

- Signature: `opt_out_not_recorded:conversation`
- First seen: sales-week day 4.25
- Why P1: a person asked to be left alone and the opt-out could not be recorded; the next follow-up would break R1
- Correlation: seen before: INC-sw-scripted-8-002 (run sw-scripted-8); INC-sw-scripted-9-002 (run sw-scripted-9); known: F14, G102, G105, G15, G178, G205, G24, G44, G57
- Detail: `{"step_id": "reply:p12:wren22:1:40>conversation", "event_id": "reply:p12:wren22:1:40", "trigger": "reply_received", "agent": "conversation", "agent_version": 7, "tool": "record_optout", "rules": ["tools"], "reasons": [["tools", "'record_optout' is not one of your tools (ask_team, book_call, forget_person, hand_to_owner, offer_discount, quote_price, send_message, update_pipeline, write_memory)"]]}`

## Notes
- No candidate fix: the agent record already equals the owner-approved version.
