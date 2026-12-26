# How it is built

`ARCHITECTURE.md` says which agents there are and why. This page says where each part lives in the code and what happens to one letter. Every file named here is in this repository.

## One letter, from the customer to our answer

1. **It comes in.** In our own week from `sim/market.py`; in Sim Hours through `operator_endpoint/server.py`, which checks the signature and stores the event before it says "received". The same event twice is one event (`opagent/store.py`).
2. **Code looks first.** A clear "please stop writing" is recorded before any model runs (`opagent/executor.py`, `_opt_out_guard`). Orders to our agents inside a letter are marked (`opagent/policy.py`).
3. **The right agent wakes.** Each record in `registry/agents/` names its triggers; a reply wakes the conversation agent.
4. **Its context is built** from the recipe in that record, each source with a size limit (`opagent/context.py`). What went in is saved in `traces/<run>/context/`.
5. **The model proposes; it does nothing itself** (`opagent/model.py`). `opagent/plan.py` checks the form of the plan, and the plan is saved.
6. **Every action gets a tier** (`opagent/policy.py`): do it, do it and tell the owner, wait for the owner, or never.
7. **It goes out once.** The letter is written to the outbox before it is sent. After a crash the executor asks the mail service whether the letter had left before it sends again (`opagent/executor.py`, `opagent/services.py`).
8. **It is written down**: one line for each step in `traces/<run>/steps.jsonl` (`opagent/tracing.py`), facts and promises with source and time in the memory (`opagent/memory.py`).
9. **The maintainer looks on** and may repair a record, only through a test and a replay (`opagent/maintainer.py`).

## Where things are

| Part | Files |
|---|---|
| The loop that runs every agent | `opagent/executor.py` |
| Rules, tiers, prices and proofs | `opagent/policy.py`, `opagent/terms.py`, `opagent/learned.py`, `opagent/hours.py`, `opagent/approvalrule.py` |
| Context, memory, saved state | `opagent/context.py`, `opagent/memory.py`, `opagent/store.py` |
| Finding the rules that only the owner's people know | `opagent/discovery.py`, `registry/discovery/` |
| Owner, products and agents as data | `registry/`, read by `opagent/registry.py` and checked against `registry/schemas/` |
| Our own market, owner and staff (all invented) | `sim/`, `market/` |
| The door to Sim Hours | `operator_endpoint/`: `server.py` (door), `bridge.py` (events to work), `adapters.py` (our actions to the world's tools), `brief.py` (the owner's brief to records), `relay.py` (without a tunnel) |
| Evals and results | `evals/cases.py`, `evals/run.py`, `evals/results/` |
| Tests | `tests/`, `operator_endpoint/tests/`; planted bugs in `tools/mutation_check.py`, `operator_endpoint/planted_bugs.py` |
| Documents made from records | `tools/gen_docs.py`, `tools/report.py`; checked by `tools/check_claims.py` |

## To change something

| You want | You change | You do not change |
|---|---|---|
| a new product | one file in `registry/products/` | code |
| a price or a limit | a new version of the entry | code; it holds from the next round of work on (G323) |
| a new agent | one record in `registry/agents/` | the executor |
| a new kind of "never" | `opagent/policy.py`, with a test | records: none of them can loosen a "never" |

After a change: `python -m pytest -q`, then `python -m evals.run --all`, then `python tools/gen_docs.py --run sw-scripted-13`. How to start everything stands in `README.md`; what does not work stands in `CLAIMS.md`.
