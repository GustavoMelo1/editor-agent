---
name: edit-video
description: Edits one of the channel's raw videos end to end with agent.py (clean, transcribe, plan, review, assemble, caption, export 16:9 and 9:16). Use when the creator asks to edit, cut or assemble a video, run the agent on a file in videos/raw/ or on a folder of clips (a compilation, "vivências"), render after changing plan.json, or test Phase 0 ("--test 180 --no-ai"). Always stops at the review gate before rendering unless they ask for a direct run.
---

# Edit video

The pipeline has a **gate**: the AI plans, the creator reviews, and only then it renders. Never skip the
gate on your own — a wrong cut rendered costs 10 minutes; a flag in review.md costs 5 seconds.

## Before running

1. Confirm the format: `gameplay`, `tech` or `vlog`. If they did not say, ask — it changes pauses, zoom and density (`style/intensity.json`).
2. Does `style/anonymity.json` exist? If not, warn and suggest copying `style/anonymity.example.json`. Without it the guard only catches spoken emails.
3. Slow PC or first test? Suggest `--test 180 --whisper base`.
4. Several clips ("vivências", a trip, a day)? They go in ONE folder (`videos/raw/<trip>/`) and the agent gets the
   folder: `python agent.py videos/raw/<trip> --format vlog`. Order = recording date (`--order name` otherwise).
   After planning, check the **Clips** table in review.md (a ⚠ clip lost everything) and that `decisions.music`
   is set — silent shots without music play in near silence.
5. A TikTok/Reels-style edit of clips with no talking (beat-cut, music only)? That is the montage, not this
   pipeline: `python agent.py montage videos/raw/<folder> --style <topic>` (recipes come from
   `python agent.py learn <topic>`; see README → Montage). Pick the music by the topic's vibe (`--mood`).

## The three rounds

```bash
# 1. plan and stop
python agent.py videos/raw/<video>.mp4 --format tech

# 2. the creator reads videos/edited/<video>/review.md, edits videos/edited/<video>/plan.json (only "decisions") and renders
python agent.py videos/raw/<video>.mp4 --format tech --resume

# 3. check the deliverables, then the human checklist, then learn
python tests/validate.py folder videos/edited/<video>
python tests/validate.py score videos/edited/<video>
python agent.py review videos/edited/<video>
```

`--direct` merges 1 and 2. `--no-ai` makes a free plan (keeps everything, drops stutters). The transcript
is cached: running again does not transcribe again. `--transcript file.json` uses a transcript you fixed by hand.

## Reading review.md with the creator

Show, in this order, briefly:
1. Raw → edited (minutes) and number of pieces. Comment if a vlog lost more than 40% or a tech video less than 10%.
2. **Anonymity** first, if there is any line. "STILL IN THE VIDEO" blocks rendering.
3. **Flags** — one by one, with a recommendation. These are the decisions worth their time.
4. Hook: read the sentence and say whether it opens a question (see the `hook` skill).
5. Moments: density per minute vs. `style/intensity.json`. Far above it = a cluttered video.
6. Stretches without speech: what was kept of each (gameplay especially). The best play may be in one of them.

## Changing the plan on request

They speak in timeline time ("cut 02:14 to 02:20"); the plan speaks in word indices. Find the indices in
`videos/edited/<video>/work/transcript.json` (each word's `start`), edit `decisions`, run `--resume`, and report
**only what changed**. Never edit `segments` by hand: they are recomputed from the decisions.

## When it fails

- `'ffmpeg' is not on PATH` → Phase 0 in the README.
- `The plan has bad word indices` → the AI got a number wrong; fix that keep in plan.json and `--resume`.
- Captions in the wrong font → the font in `style/caption_style.json` is not installed in Windows.
- Choppy or slow → the `pacing` skill (measure before changing anything).
- `validate.py folder` FAIL → read `validation_report.md`; each line names the file and the limit it broke.
