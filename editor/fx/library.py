"""Builds the free asset library (everything allowed in monetized videos, mostly CC0 = no credit needed).

    python agent.py library              # download and build everything (~700 MB with the git clones)
    python agent.py library --no-music-moods   # skip measuring the music mood (faster)

Needs git, ffprobe and (to sort music by mood) `pip install librosa`.

Output in library/:
  effects/sfx/<category>/*.wav      320 sounds (whoosh, impact, pop, riser, drop, notification...)
  effects/music/<mood>/*.mp3        41 tracks sorted into calm / epic / tense / upbeat
  effects/emojis/*.png              3D emojis (Microsoft Fluent) for stickers and reactions
  effects/particles/<pack>/*.png    smoke, explosion, sparks, splats, emotes (Kenney)
  effects/luts/*.cube               colour looks (Kodak film stocks)
  fonts/<family>/*.ttf              title, handwriting and code fonts (Google Fonts, OFL)
  catalog.json / .csv               everything in one place: what it is, when to use it, license, source
  external_sources.csv              sites to download more from (with the monetization note)
  effects/LICENSES.md
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from editor.core import LIBRARY, CATALOG, FONTS, MUSIC, ROOT, SFX

EFFECTS = LIBRARY / "effects"
CACHE = ROOT / ".cache_assets"

REPOS = {
    "sfx": "https://github.com/wyzowl/sfx-kit",
    "music": "https://github.com/effacestudios/Royalty-Free-Music-Pack",
    "kenney": "https://github.com/shorepine/kenney",
    "luts": "https://github.com/scernst13/HaldCLUT-Cube-Files",
    "index": "https://github.com/skyzhao1223/free-for-creators",
}

KENNEY_PACKS = {  # folder in the repo -> what it is for in a video
    "Particle Pack": "glow, sparks, smoke, stars: impact and highlight",
    "Smoke Particles": "smoke and dust: explosion, vanish, dramatic entrance",
    "Explosion Pack": "explosions: impact moment",
    "Splat Pack": "splats and stains: transition and title card",
    "Emote Pack": "emotion bubbles (!, ?, heart, anger) above the mascot",
    "Smilies": "simple faces",
    "Googly Eyes": "googly eyes to stick on anything (visual joke)",
    "Light Masks": "light masks: vignette, spotlight",
    "Medals": "medals: achievement, scoreboard",
    "Ranks Pack": "ranks and badges: level, progress",
}

EMOJIS = [  # folder names in microsoft/fluentui-emoji
    "Fire", "Skull", "Face with tears of joy", "Rolling on the floor laughing", "Exploding head", "Eyes",
    "Hundred points", "Check mark button", "Cross mark", "Warning", "Rocket", "Brain", "Laptop",
    "Desktop computer", "Bug", "Money bag", "Money with wings", "Trophy", "Crown", "Clown face",
    "Thinking face", "Face screaming in fear", "Grinning face with sweat", "Smiling face with sunglasses",
    "Party popper", "Collision", "High voltage", "Video game", "Joystick", "Ghost", "Alien", "Robot",
    "Nerd face", "Melting face", "Astonished face", "Pleading face", "Loudly crying face", "Angry face",
    "Thumbs up", "Thumbs down", "Clapping hands", "Flexed biceps", "Person facepalming", "Light bulb",
    "Magnifying glass tilted left", "Gear", "Hammer and wrench", "Locked", "Key", "Bomb", "Sparkles",
    "Glowing star", "Red question mark", "Red exclamation mark", "Double exclamation mark",
    "Chart increasing", "Chart decreasing", "Bar chart", "Hourglass done", "Stopwatch", "Alarm clock",
    "Bullseye", "Gem stone", "Coin", "Floppy disk", "Keyboard", "Speech balloon", "Thought balloon",
    "Zzz", "Sweat droplets", "Dashing away", "Police car light", "Stop sign", "Prohibited",
    "Right arrow", "Left arrow", "Up arrow", "Down arrow", "Face with spiral eyes", "Dotted line face",
    "Saluting face", "Face with peeking eye", "Hot face", "Cold face", "Zany face", "Sleeping face",
]

FONT_FAMILIES = {  # folder in google/fonts -> (files, use)
    "bangers": (["Bangers-Regular.ttf"], "comic-book title, impact"),
    "luckiestguy": (["LuckiestGuy-Regular.ttf"], "fat, fun title (thumbnail)"),
    "anton": (["Anton-Regular.ttf"], "tall condensed title (thumbnail)"),
    "bungee": (["Bungee-Regular.ttf"], "scoreboard, counter, game look"),
    "archivoblack": (["ArchivoBlack-Regular.ttf"], "strong caption"),
    "rubikmonoone": (["RubikMonoOne-Regular.ttf"], "chapter text"),
    "permanentmarker": (["PermanentMarker-Regular.ttf"], "marker handwriting: annotation"),
    "patrickhand": (["PatrickHand-Regular.ttf"], "clean handwriting: explanation"),
    "gochihand": (["GochiHand-Regular.ttf"], "messy handwriting: joke"),
    "kalam": (["Kalam-Bold.ttf", "Kalam-Regular.ttf"], "handwriting: diagram labels"),
    "caveat": (["Caveat[wght].ttf"], "light cursive"),
    "montserrat": (["Montserrat[wght].ttf"], "general text, captions"),
    "inter": (["Inter[opsz,wght].ttf"], "interface, small text"),
    "spacegrotesk": (["SpaceGrotesk[wght].ttf"], "tech, titles of the IT videos"),
    "jetbrainsmono": (["JetBrainsMono[wght].ttf"], "code on screen"),
}

# the composer's track name is the best signal; the measurement decides when the name says nothing
NAME_HINTS = {
    "upbeat": ["happy", "party", "sport", "commercial", "snare", "gamer", "bubble", "starter", "show"],
    "tense": ["myster", "unknown", "alarm", "illusion", "science", "unexpected", "unpredicted", "lunatic", "outsider"],
    "epic": ["cinema", "champion", "fury", "worship", "templer", "sudden", "breaker", "dubstep"],
    "calm": ["slow", "newness", "biography", "planning", "recipe", "player", "invention"],
}

RAW = "https://raw.githubusercontent.com"

LICENSES = """# Library licenses

| Folder | Source | License | Credit needed? | Monetized video? |
| --- | --- | --- | --- | --- |
| effects/sfx/ | wyzowl/sfx-kit | CC0 | No | Yes |
| effects/music/ | effacestudios/Royalty-Free-Music-Pack | CC0 | No | Yes* |
| effects/particles/ | Kenney (kenney.nl) | CC0 | No | Yes |
| effects/luts/ | scernst13/HaldCLUT-Cube-Files | CC0 | No | Yes |
| effects/emojis/ | Microsoft Fluent Emoji | MIT | Keep the MIT notice next to the files | Yes |
| fonts/ | Google Fonts | SIL OFL 1.1 or Apache 2.0 | Not in the video; OFL.txt stays next to the font | Yes |
| effects/sfx/*/gen_*.wav | generated by `editor/fx/sfxgen.py` (only when the library is missing) | own work | No | Yes |

\\* CC0 music can get a false YouTube Content ID claim if someone registered the same track. If it happens,
dispute it with the repository's CC0 license. For zero risk use the YouTube Audio Library
(it is in `library/external_sources.csv`).

The emojis are Microsoft's and any channel can use them: they are for reactions, not the brand.
The brand is the mascot, which has to be the creator's own drawing.
"""


def _download(url: str, target: Path) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(target, "wb") as f:
            shutil.copyfileobj(r, f)
        return True
    except Exception:
        target.unlink(missing_ok=True)
        return False


def _clone(name: str, url: str) -> Path:
    target = CACHE / name
    if not target.exists():
        print(f"  cloning {url}")
        subprocess.run(["git", "clone", "-q", "--depth", "1", url, str(target)], check=True)
    return target


def _rel(p: Path) -> str:
    return p.relative_to(LIBRARY).as_posix()


# ---------------------------------------------------------------- parts

def build_sfx(catalog: list[dict]) -> None:
    src = _clone("sfx", REPOS["sfx"])
    meta = json.loads((src / "sounds.json").read_text(encoding="utf-8"))
    for s in meta["sounds"]:
        target = SFX / s["category"] / Path(s["file"]).name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / s["file"], target)
        catalog.append({"id": f"sfx/{s['id']}", "type": "sfx", "category": s["category"], "file": _rel(target),
                        "name": s.get("name"), "description": s.get("description"),
                        "use_for": s.get("use_for", []), "avoid_for": s.get("avoid_for", []), "tags": s.get("tags", []),
                        "duration": s.get("duration"), "sync_s": (s.get("sync") or {}).get("at"),
                        "license": "CC0", "source": REPOS["sfx"]})
    print(f"  sfx: {len(meta['sounds'])}")


def measure_track(path: Path) -> dict:
    """Tempo, energy, dynamics and brightness of 60 s of the track."""
    import librosa
    import numpy as np
    y, sr = librosa.load(str(path), sr=22050, mono=True, offset=10, duration=60)
    if len(y) < sr * 5:
        y, sr = librosa.load(str(path), sr=22050, mono=True, duration=60)
    bpm = float(np.atleast_1d(librosa.beat.beat_track(y=y, sr=sr)[0])[0])
    rms = librosa.feature.rms(y=y)[0]
    return {"bpm": round(bpm), "energy_db": round(float(20 * np.log10(np.mean(rms) + 1e-9)), 1),
            "dynamics_db": round(float(20 * np.log10((np.percentile(rms, 95) + 1e-9) / (np.percentile(rms, 20) + 1e-9))), 1),
            "brightness_hz": round(float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr))))}


def sort_moods(measures: dict[str, dict]) -> dict[str, tuple[str, str]]:
    import numpy as np
    names = list(measures)

    def z(key):
        v = np.array([measures[n][key] for n in names], float)
        return dict(zip(names, (v - v.mean()) / (v.std() + 1e-9)))

    energy, bpm, dyn, bright = z("energy_db"), z("bpm"), z("dynamics_db"), z("brightness_hz")
    moods = {}
    for n in names:
        hint = next((m for m, words in NAME_HINTS.items() if any(w in n.lower() for w in words)), None)
        if hint:
            moods[n] = (hint, "name")
            continue
        score = {"epic": energy[n] + dyn[n], "upbeat": bpm[n] + bright[n],
                 "calm": -energy[n] - bpm[n], "tense": -bright[n] + 0.5 * dyn[n]}
        moods[n] = (max(score, key=score.get), "measurement")
    return moods


def build_music(catalog: list[dict], measure: bool) -> None:
    src = _clone("music", REPOS["music"])
    tracks = sorted(src.glob("*.mp3"))
    cache = CACHE / "music_measures.json"
    measures = json.loads(cache.read_text()) if cache.exists() else {}
    if measure:
        for t in tracks:
            if t.stem not in measures:
                try:
                    measures[t.stem] = measure_track(t)
                except Exception as e:
                    print(f"    could not measure {t.name}: {e}")
        cache.write_text(json.dumps(measures, indent=1))
    stems = {t.stem for t in tracks}
    moods = sort_moods({k: v for k, v in measures.items() if k in stems}) if measure else {}
    for t in tracks:
        mood, how = moods.get(t.stem, ("unsorted", "-"))
        target = MUSIC / mood / t.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(t, target)
        dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(t)],
                             capture_output=True, text=True).stdout.strip()
        catalog.append({"id": f"music/{t.stem}", "type": "music", "category": mood, "file": _rel(target),
                        "name": t.stem, "duration": round(float(dur), 1) if dur else None, **measures.get(t.stem, {}),
                        "description": f"mood picked from the {how} — listen and move the file if it is wrong",
                        "license": "CC0", "source": REPOS["music"]})
    counts: dict[str, int] = {}
    for m, _ in moods.values():
        counts[m] = counts.get(m, 0) + 1
    print("   ", ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or f"{len(tracks)} unsorted")


def build_particles(catalog: list[dict]) -> None:
    src = _clone("kenney", REPOS["kenney"])
    n = 0
    for pack, use in KENNEY_PACKS.items():
        base = src / "2d" / pack
        if not base.exists():
            print(f"    pack not found: {pack}")
            continue
        for png in base.rglob("*.png"):  # loose PNGs only: no spritesheets, no pixel duplicates
            parts = {p.lower() for p in png.relative_to(base).parts}
            if any("spritesheet" in p or p == "sheet" for p in parts) or "pixel" in parts:
                continue
            target = EFFECTS / "particles" / pack.lower().replace(" ", "_") / png.name
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(png, target)
            catalog.append({"id": f"particle/{pack}/{png.stem}", "type": "particle", "category": pack,
                            "file": _rel(target), "name": png.stem, "description": use,
                            "license": "CC0", "source": "https://kenney.nl (via " + REPOS["kenney"] + ")"})
            n += 1
    print(f"  particles/stickers: {n}")


def build_emojis(catalog: list[dict]) -> None:
    n = 0
    folder = EFFECTS / "emojis"
    for name in EMOJIS:
        snake = name.lower().replace(" ", "_")
        target = folder / f"{snake}.png"
        if not target.exists():
            q = urllib.parse.quote(name)
            ok = (_download(f"{RAW}/microsoft/fluentui-emoji/main/assets/{q}/3D/{snake}_3d.png", target)
                  or _download(f"{RAW}/microsoft/fluentui-emoji/main/assets/{q}/Default/3D/{snake}_3d_default.png", target))
            if not ok:
                print(f"    emoji not found: {name}")
                continue
        catalog.append({"id": f"emoji/{snake}", "type": "emoji", "category": "reaction", "file": _rel(target),
                        "name": name, "license": "MIT", "source": "https://github.com/microsoft/fluentui-emoji"})
        n += 1
    _download(f"{RAW}/microsoft/fluentui-emoji/main/LICENSE", folder / "LICENSE_MIT.txt")
    print(f"  emojis: {n}")


def build_fonts(catalog: list[dict]) -> None:
    n = 0
    for family, (files, use) in FONT_FAMILIES.items():
        for name in files:
            target = FONTS / family / name
            where = next((d for d in ("ofl", "apache") if target.exists() or
                          _download(f"{RAW}/google/fonts/main/{d}/{family}/{urllib.parse.quote(name)}", target)), None)
            if not target.exists():
                print(f"    font not found: {family}/{name}")
                continue
            where = where or "ofl"
            catalog.append({"id": f"font/{family}/{name}", "type": "font", "category": family, "file": _rel(target),
                            "name": family, "description": use, "license": "OFL-1.1" if where == "ofl" else "Apache-2.0",
                            "source": f"https://github.com/google/fonts/tree/main/{where}/{family}"})
            n += 1
        _download(f"{RAW}/google/fonts/main/ofl/{family}/OFL.txt", FONTS / family / "OFL.txt") or \
            _download(f"{RAW}/google/fonts/main/apache/{family}/LICENSE.txt", FONTS / family / "LICENSE.txt")
    print(f"  fonts: {n}")


def build_luts(catalog: list[dict]) -> None:
    src = _clone("luts", REPOS["luts"])
    folder = EFFECTS / "luts"
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for cube in src.rglob("*.cube"):
        target = folder / cube.name
        shutil.copy2(cube, target)
        catalog.append({"id": f"lut/{cube.stem}", "type": "lut", "category": "film", "file": _rel(target),
                        "name": cube.stem,
                        "description": "colour look; ffmpeg: -vf lut3d=file.cube (use it lightly, blended with the original)",
                        "license": "CC0", "source": REPOS["luts"]})
        n += 1
    print(f"  luts: {n}")


def build_external_sources() -> None:
    src = _clone("index", REPOS["index"])
    rows = []
    for name in ("music", "sound-effects", "video-production", "graphics-icons", "fonts", "stock-footage"):
        d = json.loads((src / "data" / f"{name}.json").read_text(encoding="utf-8"))
        for e in d["entries"]:
            rows.append({"category": d["category"], "name": e["name"], "url": e["url"],
                         "license": e.get("license", ""), "attribution": e.get("attribution", ""),
                         "monetization": e.get("monetization", ""), "signup": e.get("signup", ""),
                         "notes": e.get("notes", "")})
    rows.sort(key=lambda r: (r["category"], r["monetization"] != "allowed", r["name"]))
    with open(LIBRARY / "external_sources.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"  external sources: {len(rows)} sites")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="agent.py library", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--no-music-moods", action="store_true", help="do not measure the music mood (all go to music/unsorted)")
    a = p.parse_args(argv)
    for prog in ("git", "ffprobe"):
        if not shutil.which(prog):
            sys.exit(f"{prog} is missing from PATH.")
    CACHE.mkdir(exist_ok=True)
    catalog: list[dict] = []
    print("[1] sound effects"); build_sfx(catalog)
    print("[2] music" + ("" if a.no_music_moods else " (sorting by mood)")); build_music(catalog, not a.no_music_moods)
    print("[3] particles and stickers"); build_particles(catalog)
    print("[4] emojis"); build_emojis(catalog)
    print("[5] fonts"); build_fonts(catalog)
    print("[6] colour LUTs"); build_luts(catalog)
    print("[7] sites to download more"); build_external_sources()

    CATALOG.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    fields = ["id", "type", "category", "file", "name", "description", "duration", "sync_s", "bpm", "license", "source"]
    with open(LIBRARY / "catalog.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(catalog)
    (EFFECTS / "LICENSES.md").write_text(LICENSES, encoding="utf-8")
    counts: dict[str, int] = {}
    for c in catalog:
        counts[c["type"]] = counts.get(c["type"], 0) + 1
    print("\nDone:", ", ".join(f"{v} {k}" for k, v in counts.items()), f"→ {LIBRARY}")


if __name__ == "__main__":
    main()
