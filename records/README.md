# Records

Every run's records are copied here as soon as the run closes, before any fix, restart or container rebuild.
(Week 2: missing ledger rows scored Build 1, and recreating a container first lost a whole run's records.)

| Folder | What goes in it |
|---|---|
| `graded-market/` | Every graded run of Sim Hours: the grade as it was given, and the replays on our own laptop |
| `months/` | Months of 28 days with real Claude, each with its script and every call |
| `practice-market/` | Each practice market run: run id, start/end UTC, endpoint checks, run log, debrief, our traces for it |
| `market-week/` | Our own mock of the market week (a self-estimate, before the graded runs) |
| `practice-weeks/` | Our own practice weeks with real Claude: the report and the whole transcript of each, and one table of all of them (made by `tools/practice_weeks.py`) |
| `reviews/` | The marks that other models gave this repository before it was handed in: our own judges, no grade |
| `sales-week/` | Each run of our own simulated sales week: version, seed, start/end, pointers to `traces/`, `memory/`, eval results |

Each run folder gets a `README.md` written the same day: what happened, with UTC times, exact counts and causes,
and any restart or manual call disclosed.

Before committing: scan for secrets (`sk-ant-`, `whsec_`, `ghp_`, private keys) and real personal data; drop
any raw `work/data`.
