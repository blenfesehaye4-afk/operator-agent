# Test run (builder's own run)

2026-12-22, Windows 11, Python 3.15.2 (`.venv`), pytest 9.2.0. This run came after the other builder's
`tools/mutation_check.py` had finished (it plants bugs in `opagent/` while it runs). `opagent/` as it stood at
11:53 EAT was used unchanged.

```
.venv\Scripts\python.exe -m pytest operator_endpoint\tests -q -p no:cacheprovider
117 passed in 177.09s (0:02:57)          # before the 2 tests below were added
.venv\Scripts\python.exe -m pytest operator_endpoint\tests -q -p no:cacheprovider -m "not fake_market"
113 passed, 6 deselected in 90.05s        # after; the 6 fake-market tests passed in the run above
```

**119 tests.** The previous run (before the strict review) had 65. The new tests:
- 49 for the review's findings (`test_review_high.py`, `test_review_medium.py`);
- a `fake_market` test for each of the 5 stress runs (L2).

The first planted-bug run caught 28 of 30 and showed two gaps, B14 and B25 (results/planted_bugs.md). The last
two of the 49 tests were added for them: `test_h2_the_last_check_before_a_call_holds_it_while_killed` and
`test_h5_the_stored_answer_wins_even_after_the_state_changed`.

| File | Tests | What |
|---|---|---|
| test_signing.py | 7 | Standard Webhooks: valid, unsigned, wrong secret, tampered body, stale/future timestamp, key rotation, no secret |
| test_transport.py | 18 | 401s store nothing; stored before the ack; re-sent webhook-id → first answer, new JSON-RPC id; event-id dedupe; content-hash id; health hides the secret; tools/list from the map; kill switch (tool and KILL file); webhooks; dead-process claim takeover (claim keys are now run-namespaced) |
| test_contract.py | 8 | placeholders listed; fake map complete; real/fake maps cover the same ops; bad maps refused; paths/constants; envelope/webhook normalising; one-tool-per-event contract by map edit only; decision/stage words |
| test_adapters.py | 15 | F19 backoff and 12-attempt cap → dead + owner hand-off; refusal not retried; F18 lookup before resend; no lookup → held unknown; safe resend; Guard; mail lookup only when offered; executor reconciles slow sends; every outage mode (updated, see below); Factory v1 order fields |
| test_bridge.py | 16 | injection refused + hand-off; opt-out final; rejected never sent; owner price change; price hold; rule change; pilot ordered once; restart acts once; unknown sender; run end; polled decisions; hand-offs; **a new run in a data dir that holds work is refused (503)** (replaces the old "run mismatch flag" test) |
| test_review_high.py | 23 | H1 (4), H2 (5), H3 (2), H4 (5 incl. one parametrized ×2 and the settle-window budget test), H5 (3), H7 (3), H8 (1, a real SSE server) |
| test_review_medium.py | 26 | M1 (4), M2 (2), M3 (2), M4 (1), M5 (4), M6 (1, real socket), M7 (2), M8 (2), M9 (2), L1 (3), real-Claude default + slow model never delays an ack + model failures/cap (3) |
| test_fake_market.py | 6 | the whole fake market (17 scenarios) + the 5 L2 stress runs, each against the real endpoint process over HTTP |

## The new tests on the code BEFORE the fixes

The 49 review tests (`test_review_high.py`, `test_review_medium.py`) were run against a copy of `operator_endpoint/`
taken before any change. The copy used the new tests, `conftest.py`, `fake_world.py` and the fixtures.
**47 failed, 2 passed.**

The 2 that passed are guards for layers the old code already had:
- `test_a_slow_model_never_delays_an_acknowledgement`: the old code already acknowledged before any model work.
- `test_h2_the_last_check_before_a_call_holds_it_while_killed`: the Guard existed. It is tested on its own now
  because the new gate in front of it masked its removal (B14).
- Every failure was read. Each fails on the behaviour its finding describes, not on the harness:

| Test | Failure on the old code |
|---|---|
| h1 new run reusing a start webhook-id | `200 == 503`: the old run's stored answer was replayed to the new run |
| h1 archive mode | the new run read the old run's id (`practice-1` vs `graded-1`) |
| h1 contract-check run set aside | `1 == 0`: pre-run rows stayed in the inbox |
| h1 new credential | the same WorldClient was kept after the token changed |
| h2 stored kill blocks the next call | `DID NOT RAISE`: a call went out after the kill was stored |
| h2 run end while killed | `18 == 16`: calls after run end |
| h2 stored price change | old prices sent before the change was applied |
| h2 owner controls first | `reply_received` handled before the older `owner_change` |
| h3 kill on/off/on without ids | `False is True`: three events collapsed into one |
| h3 kill value must be a real boolean | `"false"` turned the switch on |
| h4 mail done then 502 / done then empty | `8 == 4`: each mail sent twice |
| h4 lookup right after an unknown send | `8 == 4`: a too-early "not found" was trusted |
| h4 ledger write done then 502 | `2 == 1`: the calendar call re-sent blind |
| h4 settle window does not use up the budget | the old code has no window: the row went `done` after a blind resend |
| h5 resend after a crash between store and answer | a freshly built answer, not the stored one |
| h5 inline duplicate | the result was missing from the duplicate's answer |
| h5 stored answer wins after the state changed | `KeyError: 'status'`: the re-sent delivery got a different answer |
| h7 price not a number | `'done' == None`: published / not held |
| h7 dollar sign | the event failed (`float("$2,500")`) |
| h7 replay after a crash mid-change | `900 == 2500.0` and `3 == 2` (registry versions): published twice, old price lost |
| h8 SSE with CRLF on an open stream | `TimeoutError`: the reader waited for the stream to close |
| m1 ×4 | rejected/`accepted:"false"`/empty answer counted as done; `found:"false"` counted as found |
| m2 lookup keeps failing | stayed `sending` for ever; never dead, owner never told |
| m2 wall-clock retry | not due when virtual time stops |
| m3 decision before link | decision lost (`pending`) |
| m3 done and link together | written separately |
| m4 older stage | `in_conversation` overwrote `call_booked` |
| m5 ×4 | a notification answered; `id:null` treated as a notification; `params:[]` and `jsonrpc:"1.0"` accepted; batch answers misaligned |
| m6 | `GET /mcp` did not return 405 |
| m7 ×2 | `AttributeError: 'list' object has no attribute 'get'` (crash); a malformed webhook got 200 |
| m8 ×2 | a pushed `live` woke no waiting pilot; a late `building` after `live` was accepted (the poll then marked the order `failed`) |
| m9 ×2 | a second process opened the same data dir; close did not wait for the call in flight, so the DB closed under the worker |
| l1 ×3 | malformed `whsec_` accepted; a second signature header field ignored; `OverflowError` on a huge timestamp |
| model default / model failures | default was `scripted`; `model_gate` did not exist |

## One existing test changed, and why

`test_adapters.py::test_mail_outage_modes_are_retried_until_delivered_once` failed after the H4 fix.
- It assumed every fault window (503, 502, empty) meets a mail **send**.
- Since H4, a 502 means "maybe done", so the next mail call is a **lookup**, and the "empty" window meets that
  lookup instead.
- The test now counts faults over sends and lookups, and also requires that a lookup happened. Its main assertion
  is unchanged: 4 mails, no key twice.

The fake market's S6 grader had the same assumption and was changed the same way.

## No real model calls

The endpoint now defaults to real Claude (`OPERATOR_MODEL=claude`). Every test sets `OPERATOR_MODEL=scripted`. An
autouse fixture in `tests/conftest.py` also replaces opagent's `ClaudeCLI.complete`: if a test reaches it, the test
fails after it ends, even when a worker thread swallowed the error. No test made a model call.

Planted bugs: results/planted_bugs.md. Fake market: results/fake_market.md.
