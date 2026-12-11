# editor-agent

Takes raw footage and returns an edited video in the channel's style. The style comes from two places:
15 reference channels and your corrections on every video.

```
 references ──► agent.py analyze ──► techniques.md ──► identity.md ─┐
                                                               ▼
 raw video ──► clean ─► understand ─► bots (plan.json) ─► [you review] ─► assemble ─► 16:9 · 9:16 · thumb · .otio
                                          ▲                                                       │
                                          │                             tests/validate.py ◄──┤
                                          └──────── rules.md ◄── review (your corrections) ◄──────┘
```

## Project layout

```
editor-agent/
├── agent.py            the ONLY command: edit, montage, learn, analyze, review, library
├── editor/             the code — editor/core.py holds EVERY project path (never write ROOT / "..." elsewhere)
│   ├── core.py           paths, ffmpeg, Claude (`claude -p`)
│   ├── anonymity.py      the anonymity guard on the speech
│   ├── video/            gather, clean, understand, cuts, action, assemble, publish
│   ├── ai/               plan (the contract), planner (runs the bots), bots/, review, channels
│   ├── montage/          build (beat-cut TikTok edit), references (reference edits → recipes)
│   └── fx/               graphics (captions), autofx, sfxgen, library (+ ANIMATION.md)
├── prompts/            one versioned prompt per bot (cutter, guardian, effects, packaging)
├── style/              the channel's style: identity, rules, techniques, intensity, captions, vocabulary, references, anonymity
├── library/            effects/ (sfx, music, particles, emojis, luts), fonts/, character/, catalog.json
├── references/         what the agent learned: recipes/ (versioned), edits/<topic>/, measurements/, downloads/
├── tests/              pytest (pure parts) + validate.py (output checks), fixtures, CHECKLIST.md
├── videos/             raw/ (what goes in) and edited/<video>/ (what comes out) — git-ignored
└── .tools/             ffmpeg build — git-ignored (see .tools/README.md)
```

One command for everything:

| Command | What it does |
|---|---|
| `python agent.py videos/raw/<video> --format tech` | edit a talking video (plan → review gate → render) |
| `python agent.py inbox` | route everything dropped in `videos/inbox/` (references vs your footage) |
| `python agent.py montage videos/raw/<folder> --style vivencias` | short vertical edit cut on the music's beat |
| `python agent.py learn vivencias` | reference edits in `references/edits/vivencias/` → montage recipe |
| `python agent.py analyze --format tech` | reference channels → `style/techniques.md` |
| `python agent.py review videos/edited/<video>` | your corrections become rules |
| `python agent.py library` | download/rebuild sounds, music and fonts |

## What works today

| Stage | File | Status |
|---|---|---|
| Clean: noise + standard loudness | `editor/video/clean.py` | DeepFilterNet if installed, otherwise ffmpeg `afftdn`; voice at -16 LUFS |
| Understand: word by word (+ scenes) | `editor/video/understand.py` | faster-whisper; WhisperX and PySceneDetect optional; `--transcript` to bring your own |
| Bots: plan by word index (guardian, cutter, effects, packaging) | `editor/ai/planner.py`, `editor/ai/bots/`, `prompts/` | Claude; `--no-ai` makes a basic plan for free |
| Cuts: padding, pauses, frames, alternating zoom, punch | `editor/video/cuts.py` | Done (deterministic, tested) |
| Stretches without speech: keep the game action / B-roll | `editor/video/action.py` | Done: audio peaks + scene cuts, per format |
| Anonymity guard on the speech | `editor/anonymity.py` | Done; the screen is still checked by eye |
| Review before rendering | `editor/ai/review.py` | `review.md` with struck-through text, moments, flags |
| Assemble: segments, sfx, ducked music, -14 LUFS | `editor/video/assemble.py` | Done |
| Karaoke captions, on-screen text, chapter cards, markers | `editor/fx/graphics.py` | Done (.ass); character/diagram become requests |
| Sound effects: generated starter library + automatic sfx | `editor/fx/sfxgen.py`, `editor/fx/autofx.py` | Done (pop on text, impact on punch, whoosh on chapters/hook) |
| Smooth punch-in zoom | `editor/video/assemble.py` | Done (ramps in over `punch_ramp_s`) |
| Output: 16:9, 9:16, thumbnail, DaVinci timeline, chapters | `editor/video/publish.py` | Done |
| Learn from corrections | `agent.py review` | Done |
| Reference analyzer | `agent.py analyze` | Done |
| Montage: beat-cut TikTok/Reels edit from a folder of clips | `editor/montage/build.py` | Done (`agent.py montage`) |
| How a reference works (watcher bot → `style/inspiration.md`, for you to choose from) | `editor/ai/bots/watcher.py`, `editor/montage/look.py` | Done (`agent.py learn` / `inbox`) |
| Montage recipes from reference edits per topic | `editor/montage/references.py` | Done (`agent.py learn`) |
| Validation (technical + human checklist) | `tests/` | Done |
| Animation (character, rough.js, vivus) | `editor/fx/ANIMATION.md` | Contract done; Motion Canvas project is Phase 3+ |
| Publishing (YouTube Data API) | — | Later (Phase 5) |

## Phase 0 — Setup

1. **Python 3.14** works for everything except the optional DaVinci timeline (OpenTimelineIO has no
   Windows package for 3.14 yet — without it the agent just skips `timeline.otio`).
2. **ffmpeg**: download `ffmpeg-release-essentials.zip` from https://www.gyan.dev/ffmpeg/builds/ and unzip
   it into `.tools/`. No PATH change needed: the agent and the validator find it there (see `.tools/README.md`).
3. Environment and libraries:
   ```powershell
   python -m venv venv
   venv\Scripts\Activate.ps1      # if PowerShell blocks scripts: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   pip install -r requirements.txt
   ```
   After activating, the prompt starts with `(venv)`. Every command below assumes that.
   **NVIDIA GPU (optional, much faster Whisper):** `pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"` (~1 GB).
   Without it Whisper runs on the CPU; with a GPU but no libraries it falls back to the CPU by itself.
4. Claude: **no API key needed if you have a Claude subscription (Pro/Max)** — with Claude Code installed and
   logged in, the agent calls `claude -p` and the planner runs on your plan's limits (no extra bill).
   With an API key instead, put it in `.env` (`copy .env.example .env`). `EDITOR_BACKEND` in `.env` picks one.
5. Anonymity: `copy channelnonymity.example.json channelnonymity.json` and fill in your terms (this file stays out of git).
6. Check everything:
   ```powershell
   python tests/validate.py env      # ffmpeg, libraries, key, config files
   python tests/validate.py suite    # synthetic videos end to end + unit tests
   ```
7. Test on one of your videos without spending anything:
   ```powershell
   python tests/validate.py run videos\raw\my-video.mp4 --format tech --test 180 --no-ai --whisper base
   ```
   Open `videos\edited\validate-my-video\` and check the cuts and captions.

## Daily use

```powershell
# 1. plan and stop for your review
python agent.py videos\raw\video.mp4 --format gameplay
#    → read videos\edited\video\review.md, edit videos\edited\video\plan.json if you want

# 2. render
python agent.py videos\raw\video.mp4 --format gameplay --resume

# 3. check: technical, then human
python tests/validate.py folder videos\edited\video
python tests/validate.py score videos\edited\video     # 10 questions, below 14/20 do not publish

# 4. learn
python agent.py review videos\edited\video
```

| Option | What for |
|---|---|
| `--test 180` | only the first 180 s |
| `--order name` | compilations: clip order by file name instead of recording date |
| `--whisper base` | faster transcription on a PC without a GPU |
| `--no-ai` | basic plan, zero cost |
| `--direct` | plan and render without stopping |
| `--transcript file.json` | skip Whisper and use this transcript |
| `--scenes` | detect window/scene changes (zoom goes back to 100% there) |
| `--whisperx` | tighter word timings (needs `pip install whisperx`) |
| `--no-vertical`, `--no-markers` | skip the 9:16 / remove the red markers |

Output in `videos\edited\<video>\`: `long_16x9.mp4`, `vertical_9x16.mp4`, `thumbnail.jpg`, `timeline.otio`
(DaVinci: File › Import › Timeline), `chapters.txt`, `plan.json`, `review.md`, `validation_report.md`,
`animation_requests.json` (character/B-roll scenes for the future animation project, see `editor/fx/ANIMATION.md`).

## Analyzer (Phase 1)

```powershell
python agent.py analyze --format gameplay   # one night per format
python agent.py analyze --format tech
python agent.py analyze --format vlog
```

Downloads the 3 most-viewed videos of each channel in `style/references.json` at 360p, measures cuts
(PySceneDetect), transcribes the first and last minute, **deletes the video**, and the AI writes
`references/recipes/<format>.json` + the format's section in `style/techniques.md`.

## Compilations ("vivências"): a folder of clips

Put the clips of one trip/day in their own folder and give the agent the folder:

```powershell
python agent.py videos\raw\viagem --format vlog            # plans and stops, as always
python agent.py videos\raw\viagem --format vlog --resume   # renders
```

- **Order:** recording date from the phone's metadata (`--order name` to use the file names instead).
- **Mismatched clips are fine:** every clip is normalized to 1920x1080 @ 30 fps; vertical phone clips get a
  blurred fill instead of black bars; a clip with no audio gets a quiet room tone.
- **Each clip is judged on its own:** the zoom resets on every new clip, and a clip without speech (landscape,
  action) keeps its loudest moments — or, if it is calm all the way, `per_clip_fallback_s` from its middle
  (`style/intensity.json → vlog.silent`). The AI sees `=== clip n ===` in the transcript (numbers only, never file names).
- **Music:** a compilation without speech everywhere needs music; the agent warns when the plan has none.
- `review.md` gets a **Clips** table (speech and silent shots kept per clip, ⚠ when a clip disappeared).
- Several separate files also work: `python agent.py videos\raw\a.mp4 videos\raw\b.mp4 --format vlog`.

## Inbox: drop anything, the agent files it

Drop videos or audio in `videos/inbox/` — loose, or inside a topic folder (`videos/inbox/ensinamentos/`) — and run
`python agent.py inbox` (`--dry-run` to only see the decisions).

- **Where it came from** (container tags + file name): a TikTok/Instagram/YouTube download is a **reference**;
  a phone, WhatsApp or video-editor export (or a voice note) is **your footage**. Unsure files stay, with the reason.
- **Topic:** the folder you put it in, or a local SigLIP guess from 6 frames (flagged when unsure).
- **References** are numbered per topic (ref01, ref02...) and fingerprinted on every axis, because a reference can be
  there for its sound, its picture or its edit: visual (light, saturation, palette, animated vs real footage), voice
  (words/min, pauses, first word), music (tempo, loudness), edit (cuts via TransNetV2, shot length along the video,
  beat sync, flashes). A frame sheet stays in `references/measurements/edits/<topic>/`, a draft entry goes to
  `style/inspiration.md` ("stands out", take, do differently), and the video is deleted.
- **Your footage** moves to `videos/raw/<date>-<topic>/` and the report says which command to run next. Nothing renders.

Nothing is copied from references: they feed `style/inspiration.md`, and only what you confirm becomes `style/identity.md`.

## Montage: a TikTok/Reels edit cut on the beat

For a folder of clips with no talking (a trip, a day, a match): the music drives the cuts.

```powershell
python agent.py montage videos\raw\viagem --style vivencias    # plans (montage.json) and stops
python agent.py montage videos\raw\viagem --style vivencias --resume
```

- Every clip is scored locally (sharpness, light, motion) — nothing from the footage goes to the AI. Clips that are
  dark or blurry all the way are dropped; the rest keep their best moments, in recording order.
- `--style <topic>` follows `references/recipes/montage_<topic>.json`: length, shot length along the video,
  where the music's drop lands, flashes, tempo, and the music `moods` for that topic (editable).
- `--mood calm` / `--music file.mp3` choose the track; `--length 30` sets the length.
- Output: `videos/edited/<folder>-montage/<name>_9x16.mp4` (1080x1920, -14 LUFS). Edit `montage.json` and `--resume`.

**Teaching it a style:** drop edits you like in `references/edits/<topic>/` (TikTok: Share → Save video) or paste
their links in `links.txt`, then `python agent.py learn <topic>` (or `learn all`). Each edit is measured and deleted.

## Gameplay without commentary

The agent edits from the speech, so a stretch with no talking would vanish. For each stretch without
speech longer than `silent.min_s` (`intensity.json`), the format decides: **gameplay/vlog → `peaks`**
(keep only where the game/ambient sound jumps above that stretch's baseline, extra weight near scene cuts,
capped at `max_keep_s`), **tech → `cut`**. Every stretch is listed in `review.md`; the kept parts are
`decisions.action_keeps` in plan.json (seconds), editable like everything else. Action segments use the
original sound (no denoise, so game audio survives) and are never zoomed. Add `--scenes` to give the detector scene cuts.

## plan.json

The contract between the stages. Two halves:

- `decisions` — what stays and what happens, **by word index**: `keeps`, `hook`, `moments`
  (punch, text, sfx, broll, character, chapter, note), `music`, `titles`, `flags`. The AI writes it; you can edit it.
  The one exception is `action_keeps` (stretches without speech), in seconds — written by the audio detector.
- `segments` — where each cut lands, in seconds. Always recomputed by the code from the decisions.

So a library can be swapped without breaking the rest, and the plan becomes a DaVinci timeline.

## Validation

`tests/validate.py` only looks at what the agent delivers (the contract is in its docstring), so it
stays valid if the agent is rewritten. Limits (`LIMITS` at the top of the file): no silence > 1.2 s,
speech before 1.0 s, A/V drift ≤ 0.15 s, no black screen > 0.5 s, -14 ± 3 LUFS, peak ≤ -0.5 dBTP,
caption lines ≤ 32 characters, no caption shorter than 0.25 s, video duration = plan duration.
Every check is OK / WARN / FAIL; any FAIL exits with code 1 (CI-ready).
`tests/CHECKLIST.md` is the 5-minute human review.

## Claude Code skills

In `.claude/skills/` — open the project in Claude Code and just ask ("edita esse vídeo de gameplay",
"ficou picotado", "vamos montar a identidade"):

| Skill | When |
|---|---|
| `edit-video` | run the pipeline with the review gate |
| `rough-cut` | what stays and what goes in the speech |
| `pacing` | choppy / slow — measure before changing |
| `hook` | the first 30 seconds |
| `on-screen-effects` | punch, text, sfx, B-roll, character, music |
| `check-anonymity` | before rendering and publishing |
| `review-and-learn` | your corrections become rules |
| `analyze-references` | Phase 1 |
| `build-identity` | Phase 2 |

## Rules and risks

| Risk | Rule |
|---|---|
| Copying too much | From references only structure and pacing. Never other people's lines, scenes or video ideas. |
| Downloading from YouTube | yt-dlp goes against YouTube's terms. Low quality, on your PC only, deleted after analysis, nothing reposted. |
| Music and effects | Free sources only (YouTube Audio Library, Pixabay). Log them in `library/effects/LICENSES.md` (the audio files themselves stay out of git). |
| Anonymity | Never a face, name, email, work or university screen. Terms in `style/anonymity.json`. |
| Cost | Whisper runs free on your PC. From your videos only text goes to the AI. On a subscription (`claude-cli`) there is no bill, but each plan uses ~10–30k tokens of your limits; on the API, watch the console (`EDITOR_MODEL=claude-sonnet-5-5` halves the cost). |
| Slow PC | `--whisper base --test 180`. |
| Endless project | Every phase has a date. If it slips, cut features, not the deadline. A published video beats a perfect agent. |

## Phases

- **0 — Setup** (Nov 30 – Dec 6): section above.
- **1 — Analyzer** (Dec 7–13): one format per night → `style/techniques.md`.
- **2 — Identity** (Dec 14–20): `build-identity` skill → `style/identity.md`; gather sounds in `library/effects/`.
- **3 — Retention** (Dec 21–25 and Jan 4–10): tune hook, zoom, text, sfx, B-roll, music per format; start the animation project.
- **4 — Real runs** (Jan 11–31): 1 video per format, compare with a manual edit, 3 correction rounds.
- **5 — Scale** (February onward): automatic Shorts, weekly publishing, README with before/after.

## Credits for ideas

Patterns studied (MIT/Apache-2.0 licenses; no code copied) and rewritten for this project:
[video-editor-skills](https://github.com/appariciojunior/video-editor-skills) (decide by word index; pacing numbers per format),
[herk-edit-kit](https://github.com/nateherkai/herk-edit-kit) (cut proposals reviewed before rendering),
[claude-youtube-editor](https://github.com/hassancs91/claude-youtube-editor) (declarative plan → tool → growing sfx library),
[reelmimic](https://github.com/edenfunf/reelmimic) and [rea-video](https://github.com/JuneYaooo/rea-video) (studying style from reference videos).
