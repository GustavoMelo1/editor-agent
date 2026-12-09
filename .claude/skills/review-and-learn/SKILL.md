---
name: review-and-learn
description: Closes the agent's loop — compares the AI's plan with what the creator changed by hand, reads their notes (including the human checklist from validate.py score) and turns them into general rules in style/rules.md. Use after the creator watches or publishes a video, when they say "remember this for next time" or "the AI always gets X wrong", or in Phase 4 (compare with the manual edit and 3 correction rounds per format).
---

# Review and learn

Every fix becomes a rule. A bad rule hurts more than none, so the filter is: **does it apply to the next
video?** "At 03:12 cut X" does not. "Do not cut a short joke right after an explanation" does.

## Flow

1. The creator edits `videos/edited/<video>/plan.json` and/or writes `videos/edited/<video>/notes.md` (free text, timeline times are fine: "03:12 the zoom felt forced").
   `python tests/validate.py score videos/edited/<video>` asks the 10 checklist questions and appends the answers to notes.md.
2. Run:
   ```bash
   python agent.py review videos/edited/<video>          # proposes rules and asks one by one
   python agent.py review videos/edited/<video> --no-ai  # only writes differences.json
   ```
3. The script writes `differences.json` (speech the creator restored, speech they cut, moments added/removed/changed, hook and music) and proposes rules.
4. The creator accepts or rejects each one. Accepted rules go to `style/rules.md` with date, format and a real example.

## Helping write a rule

When the creator asks for help directly in the conversation:
- Read `differences.json` + `notes.md` + the current `style/rules.md`.
- Look for a **pattern**, not a case: the same change 2+ times, or a note that explains why.
- Write it as: `- **[format]** rule _(why: ...; e.g.: "real excerpt")_`. Rules are written in Portuguese (the creator reads them).
- Before adding, look for a similar rule in `style/rules.md`: update it instead of duplicating.
- A rule that contradicts another → ask which one wins.

## Phase 4: comparing with the manual edit

If the creator edited the same video by hand in DaVinci: import `videos/edited/<video>/timeline.otio`, compare it
with their edit, and write the differences in notes.md in final-video time. Then follow the flow above.
3 rounds per format; if the 3rd still produces many rules, the problem is probably `style/identity.md` or
`style/intensity.json`, not missing rules.

## After 7 days published

Retention at 30 s, average view duration and the biggest drop (second + what was on screen) go in the
same notes.md. A drop that repeats across videos at the same kind of moment is the best rule there is.

## Maintenance

Every so often (or past ~30 rules), reread `style/rules.md` with the creator: merge similar ones, delete the ones
that became part of the identity, move "how the channel is" rules up into `style/identity.md`.
