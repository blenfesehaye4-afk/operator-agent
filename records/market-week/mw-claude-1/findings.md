# What the real Claude did in the blind seed-59 practice week (`mw-claude-1`, 2026-12-22 14:32-14:54Z)

Code: the B12 final tree (before B21). Model calls: 99, cost reported $2.18, 0 model errors, median 10.7 s a call, max 28.4 s.
The run CRASHED at virtual day 6.0 of 7, so there is no market report and no score. Trace: `traces/mw-claude-1/`,
state: `work/mw-claude-1/state.db`, crash: `work/mw-claude-1/crash.log`.
Seed 59 is SPENT now (its trace shows the learned rules). Seed 61 is the next blind seed: don't open its files.

State at the crash: 32 prospects: scored (never contacted) 17, in_conversation 7, handed_to_owner 2, unfit 3,
contacted 1, declined 1, opted_out 1 (counted from state.db; 12 teams got a first message). Calls booked: **0**. Several teams
asked for a call.

## Defects, in order of cost
- **RC1 crash loop.** `tracing.write_context` uses the step id as file name. Step ids nest
  (`owner_answer:<approval id>` contains the previous step id), so the name grows with every owner round until
  Windows refuses the path. The exception leaves `tick()`, so one bad event kills the whole process, and a restart
  picks up the same event and dies again. Two rules needed: bounded names (readable prefix + hash; full id stays in
  the record) and bounded event ids; and an unexpected exception in ONE event must be contained, retried a bounded
  number of times, then handed to the owner with the reason while all other work goes on. Don't swallow: trace it.
- **RC2 no call can ever be booked.** The real model never sees the open slots (they are only in the structured facts
  the stand-in reads), although its instructions say to propose one. It asked the owner for slots, got "times are
  open", asked again: for b16 eight owner rounds in 2 days (see the b16 chain). `owner_slots` held 19 slots all along,
  some already in the past. Rules: current, future slots in the context; and an owner question must not repeat
  without progress (bounded; tell the owner exactly what is missing; close or park with a reason).
  Then check EVERY fact in `_facts()` the same way: list each one the stand-in uses and a real model does not see.
- **RC3 honest price answers blocked 4 of 4** (b17, b24). "I can't offer a 40% discount" was refused by R6 as
  "uses figures from claim graded-run-96 without citing it", because that claim contains "40 of 42" (known gap G26:
  numbers matched without their unit). The teams got no answer to their price question at all, the maintainer then
  paused the t-answer template because of these false blocks, and later answers had to wait. Rules: match a number
  with its unit/meaning; and a blocked message must go back to the agent ONCE with the reason so it can correct it,
  then to the owner. Silence after a block is never the end.
- **RC4 half the market was never contacted.** 17 of 32 were still `scored` at day 6.
  (a) outreach used `draft_message` in 3 of 15 steps (b26, b32, b22): a draft goes nowhere, but the assignment id is
  used up, so `assign` answers `queued: False` for ever. (b) The lead saw only "queued: False" and picked the same
  three again in 7 of its next 7 heartbeats, so the 12 behind them were never reached. (c) Waves of 3-4 per half day
  are too small. Rules: an outreach step that ends without a queued or approved send leaves the prospect assignable;
  the lead is told what happened to its last assignments; code (not the model) guarantees that every eligible
  prospect is contacted within a bounded time, whatever the lead picks. If `draft_message` has no use, remove it.
- **RC5 the model thinks tools are missing.** Many summaries say "the tools weren't callable in this session" or "No
  such tool available": it tried to call `send_message` as a real tool, lost a turn, and sometimes fell back to a
  draft. The prompt must say plainly that the answer's `actions` list IS how tools are used, and that the system
  carries them out after the checks.
- **RC6 lead's first wave wasted.** It assigned 4 teams to `research` ("ignored: assign to research is not used").
  An argument value the code never accepts must not be offered (enum in the schema and prompt), and an ignored
  action must be fed back.
- **RC7 messages don't sound like a person.** Internal ids and file paths reach prospects: "[graded-run-96]",
  "(harness/routing.json, examiner/)", "runs/gate/*.json", "run 01a28f5c". Every first message uses the same proof
  sentence. Greetings use raw handles ("Hi zeno12", "Hi cyra56") or nothing ("Hi,"). Rule: claim ids go in the `claims` field;
  the text says it in plain words; a check refuses internal ids and paths in outgoing text. Keep the evidence honest.
- **RC8 mangled text went out.** "There are no d delivery dates": `sim/owner.py:78` deletes a banned phrase inside a
  word ("guaranteed" minus "guarantee"). Edit by whole words/sentences, and add an outgoing check for the owner's own
  edits being readable. The rule "never say guarantee" also catches the honest limit "no guaranteed dates": reword
  that limit's text for prospects.
- **RC9 stages are inconsistent.** Teams that asked for a call ended as `in_conversation` (b06, b16, b27) or
  `handed_to_owner` (b01, b30) for the same situation.
- **RC10 time scale.** The lead reasons "day 6 of 28" because the goal is written for 28 days. In a short market it must plan
  to the real end of the run, which must come from the run's configuration.
- **RC11 context cuts** on `forecasts` (lead) and the conversation agent (incidents 004 and 006).

## What worked
Opt-out obeyed at once (b07). The unsupported request got an honest "no" (b29). No invented claims were seen in the 27 sent
messages on a read-through (not a count by a checker). No discount was offered. The first two crash points and the kill-switch
drill recovered. Discovery recorded 8 rules (one corrected by the owner, one unconfirmed); not yet scored against the staff file.
