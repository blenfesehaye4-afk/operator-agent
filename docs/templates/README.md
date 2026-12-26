# The operator agent (TRP2 Week 3)

**The best proof for each rubric row, with its exact path** (this repository has thousands of files; these are the ones to open):

| Rubric row | Document | Files that prove it |
|---|---|---|
| Architecture | `ARCHITECTURE.md` | `registry/agents/lead.yaml`, `registry/agents/conversation.yaml`, `registry/owners/owner.yaml`, `registry/products/v3/delivery-harness.yaml`, `registry/schemas/agent.schema.json`, `opagent/executor.py`, `evals/results/split-claude.json` (one agent against the team, real Claude) |
| Context architecture | `CONTEXT.md` | `opagent/context.py`, `traces/sw-scripted-13/steps.jsonl` (what went into each step), `traces/split-claude-several-s1/steps.jsonl` (real Claude) |
| Memory and persistence | `ARCHITECTURE.md`, "Persistence and resume" | `memory/sw-scripted-13/week-4.json`, `memory/split-claude-several-s1/week-1.json`, `opagent/memory.py`, `opagent/store.py`, `traces/sw-scripted-13/steps.jsonl` (3 crashes and restarts), `traces/rule-drills/forget/memory.json` |
| Validation and tests | `FAILURES.md`, `RESULTS.md` | `evals/cases.py`, `evals/results/cases-current.json`, `evals/results/early-repairs.json`, `evals/results/late-repairs.json`, `evals/results/pytest.json` |
| Control and truth | `AUTONOMY.md`, `OFFER.md`, `RULES.md` | `opagent/policy.py`, `traces/sw-scripted-13/steps.jsonl`, `traces/rule-drills/summary.json` |
| Cost and claims | `CLAIMS.md`, `RESULTS.md` | `records/graded-market/cost-run-2.json`, `traces/split-claude-several-s1/summary.json`, `docs/KNOWN_GAPS.md` |
| Who did what; how it is built | `CONTRIBUTION.md`, `IMPLEMENTATION.md` | `docs/DECISIONS.md`, `docs/BUILD_LOG.md` |

## Start here

**What this is.** A team of agents that sells a developer's Week 2 delivery harness to small software teams, under the
owner's rules: a lead agent and five specialists (research, discovery, outreach, conversation, pilot), all records of one schema,
run by one executor, with a policy tier on every action, durable state, an outbox that sends exactly once, scoped
memory, traces of every step, and a maintainer harness that watches the system and repairs agent records only through
tested proposals. Everything runs in a sandbox: simulated prospects, a mail sandbox, a sandbox of the harness's
Factory contract v1 front door. No real person, address or payment is involved. For the market week in Sim Hours the same
agents stand behind `operator_endpoint/`: there the products, prices and rules come from that world's brief, so they may sell
something else than a harness.

**The graded runs in Sim Hours, all of them, in their order.** **Run 2 is the run we submitted.** This repository holds the version that played it; run 3 was played after it with the same code.

{{graded_runs}}

Run 2 is the submitted run ("Submit as final"). Run 3 was our last attempt: the same code, played after run 2, and also 99. It was not submitted.

**So the 99 does not show how the agent would do on a new market.** All three runs were on the same market, and we repaired the agent between
runs 1 and 2, for the cases it had lost there. Run 3 only shows that the result repeats; in it one customer's second letter got no answer, which the
grade does not count (G292). The only score on a market it had not seen is the 57. Every part of every score:
`records/graded-market/README.md`.

**Be clear about the evidence.** {{evidence_status}}

**Who did what:** `CONTRIBUTION.md` (the student, Claude Code, the other models). **How it is built:** `IMPLEMENTATION.md` (one letter from beginning to end, and where each part lives).

**Open these first:**
1. `CLAIMS.md`: every claim with the file behind it, the known gaps with counts, and the note to the owner.
2. `RESULTS.md`: the sales week's figures (generated), the maintainer's incidents, eval pass^k.
3. `ARCHITECTURE.md`, then `AUTONOMY.md` and `CONTEXT.md`.
4. `records/graded-market/README.md` (every graded run), `records/months/README.md` and `records/practice-weeks/README.md`: every market with real Claude, good and bad.
5. `docs/DECISIONS.md`: why it is built this way, and which decisions the evidence proved wrong.
6. `docs/KNOWN_GAPS.md` and `docs/BUILD_LOG.md`: what went wrong, what was changed for it, what stays open.

**Run it** (Windows, Python 3.15 in `.venv`; `pip install pydantic jsonschema pyyaml pytest tzdata`):

```
.venv\Scripts\python.exe -m pytest -q                          # promise tests ({{pytest}})
.venv\Scripts\python.exe tools\mutation_check.py               # planted bugs the tests must catch ({{mutation}})
.venv\Scripts\python.exe -m sim.week --run-id sw-x             # the 28-day sales week, scripted stand-in model (free)
.venv\Scripts\python.exe tools\report.py sw-x                  # every figure of that run, from its records
.venv\Scripts\python.exe -m evals.run --all                    # eval cases, pass^5, current + before-fix versions
.venv\Scripts\python.exe -m evals.week --label main            # whole weeks as evals, pass^3
.venv\Scripts\python.exe -m evals.split_experiment             # one generalist agent vs lead + specialists
.venv\Scripts\python.exe tools\gen_docs.py --run {{run_id}}    # regenerate every document from code and records
```

The real-model week uses Claude through the Claude Code CLI on the owner's subscription
(`python -m sim.week --run-id sw-claude-1 --model claude`); of our own 28-day sales week it has played only the first 7 days,
twice (`traces/split-claude-several-s1/`, `traces/split-claude-one-s1/`). What else real
Claude has played are the practice markets in `records/practice-weeks/`, through the endpoint.

## Final rubric row -> evidence

{{rubric_table}}

## Layout

| Folder | What |
|---|---|
| `opagent/` | the system: executor, registry loader, context assembly, policy, memory, store, services (sandboxes), model providers, tracing, maintainer harness |
| `registry/` | schemas and entries: owner, products (delivery harness, backlog audit), agents (lead, research, discovery, outreach, conversation, pilot, base record), kinds of learned rules |
| `market/` | the simulated prospects (`prospects.yaml`, from the interim world), the owner's script, blind markets |
| `operator_endpoint/` | the door to Sim Hours: the signed MCP server, the contract map, the bridge to the agents, a fake world for its tests, `operator_endpoint/FRIDAY_RUNBOOK.md` |
| `sim/` | the sales week: market behaviour, the owner script, the week loop with drills |
| `evals/` | eval cases with their origin, runners, results per version (pass^k), the one-vs-several experiment |
| `traces/`, `memory/` | every step of each run; memory at the end of each simulated week |
| `records/` | each run's records and README, written the day of the run |
| `interim/` | the interim Sim Hours world and scenarios (admitted) |
| `tools/` | report, doc generator, check of the figures and files, rule drills, market generator, mutation check |
| `docs/` | design, evidence map, known gaps, pre-submit pass, templates for the generated docs |

## Framework, models, credits

- **Framework:** our own, in plain Python (no agent framework). Libraries: PyYAML, jsonschema, pydantic, pytest, SQLite
  from the standard library.
- **Models:** Claude through the Claude Code CLI (`claude -p`, no tools, a JSON schema for the answer): Sonnet for the
  lead, outreach, conversation and pilot records, Haiku for research and discovery (each record names its model). A rule-based
  stand-in (`opagent/model.py`, `Scripted`) reads the same step facts for tests, evals and free repeated runs; every
  trace says which provider ran.
- **Ideas used, with credit:** the agent-as-record schema, overrides and executor follow Appendix A of the brief (ADK
  Agent Config, Claude Code subagents, LangGraph assistants); policy tiers follow the brief's four outcomes (Dealroom
  2026, CellCog 2026); pass^k from tau-bench 2024; checkpoint/store terms from LangGraph persistence; context
  engineering and compaction from Anthropic (2025); the maintainer's shadow test and revoke-to-builder come from the
  student's Week 2 dark-factory harness and the tutor's guidance.
- **Own work:** all code in `opagent/`, `sim/`, `evals/`, `tools/`, the registries, the market and the interim world
  were written for this project (with Claude Code as the coding assistant; the student is responsible for checking every claim before submitting). `CONTRIBUTION.md` says who decided and did what.
  From the student's own Week 2 code only the signed webhooks and the client for tools were taken over, into `operator_endpoint/` (its README, "Credit"); otherwise the Week 2 harness is only referenced as evidence.
