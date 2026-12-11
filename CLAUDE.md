# editor-agent

An agent that takes raw footage and returns it edited in the channel's style (anonymous Brazilian channel;
formats: tech / gameplay / vlog). Code, docs, file names and prompts are in English. The videos, captions,
on-screen text and the creator's own notes/rules are in Brazilian Portuguese.
The creator writes to you in informal Portuguese ("tu"); reply in Portuguese.

## Map

```
editor-agent/
├── agent.py            the ONLY command: edit, montage, learn, analyze, review, library
├── editor/             the code — editor/core.py holds EVERY project path (never write ROOT / "..." elsewhere)
│   ├── core.py           paths, ffmpeg, Claude (`claude -p`)
│   ├── anonymity.py      the anonymity guard on the speech
│   ├── inbox.py          `agent.py inbox`: routes anything dropped in videos/inbox/ (reference vs own footage)
│   ├── video/            gather, clean, understand, cuts, action, assemble, publish
│   ├── ai/               plan (the contract), planner (runs the bots), bots/, review, channels
│   │   └── bots/           guardian, cutter, effects, packaging, watcher (+ README: owners and next bots)
│   ├── montage/          build (beat-cut TikTok edit), references (reference edits → recipes), look (what they look like)
│   └── fx/               graphics (captions), autofx, sfxgen, library (+ ANIMATION.md)
├── prompts/            one versioned prompt per bot (front matter: bot, version, model, effort, owns)
├── style/              the channel's style: identity, rules, techniques, intensity, captions, vocabulary, references, anonymity
├── library/            effects/ (sfx, music, particles, emojis, luts), fonts/, character/, catalog.json
├── references/         what the agent learned: recipes/ (versioned), edits/<topic>/, measurements/, downloads/
├── tests/              pytest (pure parts) + validate.py (output checks), fixtures, CHECKLIST.md
├── videos/             inbox/ (drop anything), raw/ (your footage), edited/<video>/ (results) — git-ignored
└── .tools/             ffmpeg build — git-ignored
```

- `agent.py <video> --format F` — the talking-video pipeline. `agent.py montage <folder>` — beat-cut short edit
  (follows `references/recipes/montage_<topic>.json`, made by `agent.py learn <topic>`).
  `agent.py analyze` — studies the reference channels and writes `style/techniques.md`.
- `editor/ai/plan.py` — the **contract** (plan.json). `decisions` = what stays, by word index (AI or human);
  `segments` = timings, always computed by `editor/video/cuts.py`. Never edit `segments` by hand and never ask the AI for times.
- `style/inspiration.md` — one entry per reference (what stands out, take, do differently). The creator feeds
  references so we build an ORIGINAL identity: never copy; only confirmed decisions move to `identity.md`.
- `style/identity.md` + `rules.md` + `techniques.md` + `intensity.json` = everything the bots read. `rules.md` wins.
- The plan is written by small bots (`editor/ai/bots/README.md`): each owns one part of plan.json, has its prompt in
  `prompts/<bot>.md` (raise `version` on every change) and its own test in `tests/test_bots.py`. The order is code
  (`editor/ai/planner.py`), never an AI. Every call, with the raw reply, goes to `videos/edited/<video>/log.jsonl`.
- `tests/validate.py` — checks what the agent delivers (`env`, `folder`, `run`, `suite`, `score`).
  The output contract is in its docstring; keep it when changing the agent.
- Skills in `.claude/skills/` cover each part of the flow — use the right skill before improvising.

## Project rules

- Review gate: the agent plans and stops; it only renders with `--resume` or `--direct`. Do not skip the gate unless asked.
- Anonymity: no name, email, face, work or university screen. Real terms only in `style/anonymity.json` (git-ignored) —
  **never** write personal data into a versioned file; the repo will become a public portfolio.
- The creator has a Claude subscription, not API access: the AI goes through `claude -p` (editor/core.py, backend `claude-cli`).
- From the creator's videos only text goes to the AI. Reference videos: low quality, deleted after measuring.
- From references only structure and pacing; never other people's lines, scenes or video ideas.
- Music and sfx only from free sources.
- Deadline > perfection: if a phase slips, cut features, not the deadline.

## Tests

- `python -m pytest tests` — pure parts (cuts, anonymity, captions, plan, configs). No AI; no ffmpeg except the
  watcher's synthetic video (skipped without it).
- `python tests/validate.py suite` — synthetic videos end to end (needs ffmpeg; uses the AI only if a key is set).
