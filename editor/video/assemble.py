"""Stage 6 — Assemble: cut, zoom, join, add sfx and music that ducks under the voice.

Writes `base.mp4` (no captions). Captions go in at output (publish.py), because 16:9 and 9:16
need captions in different positions.

Each segment is cut into its own file and then joined with ffmpeg's concat demuxer. Slower than
one giant filter graph, but it does not run out of memory on a 20-minute video. Each segment is
forced to an exact frame count, with audio padded/trimmed to match, so A/V never drifts.
"""

from __future__ import annotations

import json
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from editor.core import LIBRARY, AUDIO_EXT, CATALOG, MUSIC, SFX, log, run, warn
from editor.ai.plan import Music, Segment

FINAL_TARGET_LUFS = -14


def _even(x: float) -> int:
    return int(round(x / 2)) * 2


def _punch_ramp(w: int, h: int, fps: float, zoom: float, ramp_s: float) -> str:
    """Smooth push-in: from 100% to `zoom` in ramp_s, then hold. Upscaled 2x first so zoompan's integer
    rounding does not make the picture shimmer."""
    frames = max(1, round(ramp_s * fps))
    return (f"scale={w * 2}:{h * 2},zoompan=z='min(1+({zoom}-1)*on/{frames},{zoom})'"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}")


def _cut_segment(k: int, s: Segment, source: Path, voice: Path, info: dict, folder: Path,
                 ramp_s: float = 0.3) -> Path:
    target = folder / f"seg_{k:04d}.mov"
    w, h, fps = info["width"], info["height"], info["fps"]
    frames = max(1, round(s.duration * fps))
    exact = frames / fps
    vf = f"fps={fps}"
    if s.effect == "punch" and s.zoom > 1.001 and ramp_s > 0:
        vf += "," + _punch_ramp(w, h, fps, s.zoom, ramp_s)
    elif s.zoom > 1.001:
        vf += f",scale={_even(w * s.zoom)}:{_even(h * s.zoom)},crop={w}:{h}"
    vf += ",setsar=1,format=yuv420p"
    af = (f"apad,atrim=0:{exact:.6f},asetpts=PTS-STARTPTS,"
          f"afade=t=in:d=0.01,afade=t=out:st={max(0.0, exact - 0.012):.4f}:d=0.012")
    run([
        "ffmpeg", "-ss", f"{s.source_start:.4f}", "-t", f"{exact + 0.5:.4f}", "-i", str(source),
        "-ss", f"{s.source_start:.4f}", "-t", f"{exact + 0.5:.4f}", "-i", str(voice),
        "-map", "0:v:0", "-map", "1:a:0", "-vf", vf, "-af", af, "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "pcm_s16le", "-ar", "48000",
        "-f", "mov", str(target),
    ])
    return target


def cut_and_join(source: Path, voice: Path, segs: list[Segment], info: dict, work: Path,
                 ambient: Path | None = None, ramp_s: float = 0.3) -> Path:
    """Action segments (no speech) take their sound from `ambient` (not denoised), the rest from `voice`."""
    folder = work / "segments"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("seg_*.mov"):
        old.unlink()  # the plan may have changed; never reuse an old cut
    log(f"Cutting {len(segs)} segments.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        files = list(pool.map(lambda ks: _cut_segment(ks[0], ks[1], source,
                                                      ambient if (ambient and ks[1].kind == "action") else voice,
                                                      info, folder, ramp_s), enumerate(segs)))
    listing = folder / "list.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in files), encoding="utf-8")
    joined = work / "joined.mov"
    run(["ffmpeg", "-f", "concat", "-safe", "0", "-i", listing.name, "-c", "copy", str(joined.resolve())], cwd=folder)
    return joined


_SYNC: dict[str, float] | None = None


def sync_offset(path: Path) -> float:
    """Seconds from the start of a library sound to its hit (catalog `sync_s`), 0 when unknown."""
    global _SYNC
    if _SYNC is None:
        _SYNC = {}
        if CATALOG.exists():
            for item in json.loads(CATALOG.read_text(encoding="utf-8")):
                if item.get("sync_s") is not None:
                    _SYNC[item["file"]] = float(item["sync_s"])
    try:
        key = path.resolve().relative_to(LIBRARY.resolve()).as_posix()
    except ValueError:
        return 0.0
    return _SYNC.get(key, 0.0)


def _pick(folder: Path, seed: str) -> Path | None:
    files = sorted(p for p in folder.glob("*") if p.suffix.lower() in AUDIO_EXT) if folder.exists() else []
    return random.Random(seed).choice(files) if files else None


def mix(joined: Path, out_moments: list[dict], music: Music | None, pacing: dict,
        duration: float, work: Path, name: str) -> Path:
    """Voice + sfx + music (ducked) → base.mp4 at -14 LUFS."""
    inputs = ["-i", str(joined)]
    filters = ["[0:a]asplit=2[voice][voice_sc]"]
    layers = ["[voice]"]
    idx = 1

    sfx_db = pacing.get("sfx_volume_db", -12)
    for k, m in enumerate(x for x in out_moments if x["kind"] == "sfx"):
        path = _pick(SFX / m["detail"], f"{name}-{k}")
        if not path:
            warn(f"No sound in library/effects/sfx/{m['detail']}; skipping that sfx.")
            continue
        inputs += ["-i", str(path)]
        # the moment's time is where the HIT lands, so the file starts sync_s earlier
        delay = int(max(0.0, m["start"] - sync_offset(path)) * 1000)
        filters.append(f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=mono,adelay={delay}|{delay},volume={sfx_db}dB[s{idx}]")
        layers.append(f"[s{idx}]")
        idx += 1

    ducked = False
    if music:
        path = _pick(MUSIC / music.mood, name)
        if path:
            vol = music.volume_db if music.volume_db is not None else pacing.get("music_volume_db", -28)
            inputs += ["-stream_loop", "-1", "-i", str(path)]
            filters.append(
                f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=mono,atrim=0:{duration:.3f},volume={vol}dB,"
                f"afade=t=in:d=1.5,afade=t=out:st={max(0, duration - 2):.3f}:d=2[mus]"
            )
            # ducking: the music drops by itself whenever there is voice
            filters.append("[mus][voice_sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350[musd]")
            layers.append("[musd]")
            ducked = True
            idx += 1
        else:
            warn(f"No music in library/effects/music/{music.mood}; continuing without music.")

    if not ducked:
        filters.append("[voice_sc]anullsink")
    filters.append(
        f"{''.join(layers)}amix=inputs={len(layers)}:duration=first:normalize=0,"
        f"loudnorm=I={FINAL_TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000[a]"
    )
    graph = ";".join(filters)
    (work / "mix.txt").write_text(graph.replace(";", ";\n"), encoding="utf-8")  # kept only for debugging

    base = work / "base.mp4"
    log(f"Mixing audio ({len(layers) - 1} layers on top of the voice).")
    # Inline graph: -filter_complex_script was removed in ffmpeg 9 (and the replacement syntax needs ffmpeg 7+).
    # Stereo out (-ac 2): ffmpeg 9's AAC encoder can loop forever on MONO at 192k with some signals
    # (reproduced on a compilation: 6/6 hangs mono, 0 hangs stereo). Stereo is YouTube's norm anyway.
    run(["ffmpeg", *inputs, "-filter_complex", graph, "-map", "0:v", "-map", "[a]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{duration:.3f}", str(base)])
    return base
