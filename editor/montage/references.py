"""Reference edits (TikTok / Reels / Shorts) per topic → a montage recipe per topic.

    references/edits/<topic>/            one folder per topic: vivencias, praia, gameplay, ...
        *.mp4                          edits you saved yourself (TikTok: Share → Save video)
        links.txt                      and/or links, one per line (downloaded with yt-dlp)

`python agent.py learn vivencias` (or `learn all`) measures every edit of the topic, explains how it
works (the watcher bot → style/inspiration.md), deletes the video (the measurement stays), and writes references/recipes/montage_<topic>.json, which
`agent.py montage <folder> --style <topic>` follows.

Only structure is measured — cut timing, rhythm against the beat, flashes, length, where the drop falls,
the music's tempo. Never the footage, the people or the song itself (project rule: from references,
structure and pacing only).
"""

from __future__ import annotations

import statistics
import subprocess
from pathlib import Path

import numpy as np

from editor.core import REFERENCES, MEASUREMENTS, RECIPES, log, probe_video, read_json, require, warn, write_json
from editor.video.gather import VIDEO_EXT
from editor.montage.build import beats

EDITS = REFERENCES / "edits"
EDIT_MEASUREMENTS = MEASUREMENTS / "edits"
# a starting point per topic until the creator says otherwise (recipe → "moods", editable)
DEFAULT_MOODS = {"gameplay": ["epic"], "vivencias": ["calm"], "praia": ["upbeat", "calm"]}


def topics() -> list[str]:
    return sorted(p.name for p in EDITS.iterdir() if p.is_dir()) if EDITS.exists() else []


# ---------------------------------------------------------------- download

def download_links(folder: Path, cookies: str | None) -> list[str]:
    """Download every link in links.txt that is not measured yet. Returns the links that failed."""
    links_file = folder / "links.txt"
    if not links_file.exists():
        return []
    from yt_dlp import YoutubeDL

    done = {p.stem for p in (EDIT_MEASUREMENTS / folder.name).glob("*.json")}
    failed = []
    for url in (l.strip() for l in links_file.read_text(encoding="utf-8").splitlines()):
        if not url or url.startswith("#"):
            continue
        opts = {"format": "worst[height>=480]/worst", "outtmpl": str(folder / "%(id)s.%(ext)s"),
                "quiet": True, "no_warnings": True}
        if cookies:
            opts["cookiesfrombrowser"] = (cookies,)
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if info["id"] in done or any(folder.glob(f"{info['id']}.*")):
                    continue
                ydl.download([url])
        except Exception as err:  # yt-dlp raises many types
            failed.append(url)
            warn(f"Could not download {url}: {str(err).splitlines()[0][:150]}")
    return failed


# ---------------------------------------------------------------- measure

def _luma(path: Path, fps: int = 15) -> np.ndarray:
    proc = subprocess.run([require("ffmpeg"), "-v", "error", "-i", str(path), "-vf",
                           f"fps={fps},scale=64:114,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    f = np.frombuffer(proc.stdout, np.uint8)
    n = len(f) // (64 * 114)
    return f[: n * 64 * 114].reshape(n, -1).mean(axis=1)


_TRANSNET = None


def detect_cuts(path: Path) -> list[float]:
    """Cut times in seconds. TransNetV2 (a model trained on real edits) when installed: it does not mistake a
    shaking phone or a fast pan for a cut. PySceneDetect otherwise."""
    global _TRANSNET
    try:
        if _TRANSNET is None:
            import torch
            from transnetv2_pytorch import TransNetV2
            _TRANSNET = TransNetV2(device="cuda" if torch.cuda.is_available() else "cpu").eval()
        scenes = _TRANSNET.detect_scenes(str(path))
        return [float(s["start_time"]) for s in scenes][1:]
    except ImportError:
        from scenedetect import ContentDetector, detect
        scenes = detect(str(path), ContentDetector(threshold=24, min_scene_len=4))
        return [s.get_seconds() for s, _ in scenes][1:]


def measure_edit(path: Path) -> dict:
    duration = probe_video(path)["duration"]
    cuts = detect_cuts(path)
    edges = [0.0, *cuts, duration]
    shots = [b - a for a, b in zip(edges, edges[1:]) if b > a]

    # flashes: the picture jumps much brighter and comes back within ~0.3 s
    luma, fps = _luma(path), 15
    flashes = [i / fps for i in range(1, len(luma) - 1)
               if luma[i] - luma[i - 1] > 45 and luma[min(len(luma) - 1, i + 4)] < luma[i] - 25]

    b = beats(path)
    grid = np.array(b["beats"])
    half = np.sort(np.r_[grid, grid + b["period"] / 2])
    on_beat = [float(np.min(np.abs(grid - c))) < 0.08 for c in cuts] if len(grid) else []
    on_half = [float(np.min(np.abs(half - c))) < 0.08 for c in cuts] if len(grid) else []
    e = np.array(b["energy"])
    drop = None
    if len(e) > 8:
        rise = [e[i:i + 4].mean() - e[i - 4:i].mean() for i in range(4, len(e) - 4)]
        drop = round(b["beats"][4 + int(np.argmax(rise))] / duration, 2)

    quarters = [[s for a, s in zip(edges, shots) if q * duration / 4 <= a < (q + 1) * duration / 4] for q in range(4)]
    return {
        "duration": round(duration, 2),
        "cuts": len(cuts),
        "shot_median_s": round(statistics.median(shots), 2),
        "shot_by_quarter_s": [round(statistics.median(q), 2) if q else None for q in quarters],
        "cuts_on_beat": round(sum(on_beat) / len(on_beat), 2) if on_beat else None,
        "cuts_on_half_beat": round(sum(on_half) / len(on_half), 2) if on_half else None,
        "flashes_per_10s": round(len(flashes) / duration * 10, 2),
        "bpm": b["bpm"],
        "drop_at": drop,                       # fraction of the video where the music's biggest rise lands
        "_cuts": [round(c, 3) for c in cuts],
    }


# ---------------------------------------------------------------- recipe

def _med(values: list) -> float | None:
    v = [x for x in values if x is not None]
    return round(statistics.median(v), 2) if v else None


def write_recipe(topic: str) -> Path | None:
    rows = [r for r in (read_json(p) for p in sorted((EDIT_MEASUREMENTS / topic).glob("*.json")))
            if "shot_median_s" in r]  # audio-only references have no edit numbers
    if not rows:
        return None
    target = RECIPES / f"montage_{topic}.json"
    old = read_json(target) if target.exists() else {}
    recipe = {
        "_read_me": "Measured from the reference edits in references/edits/<topic>/ (structure only). "
                    "'moods' is yours to edit: which library/effects/music/<mood> folders fit this topic.",
        "topic": topic,
        "edits_measured": len(rows),
        "duration_s": _med([r["duration"] for r in rows]),
        "shot_median_s": _med([r["shot_median_s"] for r in rows]),
        "shot_by_quarter_s": [_med([r["shot_by_quarter_s"][q] for r in rows]) for q in range(4)],
        "cuts_on_beat": _med([r["cuts_on_beat"] for r in rows]),
        "cuts_on_half_beat": _med([r["cuts_on_half_beat"] for r in rows]),
        "flashes_per_10s": _med([r["flashes_per_10s"] for r in rows]),
        "bpm": _med([r["bpm"] for r in rows]),
        "drop_at": _med([r["drop_at"] for r in rows]),
        "moods": old.get("moods") or DEFAULT_MOODS.get(topic, ["upbeat"]),
    }
    write_json(target, recipe)
    return target


def analyze_topic(topic: str, keep: bool = False, cookies: str | None = None, no_ai: bool = False) -> Path | None:
    from editor.ai.bots import watcher

    folder = EDITS / topic
    out = EDIT_MEASUREMENTS / topic
    out.mkdir(parents=True, exist_ok=True)
    failed = download_links(folder, cookies)
    videos = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT]
    log(f"[{topic}] {len(videos)} edit(s) to measure.")
    for v in videos:
        target = out / f"{v.stem}.json"
        try:
            if not target.exists():
                write_json(target, {"file": v.name, **measure_edit(v)})
        except Exception as err:
            warn(f"[{topic}] could not measure {v.name}: {err}")
            continue
        # how it works, not only its rhythm — before the video is gone (and it stays if this fails)
        watched = watcher.watch(v, topic, v.stem, read_json(target).get("_cuts"), no_ai)
        if watched and not keep:
            v.unlink()  # project rule: reference videos are deleted after measuring
    if failed:
        warn(f"[{topic}] {len(failed)} link(s) failed. Save those videos in the app and drop them in {folder}.")
    recipe = write_recipe(topic)
    if recipe:
        r = read_json(recipe)
        log(f"[{topic}] recipe from {r['edits_measured']} edit(s): {r['duration_s']} s, shot {r['shot_median_s']} s, "
            f"on beat {r['cuts_on_beat']}, {r['flashes_per_10s']} flashes/10 s → {recipe}")
    return recipe
