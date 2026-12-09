# Reference edits (montage recipes)

One folder per topic (`vivencias/`, `praia/`, `gameplay/`, ... — create more freely). In each one:

- drop edits you saved yourself (TikTok: Share → Save video), and/or
- paste links in `links.txt`, one per line (TikTok, Reels, Shorts — downloaded with yt-dlp).

Then `python agent.py learn <topic>` (or `learn all`). Each edit is measured — cut timing, cuts on the
beat, shot length along the video, flashes, length, where the drop lands, tempo — and **deleted**; the numbers
stay in `references/measurements/edits/` and become `references/recipes/montage_<topic>.json`.
Use it with `python agent.py montage videos/raw/<folder> --style <topic>`.

Only structure is measured, never the footage or the song. Videos and links here are git-ignored.
In a recipe, `moods` (which `library/effects/music/<mood>` folders fit the topic) is yours to edit.
