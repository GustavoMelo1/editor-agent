---
name: on-screen-effects
description: When and how to place punch-ins, on-screen text, sound effects, B-roll markers, character scenes and chapters in plan.json, with density per format. Use when reviewing or writing a plan's "moments", organizing the library/effects/ folder, choosing free sounds, or when the video feels cluttered or flat (checklist item 8).
---

# On-screen effects

Every moment in the plan is by word index and names the `technique` from style/techniques.md that justifies it.
A moment without a reason is clutter.

```json
{"kind": "text", "first": 301, "last": 305, "text": "8 GB NÃO É POUCO", "technique": "dry on-screen text"}
```

Everything the viewer reads (`text`, character lines, chapter names) is in Brazilian Portuguese.

## Density

Target per minute in `style/intensity.json` (`punch_per_min`, `text_per_min`, `sfx_per_min`, `broll_per_min`).
It is a ceiling, not a quota: a calm stretch can have nothing.

## Each kind

**punch** — strong zoom only on the punchline (conclusion, twist, strong opinion). It covers only the
sentence's words; if it covers 30 seconds, it is wrong.

**text** — at most 6 words, reinforces the idea, **does not repeat the caption**. Good: a number, a
command name, the conclusion in 3 words, the dry joke. Tech uses more. It sits at the top; captions at the bottom.

**sfx** — `detail` = a folder name in `library/effects/sfx/`. Combinations that work:
`pops` when text enters · `whooshes` on a topic change · `notifications` (error) when something goes wrong ·
`shimmers`/`notifications` (success) on the answer · `impacts`/`cinematic-hits` on a punch · `booms-and-bass` on a reveal ·
`risers-and-fallers` building into a peak · `keyboard` on a terminal screenshot · `celebration` on a win. On a joke: after the punchline, never on top of it.
The AI only sees categories that have a file — an empty folder does not exist for it.

**broll** — a concrete `detail`: "screenshot of Task Manager with RAM at 95%", not "a RAM image".
Anonymous channel: B-roll is screenshots, screens, hands, setup — never a face, never a work or university screen.
Today it becomes a red marker in the preview and in the DaVinci timeline.

**character** — `detail` = a file name in `library/character/` (pose), `text` = what it thinks/says.
Today it becomes a request in `videos/edited/<video>/animation_requests.json` + a marker.

**chapter** — short `text`. With 2+ chapters, `chapters.txt` comes out ready for the YouTube description.

**note** — a note for the creator to review ("check whether this screenshot shows the IP").

## What the agent adds by itself

- **Sound library**: 320 CC0 sounds in `library/effects/sfx/<category>/`, each described in `library/catalog.json`
  (`use_for`, `avoid_for`, `sync_s`). Rebuild with `python agent.py library`; `editor/fx/sfxgen.py` is only the fallback when it is empty.
- **Automatic sfx** (`editor/fx/autofx.py`): pops on text, impacts on punch, whooshes on chapter and after the hook —
  only where the plan has no sfx within 0.5 s, and never above `sfx_per_min`. Off per format: `"auto_sfx_enabled": false`.
- **Punch-in ramps** over `punch_ramp_s` (0.3 s) instead of jumping.
- **Chapter cards**: big centered title with fade (`style/caption_style.json → chapter_card`).
So the plan only needs sfx where there is a *reason* (a joke, a reveal); the reflex ones come for free.

## Music

`"music": {"mood": "calm"}` = a folder in `library/effects/music/`. It ducks under the voice automatically
(sidechain). The format's default volume is in `style/intensity.json`. Free music only — log it in `library/effects/LICENSES.md`.

## "It's cluttered"

Count moments per minute in `review.md` vs. the target density. Cut the ones without a `technique` first.
If the AI always overdoes it, it becomes a rule (`review-and-learn`).
