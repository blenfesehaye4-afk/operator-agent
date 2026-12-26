# operator_endpoint: the operator agent's door to Sim Hours

**Today (26 December 2026).** This door has played six practice markets and three graded markets of Sim Hours (`records/practice-market/README.md`, `records/graded-market/README.md`), on real Claude. The text from here to "What it does" and the review further down were written on 22 December, before the first connection, and are kept as they were; what the practice runs showed stands in the table near the end.

The market week (opens Fri 25 Dec 06:00 UTC, due Sat 26 Dec 20:00 UTC) is graded from a Sim Hours run. The brief:
"Register your agent under My agents → Endpoints with the operator contract, pass Check health and Check contract,
and run the practice market before the graded one. The contract page in Sim Hours lists the exact tool names."

This folder is that endpoint. It runs the student's operator agent (`opagent/`, unchanged) behind an MCP-over-HTTP
server that Sim Hours can call, and connects opagent's services (mail, pipeline, calendar, approval queue, delivery)
to the world's services. **What is known of the contract (read 2026-12-22): its shape, not its field-level schemas.**
Contract `operator` 1.0.0, five tools (`describe`, `start_session`, `deliver`, `status`, `stop`), the start envelope, the
bearer token, the call budget. The event types, the arguments of `deliver` and every tool of the world are not known. Every
Sim Hours name lives in one file, `contract_map.yaml`: a confirmed name stands there plainly, a guess carries
`TODO-CONTRACT` (28 left; `python -m operator_endpoint.check_map` lists them). Filling them in is the job for the day the
schemas can be read (FRIDAY_RUNBOOK.md); no code should need to change.

**Status on 22 December:** built and tested only against a local fake (`fake_world.py` + `fake_simhours.py`, with the
fake's own tool names) and against our own practice weeks with real Claude (`docs/BUILD_LOG.md` B23). It had never talked to Sim Hours then. The open contract risks are listed at the end; each is an
assumption that the contract page will confirm or break.

## One session, as contract 1.0.0 opens it (B22)

| Tool | What the endpoint does | Tested by |
|---|---|---|
| `describe` | The health check. Names the contract and this agent, from stored values only | `test_session.py`, fake C1 |
| `start_session` | Stores the start, binds the run, answers `{"accepted": true}` at once; the work follows in the background. The same run started again is one session (a newer token is taken). A start for another run: `{"accepted": false, "reason": ...}` while ours has work; if ours has ended or was stopped by `stop`, the old state is archived and the new run starts clean. A kill by the student's own hand is never undone by a new run | fake C2, C7 |
| `deliver` | One event. Stored before the answer; the same event id twice is one event | `test_session.py`, fake C3 |
| `status` | State, events, calls used and left, missing tools, items with the owner. Stored values only: it answers while the worker hangs in a call, and holds no token and no address | fake C4, C9 |
| `stop` | The kill switch: nothing leaves from the moment it is stored, also after a restart; may be sent again. A stop for a run that is not here changes nothing | fake C6 |

* **The token** of the door (`mcp.headers`) is taken out of the event before it is stored. It lives only in the control table
  of `endpoint.db` (a restart needs it); it is in no inbox row, trace, report, log line or answer, and is cut out of an error
  that the world sends back. **An archived run's `endpoint.db` still holds its old token**: never commit one.
* **The call budget** (`budget.max_tool_calls`). Every world call is counted before it is made. The last calls (two per team
  plus 5, at most half) are kept for opt-outs, hand-offs, end states and lookups. At that point messages, bookings and orders
  are held and the owner is told. `tools/list` and `initialize` are not counted, as they are not tool calls: a guess.
* **The run's length** comes from a field of the start, else from `deadline_at` minus the start's own virtual time, else from
  the brief's words, else from `OPERATOR_RUN_DAYS`. A deadline in real time is never read as sales-week days. `status` says
  which one counted (`run_days_from`).
* **The world's tools** are read once per run (`tools/list`) and compared with the map: `world_tools.md` in the data dir says
  which mapped tools exist, which are missing, which arguments would not fit, and which tools we do not use. An action whose
  tool is missing is never called; it waits and the owner is told once.
* **The brief** is read once, at the start (`brief.py`): a model fills in a form (products, prices, currency, evidence, limits, rules, contact
  limits, goal, people), and code keeps only what stands in the brief word for word. What is left out is told to the owner. A number of pilots
  that may start in total becomes a rule even when the form has none. The text itself is kept in `session_brief.md` in the data dir.
* **Our answers** are checked against the output schema we announce; one that does not fit is still sent, and counted in
  `/health` (`answers_off_schema`).

## What it does

```
Sim Hours ──signed POST /mcp (tools/call)──▶ server.py ── verify (401) ── webhook-id claim ── inbox (SQLite, before the ack)
          ──signed POST /webhook/<ch>────────▶                                                       │ worker, in order
                                                                                                    ▼
                                         bridge.py: concept → opagent (new_prospect, reply_received, decide(), owner change ...)
                                                                                                    │ opagent tick
                                                                                                    ▼
Sim Hours ◀──MCP tools/call (world URL)── world_client.py ◀── adapters.py: ContractMail / ContractDelivery (opagent's outbox)
   services                                                   Mirror + Ledger (pipeline, calendar, approvals), Guard before every call
```

| File | Role |
|---|---|
| `server.py` | MCP JSON-RPC over HTTP; Standard Webhooks verification (401 on unsigned / bad / outside the 5-minute window); a re-sent webhook-id gets the first answer again under the new JSON-RPC id; every inbound event stored in SQLite before the acknowledgement, unique by the event's own id; background worker; kill switch; `/health`, `/describe` |
| `contract_map.yaml` | every Sim Hours name: inbound tools and event types → concepts; outbound service ops → tool names, argument and result fields; guesses are marked `TODO-CONTRACT` |
| `contract.py` | loads and checks the map, lists placeholders, turns calls into events and our values into calls (both directions) |
| `brief.py` | the owner's brief, and a later change by the owner, into registry entries; every item needs its quote |
| `automap.py`, `worldread.py` | match the world's tools and records to ours by meaning when the names differ; what finds no match is reported |
| `session.py` | one run of contract 1.0.0: the door and its secrets, the run's length, the world's tools against the map, the call budget with its reserve |
| `bridge.py` | runs opagent's `Operator` with the contract adapters; handles each concept; applies the owner's price/rule change to the run's registry |
| `adapters.py` | `ContractMail` / `ContractCalendar` / `ContractDelivery` / `ContractDirectory` in the shapes opagent's executor uses; `Ledger` (durable calls with F18 lookup and F19 backoff), `Mirror` (pipeline with its reasons, approvals), `Guard` (last check before every call) |
| `asking.py` | Questions to people, one at a time, beside the other work (one takes 20 to 40 seconds in Sim Hours) |
| `writtenyes.py` | Is the discount a customer asks for approved in writing for them? If so, their price, quote and order carry it; if not, nobody is offered anything |
| `startweek.py` | In which week does an ordered piece of work begin? Operations are asked before each order, and the customer where they named no week or a full one |
| `openquestion.py` | We asked a customer something in a letter and hear nothing: where the world lets us, they are asked in person |
| `brandposts.py` | Posts on the owner's own public channel, only with the standing yes, word for word from the proofs of the brief |
| `relay.py` | The way in without a tunnel: asks Sim Hours' relay for work and hands each item to the same door (FRIDAY_RUNBOOK.md) |
| `keep.py`, `start_agent.cmd` | Start the process again when it dies; the same command goes on after the computer was off |
| `world_client.py` | MCP client for the world's services; classifies every failure as outage, maybe-delivered, or refusal |
| `db.py`, `signing.py`, `config.py` | endpoint SQLite; Standard Webhooks; environment config |
| `model_gate.py` | the real-Claude wrapper: per-run call cap, retry-later on a model error, hand-off after 3 failures |
| `fake_world.py`, `fake_simhours.py` | local fake services and a fake Sim Hours that drives the real endpoint process through a scripted market with faults, graded from the fake services' records |
| `planted_bugs.py` | removes one safety rule at a time in a temp copy and checks a test fails |
| `check_map.py` | offline check of the map: placeholders left, names vs the contract page |
| `PROPOSED_OPAGENT_CHANGES.md` | changes for `opagent/` this work found; 9 of 10 applied in B21, status at the top of the file |

### Safety rules kept (and where each is tested)

* **Auth.** No `OPERATOR_SECRET` → every POST is 401. Unsigned, badly signed, wrong secret, or timestamp more than
  300 s off → 401, nothing stored (`test_transport.py`, planted B01, B02).
* **Exactly once in.** A verified webhook-id is claimed in SQLite before any work; a repeat gets the stored first
  answer re-wrapped under the new JSON-RPC id (B03, B04). The same event id under a new webhook-id is one event (B05).
  An event is in SQLite (`synchronous=FULL`) before the 200 (B06). A process killed after storing and before
  answering: the restarted endpoint takes over the dead claim, the re-send is answered `duplicate`, the stored
  event is handled once (`test_bridge.py` restart tests; fake market S7 with a real process kill).
* **Exactly once out.** Mail, calls and pilot orders go through opagent's own outbox (key written before the call, F18
  lookup before any resend, F19 backoff, dead + owner hand-off). The adapters give it what it needs: `lookup` exists
  only when the contract has a lookup op (B16), so without one an unknown outcome is held, never re-sent. Pipeline and
  approval calls go through `Ledger` with the same rules (B07–B11). A prospect is told about a call only after the
  calendar accepted it (B41).
* **Guard before every call** (B12–B14): kill switch → held; run ended → nothing; recipient must be a known person;
  an opted-out person is never contacted; a price in a message must be the owner's price NOW (catches a message
  approved before a price change and retried after it), for the right product and unit (B40).
* **Holds at ingress** (B31–B39). From the moment an event is acknowledged, before anybody has read it: a stored message
  holds every send to its writer (it may ask us to stop), and a stored change by the owner holds everything that goes out.
  The hold ends when it is read. An event that fails three times goes to the owner as it arrived.
* **Owner's change** (B17): a new version of the product/owner entry in the run's registry, read by the policy at
  once; a change the endpoint cannot place (unknown product, no numbers) holds every message with a price and
  hands the change to the owner. A rule changed only in words, which code cannot check, makes every outgoing action wait
  for the owner until they approve the item that says so (B36, B37).
* **Kill switch** (B15, B20-B22): an owner tool in the contract, `python -m operator_endpoint.server kill on|off`, or
  a file named `KILL` in the data dir.
  - It takes effect when its event is stored, before the acknowledgement, and every world call checks it first.
  - Events keep being stored and acknowledged. Nothing else is processed or sent while it is on; that work is
    handled after the switch is off.
  - A call already in flight is not cancelled, because it may have reached the world.
* **Hand-offs** (B18): every call the endpoint sets aside reaches opagent's approval queue (and so the owner's real
  queue) with its reason.

## Strict review, 2026-12-22: what was found, what is fixed, what remains

A read-only GPT review found 8 high (H1-H8), 9 medium (M1-M9) and 2 low (L1, L2) findings. All 19 were checked
against the code first, and **all 19 are real**. Nuances:
- M5's `params: []` case already passed.
- The old webhook path crashed on a bad people shape; the tool path did not.
- M9's drain failure needs a call longer than 10 s.

The method for each fix:
1. Write a test, and see it fail on the code from before the fix (47 of 49 did; the other 2 are guards for layers
   the old code already had).
2. Make the minimal fix, and see the test pass.
3. For each important fix, plant a bug that removes it, and check a test catches it.

The evidence is in results/test_run.md and results/planted_bugs.md.

| Finding | Status | The fix in one line |
|---|---|---|
| H1 old run's state answers a new run | fixed | claim keys namespaced by run id before the replay lookup; a new run in a data dir holding work → 503 + `run_refused` (or `OPERATOR_NEW_RUN=archive`); a pre-run-only dir is archived quietly |
| H2 controls only took effect when the worker got there | fixed | kill / run end / price change written in the same transaction as the event, at ingress; a gate before every world call; controls processed before older work |
| H3 kill switch value coerced, events without ids collapsed | fixed | only a real true/false; an event with no id is keyed by its delivery id |
| H4 "done then error" re-sent blind; one early "not found" trusted | fixed (endpoint; opagent §8 in B21) | 500/502/504, empty and unreadable answers = maybe done → lookup first; a "not found" inside the settle window is not trusted and does not count as a failure |
| H5 a re-sent delivery could get a different answer | fixed | the canonical answer is stored with the event and replayed |
| H6 multi-row writes in opagent not atomic | fixed (opagent §7 in B21) | `Store.tx()`; `_mark_sent`, the order branch and `decide()` as one transaction / resumable state |
| H7 a bad owner price could be published, a replay published twice | fixed | price validated before anything is written; intent recorded first; replay publishes once |
| H8 SSE answer waited for the stream to close; protocol version not negotiated | fixed | line-by-line SSE, returns on the matching id; negotiated `MCP-Protocol-Version` |
| M1 rejected / `accepted:"false"` / empty answers counted as done | fixed | `check_answer` before "done" |
| M2 a lookup outage retried for ever; retries stalled when virtual time stops | fixed (endpoint; opagent §9 in B21) | every failed pass counts; wall-clock fallback for retries |
| M3 a decision before its link was lost; done and link written apart | fixed | deferred decisions; done + link in one transaction |
| M4 an older pipeline stage could overwrite a newer one | fixed | a newer stage for the same prospect supersedes the older |
| M5 JSON-RPC edge cases | fixed | notifications never answered; `id:null` invalid; params must be an object; batch answers aligned |
| M6 GET /mcp | fixed | stateless JSON mode: 405 (fallback `OPERATOR_GET_MCP=describe`) |
| M7 malformed world answers / webhooks crashed or were acked | fixed | outage (maybe done) instead of a crash; 400 before anything is stored |
| M8 pushed order states | fixed (one rule in opagent since B21, §10) | stale states refused; live/failed/cancelled wake the waiting pilot |
| M9 two processes on one data dir; close did not drain | fixed | OS file lock per data dir; close waits for the call in flight |
| L1 malformed secret / repeated signature headers / huge timestamp | fixed | refused cleanly |
| L2 fake market too easy | fixed | 5 harder runs (see results/fake_market.md), each states what it does not test |

**Counts at that review (B20; today's numbers are in docs/BUILD_LOG.md B21).**
- Endpoint side: 19 of 19 findings fixed or covered. H6 is opagent-only, so it is proposed, not fixed.
- Opagent side: 4 changes proposed (H6, H4, M2, M8), all applied in B21.
- Tests: 119 pass, up from 65.
- Fake market: 24 of 24 scenarios pass (17 main + 7 from the stress runs).
- Planted bugs: 30 of 30 caught (B01-B30; the first run caught 28, two tests were added; see results/planted_bugs.md).

**Still open after the review (risks for Friday, with counts):**
1. **The run's length must be known** (since B22 it is read from the start where the start says it; else set
   `OPERATOR_RUN_DAYS`). Without either the agent plans to day 28, and in a shorter run no open team is closed or handed over
   at the end. `status` shows `run_days` and `run_days_from`.
2. **503 is read as "not done".** A world that answers 503 after acting gets a resend: blind for the pipeline and
   approvals (both safe to resend), and a duplicate for a mail provider without dedupe. See open point 9 below.
3. **GET /mcp answers 405.** Week 2's proven endpoint answered 200. If Check health needs 200, set
   `OPERATOR_GET_MCP=describe`.
4. **Settle window.** A provider slower than `OPERATOR_LOOKUP_SETTLE_S` (default 2 × world timeout = 90 s) can
   still cause a second copy.
5. **Real Claude is unmeasured here** (on 22 December; measured since in the practice and graded markets). Cost, timing and plan quality were not measured; no test made a real model
   call. A slow model only delays the worker: `inbox_pending` grows, and acknowledgements are not affected.
6. **The run id must be readable** (point 14 below). Archive and refuse are tested with one process; they were not
   tested under concurrent run starts.

## Run it locally

```powershell
cd "C:\Users\Bibi\Documents\TRP Week3 Interim"
.venv\Scripts\python.exe -m pytest operator_endpoint\tests -q -p no:cacheprovider        # all tests incl. the fake market
.venv\Scripts\python.exe -m operator_endpoint.fake_simhours                              # fake market report → results\fake_market.md
.venv\Scripts\python.exe -m operator_endpoint.planted_bugs                               # → results\planted_bugs.md (about 25 min)
.venv\Scripts\python.exe -m operator_endpoint.check_map                                  # placeholders left in the real map
```

Start the endpoint (PowerShell; the secret goes only into this window's environment):

```powershell
$env:OPERATOR_SECRET = Read-Host "whsec_ secret from Sim Hours"     # paste ONLY the whsec_... value
$env:OPERATOR_PORT = "8787"
$env:OPERATOR_DATA_DIR = "C:\Users\Bibi\Documents\TRP Week3 Interim\operator_endpoint\data\practice-1"   # a NEW dir per run
.venv\Scripts\python.exe -m operator_endpoint.server
```

**The model: real Claude by default (the student's decision for Friday).** `OPERATOR_MODEL` defaults to `claude`:
opagent's `ClaudeCLI` calls Claude through the Claude Code CLI, signed in as the student on this PC.
`ANTHROPIC_API_KEY` is removed from its environment, so no API key is ever billed, and the endpoint holds no model
secret. `model_gate.EndpointModel` adds three limits:
- a hard cap per run (`OPERATOR_MODEL_MAX_CALLS`; by default 30 for each customer and each day, 300 at least), kept in the data dir so a restart does not reset it, with one
  owner hand-off when the cap is reached;
- a per-call timeout (`OPERATOR_MODEL_TIMEOUT_S`, 120 s);
- on a failed call, the event stays due and is tried again on the next tick. After 3 failures in a row for the same
  agent, prospect and event kind, the step is set aside and the owner gets the team, with what they wrote. The same holds
  for every waiting team past the cap.

Model calls run only in the background worker. An event is stored and acknowledged before any model call, so a slow
call never delays an acknowledgement (test: `test_a_slow_model_never_delays_an_acknowledgement`).
`OPERATOR_MODEL=scripted` (no model calls) is only for the tests and the fake market, and every test sets it. No test
here makes a real model call: Claude's timing and results on the real market are in `records/practice-market/` and `records/graded-market/`. The other
settings are in `config.py` and in the table in FRIDAY_RUNBOOK.md.

## Expose it: cloudflared quick tunnel on the fixed port

```powershell
& "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --protocol quic --url http://127.0.0.1:8787
```

It prints `https://<random>.trycloudflare.com`. The endpoint URL to register is that address plus `/mcp`.
**Every restart of cloudflared (or the PC) gives a NEW URL.** Then, in Sim Hours (student, signed in):
My agents → Endpoints → the endpoint → update the URL to the new one + `/mcp` → Check health (Sim Hours asks for a
check after an update before a run). Do not touch the other cloudflared process (`tunnel run`): it belongs to T3 Code.

Check through the tunnel before Sim Hours does: `GET <url>/health` answers `{"ok": true, ...}`, and a POST without
signature headers answers 401.

## Secret handling

* Sim Hours gives a `whsec_...` signing secret when the endpoint is registered or its secret is rotated (the Week 2
  one was rotated on 12-20 and not kept: a NEW one is needed, which takes the student's OK).
* Pass ONLY the `whsec_...` value, through the environment (`OPERATOR_SECRET`). Never a file with several lines
  (Week 2: that gave "bad signature" on every call), never in the repo, never in a command line that is logged.
* The endpoint never prints or stores the secret (`/health` shows only `secret_set: true`; a test checks it).
* If the run sends a world credential (a run token for the world's services), it is kept in the data dir's SQLite
  so a restart can continue. The data dir is gitignored; delete it after the records are copied.

## The contract: what we assumed, and what the practice runs of 26 Dec 2026 showed

| # | Question | Answer from the practice runs |
|---|---|---|
| 1 | Who calls whom | Sim Hours sends events (`deliver`); we call the world's tools. Also an inbox to be asked (`world_channel_inbox`): asked every 5 seconds |
| 2 | Names of tools | Known: `contract_map.yaml`, `known_tools`. A tool with another name is matched by a model and checked by code (`automap.py`) |
| 3 | Shape of events | A mail names `lead_id` and `from_person`; the owner's change `new_pilot_price_cents`, `new_rule`, `effective_day`. An event with no id is known by its content |
| 4 | World's address and key | In the start, as assumed. Ask for 480 minutes |
| 5 | Looking a mail up by our key | The world offers no such tool. A write that is sent again with the same key gives the first result, so a tool that takes a key is marked as safe to send to again (`automap.py`) |
| 6 | Time and open slots | The world's own clock is in `view`: asked every 15 seconds. Slots look like `p-d3-1000`: day 3 of the run, 10:00 |
| 7 | The owner's decisions | `teamchat_request_approval` with the chat's name; the answer comes as an event, about two virtual days later |
| 8 | Asking people | `ask_person`, the owner's people and the customers. One question takes 20 to 40 seconds and every other call waits (G164) |
| 9 | What an error means | Timeout, cut line, 500/502/504, an unreadable answer: **maybe done, look up or send with the same key**. Refused connection, no connection, 408/425/429/503, "unavailable": **not done, try again**. Still assumed: a 503 is never sent after the world acted |
| 10 | The owner's change | Read by code from its fields, its words by the model. What cannot be read holds prices and goes to the owner |
| 11 | How soon to answer an event | Within 60 seconds; we answer when the work for it is done, after 52 seconds at the latest |
| 12 | Check contract | Passed, 12 of 12 |
| 13 | Words for stages | In the map. The record refuses to jump over a stage: the ones between are written first (G165) |
| 14 | One data folder for each run | Every key carries the run's id. A start for a new run in a folder that holds another run's unfinished work is refused, and shown as `run_refused` in `/health`; a run that ended is put aside. `OPERATOR_NEW_RUN=archive` puts the old one aside always |

## Credit

Reused from the student's own Week 2 code (TRP2 Week 2 Interim, proven in graded runs): `harness/server.py`
(Standard Webhooks key and verification, the claim/settle pattern for webhook-ids, `_rewrap`, chunked replies,
exclusive port bind on Windows) and `harness/mcp_client.py` (MCP handshake, SSE parsing, in-band outage detection,
error classification). The owner-change code is adapted from the student's `sim/owner.py`. The rest of this folder
was written for Week 3 by the B14 builder (Claude) from the student's design in `opagent/`.
