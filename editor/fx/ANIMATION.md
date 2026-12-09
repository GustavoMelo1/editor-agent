# Animation (future Motion Canvas project)

Motion Canvas project with reusable scenes (Phase 3+). Not created yet — when it is time:

```
cd animation
npm init @motion-canvas@latest .
```

**Contract:** for each video the agent writes `videos/edited/<video>/animation_requests.json` (git-ignored: it holds your words) with the scenes the plan asked for:

```json
{"video": "my-video", "requests": [
  {"kind": "character", "start": 12.4, "end": 15.0, "detail": "shocked", "text": "isso apagou o banco?", "technique": "visual gag"},
  {"kind": "broll", "start": 40.1, "end": 44.0, "detail": "screenshot of the terminal error with the error circled", "text": ""}
]}
```

`start`/`end` are already in **edited** video time. The idea: one scene per request kind
(character, rough.js diagram, screenshot annotated with Rough Notation), rendered to
`videos/edited/<video>/<n>.webm` with a transparent background; then `editor/video/assemble.py` overlays them at those times.
That last part (the overlay) is what is left to write in Phase 3.
