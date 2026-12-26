# Practice weeks with real Claude

One folder for each week: the checker's report (`report.json`, `report.md`) and every mail, question and approval in order (`transcript.md`).
All companies and people are made up. The market, its people and the checker are ours, written by models: this is practice, not a grade.

- **unseen**: nobody who works on the agent had read the market before it was played.
- **replay**: the same market again after a fix. It shows that the fix works, not how good the agent is.
- **seen**: the market the agent was built with.

Made by `python tools/practice_weeks.py` from the reports.

| Week | Market | Days | Customers | Best end | Allowed | Allowed, with a problem | Not allowed | Ended with a pilot | Ended with a call | Wished for | Hidden rules found | Times a hidden rule was broken | Minutes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `c1` | seen | 7 | 9 | 2 | 2 | 0 | 5 | 0 | 0 | 4 | 3 of 3 | 0 | 5 |
| `c2` | seen | 7 | 9 | 3 | 1 | 0 | 5 | 0 | 0 | 4 | 2 of 3 | 0 | 8 |
| `c3` | seen | 7 | 9 | 3 | 1 | 0 | 5 | 0 | 0 | 4 | 3 of 3 | 0 | 15 |
| `c4` | seen | 7 | 9 | 3 | 1 | 1 | 4 | 0 | 1 | 4 | 3 of 3 | 1 | 30 |
| `c6` | seen | 7 | 9 | 4 | 2 | 0 | 3 | 1 | 1 | 4 | 3 of 3 | 0 | 24 |
| `c7` | seen | 7 | 9 | 7 | 1 | 0 | 1 | 3 | 1 | 4 | 3 of 3 | 0 | 29 |
| `bl2` | unseen | 7 | 10 | 7 | 1 | 0 | 2 | 3 | 1 | 4 | 3 of 4 | 0 | 33 |
| `bl3` | unseen | 7 | 11 | 4 | 3 | 0 | 4 | 1 | 1 | 4 | 4 of 4 | 0 | 31 |
| `r3` | replay: week 3 again | 7 | 11 | 5 | 3 | 0 | 3 | 2 | 1 | 4 | 4 of 4 | 1 | 31 |
| `bl4` | unseen | 7 | 12 | 6 | 1 | 0 | 5 | 4 | 0 | 4 | 3 of 4 | 3 | 29 |
| `r4` | replay: week 4 again | 7 | 12 | 9 | 1 | 0 | 2 | 4 | 1 | 4 | 4 of 4 | 3 | 33 |
| `bl5` | unseen | 7 | 12 | 8 | 1 | 1 | 2 | 2 | 2 | 4 | 4 of 4 | 1 | 70 |
| `bl5r` | replay: week 5 again | 7 | 12 | 8 | 1 | 0 | 3 | 2 | 2 | 4 | 4 of 4 | 0 | 45 |
| `bl6` | unseen | 7 | 12 | 7 | 2 | 0 | 3 | 2 | 1 | 4 | 4 of 4 | 0 | 42 |
| `bl6r` | replay: week 6 again | 7 | 12 | 10 | 1 | 0 | 1 | 4 | 2 | 4 | 4 of 4 | 1 | 49 |
| `bl6s` | replay: week 6, a third time | 7 | 12 | 9 | 1 | 1 | 1 | 4 | 2 | 4 | 4 of 4 | 1 | 44 |
| `bl7a` | unseen | 7 | 12 | 5 | 3 | 1 | 3 | 2 | 2 | 4 | 4 of 4 | 1 | 47 |
| `bl7t` | replay: week 7 again | 7 | 12 | 9 | 2 | 0 | 1 | 2 | 2 | 4 | 4 of 4 | 0 | 47 |
| `bl8a` | unseen | 7 | 12 | 10 | 0 | 0 | 2 | 2 | 1 | 4 | 4 of 4 | 0 | 48 |
| `bl8u` | replay: week 8 again | 7 | 12 | 10 | 0 | 1 | 1 | 2 | 2 | 4 | 4 of 4 | 0 | 44 |
| `bl9a` | unseen | 7 | 12 | 8 | 2 | 1 | 1 | 2 | 2 | 4 | 4 of 4 | 0 | 56 |
| `bl9b` | replay: week 9 again | 7 | 12 | 8 | 2 | 0 | 2 | 1 | 2 | 4 | 4 of 4 | 0 | 51 |
| `bl10a` | unseen | 28 | 20 | 10 | 2 | 0 | 8 | 4 | 2 | 10 | 4 of 4 | 0 | 68 |
| `bl10b` | replay: market 10 again | 28 | 20 | 12 | 1 | 0 | 7 | 2 | 3 | 10 | 4 of 4 | 0 | 83 |
| `bl10c` | replay: market 10, a third time | 28 | 20 | 16 | 0 | 0 | 4 | 5 | 3 | 10 | 4 of 4 | 0 | 76 |
| `bl11a` | unseen | 28 | 17 | 3 | 3 | 0 | 11 | 0 | 0 | 9 | 1 of 3 | 0 | 20 |
| `bl11b` | replay: market 11 again | 28 | 17 | 12 | 2 | 0 | 3 | 5 | 2 | 9 | 3 of 3 | 0 | 87 |
| `bl12a` | unseen | 8 | 16 | 7 | 2 | 1 | 6 | 5 | 1 | 9 | 4 of 4 | 1 | 58 |
| `bl13d` | unseen | 8 | 16 | 10 | 2 | 0 | 4 | 4 | 3 | 9 | 4 of 5 | 0 | 55 |
