---
name: analyze-references
description: Runs agent.py analyze on the reference channels (style/references.json) to measure pacing, hook and ending of their most-viewed videos, and writes style/techniques.md and references/recipes/<format>.json. Use in Phase 1, when adding or swapping a reference channel, when the analyzer warns that a handle changed, or to explain what a technique in style/techniques.md means and where it came from.
---

# Analyze references

One night per format. The analyzer finds the 3 most-viewed videos of each channel by itself — no need to pick.

```bash
python agent.py analyze --format gameplay   # SmallAnt, Wirtual, Karl Jobst, Dream, Fundy
python agent.py analyze --format tech       # Fireship, NetworkChuck, Johnny Harris, Veritasium, Ali Abdaal
python agent.py analyze --format vlog       # Casey, Ryan Trahan, Yes Theory, Matt D'Avella, Peter McKinnon
```

Useful options: `--channel @Fireship` (one only), `--videos 2`, `--frames` (sends up to 12 hook frames to
the AI to see on-screen text/zoom/B-roll — costs more), `--summarize-only` (rebuild style/techniques.md without
downloading), `--no-ai` (measure only).

## What it measures and what it does not

| Measurement | How | Reliable? |
|---|---|---|
| Cuts per minute, mean/median/p90 take, cuts in the hook, cuts minute by minute | PySceneDetect on the 360p video | Yes. Undercounts soft cuts (fades) |
| Words per minute, time to first speech | faster-whisper on the first and last minute | Yes |
| Hook and ending structure | The AI reading the transcript | Good, it is interpretation |
| On-screen text, zoom, shot type | Only with `--frames` | A sample, not a measurement |

Output: `references/measurements/<format>/<channel>__<id>.json` (kept locally, git-ignored: it holds other channels' transcripts), `references/recipes/<format>.json` (recipe +
techniques + intensity suggestion) and the format's section in `style/techniques.md`.

## Non-negotiable rules

- Videos download in low quality, stay on the PC only, and are **deleted after measuring** (the default; `--keep` only for debugging). Nothing is reposted.
- From references: structure and pacing. Never lines, scenes or video ideas. Quotes in style/techniques.md are short evidence, not a script.
- Johnny Harris and Veritasium have teams: steal the structure, not the production. Fireship, Ali Abdaal and SmallAnt are the easiest to copy alone — style/techniques.md marks `solo_difficulty`.

## When a handle fails

The analyzer warns "Could not list @X" or "@X is called 'Y' on YouTube". Find the right channel,
fix the `handle` in `style/references.json` and set `"confirmed": true`.

## Next

Techniques ready for all 3 formats → `build-identity` skill (Phase 2). The `intensity_suggestion` does not
overwrite anything: the creator decides whether it goes into `style/intensity.json` (see the `pacing` skill).
