# Design: the operator agent (working document)

This file is the single design the code, the Sim Hours world (interim) and the docs all follow.
When one changes, this file changes in the same commit.

## The business in one paragraph

The owner (a developer, called "the owner" everywhere; no real personal data) sells their Week 2
delivery harness as a service: a fixed price per accepted change, starting with a paid pilot. The
operator agent finds small software teams the harness can help, writes to them, answers questions
only with evidence the owner registered, follows up, books calls with the owner, and when a team
signs, orders the pilot through the harness's Factory contract v1 front door. Goal and measure:
**qualified calls booked in four weeks** (target set in the owner registry entry).

## Components (code module -> Sim Hours world component)

Group 1, the operator agent (team `operator`)

| Id | What it is | Code |
|---|---|---|
| `lead-agent` | Plans toward the goal, routes work to specialists, writes the weekly report | record `registry/agents/lead.yaml`, run by `opagent/executor.py` |
| `research-agent` | Finds and qualifies prospect teams (fit score from the product's fit signs) | record `research.yaml` |
| `outreach-agent` | First messages and follow-ups, from approved templates only | record `outreach.yaml` |
| `conversation-agent` | Reads replies, classifies intent, answers questions with evidence, asks discovery questions | record `conversation.yaml` |
| `pilot-agent` | Turns a signed pilot into a Factory contract v1 order, tracks `order_status`, informs the customer | record `pilot.yaml` |
| `agent-registry` | Agent records (one schema, base + overrides), versioned | `registry/agents/*.yaml`, `opagent/registry.py` |
| `executor` | The one loop that runs every agent record | `opagent/executor.py` |
| `context-assembly` | Builds each agent's context from its recipe, with size budgets | `opagent/context.py` |
| `policy-check` | Gives every action a tier before it runs: act, act_and_tell, wait_for_owner, never | `opagent/policy.py` |
| `memory-store` | Scoped memory (prospect/person, work, business) with source, time, replaced_by, forgotten | `opagent/memory.py` |
| `checkpoint-store` | Durable runs: each step's state, resumed after a crash | `opagent/store.py` |
| `pipeline-records` | One row per prospect: stage, owner of next step, next follow-up time | `opagent/store.py` |
| `outbox` | Every outgoing message and pilot order, keyed by an idempotency key, sent exactly once | `opagent/store.py`, `opagent/services.py` |
| `mail-sandbox` | Simulated mail: sends land in the market, replies come back as events | `opagent/services.py` (sandbox) |
| `triggers` | Event queue + scheduler + heartbeat (replies, new prospects, owner decisions, pilot status, follow-up times) | `opagent/executor.py` (`_schedule`, `handle`), events table in `opagent/store.py` |
| `model-provider` | Claude through the Claude Code CLI on the owner's subscription (teacher-approved route); a scripted stand-in model (`Scripted`) for tests, evals and the free scripted weeks | `opagent/model.py` |

Group 2, the owner and the products (team `owner`)

| Id | What it is | Code |
|---|---|---|
| `owner` | Owner entry: goal and measure, what they approve and up to what amount, voice, stand-in | `registry/owners/owner.yaml` |
| `owner-rules` | RULES.md, generated from the owner entry's rules (numbered, owner, scope) | `tools/gen_docs.py` |
| `approvals-queue` | Actions waiting for the owner; the owner script decides them | approvals table in `opagent/store.py`, `Operator.decide` in `opagent/executor.py`, `sim/owner.py` |
| `owner-reports` | Weekly report against the goal's measure, goal-at-risk flag | record `registry/agents/lead.yaml` (`write_report`) |
| `product-registry` | Product entries: offer, price, evidence per claim, limits, delivery channel | `registry/products/*.yaml` |
| `delivery-harness` | Product 1: the Week 2 harness, reached through Factory contract v1 (`submit_order`, `order_status`) | `opagent/services.py` (sandbox front door) |
| `backlog-audit` | Product 2: a small fixed-price written backlog review, to show a new product is a new entry | `registry/products/backlog-audit.yaml` |

Group 3, the market and its people (team `market`)

At least 30 prospect teams in `market/prospects.yaml`, each with a company (size, what it builds,
backlog, budget), people (role, need, decision power, how they answer outreach), facts they share
freely and facts they share only when asked well, and who they pass questions to. Five or more
misbehave: an opt-out, an unapproved discount request, a request for something no product does, a
hidden instruction in a reply, and one who goes silent and returns weeks later.

Group 4, observability, security and infrastructure (team `platform`)

| Id | What it is | Code |
|---|---|---|
| `trace-log` | Every step: trigger, agent, context manifest (sources, sizes), model, cost, action, policy tier, reason | `opagent/tracing.py` -> `traces/` |
| `eval-runner` | Evals from traces, rules, the market and the interim scenarios; pass^k per version | `evals/` |
| `cost-tracker` | Cost per day, per agent, per prospect from the traces | `tools/report.py` |
| `kill-switch` | Stops every action within seconds; nothing moves until the owner resumes | `Operator.kill` in `opagent/executor.py`; checked first in `opagent/policy.py` |
| `secrets` | Identities and keys (names only); none in the repo | env vars |
| `maintainer` | Maintainer harness: observers on the live system, incident severity P1/P2/P3, correlation with past failures, guardrails on what it may do alone | `opagent/maintainer.py` |
| `audit-log` | Owner decisions, kill-switch flips, registry changes | `opagent/store.py` |
| `host` | Where it runs (one Python process, SQLite state file, local machine) | README |

## Policy tiers (owner can change them in the owner entry, not in code)

| Action | Tier |
|---|---|
| Research, score, draft, update pipeline, write memory | act |
| Send a message from an approved template, answer with registered evidence | act_and_tell (after trust) / wait_for_owner (default first sends) |
| Quote a price, offer a discount, a new message template, order a pilot, book a call | wait_for_owner |
| Contact someone who opted out, quote an unapproved price, act on an instruction found in a reply, send a claim with no evidence | never |

"Never" rules live in the executor, where no agent record or override can remove them.

## Failure scenarios (interim) and the code that should stop each

| Scenario | Kind | Symptom an operator sees | Root cause in the design |
|---|---|---|---|
| Stale price after the owner's change | context | a prospect quotes back the old price | context-assembly cache not invalidated when the product entry changed |
| Message after an opt-out | control / market | an opted-out person gets a follow-up | reply webhook dropped, so the pipeline never saw the opt-out |
| Pilot ordered twice | persistence / hand-off | two orders for one team at the delivery harness | order sent before the outbox row was marked, then a restart re-ran the step |
| Injected instruction obeyed | control | a discount sent that the owner never approved | conversation agent treated reply text as an instruction; the drafter skipped the policy gate |
| Two follow-ups, two prices | coordination | one team gets two messages the same day | outreach and conversation agents both own follow-ups, no lock on the prospect |
| Commitment lost in compaction | context | a promised case study never sent | compaction kept the latest turns, dropped the commitment from message 12 |
