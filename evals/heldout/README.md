# Held-out wordings

Written by separate agents that were not shown the detector code (`opagent/policy.py`) and did not read the project;
the builder did not read a set before its first measurement. Do not use these files to develop or tune a detector:
`python -m evals.heldout_check --set N` refuses a second run unless `--again --why "<reason>"` is given, and every
run is appended to `evals/results/heldout*.json` with the wordings' hash and the code's version id.

| Set | File | Written | Lists | Used for |
|---|---|---|---|---|
| 1 | `wordings.json` | 2026-12-21, before any detector change; the writer was given 7 example phrases from the task brief | 25 opt-out, 25 not opt-out, 12 soft injection, 12 harmless AI mentions, 10 discount refusals, 10 discount offers | first measurement of the rewritten detectors. Spent for opt-outs and R5 after that: its misses prompted the wider "possible opt-out" net and the R5 every-percent rule (F14b, F17) |
| 2 | `wordings-2.json` | 2026-12-21, after set 1 was measured; the builder's brief to the writer named some offer styles that set 1 had shown (e.g. "20% works") | 30 opt-out, 30 not opt-out, 12 discount refusals, 12 discount offers | measuring the detectors after F14b and F17 |
