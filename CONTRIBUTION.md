# Who did what

Short and plain, so that nobody has to guess. "The student" is the person who hands this in. In the code and the records the same person is "the owner": they own the products, set the rules and sign the agents' records. (In our own simulated weeks a script plays the owner: `sim/owner.py`.)

## What the student decided and did

| What | Why | Where it shows |
|---|---|---|
| **Sell their own Week 2 delivery harness.** It is the first product here; its code and its records are the student's Week 2 work | A real product with real, partly bad records: the agent has to sell it without hiding them | `registry/products/v3/delivery-harness.yaml`, `OFFER.md`, the Week 2 repository named in `RESULTS.md` |
| **A maintainer harness beside the agents.** The student asked the tutors whether a harness may repair a live app and chose: observers, levels of urgency, written limits, the old version stays until the new one has passed, a bad repair is taken back | A repair that breaks a running sales week is worse than the fault | `opagent/maintainer.py`, `AUTONOMY.md` (last part), `traces/sw-scripted-13/maintainer/incidents.jsonl` |
| **What a customer pays when they accept only some changes of a pilot**: an equal share for each accepted change | An agent had made up a rule of its own (G66) | the owner's line for version 3 in `registry/products/v3/delivery-harness.yaml` |
| **When an agent's record may be signed**: only after all tests and a new hard practice week | The maintainer trusts only signed versions | `lineage` in `registry/agents/`, `registry/products/` |
| **Real Claude, not the stand-in, for the graded market** | The stand-in shows that the machine works, not that it sells | `operator_endpoint/model_gate.py`, `records/graded-market/` |
| **"Fix it first; writing it down is the last option."** Markets that nobody here had read, played before the graded one, and played again after each repair | The first graded run was to be treated as the only one | `records/practice-weeks/README.md`, `records/months/README.md`, `docs/BUILD_LOG.md` |
| **Asked what happens when the world or the model is silent for a long time** | The answer was bad: work was given up | G92 in `docs/KNOWN_GAPS.md`, `operator_endpoint/tests/test_long_silence.py` |
| **Asked for a replay of two lost customers before the second graded run** | It found the last serious fault: after an outage, "pilot ordered" went back to an older stage. The same outage came in graded run 2, and the order went through | G274 in `docs/KNOWN_GAPS.md`, `docs/BUILD_LOG.md` (second graded run) |
| **Gave the yes for every graded run and chose the one to submit** (run 2). No graded run could begin without their word | The score is theirs to risk | `records/graded-market/README.md` |
| **Four models as judges**, and every weakness they find is told | A reader should not find something that we knew and kept quiet | `CLAIMS.md`, `docs/KNOWN_GAPS.md` |

Most of these were said in the working conversation with Claude Code. Where a file shows the decision or what came of it, it is named above.

## What models did

- **Claude Code wrote the code, the tests and the first text of the documents**, on the student's instructions. The student did not type the code by hand.
- **Claude runs inside the product**: Sonnet for the lead, outreach, conversation and pilot agents, Haiku for research and discovery. A stand-in without a model plays the free runs (`opagent/model.py`).
- **Claude Opus, Claude Fable, Gemini and GPT read the repository** and wrote practice markets that the builder had not seen. They changed no code.

## What was taken from elsewhere

- From the student's Week 2 code: the signed webhooks and the client for tools (`operator_endpoint/signing.py`, `operator_endpoint/world_client.py`; listed in `operator_endpoint/README.md` under "Credit").
- From the course: the brief, the operator contract and the market of Sim Hours.
- Packages: `pydantic`, `jsonschema`, `pyyaml`, `pytest`, `tzdata`. No agent framework.
