# library/effects/

The free library (all allowed in monetized videos, see `LICENSES.md`). Rebuild it on another PC with
`python agent.py library`. Every file is described in `library/catalog.json` (what it is, when to use it,
when to avoid it, duration, license, source).

| Folder | What | How many |
|---|---|---|
| `sfx/<category>/` | whooshes, swishes, impacts, cinematic hits, booms and bass, risers and fallers, pops, appear/vanish, interface, keyboard, writing, notifications, shimmers, logo stings, celebration, time, money... | 320 |
| `music/<mood>/` | calm, epic, tense, upbeat (sorted by name + measurement — listen and move files that landed in the wrong mood) | 41 |
| `particles/<pack>/` | smoke, explosions, sparks, splats, emotes, googly eyes, light masks, medals, ranks (Kenney) | 562 |
| `emojis/` | 3D emojis for reactions and stickers (Microsoft Fluent, MIT) | 86 |
| `luts/` | Kodak film colour looks (`.cube`) | 14 |

Fonts live in `library/fonts/<family>/` and are loaded by the caption renderer directly (no install needed).
`library/external_sources.csv` lists 136 sites to get more, with license and monetization notes.

## How the agent uses it

- `sfx/<category>` — the folder name is the category the AI uses in the plan (`"kind": "sfx", "detail": "whooshes"`).
  The AI only sees categories with at least one audio file. New folders are fine.
- **Sync:** catalog sounds have `sync_s`, the second where the hit is. The moment's time is where the hit lands,
  so the file starts `sync_s` earlier — an impact hits exactly on the cut.
- `music/<mood>` — `"music": {"mood": "calm"}`. It ducks automatically under the voice.
- **Automatic sfx:** pops on on-screen text, impacts on punches, whooshes on chapters and after the hook
  (`auto_sfx` in style/intensity.json; never above the format's `sfx_per_min`).
- With more than one file in a folder, the agent picks one at random (always the same one for the same video).
- If `sfx/` has no sound at all, `editor/fx/sfxgen.py` generates a small starter set by math (`gen_*.wav`).

Tips for later effects: light masks and smoke have a black background — overlay them with `blend=all_mode=screen`.
LUTs: `-vf lut3d=file.cube`, blended lightly (30–50%) with the original.

Still the creator's job: the channel mascot (a transparent PNG of their own drawing — the only real brand asset)
and moving music files that sound like the wrong mood.
