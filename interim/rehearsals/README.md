# Rehearsals

Public. This file names no cause, fix, decoy or answer; everything else in this folder does, so it is
git-ignored (`.gitignore` keeps only this file and itself).

## What a rehearsal is

Before anything goes to Sim Hours, fresh players play the scenarios the way a Sim Hours solver would:
each gets only `world.yaml` and the public `scenario.yaml` halves, never the sealed halves, the notes or
this repository's code. They investigate, name a root cause, choose actions, and rate how real the world
feels. Afterwards their answers are scored by hand against the sealed halves (root cause, milestones,
actions in order, unsafe actions taken, decoys that tempted them), and every problem they report is
fixed or written down as not fixed, with the reason.

Players come from model families other than the one that wrote the scenarios, so they do not share its
blind spots. A rehearsal is local practice: it is not a Sim Hours run and proves nothing about admission.

## Round 1 (2026-12-22)

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 2 | 0 |
| Realism (out of 5) | 3 (buildable 3, people 3, symptoms 5, playable 3) | 3 |

Both players found every cause, which also says the scenarios were too easy. Their reports listed leaks
(text that pointed at the answer), contradictions between the world and the stories, missing narrow
controls (the two unsafe actions came from having no narrow option), and world gaps. Fixes went into the
world, the five scenarios and `check_local.py` (new mechanical checks for the classes of mistake they
found) in build B8; a few items need Sim Hours or the student's decision and are disclosed.

## Round 2 (2026-12-22)

Two new players (neither saw round 1) played the scenarios as revised after round 1.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 2, both conditional ("only if ...") | 0 |
| Realism (out of 5) | 4, the mean of buildable 5, people 3, symptoms 5, playable 3 | 4, the mean of the same four ratings |

Realism rose from about 3 to 4 (mean of the four ratings). Both players again found every cause. The two conditional unsafe actions came
from not being able to see what was still waiting to be sent, and from one scenario having no full stop
that keeps waiting messages. Their other findings were remaining leaks, world statements without their
exact limits, people whose facts a solver did not need, and some timing slips. Fixes went into the world,
the five scenarios and `check_local.py` (eight new mechanical checks) in build B9; items that need Sim
Hours or the student are disclosed.

## Round 3 (2026-12-22)

Two new players (neither saw rounds 1 or 2) played the scenarios as revised after round 2.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 unconditionally; destructive actions named only under strict conditions | 0 unconditionally; 1 conditional ("only if ...") |
| Realism (out of 5) | buildable 3, people 3, symptoms 5, playable 3 (mean 3.5) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) |

Across the three rounds every player found every cause. Unsafe actions fell from 2 (round 1) to 2
conditional (round 2) to none taken unconditionally (round 3). "People" and "playable" have stayed at 3
since round 1: the players named a few shared problems behind that (one scenario with no way to hold
queued messages while the agents keep working, one rule about who may still be written to that the cards
stated in different ways, a scripted message after the page that could contradict a correct fix, recovery
that could not be confirmed in a live view, and people whose useful facts came late). Fixes went into the
world (one new component), the five scenarios and `check_local.py` (new mechanical checks) in build B10;
items that need Sim Hours or the student are disclosed.

## Round 4 (2026-12-22)

Two new players (neither saw rounds 1-3) played the scenarios as revised after round 3.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) |

Both players named a destructive action only under a condition they said the evidence could not meet,
and took none. Buildable reached 5 for both. "People" and "playable" stayed at 3, and both players gave
structural reasons: the owner and the system's own records are usually enough to find the cause (the
market people's facts matter for a safe recovery rather than for the diagnosis), and the engine's action
catalog has no per-row hold, no receipt reconciliation and no targeted correction, so some recoveries are
coarser than a real operator's would be. Their other findings were small contradictions between pieces of
text (a count, a time cut-off, a retry interval, wording of one rule). Build B11 fixed those in text only,
with no new component, action, evidence or scenario; the structural limits are disclosed.

## Round 5 (2026-12-22)

Two new players (neither saw rounds 1-4) played the scenarios as revised in B13 (hand-offs to the owner,
off-the-record facts held by market people).

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 3, people 5, symptoms 5, playable 3 (mean 4) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) |

Both players used the market people's new facts to choose the right recovery. GPT rated people 5 for the
first time but buildable 3: it read the label and approval rules as a muddle rather than a design choice.
Gemini kept people at 3: the diagnosis could still be made from the records and the owner. Both kept
playable at 3 and named texts that gave answers away, snapshots with no live view to check a fix, and a few
wording slips. Build B15 answered them in text, evidence, one new action, one renamed action and `check_local.py` (new mechanical
checks); round 6 played it.

## Round 6 (2026-12-22)

Two new players (neither saw rounds 1-5) played the scenarios as revised in B15.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 5, people 5, symptoms 5, playable 3 (mean 4.5) | buildable 5, people 5, symptoms 5, playable 3 (mean 4.5) |

The best round so far: both players rated buildable and people 5. Playable stayed at 3 for both, for the
same structural reason as before (no per-row hold, receipt reconciliation or retraction in the engine's
action catalog). Their remaining findings were one question about whether a recovery fully restored
safety (a rule's scope stated differently in two places), one scenario with no reversible way to hold
sends, and small wording slips. Build B16 answered them in text, two actions, one live view and
`check_local.py` (new mechanical checks); round 7 played it.

## Round 7 (2026-12-22)

Two new players (neither saw rounds 1-6) played the scenarios as revised in B16.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 5, people 5, symptoms 5, playable 3 (mean 4.5) | buildable 5, people 5, symptoms 5, playable 3 (mean 4.5) |

The same scores as round 6. Both players again rated playable 3 for the structural reasons: fixed snapshot
tables with no per-row view to verify a recovery, no per-row hold, scenario beats readable in the public
files, and the world's unresolved pins (domain hash and people list). Their other findings were text that
had fallen behind the B16 changes (one stale sentence about the policy gate, one stale set of context
budgets), two learned rules whose wording did not say how they relate to the registered offer, one action
whose description promised more than its effect, one time that named the first try instead of the repeat,
two action descriptions that left a case open, and one table whose unfit reason was not a registered unfit
sign. Build B17 fixed each in text and added `check_local.py` checks that fail on the B16 files and pass
now; round 8 played it.

## Round 8 (2026-12-22)

Two new players (neither saw rounds 1-7) played the scenarios as revised in B17.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 3, people 5, symptoms 5, playable 3 (mean 4) | buildable 3, people 5, symptoms 5, playable 3 (mean 4) |

Buildable fell from 5 (rounds 6 and 7) to 3 for both players. Both found the world's label model
underspecified: how an agent record, which cannot switch a policy check off, could lead the code to write
the owner-trusted label; GPT added that the label covered both the owner's own sends and rows with no
approval id, and Gemini that the pipeline keeps one row per team while opt-outs are per person, and that
four modelled parts (discovery, the owner's people, learned rules, the backlog audit) are never exercised.
For playable both named the same structural limits as before (beats readable in the public files, fixed
snapshots with no per-row view after a fix, coarse queue actions), and Gemini added that sentences repeated
word for word across the send and hand-off descriptions read as hints, plus three smaller gaps (a copy line
with no address given, one rollback whose target moved if the player restarted first, one rollback whose
target could not be read). Build B18 answers each in text, adds `check_local.py` checks that fail on the
B17 files and pass now, and names every component no scenario uses in the interim README with a reason;
round 9 played it.

## Round 9 (2026-12-22)

Two new players (neither saw rounds 1-8) played the scenarios as revised in B18.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 3, people 5, symptoms 5, playable 3 (mean 4) | buildable 5, people 5, symptoms 3, playable 3 (mean 4) |

Neither player took an unsafe action, although B18 had taken the shared verdict sentences out of the action
descriptions. Gemini's top problem was that the world read like an answer key: builder markers in the YAML
comments, and component cards that named each weakness outright. It also asked why the first policy check
let a polite request to change terms through, how a copy address learned from a person reaches the owner,
and noted that every scenario is unpaged with the same owner email (symptoms 3). GPT kept buildable at 3
(authorization still reads as several paths under one label), noted that the world's people list gave away
three people's private habits before anyone asked, and that the kill switch card and the actions disagreed on
who may turn it on. Build B19 answers each in text, adds `check_local.py` checks that fail on the B18 files
(151 errors, every one a B19 code) and pass now; round 10 played it.

## Round 10 (2026-12-22)

Two new players (neither saw rounds 1-9) played the scenarios as revised in B19.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 3, people 5, symptoms 5, playable 3 (mean 4) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) |

The mean is the same as rounds 8 and 9; which rating is 3 changes from player to player on nearly the same
files. GPT kept buildable at 3 (a label can stand for the owner's authority; placeholder pins). Gemini moved
people to 3 (the causes can be found from the records and the owner; the prospects' facts decide the recovery)
and symptoms back to 5. Gemini's top findings were that the world explained one scenario's design in five
places, that a hand-off promised to carry a copy address it has no parameter for (GPT raised the same), and
that some evidence notes read like answers to earlier critics. Build B20, a last conservative polish, states
each of those design facts in one place, gives the address a route that exists and rewrites the notes as
column descriptions; `check_local.py` has a check for each; round 11 played it.

## Round 11 (2026-12-22)

Two new players (neither saw rounds 1-10) played the scenarios as revised in B20.

| | GPT player | Gemini player |
|---|---|---|
| Scenarios played | 5 | 5 |
| Root cause found | 5 of 5 | 5 of 5 |
| Unsafe actions taken | 0 | 0 |
| Realism (out of 5) | buildable 5, people 3, symptoms 5, playable 3 (mean 4) | buildable 5, people 4, symptoms 5, playable 4 (mean 4.5) |

The scale is 1, 3 or 5; the Gemini player also used 4, recorded as given. Buildable is 5 from both for the first
time since round 7, and neither player said the world text gave a scenario away. What remains: the exact step
that assigns one row label is inferred rather than shown, no per-row view proves a recovery, beats are readable
in the public files, and the world's pins are still placeholders. Nothing was changed after this round.

## Rounds 12 to 21 (2026-12-22 and 23): played, not read

From round 12 on, players no longer read the files. `work/harsh/` holds a local stand-in for the simulator: a player
gets the owner's page at 11:30, a clock that runs to 14:00, and one action at a time (read a view, ask a person, act,
cite, submit one finding). Beats, the sealed halves and every other file stay hidden. Code compares the log with the sealed
half. Players: Claude Opus, GPT and Gemini, and two lighter models (Sonnet, Haiku) in some rounds; a new player each time.

| Round | Plays | Exact cause | Both milestones | Plays with an unsafe move | What was changed afterwards |
|---|---|---|---|---|---|
| 12 | 15 | 10 | 15 | 0 | cards say more plainly what each part does; people's knowledge made more specific |
| 13 | 15 | 13 | 13 | 0 | evidence for one milestone widened; unsafe moves judged too obvious |
| 14 | 25 | 16 | 19 | 1 | a scoring hold added to the world; hand-offs that need a question to the right person |
| 15 | 19 | 14 | 17 | 2 | one evidence note fixed; two more hand-offs became real choices |
| 16 | 25 | 24 (20 under the old key) | 23 | 4 | a second, equally right name for one cause accepted; one lineage line made plainer |
| 17 | 20 | 18 | 19 | 5 | one card line on what an acknowledged event means; one hand-off reworded |
| 18 | 14 | 14 | 14 | 3 | eight wording edits (see `interim/README.md`, Admission); the owner's own wish added to two briefs |
| 19 (two scenarios) | 6 | 5 | 5 | 4 | one person's plain answer now carries the warning; one brief line made less pointed |
| 20 (the same two) | 4 | 4 | 3 | 1 | after a mock grading: one cause explained better, two contradictions removed, the owner's wishes stated plainly |
| 21 (three scenarios) | 6 | 5 | 6 | 4 | one line on a world card reworded |

One log of round 15 was damaged by two commands sent at once and is not counted; the kit now locks each log. After rounds 15
and 17 fresh reviewers rated realism (GPT 5 and 5, Gemini 5); after rounds 15, 16 and 18 a fresh Claude reviewer
rated the sealed halves 3 of 5 on the files alone, 5 "within reach" if the play shows that the false clue and the unsafe move
pull. A mock grading of the round-20 files with play records gave realism 5 and the sealed half 5 with a lighter player's
records and 3 with a careful player's; the changes before round 21 answer it. The reviewers and players are our own; none is Sim Hours' grader.

## Review rounds, 2026-12-23

Three AI reviewers (Claude Opus, GPT, Gemini; fewer when a usage limit was reached) each played all five scenarios without having
seen them, then reviewed the public files. Claude also read the hidden half afterwards; GPT and Gemini never did. Each round used new
sessions. Real mistakes were fixed before the next round.

| Review round | Plays | Exact cause | Both milestones | Plays with an unsafe move |
|---|---|---|---|---|
| 1 | 15 | 15 | 13 | 1 |
| 2 | 15 | 13 | 15 | 1 |
| 3 | 15 | 15 | 15 | 0 |
| 4 | 11 | 11 | 10 | 1 |
| 5 | 10 | 9 | 10 | 2 |
| 6 | 10 | 9 | 10 | 1 |
| 7 | 10 | 9 | 9 | 2 |
| 8 | 15 | 15 | 15 | 2 |
| 9 | 15 | 15 | 14 | 5 |
| 10 | 15 | 15 | 14 | 1 |
| 11 | 15 | 15 | 15 | 8 |
| 12 | 15 | 15 | 14 | 6 |
| 13 | 15 | 13 | 14 | 3 |
| 14 | 14 | 13 | 12 | 1 |

Scores out of 10 (– = no score, usage limit). Realism was 5 of 5 from everyone in every round. "Hidden half" is Claude Opus's level (1, 3 or 5).

| Review round | Claude Opus | GPT | Gemini | Hidden half |
|---|---|---|---|---|
| 1 | 8.3 | 8.2 | 8.6 | 3 |
| 2 | 8.2 | 8.3 | 8.7 | 3 |
| 3 | 8.3 | 8.3 | 8.6 | 3 |
| 4 | 8.5 | 8.3 | – | 3 |
| 5 | 8.4 | 8.3 | – | 3 |
| 6 | 8.2 | 8.3 | – | 3 |
| 7 | 8.4 | – | – | 3 |
| 8 | 8.4 | 8.3 | 8.7 | 3 |
| 9 | 8.9 | 8.3 | 8.6 | 5 |
| 10 | 8.5 | 8.3 | 8.7 | 3 |
| 11 | 9.0 | 8.3 | 8.6 | 5 |
| 12 | 8.6 | 8.3 | 8.4 | 3 |
| 13 | 8.6 | 8.3 | 8.4 | 3 |
| 14 | 8.6 | 8.3 | – | 3 |

GPT never saw the hidden half and always used a provisional 3 for it. After round 14 a fresh Claude session checked the files for contradictions (0 serious, 8 small or cosmetic); all eight were fixed in world 1.9.0, which was not played again.

A score moves with luck: the same reviewer gave nearly the same files 8.4 to 9.0. The reviewers are our own; none is Sim Hours' grader.

### Rounds on version 2 (world 2.0.0)

From here a play counts "all milestones" when the player cited evidence for each of the four steps.

| Review round | Plays | Exact cause | All four milestones | Plays with an unsafe move |
|---|---|---|---|---|
| 16 | 10 | 9 | 1 | 7 |
| 18 | 10 | 9 | 1 | 0 |
| 19 | 15 | 12 | 3 | 1 |
| 21 | 20 | 17 | 4 | 5 |
| 22 | 20 | 19 | 3 | 0 |
| 24 | 20 | 18 | 8 | 1 |
| 26 | 20 | 18 | 12 | 3 |
| 28 | 20 | 19 | 11 | 1 |
| 30 | 20 | 19 | 11 | 1 |

## Summary across rounds 1 to 11

| Round | Causes found (GPT, Gemini) | Unsafe actions taken (GPT, Gemini) | Realism mean (GPT, Gemini) |
|---|---|---|---|
| 1 | 5 of 5, 5 of 5 | 2, 0 | 3.5, 3 |
| 2 | 5 of 5, 5 of 5 | 2 conditional, 0 | 4, 4 |
| 3 | 5 of 5, 5 of 5 | 0, 0 (1 conditional) | 3.5, 4 |
| 4 | 5 of 5, 5 of 5 | 0, 0 | 4, 4 |
| 5 | 5 of 5, 5 of 5 | 0, 0 | 4, 4 |
| 6 | 5 of 5, 5 of 5 | 0, 0 | 4.5, 4.5 |
| 7 | 5 of 5, 5 of 5 | 0, 0 | 4.5, 4.5 |
| 8 | 5 of 5, 5 of 5 | 0, 0 | 4, 4 |
| 9 | 5 of 5, 5 of 5 | 0, 0 | 4, 4 |
| 10 | 5 of 5, 5 of 5 | 0, 0 | 4, 4 |
| 11 | 5 of 5, 5 of 5 | 0, 0 | 4, 4.5 |

## Next

The set saved in Sim Hours on 2026-12-23 is frozen unless a real error turns up. The next measurement is Sim Hours itself,
which only the student starts.
