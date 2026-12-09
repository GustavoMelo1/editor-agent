---
name: pacing
description: The numbers that make a transcript cut feel natural — max pause, kept air, word padding, video edges, alternating jump-cut zoom and punch-in — per format (style/intensity.json). Use when the creator says the video feels choppy, slow, frantic or "jumpy", when validate.py reports leftover silence, or when tuning style/intensity.json with the analyzer's suggestion.
---

# Pacing

A transcript cut is **too** precise: if every pause becomes a cut, the video "pops". The numbers live in
`style/intensity.json` (`common` + one block per format) and the algorithm in `editor/video/cuts.py`.

## What each number does

| Key | Controls | Up → | Down → |
|---|---|---|---|
| `max_pause` | pause length that becomes a cut | fewer cuts, more air | more cuts, drier |
| `pause_kept` | air left at the cut (40% before / 60% after) | more natural | faster |
| `word_pad_before/after` | margin so consonants are not clipped | safer | risk of clipping "s" and "t" |
| `edge_start/end` | air at the start and end of the video | — | — |
| `jump_zoom` | jump-cut zoom (alternates 100% / X) | more visible cut | more hidden cut |
| `punch_zoom` | punchline zoom | more drama | subtler |

Zoom rules (already in the code): a jump cut inside the same scene alternates 100% ↔ `jump_zoom`; a new
scene (after the hook, or a scene cut with `--scenes`) always goes back to 100%; a punch lasts only for
the punchline's words, then goes back.

## Validator limits that depend on this

`tests/validate.py` fails a video with a silence longer than `max_silence_s` (1.2 s) or with speech
starting after 1.0 s. With the defaults, `pause_kept` ≤ 0.6 and `edge_start` 0.4 stay inside that.
If you raise them for a vlog, raise the limit in `LIMITS` too — on purpose, not by accident.

## "It's choppy" — measure before changing

1. Open `videos/edited/<video>/review.md` → table **"What if the max pause were different?"**. It shows how many cuts and seconds each value gives.
2. Count where the cuts come from: shortened pauses (many small pieces in `plan.json → segments`), keeps cut by the AI, or punches.
3. Fix the real cause:
   - many shortened pauses → raise the format's `max_pause` and `pause_kept`;
   - too many AI cuts → a rule in `style/rules.md` (`review-and-learn` skill);
   - zoom drawing attention → lower `jump_zoom`.
4. `--resume` recomputes without spending on the AI (the plan stays, only timings change).

## "It's slow"

The opposite: lower `max_pause`, and check whether the AI kept filler (rule 4 of `rough-cut`).

## Known starting point

For a class/tutorial, 0.5 s / 0.3 s feels tight and good. For a vlog, 0.5/0.3 "pops" — 1.0 s / 0.6 s
breathes. That is why tech and vlog start like that in `style/intensity.json`. Gameplay starts drier (0.35/0.2).

## Stretches without speech

Long gaps (gameplay without commentary, vlog B-roll) are not pauses: `style/intensity.json → formats.<f>.silent`
decides them (`peaks` / `keep` / `cut`, see README). "The best play got cut" → check the stretch in review.md:
lower `peak_margin_db` or raise `max_keep_s`, or add the span to `decisions.action_keeps` by hand and `--resume`.
"Too much dead gameplay" → the opposite. Run with `--scenes` so scene cuts count as action.

## Using the analyzer

`references/recipes/<format>.json → intensity_suggestion` has numbers taken from the references. **Do not copy it
straight**: a channel with a team cuts more than a solo voice can take. Change one number at a time,
run one video, compare.
