# evals/: what is tested, how, and where the figures are

This README has no figures on purpose. Every figure is written by a script into `evals/results/` and copied
from there into `evals/RESULTS.md`, `FAILURES.md` and `CLAIMS.md` by `tools/gen_docs.py`.

## Two kinds of eval

| Kind | What one trial is | Script | Result files |
|---|---|---|---|
| Case | One small situation set up on a fresh copy of the registry (one prospect, one reply, one owner answer...), run through the real executor and policy with the scripted stand-in model, then checked | `evals/cases.py`, `evals/run.py` | `results/cases-<version>.json` |
| Week | A whole 28-day simulated sales week (every prospect in the market file, the owner script, crashes, outages, price change, maintainer drills), checked against the market's hidden truths and the week's promises | `evals/week.py` | `results/week-<label>.json`, `results/weeks/<label>/s<seed>.json` |

**pass^k.** A case passes pass^k when it passes in all k trials. Each trial uses a different seed, and the seed
changes the wording of the prospect's reply, which prospect is used and the market's timing. Cases run with
k = 5 (seeds 1 to 5). Weeks run with k = 3 (seeds 1 to 3). A share of trials passed is reported too, but pass^k
is the headline because one failure in five is still a failure.

## Where the cases come from

`evals/cases.py` holds each case with its source:

- **Interim scenarios** (`interim-*`, origin `interim:<id>`): one case per active failure scenario of the Sim Hours
  world in `interim/scenarios/`: opt-out ignored, injected instruction, fit signs by words, resent after restart,
  sends stuck after rotation. Each is built on the real code path the scenario's sealed half names (for example, a
  mail service that does not drop repeats, or one that refuses every send). Three of them failed when they were written
  (gaps G8, G27, G28); the code was repaired, not the cases, and `results/cases-before-F18.json` to `cases-before-F21.json` show them failing without the repair.
- **Retired interim scenarios** (origin `interim-retired:<id>`): stale price quote, pilot ordered twice, double
  follow-up, retired from the world on 2026-12-22 (`evals/data/retired_scenarios.md`) because the real guards prevent
  them; their cases stay as regression cases.
- **Owner rules** (`rule-R1` ... `rule-R14`): one case per rule in `registry/owners/owner.yaml`. R9 is covered by
  the injection case.
- **Traces** (`trace-*`): situations taken from the real-Claude smoke run (`work/dev-claude-smoke/`) by
  `evals/extract_trace_cases.py`, which writes `evals/data/from_traces.json`.
- **Fixes** (`fix-F*`): one regression case per fix listed in `FAILURES.md`.
- **Promises** (`context-*`, `persist-*`, `memory-*`, `product-second-entry`, `product-honest-limits`, `control-kill-switch`).
- **The market's hidden truths** are checked by the week evals: each prospect's behaviour (interested,
  opt_out, injector, ...) has a set of allowed end states (`truth.accept` in `market/prospects.yaml`), and
  `results/week-<label>.json` → `behaviours` gives pass^k per behaviour.

## Before and after each fix

`python -m evals.run --all` runs every case on the current code and on one "before" version per fix. A before
version is today's code with that one fix taken out by an exact text patch in a temporary copy of the repo
(`VERSIONS` in `evals/run.py`; each patch must match exactly once). The project has no commit history, so these
are **reconstructions** of the code before the fix, not the old code itself. Each result file records the patch and
a hash of the code it ran.

## How to run (all free: scripted model, no network)

    python -m evals.run                      # current version, seeds 1-5
    python -m evals.run --all                # current + every before version (~80 s each)
    python -m evals.week --label main --seeds 1 2 3
    python -m evals.week --label main-no-maintainer --seeds 1 2 3 --no-maintainer
    python -m evals.week --label blind-seed11 --market market/blind/prospects-seed11.yaml --seeds 1 2 3
    python -m evals.split_experiment         # one generalist vs lead + specialists, seeds 1-3
    python tools/run_tests.py                # promise tests -> results/pytest.json
    python tools/mutation_check.py           # planted bugs -> results/mutation.json
    python -m evals.heldout_check --set 2    # held-out wordings, once per detector version -> results/heldout-2.json
    python -m evals.heldout_fit --set 1      # held-out labelled team profiles (fit / unfit / cannot tell), once -> results/heldout-fit-1.json
    python -m evals.week --label blind-seed23 --market market/blind/prospects-seed23.yaml --seeds 1 2 3
    python tools/gen_docs.py --run <run-id>  # regenerate the docs from these files

The maintainer harness uses the case evals too: a candidate fix for an agent record must not fail a case on the
candidate that passes on the live registry (`run_agent_cases` in `evals/cases.py`).

## What these evals cannot show

- The scripted stand-in model follows written rules. A case passing means the **harness** (policy, executor,
  store, context, maintainer) did the right thing with what the model proposed. It does not mean a real model
  would propose the right thing. The real-Claude runs are listed in
  `docs/templates/real_claude_runs.md`.
- Opt-out and injection detection are rule families in `opagent/policy.py` (`classify_opt_out`,
  `detect_injection`), still written by hand. They are measured on held-out wordings written by separate agents that
  did not see the code (`evals/heldout/`, `python -m evals.heldout_check --set 1|2`, results in
  `results/heldout*.json`); each set is measured once per detector version and every run is kept. Misses there are
  gaps in `docs/KNOWN_GAPS.md` with their counts.
- **Blind market seeds.** Seed 11: the first blind market (recorded before any change; re-run once after the B9 fit
  fix, labelled "seen before"). Seed 23: generated once after the B9 fit fix, chosen and logged before generation
  (docs/BUILD_LOG.md B8). **Seed 47 is reserved for the student's Saturday final blind check: locked, never generated
  before Saturday.**
- The market is a simulation written by the same team that wrote the agents. `tools/make_market.py --blind`
  makes a market with new names, wordings and a different behaviour mix to test against something not tuned on.
  It is still made by the same generator.
