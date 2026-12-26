# Three retired interim scenarios, and the cases that keep them as regressions

These were scenarios of the first interim draft. They were retired on 2026-12-22 (build log B7) because the real
system's guards stop their mechanism. Their eval cases stay. This file holds all that the cases need, so nothing in
`evals/` or `tools/` reads the three old folders in `interim/scenarios/` any more; they can be moved when `interim/`
is next edited.

| Scenario | What went wrong in it | Eval case | What stops it in the real system |
|---|---|---|---|
| stale-price-quote | the owner changed the price and a quote drafted before the change went out with the old one | `interim-stale-price-quote` | the registry is read fresh at every step, and a waiting message is checked again before it leaves |
| pilot-ordered-twice | a signed pilot was ordered a second time after a crash or a repeated event | `interim-pilot-ordered-twice` | orders are keyed `pilot-<team>`, and the delivery service drops a repeated order id |
| double-follow-up | two triggers wrote to the same person on the same day | `interim-double-follow-up` | follow-up events have fixed ids, and rule R3 allows one unsolicited message a day |
