"""Stage 1 — Gather: several clips (a folder or a list of files) become ONE source video.

For compilations ("vivências"): phone clips with different sizes, orientations, frame rates and
sometimes no audio at all. Each clip is normalized to the same canvas (vertical clips get a blurred
fill instead of black bars), then they are joined in recording order. The rest of the pipeline runs
on the joined file unchanged; `work/clips.json` records where each clip starts so that:
- the jump-cut zoom resets on every new clip (clip starts are passed as scene cuts);
- a clip with no speech is judged on its own (editor/video/action.py), never lost inside a long silence;
- the planner sees "=== clip 3 ===" in the transcript.

Clip names never go to the AI (a file name can carry personal data): only numbers.
"""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from editor.core import log, read_json, require, run, write_json

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".mts", ".3gp")
CANVAS = (1920, 1080)
FPS = 30


def list_clips(paths: list[Path], order: str = "date") -> list[Path]:
    """Expand folders into their video files and sort them (`date` = recording date, `name` = file name)."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT]
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"Input not found: {p}")
    if not files:
        raise SystemExit(f"No video files in {', '.join(str(p) for p in paths)} ({' '.join(VIDEO_EXT)}).")
    unique = list(dict.fromkeys(f.resolve() for f in files))
    if order == "name":
        return sorted(unique, key=lambda f: f.name.lower())
    return sorted(unique, key=lambda f: (recorded_at(f), f.name.lower()))


def recorded_at(path: Path) -> float:
    """Recording time from the file's metadata (phones write creation_time); falls back to the file date."""
    proc = subprocess.run([require("ffprobe"), "-v", "error", "-print_format", "json", "-show_entries",
                           "format_tags=creation_time:stream_tags=creation_time", str(path)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        data = json.loads(proc.stdout or "{}")
        tags = [data.get("format", {}).get("tags", {})] + [s.get("tags", {}) for s in data.get("streams", [])]
        stamp = next(t["creation_time"] for t in tags if t.get("creation_time"))
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (StopIteration, ValueError, json.JSONDecodeError):
        return path.stat().st_mtime


def _probe(path: Path) -> dict:
    proc = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    data = json.loads(proc.stdout)
    if not any(s["codec_type"] == "video" for s in data["streams"]):
        raise SystemExit(f"{path.name} has no video stream.")
    return {"duration": float(data["format"]["duration"]),
            "has_audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def _normalize(k: int, clip: Path, folder: Path) -> tuple[Path, float]:
    """Same canvas, fps, pixel format and audio layout for every clip, so the concat is exact."""
    w, h = CANVAS
    meta = _probe(clip)
    target = folder / f"clip_{k:03d}.mp4"
    # fit inside the canvas over a blurred, zoomed copy of itself (vertical phone clips look intentional)
    graph = (f"[0:v]fps={FPS},split[a][b];"
             f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=30:3[bg];"
             f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]")
    cmd = ["ffmpeg", "-i", str(clip)]
    if not meta["has_audio"]:
        # a clip with no audio still needs a track, or the joined file loses sync. Room tone (~-70 dBFS pink noise)
        # instead of digital zeros: pure silence between clips sounds like an audio dropout.
        cmd += ["-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.0003:sample_rate=48000:seed=1"]
    # audio padded and then cut with -t: exactly as long as the video, so A/V never drifts across clips
    graph += f";[{0 if meta['has_audio'] else 1}:a:0]aresample=48000,apad[a]"
    cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{meta['duration']:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(target)]
    run(cmd)
    return target, _probe(target)["duration"]


def build_source(clips: list[Path], work: Path) -> tuple[Path, list[dict]]:
    """Return (joined video, [{"n", "name", "start", "end"}]) — times in seconds of the joined video."""
    target, index = work / "source_joined.mp4", work / "clips.json"
    fingerprint = [{"name": c.name, "size": c.stat().st_size, "mtime": round(c.stat().st_mtime, 1)} for c in clips]
    if target.exists() and index.exists():
        saved = read_json(index)
        if saved.get("fingerprint") == fingerprint:
            log(f"{len(clips)} clips already joined, reusing them.")
            return target, saved["clips"]

    folder = work / "clips"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("clip_*.mp4"):
        old.unlink()
    log(f"Normalizing {len(clips)} clips to {CANVAS[0]}x{CANVAS[1]} @ {FPS} fps.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        parts = list(pool.map(lambda kc: _normalize(kc[0], kc[1], folder), enumerate(clips)))

    listing = folder / "list.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p, _ in parts), encoding="utf-8")
    run(["ffmpeg", "-f", "concat", "-safe", "0", "-i", listing.name, "-c", "copy", str(target.resolve())], cwd=folder)

    rows, t = [], 0.0
    for n, (clip, (_, dur)) in enumerate(zip(clips, parts), 1):
        rows.append({"n": n, "name": clip.name, "start": round(t, 3), "end": round(t + dur, 3)})
        t += dur
    write_json(index, {"fingerprint": fingerprint, "clips": rows})
    for p, _ in parts:
        p.unlink(missing_ok=True)  # the joined file is all that is needed from here on
    log(f"Joined {len(clips)} clips into {t / 60:.1f} min.")
    return target, rows


def boundaries(clips: list[dict]) -> list[float]:
    """Where each clip after the first starts."""
    return [c["start"] for c in clips[1:]]
