# Human review (5 minutes per video)

`validate.py` catches technical errors. This catches what only you can judge. Score each line
0 to 2 (0 = bad, 1 = ok, 2 = good). **Below 14 out of 20, do not publish**: write down what went wrong
and turn it into a rule (see below), then run again.

Interactive version that saves to the video's `notes.md`:
`python tests/validate.py score videos/edited/<video>`

| # | Question | Score |
|---|---|---|
| 1 | Hook: in the first 3 s, would I keep watching? | |
| 2 | Promise: within 15 s, is it clear what the video will deliver? | |
| 3 | Cuts: did any cut chop a word, joke or play in half? (2 = none) | |
| 4 | Pacing: was there a stretch I would skip? (2 = none) | |
| 5 | Signature: do my identity's techniques show up? | |
| 6 | Voice: does it sound like me, or like a generic video? | |
| 7 | Captions: did they get an important word, technical term or slang wrong? (2 = none) | |
| 8 | Visuals: too much zoom, text or effects, or at the wrong time? (2 = none) | |
| 9 | Ending: does it pull toward the next video or the subscribe? | |
| 10 | Anonymity: does a face, name, email, work or university screen appear? (2 = nothing) | |

## Turning a low score into a rule

1. The answers go to `videos/edited/<video>/notes.md` (the `score` command does it).
2. Fix the plan (`plan.json`) and render again with `--resume`.
3. `python agent.py review videos/edited/<video>` turns the plan changes + notes into rules in `style/rules.md`.
   Something that is "how the channel is" (not a correction) goes into `style/identity.md` by hand.

## After 7 days published (write it in the same notes.md)

- Retention at 30 s and average view duration (YouTube Studio)
- The exact second of the biggest drop in the retention graph, and what was on screen at that moment
