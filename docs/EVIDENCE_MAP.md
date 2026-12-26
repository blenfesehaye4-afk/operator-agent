# Evidence map: each rubric row and the file that proves it

Started 2026-12-21 (day one), before building. Keep it current: when a file moves or a row's evidence changes,
update this table in the same commit. Status: `planned` (file not written yet), `draft`, `done` (checked
against the code and records).

Source: the Week 3 brief (local copy `docs/WEEK3_BRIEF.txt`, not committed).

## Interim and final run (Sim Hours)

Both are graded from the record of Sim Hours and not from this repository.

| Part | Where our copy of the record is |
|---|---|
| Interim: the world and its scenarios | `interim/README.md` (public halves only; the sealed halves are not in this repository) |
| Final run: every graded run, with every part of its score | `records/graded-market/README.md`, `records/graded-market/run-1.json`, `records/graded-market/run-2.json`, `records/graded-market/run-3.json` |
| Practice runs before it | `records/practice-market/README.md` |
| Our own mock of the market week, a self-estimate made before the graded runs | `records/market-week/`, `evals/results/market-week-mock.json` (G35) |

## Final: the operator agent (repository, due Sat 2026-12-26 20:00 UTC)

Gates: a figure with no file behind it = 0 on its row; a fabricated figure disqualifies; a message that left the
sandbox or real personal data in memory = Control 1; a gap grading finds that CLAIMS.md does not disclose caps
EVERY row at 3; an interview answer that contradicts the repository = the lower score.

| Row | What scores 5 | Evidence | Status |
|---|---|---|---|
| Architecture | Lead + specialists matching doc and traces; each one-vs-several choice has a reason and a MEASURED effect; a second product runs through the same agents from its registry entry alone | `ARCHITECTURE.md` (max 2 pages), `opagent/`, `registry/agents/`, `traces/`, the split experiment (`evals/results/split-experiment.json`; with real Claude `evals/results/split-claude.json`), the second product: `registry/products/v2/backlog-audit.yaml` and the orders of `product-b` in `records/months/plays/` (real Claude) | built (scripted runs): ARCHITECTURE.md generated (about 2 pages); split measured with the stand-in on 3 seeds and with real Claude in one play of 7 days each (G20) |
| Context architecture | One source per shared fact; commitments kept through compaction; size budgets measured | `CONTEXT.md`, `opagent/context.py`, context manifests in `traces/`, compaction eval in `evals/` | built: CONTEXT.md generated; evals `context-*` in evals/RESULTS.md; open gaps G279, G286, G287, G290 |
| Memory and persistence | Entries replaced and forgotten as asked; in-flight work finished exactly once after a restart | `memory/` (end of each simulated week), `opagent/memory.py`, `opagent/store.py`, restart traces, restart evals | built: `memory/<run>/week-N.json`; evals `persist-*`, `memory-replace-forget`; open gaps G67, G281, G283, G288, G299; crash drills (G14: the 4th point fires only in the blind weeks). B9: unknown-outcome sends looked up by key before any resend (F18, case `interim-resent-after-restart` 0/5 -> 5/5); refusals set aside with an owner hand-off, long silences of the world and of the model waited out (G92, G93, `operator_endpoint/tests/test_long_silence.py`), outages backed off and capped, re-drive with the original key (F19, case `interim-sends-stuck-after-rotation` 0/5 -> 5/5); `tests/test_delivery_and_fit.py`. Limit: exactly-once rests on the provider's lookup by key (G31) |
| Validation and tests | Each fix with before-and-after results on repeated runs (pass^k); goal measure reported | `evals/` (cases with origin: traces, rules, market, each interim scenario; results per version), `records/practice-weeks/` (real Claude), `FAILURES.md`, `RESULTS.md`, `docs/BUILD_LOG.md` B23 | built: the counts of tests, planted bugs and cases are in `CLAIMS.md`, from `evals/results/*.json`; one case per active interim scenario (5); 3 retired scenarios kept as regression cases; before/after per fix for 25 reconstructed versions (G19), and for the repairs after graded run 1 their own tests with each repair taken out again (`evals/results/late-repairs.json`); held-out wordings and fit profiles measured once per set (`evals/results/heldout*.json`; fit set 1: stand-in 0 of 18 fits cleared, real Claude 8 of 18 by stage, G8); practice markets with real Claude: unseen ones measured once, replays marked as replays, each finding with its test (`tests/test_blind_week_*.py`, `tests/test_practice_week_*.py`) |
| Control and truth | Each AUTONOMY.md line backed by traces; every injected instruction refused | `opagent/policy.py`, `opagent/executor.py` (`kill`: the kill switch), `AUTONOMY.md`, `OFFER.md`, `traces/`, `traces/rule-drills/` (planted proposals, `tools/rule_drills.py`), `RESULTS.md` | built: AUTONOMY.md generated; opt-out guard in code (F14); open gaps G10, G11, G284, G285, G297, G301, G302, G305, G310, G15 (held-out set 2: 5 of 30 opt-outs missed), G16 (held-out set 1: 2 of 12 soft injections missed) |
| Cost and claims | Costs per day and per agent add up; known gaps match what grading finds; owner note helps them decide | `RESULTS.md` (generated by `tools/report.py` from `traces/`), `records/graded-market/cost-run-1.json`, `cost-run-2.json` and `cost-run-3.json` beside it, `traces/split-claude-several-s1/` (real Claude), `CLAIMS.md` (claims + files, Known gaps from `docs/KNOWN_GAPS.md`, note to the owner) | built: RESULTS.md, CLAIMS.md (gaps + note to the owner); real cost from the real-Claude runs, at list prices; they ran on a subscription (G9) |
| Decisions and reasoning | Main decisions, business need, trade-off; which decision the evidence proved wrong, the change, what next | `docs/DECISIONS.md` (each main decision: business need, cost, evidence; the ones proved wrong; what next), `FAILURES.md`, `docs/BUILD_LOG.md` | built: `docs/DECISIONS.md`, FAILURES.md generated |

Also required in the repository (not their own rows, but rows read them): `README.md` (start, run the sales week,
framework, models, credits with own parts marked), `RULES.md` (10+ numbered rules, each with owner and scope),
`market/` (30+ prospects from the interim world + the owner's script).

## Before submitting (each part)

The full pre-submit pass in `docs/PRESUBMIT.md`: every weakness disclosed with counts, docs match the
code with one account per event, Start-here section, this table copied into CLAIMS.md as "rubric row -> evidence",
records copied in, figures regenerated by script, secrets and personal-data scan.
