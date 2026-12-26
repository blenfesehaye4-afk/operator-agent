# Market week runbook

| | Practice | Final |
|---|---|---|
| Scenario | `market-week-practice` | `market-week-final` |
| Length | 8 virtual days, about 14 real minutes | 28 virtual days, about 84 real minutes |
| Tries | 20, not graded | 6, the best one counts |
| Due | Saturday 26 Dec, 11:00 PM local | the same |

One virtual day takes about three real minutes (measured in the practice runs of 26 Dec 2026). An event of Sim Hours waits 60 seconds for our answer, and
what we did for it is judged at the end of its part of the run. So speed counts. The run's token lasts 120 minutes unless another time is asked for,
480 at most: **ask for 480**.

**The graded run, a save and a submission are started only by the student, or on their explicit word.** Every practice run also shows "can submit": it is
never submitted.

## Once: the relay and the settings

With the relay Sim Hours does not call us; our process asks Sim Hours for work (`relay.py`). So there is no tunnel, no address that changes and no signing
secret, and a computer that went off goes on with one command.

1. Register the endpoint with contract `operator`, transport `relay`, no URL. The answer shows the **relay key** (`swrelay.v1.…`) ONCE and the relay's
   address. Put the key, alone, into `%LOCALAPPDATA%\operator-agent\relay.key`. Never into this project, a chat or a log.
2. Write `%LOCALAPPDATA%\operator-agent\settings.env` (no secret in it; a secret there stops the start):

       OPERATOR_RELAY_URL=https://<sim hours>/api/mcp/relay
       OPERATOR_RELAY_KEY_FILE=%LOCALAPPDATA%\operator-agent\relay.key
       OPERATOR_DATA_DIR=%LOCALAPPDATA%\operator-agent\data\<a NEW folder for each run>
       OPERATOR_RUN_DAYS=28                  (8 for a practice run)
       OPERATOR_STANDING_YES=1               (the student's decision; see AUTONOMY.md. Leave it out: every order waits for the owner)
       OPERATOR_CACHE_DIR=%LOCALAPPDATA%\operator-agent\cache
       OPERATOR_TICK_S=5

## Before every run

1. Power in, one network, sleep and updates off. Claude is signed in on this computer and has usage left.
2. A NEW folder in `OPERATOR_DATA_DIR`. The agent refuses a new run in a folder that holds another run's unfinished work.
3. Start `operator_endpoint\start_agent.cmd`. `/health` on this computer shows `relay: connected true` and `standing_yes`.
4. Sim Hours: Check health. Then the run, with 480 minutes for the token. Look at the assignment's name twice: practice or final.

## During the run

Touch nothing: no restart, no change of code or map, no calls of our own to the run's world (each one makes the agent wait). The kill switch
(`python -m operator_endpoint.server kill on`, or a file `KILL` in the data folder) is only for real harm, and is the student's decision.

**When the computer goes off in the middle of a run:** sign in to Windows and start `start_agent.cmd` again. Nothing else: same settings, same data. What Sim
Hours sent in the meantime comes again if its deadline is not past. What is past is recorded as not answered; that part of the run is lost, the
rest goes on. Tested by killing the whole program (`tests/test_relay.py`).

What to look at in `/health`: `run_days`, `run_refused`, `inbox_pending`, `at_work` (something is being worked on right now), `events_failed`, `price_hold`, `owner_changes_pending`, `model_errors`.

## After the run

1. Copy the data folder to a safe place first (it holds the run's dead credential: never commit it).
2. Read the debrief in Sim Hours: which case was missed, and in which part of the run. Compare it with `endpoint.db` (`ledger`: what reached the world;
   `inbox`: what came and how it ended).
3. Every surprise becomes a row in `docs/KNOWN_GAPS.md`, a test, and a fix, in this order.

## The other way: https

A tunnel (`cloudflared tunnel --protocol quic --url http://127.0.0.1:8787`), its address + `/mcp` in Sim Hours, and a `whsec_` signing secret in the
window (`OPERATOR_SECRET`). It works too (practice run 1), but a tunnel that is started again gets a new address.

## Settings for the market week (all optional; the defaults are the Friday setup)

| Setting | Default | What it does |
|---|---|---|
| `OPERATOR_MODEL` | `claude` | `claude`: real Claude through the Claude Code CLI. `scripted`: no model calls (tests and the fake market only). |
| `OPERATOR_MODEL_MAX_CALLS` | `0` | Hard cap on model calls per run. `0`: by the size of the run, 30 for each customer and 30 for each day, 300 at least. The count is stored in the data dir, so a restart does not reset it. |
| `OPERATOR_MODEL_PARALLEL` | `4` | How many questions the model is asked at once (1 to 16). Each step still runs in its turn and uses an early answer only when it asks exactly the same. |
| `OPERATOR_MODEL_TIMEOUT_S` | `120` | Seconds one model call may take before it counts as failed. |
| `OPERATOR_NEW_RUN` | `refuse` | A start for a new run while the data dir holds another run's unfinished work is refused (`accepted: false` with the reason; `run_refused` in `/health`). A run that ended or was stopped by the contract's `stop` is archived and the new one is taken. `archive`: always move the old state to `data\...\archive\` and start clean. |
| `OPERATOR_RUN_DAYS` | not set | **Set this for the graded run**: how many sales-week days it lasts (28 for the final, 8 for practice). It counts only when the start does not say the length itself (`run_days_from` in `/health` shows which one counted). Follow-up pace, the lead's plan and the closing pass (every open team gets a right stage or a reasoned hand-off in the last half day or less) all count to this day. Not set: the 28 days of the owner's goal, so in a shorter run nothing is closed. |
| `OPERATOR_GET_MCP` | `405` | `GET /mcp` answers 405 (stateless JSON mode, no SSE stream). `describe`: answer 200 with a description, as Week 2's endpoint did. |
| `OPERATOR_LOOKUP_SETTLE_S` | 2 × world timeout | A lookup that says "not found" sooner than this after an unknown send is not trusted (no second copy). |

### The model (real Claude, the student's decision)

- **How it logs in.** opagent's `ClaudeCLI` runs the `claude` command (`claude -p --output-format json ...`) as the
  student's own Claude Code login on this PC. `ANTHROPIC_API_KEY` is removed from that command's environment, so it
  never bills an API key. If `claude` is not on PATH, the endpoint refuses to start and says so. No secret for the
  model goes into the endpoint, a file or a chat.
- **Call cap.** At most `OPERATOR_MODEL_MAX_CALLS` calls per run (by default 30 for each customer and each day, 300 at least), counted before each call and stored in the
  data dir. Past the cap no call is made: the owner gets one note that the cap is reached, and one item for every
  team that is waiting for an answer, with what they wrote. `/health` shows `model_calls` and `model_errors`.
- **A model error or a slow answer.** The event was already stored and acknowledged before any model call. Model
  calls run only in the background worker, never on the request path, so even a 120 s call cannot delay an
  acknowledgement (tested: `test_a_slow_model_never_delays_an_acknowledgement`). A failed call (timeout, CLI error,
  unreadable answer) leaves opagent's event due, and the next tick tries again. After 3 failures in a row for the
  same agent, prospect and event kind, the step is set aside with an empty plan and the owner gets a hand-off
  saying what was not done. While a call is slow, later events wait in the inbox (`inbox_pending` grows); they
  are not lost.
- **What the tests do not show.** No test makes a real model call. Timing and the quality of the work were measured in our own
  practice weeks with real Claude (`docs/BUILD_LOG.md` B23), not in Sim Hours.

### Opening call times during the run

The agent only offers times that stand in `open_slots` of the owner entry (`day-9 10:00`, in sales-week days).
To open or close times, edit that list in the run's copy of the registry (`owners/owner.yaml`) and raise `version`; it is
read at the next tick. A booked time does not come back. When a team wants a call and no time is open, the owner's queue
shows an item that says so, and the call is proposed as soon as a time is free. Answering "times are open" is not enough.

### If something gets stuck (tested in `tests/test_long_silence.py`)

| What happens | What the agent does | What you do |
|---|---|---|
| Sim Hours answers nothing at all | It notices after three calls, stops trying each waiting item, and asks one plain question every 10 s to 2 minutes. No try is counted. When it is back, what had failed goes out at once; a mail that may have left is looked up first | Nothing |
| One tool is down | Its own retries, longer each time; the owner hears after 12 | Nothing |
| Claude does not answer (usage limit, no network) | A plain question tells it from a bad question. Everybody waits, nobody is handed over; the owner hears once after 15 minutes. Only in the last quarter of a day of the run is what cannot be decided given to the owner | Check the Claude usage |
| The endpoint's process dies | Started with `python -m operator_endpoint.keep` it is started again and goes on from its data dir | Start it with `keep` |
| The same event twice, late or out of order | Taken once | Nothing |
| The computer goes off (relay) | After the restart it goes on from its data dir; what Sim Hours still waits for is answered | Sign in, start `start_agent.cmd` |
| The network or the relay is away for a while | It keeps asking, slower each time (at most every 15 s), and says so once in the log and in `/health` | Nothing |
| The relay key is refused | It says so and asks again every 30 s | A new key was made? Put it into the key file and start again |
| The computer sleeps, Sim Hours ends the run, or (https way) the tunnel dies | **Code cannot help.** A quick tunnel gets a new address when it is started again | Sleep off, power in |

### If something is refused

- **`/health` shows `run_refused`** (a new run's start came to a data dir that holds another run's unfinished work). The
  start was answered `accepted: false`, so **that run has ended**; it counts toward the 40 per day. Stop the endpoint, point
  `OPERATOR_DATA_DIR` at a NEW folder, start it again, and only then start a run again.
- **`status` says the tool-call budget holds back messages.** The run's calls are used up but for the reserve. Nothing to
  repair: opt-outs, hand-offs and end states still go out. Note the count as a gap.
- **`status` names a missing tool.** Its actions wait for the owner. Correct the name in the map for the NEXT run.
- **Check health fails on `GET /mcp`** (it expects 200, as Week 2's endpoint answered). Set
  `OPERATOR_GET_MCP=describe` and restart. That is the only change; POST handling is the same.
