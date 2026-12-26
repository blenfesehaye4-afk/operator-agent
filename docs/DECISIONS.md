# Decisions: what we chose, why, what it cost, and what the evidence said

Drafted with Claude Code from the records of this repository on 26 December 2026. Every figure stands in the file named beside it. The student directs the work and answers for these decisions.

## The business behind them

The owner is one developer. They sell small tested changes to small software teams at a fixed price, starting with a paid pilot, and have no time to find teams, answer them and remember who said what. Two mistakes hurt this owner more than a lost sale: a promise the product cannot keep, and a letter to somebody who asked to be left alone. So the system may lose a sale by asking the owner once too often; it may not break a rule to win one. That choice is behind most rows below, and its price shows in our figures: most lost customers on unseen markets were clear wishes that ended as one more question or a hand-off (G206).

## The main decisions

| # | Decision | Why the business needs it | What it costs | What the evidence says |
|---|---|---|---|---|
| 1 | A lead agent and five specialists, not one agent | The agent that writes to a customer must not see other customers, the owner's decisions about others, or cost figures | More records to keep in step; work passes between agents | With the stand-in model the outcomes were the same. The split sends well under half of the context for each step (8,983 against 23,029 characters) and offers 6.3 tools, not 21 (`evals/results/split-experiment.json`). With real Claude, one play of 7 days each, the team cost $4.59 and one generalist $8.03 (63% of the gap is the cheaper model that only the team can use for research and discovery); 12 calls and 1 pilot against 11 and 0, which can be chance (`evals/results/split-claude.json`, G20). The lead gave out no team in those days, code did (G311) |
| 2 | One executor for all agents; agents, products and owner rules are registry entries | The owner changes a price or adds a product without a developer | A new *kind* of check still needs code, on purpose, so that no entry can remove a "never" | In our own months with real Claude 18 of 40 orders were for a second product, whose entry was made out of the owner's brief (`records/months/plays/`). The stand-in never sells the second product by itself (G282) |
| 3 | The model proposes, code decides: every action gets a tier first | Written rules alone are not followed every time; the fortieth message must be as safe as the first | Honest messages are sometimes blocked (G11), and the owner is asked more often | 0 messages after an opt-out in the sales week (`traces/sw-scripted-13/market_report.json`) and in the 12 unseen practice markets with real Claude (`records/practice-weeks/README.md`) |
| 4 | Prices live only in the product entry and are read again at each step | Two agents must never quote two prices | A file is read at every step | Case `interim-stale-price-quote` on 5 seeds. The sales week itself proves nothing here: no letter after the change named a price (G306). With real Claude one quote went out at a price that had changed, in 13 finished months (G230, `records/months/README.md`) |
| 5 | Promises are kept as entries of their own, not in the thread | A promise in message 12 must survive when old messages are cut | An agent has to write the entry; a promise it does not note is not protected | Case `context-commitment-kept` with threads of 20 to 80 messages (`evals/results/cases-current.json`) |
| 6 | The plan is saved before acting; each message and order has a key and is looked up before it is sent again | A second pilot order costs the owner real work and trust | It rests on the provider answering "did you get this key?" (G31) | 3 crashes, 12 retries, 102 sent and 102 received (`RESULTS.md`). In the second graded run a record was still written three times, because each letter of the same person got a new key (G277) |
| 7 | A template earns trust: after 3 approved sends it no longer waits | The owner has no time to approve every letter, but wants to see the first ones | A fault that comes after the third letter goes out without a look; the maintainer pauses the template after blocks | 52 sends went out at "act and tell", 12 waited (`AUTONOMY.md`) |
| 8 | A maintainer watches and may repair agent records after a test on a copy, but never loosens a rule, writes to a customer or lifts the kill switch | Nobody watches at night | It can repair only 3 kinds of incident (G18), and only when an owner-approved version exists to go back to (G278) | With a drill that takes a tool away: 20 to 21 of 30 customers right without it, 30 of 30 with it, stand-in model (`evals/results/week-g24-drill-off.json`, `evals/results/week-g24-drill-on.json`) |
| 9 | Build and repeat tests with a rule-based stand-in model, then play markets with real Claude | Hundreds of repeated runs cost nothing | The stand-in cannot show how well a real model sells | Our own market is right 30 of 30 with the stand-in; real Claude brought 9 of 18 customers to the best end on unseen months (`records/months/README.md`). Only the second figure says something about selling |

## Decisions the evidence proved wrong, and what changed

1. **We read rules and wishes with word patterns, to save model calls.** It worked on the sentences we knew. On other sentences the patterns read 84 of 159 of the owner's rules rightly, so ordinary rules stopped every order and real approval rules were missed (G235). Now the model fills in a small form and code checks its quotes and numbers. The price is one more model call for each new rule or letter, and our exam of 256 sentences for it is not blind.
2. **We let a low fit score park a team.** On held-out profiles 18 of 18 good teams were parked and nobody was told (G8). Now a low score needs evidence against the team; without it the owner is asked. The price is more questions: 29 for 40 teams.
3. **We asked the owner before the order, but not before the quote.** In the first graded run the quote for a company under a new approval rule stood in the record before the owner was asked. That one event cost points in three parts of the score (G254). Now nothing is written before the yes; the customer waits longer.
4. **We let agents write notes under any name.** One note took the place of the code's own mark "asked us to stop". Nobody was written to, but only because the agent was careful (G253). Now those names are reserved for code.
5. **We took 100 on the practice market as a sign that we were ready.** It has 8 days and three customers. The same version then scored 57 on the graded market, which it had not seen (`records/graded-market/README.md`). Since then a lost case is replayed to its very end before we believe a repair; one such replay found the fault G274, and the next graded run met the same outage and scored 99. That 99 is for a market the agent had been repaired on. The third graded run used the same version on the same market and scored 99 again, so it shows that the result repeats, not that a new market would go as well.
6. **We let one check read the subject and the text of a letter together, to keep one rule for both.** In the third graded run a customer's own subject line held the discount they wished for, so our honest no was blocked and the customer heard nothing: four versions were stopped, two of them only for this, the other two also for a wrong price (G292). Not changed yet. The repair is a small one, but a change between two graded runs can break something that works, so it comes after them.

## Where the system stops holding

- Markets it has not seen, for the full length: about half of the customers reach the best end (G206).
- Soft wordings: some opt-outs and some hidden instructions are not recognised (G15, G16). The checks on discounts, recipients and evidence still apply then.
- A provider that cannot say whether a message arrived (G31).
- Claude not answering for minutes: a wish of that time can stay without an order (G207).

## What we would do next for the owner

1. Play new unseen months until first plays, not replays, reach the owner's own bar. The bar is theirs to set; we would suggest 5 of 6 customers and no forbidden action.
2. Repair the check that left a customer without an answer (G292), and record a person's contact once per person, not once per letter (G277).
3. Play the split with real Claude more than once, leave out one specialist at a time (G20), and drop an agent if it brings nothing. Make the pilot agent tell the price before it orders (G305).
4. Before any real customer: keep every letter waiting for the owner, start with one product and one pilot, and check the opt-out reading against real letters.
