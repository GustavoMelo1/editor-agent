# Bots

The plan (`plan.json` → `decisions`) is written by small bots. The order is fixed, so the boss is plain
code: `editor/ai/planner.py`, not an AI.

```
transcript ─► guardian ┐                           ┌► effects   ┐
              cutter   ┴► code removes marked words ┴► packaging ┴► plan.json ─► [you review]
```

## Rules

1. **One owner per part.** A bot writes only its own part of `plan.json`; the planner puts the parts together.
2. **Versioned prompt.** `prompts/<bot>.md` starts with front matter (`bot`, `version`, `model`, `effort`, `owns`).
   Raise `version` on every change, so `log.jsonl` and `plan.json → bots` show which version made which video.
3. **Own test.** A bot does not go in without a test in `tests/test_bots.py` (a fake `ask`, no real AI).
4. **Raw log.** Every call goes to `videos/edited/<video>/log.jsonl` (bot, version, model, tokens, seconds,
   raw reply). If the reply is broken, it is sent back once with the error. After 2 failures the run stops
   and points to the log.

## Working now

| Bot | Owns | Reads | If it fails |
|---|---|---|---|
| guardian | `anonymity` | the whole transcript | the run stops (nothing renders without it) |
| cutter | `keeps`, `cuts`, `hook`, `flags`, `summary` | transcript by sentence (`s12`) and word (`[340]`) | the run stops |
| effects | `moments`, `music` | only the kept speech | the plan goes on without effects |
| packaging | `packaging` (titles, thumbnail, description) | only the kept speech (cheaper model) | the plan goes on without packaging |

The cutter decides **every** sentence (`keep` / `cut` + category + reason). A sentence it leaves out stays in
the video and gets a flag. The guardian's marks are removed by code, whatever the cutter decided.
Code also drops a hook that plays a marked or cut word, or that does not last 2 to 15 s, and leaves a flag.
The `anonymity.json` term list also always runs, and it is never sent to the AI.

## Outside the plan

| Bot | Owns | Reads | If it fails |
|---|---|---|---|
| watcher | drafts in `style/inspiration.md` | frames, speech and sound of a REFERENCE video (`agent.py learn` / `inbox`) | the video is kept, to try again |

No bot reads the watcher's output. The creator picks an idea, it moves to `style/identity.md`, and only then it
reaches the videos.

## Next, in this order (each one only when the previous ones are stable)

| Bot | Would own | Solves |
|---|---|---|
| shorts | `shorts`: 1 to 3 clips of 30 to 60 s with a hook, from the long video | today the 9:16 version is the long video reframed |
| structurer | `structure`: hook / context / development / turn / climax / call to action | gives the cutter and the hook a map |
| hook | `hook` + the text of the first 3 s (taken over from the cutter) | today the hook is just one repeated stretch |
| reviewer | nothing: points out problems and which bot owns them | catches errors before you watch |
| learner | proposes rules for `style/rules.md` (today `agent.py review`, not a bot yet) | learns from your corrections |

Missing before splitting further: a gold set (3 to 5 videos you edited by hand, marking keep/cut per sentence)
to measure the cutter, and real examples in `prompts/cutter.md` taken from it.
