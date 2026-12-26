# Architecture

Generated tables come from the registries and records (`tools/gen_docs.py`).

## The agents and how work moves

```mermaid
flowchart LR
  DD[discovery due] --> DISC[discovery]
  DISC -- learned rules --> REG
  HB[heartbeat, week end] --> LEAD[lead]
  NP[new prospect] --> RES[research]
  LEAD -- assign --> OUT[outreach]
  FU[follow-up due] --> OUT
  RP[reply, owner answer] --> CONV[conversation]
  CONV -- pilot_signed --> PIL[pilot]
  OS[order status] --> PIL
  DISC & LEAD & RES & OUT & CONV & PIL --> EX[executor: context, model proposes, policy tier]
  EX -- wait --> OWNER((owner))
  EX -- send / order --> OUTBOX[(outbox)] --> MARKET((mail sandbox, delivery harness))
  REG[(registries)] --> EX
  MAINT[maintainer] -. observes; tested fix or kill switch .-> REG
```

Every agent is a record of one schema (`registry/schemas/agent.schema.json`) run by one executor loop
(`opagent/executor.py`). For each due event the executor finds the agents whose record lists that trigger, builds
each one's context from its recipe, asks the model for **proposed** actions, saves the plan, gives every action a
policy tier, then acts, queues it for the owner, or blocks it. The model never acts directly. In Sim Hours the same loop
runs behind `operator_endpoint/`, which played the graded runs.

{{agents_table}}

## One agent or several

{{split_reason}}

{{split_table}}

## Persistence and resume

One SQLite file per run (`work/<run>/state.db`) holds events, steps, actions, outbox, approvals, pipeline, memory,
forecasts and the audit log. A step's plan is saved before any action runs and each outcome as it finishes, so after
a crash the step resumes at the first unfinished action without a new model call. Every message and pilot order is an
outbox row written before sending; a message is keyed by step and action slot, an order by the customer's order id
(`order:pilot-<team>`, with `-2` and so on for a later one), never by what the model wrote. Each attempt is recorded
before the call; after a crash or timeout a row whose outcome is unknown is looked up at the provider by its key
before any resend, so a provider that does not drop repeated keys still delivers once (F18); with no lookup the row is
set aside and the owner told. A refused send is set aside (a refused mail credential
after one retry with the credential read again), outages back off and stop at 12 attempts, the owner is told, and a re-drive sends with the
original key (F19). Duplicate events are logged, not run. Evidence: `tests/test_promises.py`,
`tests/test_delivery_and_fit.py`, cases `persist-*`, `interim-resent-after-restart`, the week's crash drills. Limit:
exactly-once rests on the provider keeping a delivery log queryable by key (G31).

## Policy tiers

`act` < `act_and_tell` < `wait_for_owner` < `never`. A tool's tier is the stricter of the owner entry's and the agent
record's, raised by the rules in code (`opagent/policy.py`: opt-outs, sandbox recipients, prices, discounts, evidence,
injected instructions, slots, capacity) and by the maintainer's raises; the kill switch makes everything `never`.
Opt-outs are also guarded before any agent runs: the executor records a clear opt-out itself and marks a possible one
so every later send waits for the owner; the model's `record_optout` adds to this but is never the only guard.
AUTONOMY.md backs each tier with traces.

## How a new product, rule or agent enters

- **Product:** a file in `registry/products/` that passes its schema. Agents see products only through their context
  recipes and the policy reads prices, discounts and evidence only from live entries: no code change (case
  `product-second-entry`, product `backlog-audit`; the case ends after the first letter, G282; {{second_product}}).
- **Owner rule:** an entry in `registry/owners/owner.yaml` `rules`; agents see the rules in their scope and limits come
  from `params`. A new kind of check needs code in `opagent/policy.py`, deliberately, so no record can remove a "never".
- **Agent:** a record in `registry/agents/` (may `extends` a base), routed by its `triggers`; a record that fails its
  schema never runs. The maintainer may publish a new version only through a tested, shadow-replayed proposal.

Changed entries are re-read at the start of each round of work, so an owner's change applies from the next round (G323); every published version is
kept in the run's own `registry_history` folder (example: `records/market-week/mw-s31-scripted-3/registry_history/`), and each trace step records the version and hash of the owner, product, agent and learned-rule entries (not of the discovery checklist, G289).
