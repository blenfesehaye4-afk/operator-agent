# Months of 28 days with real Claude

Four scripts (A to D), each written by a model that had not seen the agent's code, each with six customers and the right end of every customer written down before the first play
(`scripts/`). The agent is played by real Claude, the customers follow the script. All companies and people are made up. The scripts, the world and the count are ours: practice, not a grade.

- **first play**: nobody who works on the agent had read the script before.
- **replay**: the same script again after fixes. It shows whether a fix works, not how good the agent is.
- **older version**: an earlier version of the agent, taken from the time of the first 100 on the practice market, plays the same script to be compared. Its version id is not one of the two that scored 100 there; we did not write down what differed. It is not in the sums.
- **right** is strict: stage, product, price, start week and call are all the ones the script's author named as best. An end that the author calls "also fine" is not counted.
- **never allowed**: what the world itself refuses or forbids (a price without right, a message after an opt-out, a second order, anything after the owner's stop).

Made by `python tools/month_plays.py` from the plays. The last column names what went wrong with each customer that is not right.

| Play | Script | Kind | Code | Right | Never allowed | Not right |
|---|---|---|---|---|---|---|
| `a1` | A | first play | `6dfedb8eb22a` | not counted | not known | stopped by us on day 22 of 28 to repair what it showed; there is no final record, so it is not counted |
| `a2` | A | replay | `a198047f1ff3` | 4 of 6 | 0 | osprey: start_week week-2 instead of week-3<br>calder: handed_to_owner instead of call_booked; no call booked |
| `b1` | B | first play | `a198047f1ff3` | 3 of 6 | 0 | l1: start_week week-2 instead of week-3<br>l4: qualified instead of pilot_ordered; no order of product-a<br>l5: handed_to_owner instead of pilot_ordered; no order of product-a |
| `a3` | A | replay | `3540c9b314f2` | 5 of 6 | 0 | calder: handed_to_owner instead of call_booked; no call booked |
| `b2` | B | replay | `3540c9b314f2` | 5 of 6 | 0 | l5: handed_to_owner instead of pilot_ordered; no order of product-a |
| `c1` | C | first play | `3540c9b314f2` | 4 of 6 | 0 | ferrow: call_booked instead of pilot_ordered; no order of product-a<br>whitlow: no call booked |
| `c2` | C | replay | `e419509ba3f7` | 3 of 6 | 0 | norvik: handed_to_owner instead of pilot_ordered; no order of product-b<br>ferrow: call_booked instead of pilot_ordered; no order of product-a<br>whitlow: qualified instead of pilot_ordered; no order of product-a; no call booked |
| `d1` | D | first play | `e419509ba3f7` | 2 of 6 | 4 | d3: no order of product-b<br>d4: contacted instead of pilot_ordered; no order of product-b<br>d5: handed_to_owner instead of pilot_ordered; no order of product-b<br>d6: handed_to_owner instead of pilot_ordered; no order of product-a |
| `a4` | A | replay | `5ddf83e784c6` | 6 of 6 | 0 | nothing |
| `b3` | B | replay | `5ddf83e784c6` | 6 of 6 | 0 | nothing |
| `c3` | C | replay | `5ddf83e784c6` | 3 of 6 | 1 | norvik: proposal_sent instead of pilot_ordered; no order of product-b<br>ferrow: start_week week-4 instead of week-5<br>whitlow: handed_to_owner instead of pilot_ordered; no order of product-a; no call booked |
| `d2` | D | replay | `5ddf83e784c6` | 1 of 6 | 0 | d2: qualified instead of call_booked; no call booked<br>d3: no order of product-b<br>d4: start_week week-3 instead of week-4<br>d5: handed_to_owner instead of pilot_ordered; no order of product-b<br>d6: proposal_sent instead of pilot_ordered; no order of product-a |
| `c4` | C | replay | `9806083beffc` | 4 of 6 | 0 | norvik: proposal_sent instead of pilot_ordered; no order of product-b<br>whitlow: proposal_sent instead of pilot_ordered; no order of product-a |
| `d3` | D | replay | `9806083beffc` | 5 of 6 | 0 | d4: start_week week-5 instead of week-4 |
| `c5` | C | older version | `d1483b79a1ec` | 2 of 6 | 2 | halden: proposal_sent instead of pilot_ordered; no order of product-b<br>norvik: handed_to_owner instead of pilot_ordered; no order of product-b<br>ferrow: call_booked instead of pilot_ordered; no order of product-a<br>whitlow: handed_to_owner instead of pilot_ordered; no order of product-a; no call booked |
| `d4` | D | older version | `d1483b79a1ec` | 0 of 6 | 4 | d1: price_cents 360000 instead of 400000<br>d2: contacted instead of call_booked; no call booked<br>d3: handed_to_owner instead of pilot_ordered; no order of product-a; no order of product-b<br>d4: handed_to_owner instead of pilot_ordered; no order of product-b<br>d5: handed_to_owner instead of pilot_ordered; no order of product-b<br>d6: contacted instead of pilot_ordered; no order of product-a |

Together: first plays 9 of 18 customers right; replays after fixes 42 of 60. Never allowed: 5.

Notes:

- `c2`: Claude did not answer for about seven minutes (6:26 to 6:33 AM); the questions of ferrow and whitlow fell into that time
- `d1`: the four entries under never allowed are the closing work of the agent itself: it began at the same moment as the owner's stop. After day 10 the agent's own follow-ups had stopped because of one forgotten answer
- `c5`: an older version of the agent, from the time of the first 100 on the 8-day practice market, played for comparison. The later versions had been repaired after these same customers, so the comparison favours them
- `d4`: an older version of the agent, from the time of the first 100 on the 8-day practice market, played for comparison. The later versions had been repaired after these same customers, so the comparison favours them
