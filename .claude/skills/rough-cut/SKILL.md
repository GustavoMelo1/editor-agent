---
name: rough-cut
description: Editorial rules for WHAT stays in the speech (retakes, false starts, spoken notes to the editor, filler, verbal tics) and how to write plan.json keeps by word index. Use when deciding or reviewing a cut, changing the "keeps" in a plan, tuning the cutter bot's prompt (prompts/cutter.md), or when the creator says the AI cut too much or too little.
---

# Rough cut: what stays

Decisions are by **word index**. Where the cut lands (padding, pause, frame) is the job of
`editor/video/cuts.py` — never compute seconds by hand.

## Reading order

The whole transcript, as a story, before deciding anything. A cut decided at sentence 3 without
knowing what comes at sentence 40 is the most common mistake.

## The rules

1. **Retake** → keep the last complete take. If the last one trails off, keep the best complete one. The cue goes too ("pera", "de novo", swearing at themselves).
2. **False start** → the abandoned sentence + the cue go.
3. **Spoken note to the editor** ("aqui põe o print do erro") → leaves the speech and becomes a `broll` or `note` at the same point.
4. **Filler** depends on the format (`style/intensity.json` → `filler_policy`): tech cuts intros and repetition but keeps the step-by-step; gameplay cuts everything that is not a peak/reaction/progress; vlog keeps the mood.
5. **Verbal tics stay.** "Bah", "mano", "tipo" are part of the voice. Only dead air on its own goes. The creator's slang is in the Brand section of `style/identity.md` — never cut those.
6. **A stumble inside a word stays** (cutting it makes a visible jump). A whole repeated word ("o o") goes.
7. **Jokes, asides, laughs, a pause before the conclusion** → stay. That is what makes the channel theirs.
8. **Long pauses are not your job.** Give the whole thought as one keep; the script shortens them.
9. **Recorded order**, except the hook (`hook` skill).
10. **When unsure, keep and flag.** Good flags: two near-identical sentences in a row (emphasis or retake?), a self-correction ("não, pera, é 8 GB"), a joke about having recorded it 3 times.

## Shape in plan.json

```json
"keeps": [
  {"first": 0,   "last": 212, "reason": "opening, 2nd take"},
  {"first": 240, "last": 731, "reason": "step by step", "pad_after": 0.8}
],
"flags": [{"word": 455, "note": "repetiu 'é muito rápido' — ênfase ou regravação?"}]
```

`first`/`last` are inclusive and keeps go in order without overlapping (the validator checks).
`pad_before`/`pad_after` only when a stretch needs non-default air (e.g. let a laugh finish).
Two keeps with neighboring indices are one continuous stretch — to cut, leave a word out between them.

## Checking afterwards

In `review.md`, the struck-through text must be **only** what you meant to cut. Report: raw vs. edited,
every retake removed (time + a 5-word summary), every flag.
