---
name: build-identity
description: Runs Phase 2 — picking the 5 to 7 signature techniques from style/techniques.md, answering the 7 brand questions and writing style/identity.md (the channel's single editing identity, the same for tech, gameplay and vlog). Use when the creator wants to define or revise the channel's identity, signature, brand or fixed look, or when style/identity.md still has TODOs.
---

# Build identity

Not 3 recipes. **One** identity, built from techniques of the 15 channels and chosen by the creator.
What is authentic is not any single technique — it is the combination + their voice.

The conversation with the creator happens in Portuguese; the file structure stays as in `style/identity.md`.
The brand answers are written in the creator's own words (Portuguese), because the planner matches them
against the Portuguese transcript.

## Prerequisite

`style/techniques.md` with all 3 formats (Phase 1). If one is missing you can start, but warn that the
signature may change when that format arrives.

## Step 1 — Signature (a conversation, not a form)

1. Read the whole `style/techniques.md`. Group similar techniques from different channels (e.g. "question in the hook" shows up in Veritasium and Karl Jobst → one technique).
2. Show a short list (10–15) of the ones that work **in all 3 formats** and have `solo_difficulty` easy/medium. For each: name, source, how it looks in tech / gameplay / vlog in one line.
3. The creator picks 5 to 7. If they pick 9, ask which 2 are "sometimes" — those go to the toolbox.
4. For each pick, agree on **their own name** for the technique (it becomes the channel's vocabulary) and what it is **not** (the limit).

## Step 2 — Brand

One question at a time, with an example of a good answer if they get stuck:

1. In 3 words, how do you want people to describe the channel?
2. How does every video open, and how does it close?
3. What is your kind of humor? Give 2 examples of your jokes.
4. Which words and slang are yours? ("bah", "mano"...) — the agent never cuts these.
5. What would you never do in a video?
6. Fixed look: color, font, caption style, avatar or symbol of the anonymous channel.
7. Which segment repeats? (e.g. "the bug of the week")

A vague answer ("I want to be funny") → ask for the concrete example. The AI can only apply what it
can recognize in the transcript.

## Step 3 — Write

Fill `style/identity.md` using the template already there (Signature / Toolbox / Brand / Fixed rules).
Each signature technique in this shape:

```markdown
1. **<their name>** (from: Fireship) — what it is. How the agent applies it: <plan field + when>.
   Tech: … · Gameplay: … · Vlog: … · **Not:** …
```

Then:
- Fixed look → update `style/caption_style.json` (font, colors, position). Remind them to install the font in Windows.
- Slang → make sure it is in the Brand section (the planner reads it from there).
- Show the file and ask them to **cut what is not them**. This is the most important step.

## Step 4 — Sounds

Phase 2 also gathers free sounds into `library/effects/sfx/<category>/` and `library/effects/music/<mood>/` (see the
`on-screen-effects` skill). Suggest categories that match the chosen signature.

## Revising later

A rule in `style/rules.md` that shows up in every format and is "how the channel is" moves up here. The identity
changes slowly; rules change fast. Checklist item 5 (signature) scoring low across videos means this file needs work.
