"""Montage — a short, music-driven edit (TikTok / Reels / Shorts) from a folder of clips.

Different from the main pipeline: no speech, no transcript, no AI. The MUSIC drives the cuts.
1. measure: every clip is decoded small (grayscale) and scored every 0.25 s — sharpness, motion, light.
   Everything is measured locally; nothing from the creator's video goes to the AI.
2. beats: the track's tempo and beat grid (spectral flux + autocorrelation), and its most energetic window.
3. plan: shots land on beats, clips stay in recording order, each clip gives its best window(s);
   a clip that is dark/blurry all the way is dropped. Written to montage.json (editable) — then the gate.
4. render: 1080x1920, cover-crop (horizontal clips get a blurred fill), grade, flash on the cut,
   push-in on strong beats, 60 fps sources played at half speed on some shots. Music only, -14 LUFS.
"""

from __future__ import annotations

import json
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from editor.core import AUDIO_EXT, MUSIC, RECIPES, log, read_json, require, run, warn, write_json

W, H, FPS = 1080, 1920, 30
STEP = 0.25                      # measurement resolution, seconds
MW, MH = 90, 160                 # measurement frame size
MOODS = ("epic", "upbeat")       # where the music is picked from by default


# ---------------------------------------------------------------- 1. measure the clips

def _probe(path: Path) -> dict:
    data = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                           "-show_format", str(path)]).stdout)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").split("/")
    rot = 0
    for sd in v.get("side_data_list", []):
        rot = int(sd.get("rotation", 0) or 0)
    w, h = int(v["width"]), int(v["height"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duration": float(data["format"]["duration"]), "fps": float(num) / float(den or 1),
            "width": w, "height": h}


def measure(path: Path) -> dict:
    """Per-STEP scores: sharpness (Laplacian variance), motion (frame difference), brightness."""
    meta = _probe(path)
    proc = subprocess.run([require("ffmpeg"), "-v", "error", "-i", str(path), "-vf",
                           f"fps={1 / STEP},scale={MW}:{MH},format=gray", "-f", "rawvideo", "-"],
                          capture_output=True)
    frames = np.frombuffer(proc.stdout, np.uint8)
    n = len(frames) // (MW * MH)
    f = frames[: n * MW * MH].reshape(n, MH, MW).astype(np.float32)
    lap = (-4 * f[:, 1:-1, 1:-1] + f[:, :-2, 1:-1] + f[:, 2:, 1:-1] + f[:, 1:-1, :-2] + f[:, 1:-1, 2:])
    sharp = lap.reshape(n, -1).var(axis=1)
    motion = np.r_[0.0, np.abs(np.diff(f, axis=0)).mean(axis=(1, 2))] if n > 1 else np.zeros(n)
    bright = f.mean(axis=(1, 2))
    return {**meta, "sharp": sharp.tolist(), "motion": motion.tolist(), "bright": bright.tolist()}


def quality(m: dict) -> np.ndarray:
    """0..1 per STEP. Sharp, well lit, with some movement — but not a whip pan or a shaking phone."""
    sharp = np.log1p(np.array(m["sharp"]))
    motion = np.array(m["motion"])
    bright = np.array(m["bright"])
    s = np.clip((sharp - 2.5) / 3.0, 0, 1)                       # log-variance ~2.5 blurry .. ~5.5 crisp
    light = np.clip(1 - np.abs(bright - 115) / 115, 0, 1)
    mov = np.clip(motion / 8, 0, 1) - np.clip((motion - 30) / 30, 0, 1)  # alive, but punish chaos
    # in the dark, sensor noise looks like detail: a near-black frame is bad whatever its "sharpness"
    dark = np.clip((bright - 15) / 45, 0, 1)
    return np.clip((0.5 * s + 0.25 * light + 0.25 * mov) * dark, 0, 1)


# ---------------------------------------------------------------- 2. the music

def _decode(path: Path, sr: int = 22050) -> np.ndarray:
    proc = subprocess.run([require("ffmpeg"), "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                           "-f", "f32le", "-"], capture_output=True)
    return np.frombuffer(proc.stdout, np.float32)


def beats(path: Path, sr: int = 22050, hop: int = 512) -> dict:
    """Tempo, beat times and an energy curve (per beat)."""
    x = _decode(path, sr)
    win = np.hanning(2048).astype(np.float32)
    n = max(0, (len(x) - 2048) // hop)
    spec = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, 2048)[::hop][:n] * win, axis=1))
    flux = np.maximum(0, np.diff(np.log1p(spec), axis=0)).sum(axis=1)
    flux = (flux - flux.mean()) / (flux.std() + 1e-9)
    fr = sr / hop
    ac = np.correlate(flux, flux, "full")[len(flux) - 1:]
    lags = np.arange(len(ac)) / fr
    ok = (lags > 60 / 180) & (lags < 60 / 75)
    period = lags[ok][np.argmax(ac[ok])]
    step = period * fr
    # phase: the offset whose grid collects the most onset
    phases = np.arange(int(step))
    score = [flux[np.round(np.arange(p, len(flux) - 1, step)).astype(int)].sum() for p in phases]
    t0 = phases[int(np.argmax(score))] / fr
    times = np.arange(t0, len(x) / sr - 0.05, period)
    rms = np.array([np.sqrt(np.mean(x[int(t * sr): int((t + period) * sr)] ** 2) + 1e-12) for t in times])
    return {"bpm": round(60 / period, 1), "period": float(period), "beats": times.round(4).tolist(),
            "energy": rms.tolist(), "duration": len(x) / sr, "clarity": float(np.max(score) / (np.mean(score) + 1e-9))}


def pick_music(path: Path | None, seed: str, moods: list[str] | tuple = MOODS, bpm: float | None = None) -> Path:
    if path:
        return path
    pool = sorted(p for mood in moods for p in (MUSIC / mood).glob("*") if p.suffix.lower() in AUDIO_EXT)
    if not pool:
        raise SystemExit(f"No music in library/effects/music/{{{','.join(moods)}}}. Use --music file.mp3.")
    # a montage lives on its beat: clear beats win; with a recipe, the tempo closest to the references' too
    scored = []
    for p in pool:
        b = beats(p)
        if b["duration"] < 30:
            continue
        score = b["clarity"]
        if bpm:
            gap = min(abs(b["bpm"] - bpm), abs(b["bpm"] * 2 - bpm), abs(b["bpm"] / 2 - bpm))
            score *= 1 / (1 + gap / 15)
        else:
            score *= min(b["bpm"], 150) / 100
        scored.append((score, p.name, p))
    scored.sort(reverse=True)
    top = [p for _, _, p in scored[:3]] or pool
    return random.Random(seed).choice(top)


def load_recipe(style: str | None) -> dict | None:
    if not style:
        return None
    path = RECIPES / f"montage_{style}.json"
    if not path.exists():
        raise SystemExit(f"No recipe for '{style}' yet: put reference edits in references/edits/{style}/ "
                         f"and run `python agent.py learn {style}`.")
    return read_json(path)


# ---------------------------------------------------------------- 3. plan

def _best_window(q: np.ndarray, length_s: float, taken: list[tuple[float, float]], dur: float) -> tuple[float, float]:
    k = max(1, int(round(length_s / STEP)))
    if len(q) <= k:
        return 0.0, float(q.mean()) if len(q) else 0.0
    sums = np.convolve(q, np.ones(k) / k, "valid")
    order = np.argsort(-sums)
    for i in order:
        a = i * STEP
        b = a + length_s
        if b > dur - 0.1 or a < 0.15:
            continue
        if any(b > x - 0.5 and a < y + 0.5 for x, y in taken):  # overlaps (or touches) a shot already taken
            continue
        return round(a, 3), float(sums[i])
    return 0.0, float(sums[0])


def _beats_for(seconds: float, period: float) -> int:
    """Whole beats (1, 2, 4, 8) closest to a shot length — cuts always land on the grid."""
    options = [n for n in (1, 2, 4, 8) if n * period >= 0.35] or [8]
    return min(options, key=lambda n: abs(n * period - seconds))


def _slots(target: float, period: float, recipe: dict | None) -> list[int]:
    """Beats per shot, in order. With a recipe the shot length follows the references' curve per quarter."""
    if recipe:
        curve = [s or recipe.get("shot_median_s") or 1.6 for s in recipe.get("shot_by_quarter_s") or [None] * 4]
    else:
        n = 2 if 60 / period < 100 else 4
        if period * n < 1.2:
            n *= 2
        curve = [period * n] * 4
    slots, t = [], 0.0
    while t < target - 0.2:
        n = _beats_for(curve[min(3, int(t / target * 4))], period)
        slots.append(n)
        t += n * period
    return slots


def plan(clips: list[Path], measures: list[dict], music: Path, target_s: float | None,
         recipe: dict | None = None) -> dict:
    b = beats(music)
    period = b["period"]
    q = [quality(m) for m in measures]
    probe = max(1, int(1.5 / STEP))
    best = [float(np.convolve(x, np.ones(probe) / probe, "valid").max()) if len(x) > probe else float(x.mean())
            for x in q]
    floor = max(0.25, float(np.percentile(best, 20)) * 0.8)
    keep = [i for i, s in enumerate(best) if s >= floor] or list(range(len(clips)))

    # length: the references' (recipe), or ~3 s per kept clip, 20–60 s
    target = target_s or (recipe or {}).get("duration_s") or min(60.0, max(20.0, 3.0 * len(keep)))
    slots = _slots(target, period, recipe)
    if len(slots) < len(keep):  # shorter than one shot per clip: the best clips stay, still in order
        keep = sorted(sorted(keep, key=lambda i: -best[i])[: len(slots)])
    dropped = [clips[i].name for i in range(len(clips)) if i not in keep]

    # extra shots go to the longest/best clips
    durs = np.array([measures[i]["duration"] for i in keep])
    weight = np.sqrt(durs) * (0.5 + np.array([best[i] for i in keep]))
    alloc = np.ones(len(keep), int)
    for _ in range(len(slots) - len(keep)):
        room = durs > 2.0 * (alloc + 1)
        j = int(np.argmax(weight / (alloc + 1) * room)) if room.any() else int(np.argmax(weight / (alloc + 1)))
        alloc[j] += 1

    # music window: with a recipe the track's biggest rise lands where the references' drop does;
    # otherwise the most energetic stretch. Always starting on a beat.
    need = sum(slots)
    e = np.array(b["energy"])
    last = max(0, len(e) - need)
    rise = np.array([e[i:i + 4].mean() - e[max(0, i - 4):i].mean() if i >= 4 else 0 for i in range(len(e))])
    if recipe and recipe.get("drop_at") is not None and len(e) > 8:
        s0 = int(np.clip(int(np.argmax(rise[4:-4])) + 4 - round(recipe["drop_at"] * need), 0, last))
    else:
        s0 = max(range(last + 1), key=lambda i: e[i:i + need].mean() + 0.3 * rise[min(i + 4, len(e) - 1)])
    music_start = b["beats"][s0]
    loud = e[s0: s0 + need]
    strong_cut = np.percentile(loud, 70) if len(loud) else 0
    flashes_left = round(recipe["flashes_per_10s"] * target / 10) if recipe and recipe.get("flashes_per_10s") is not None else None

    # pick the windows clip by clip (recording order), then lay them on the slots in order
    picks_all, k = [], 0
    for j, i in enumerate(keep):
        m, taken, picks = measures[i], [], []
        for n in slots[k: k + alloc[j]]:
            out_s = n * period
            slow = m["fps"] >= 50 and best[i] > 0.4 and random.Random(f"{i}-{len(picks)}").random() < 0.35
            src = out_s * (0.5 if slow else 1.0)
            a, sc = _best_window(q[i], src, taken, m["duration"])
            taken.append((a, a + src))
            picks.append({"clip": i + 1, "in": a, "speed": 0.5 if slow else 1.0, "score": round(sc, 2)})
        picks_all += sorted(picks, key=lambda p: p["in"])  # recording order inside the clip too
        k += alloc[j]

    shots, beat_i = [], 0
    by_strength = sorted(range(len(slots)), key=lambda s: -(loud[sum(slots[:s])] if sum(slots[:s]) < len(loud) else 0))
    flash_at = set(by_strength[:flashes_left]) if flashes_left is not None else None
    for s, (p, n) in enumerate(zip(picks_all, slots)):
        out_s = n * period
        src = min(out_s * p["speed"], measures[p["clip"] - 1]["duration"] - p["in"])
        on_strong = bool(loud[beat_i] >= strong_cut) if beat_i < len(loud) else False
        flash = (s in flash_at) if flash_at is not None else (on_strong or s == 0)
        shots.append({**p, "src_s": round(src, 3), "beats": n, "out_s": round(out_s, 4),
                      "punch": on_strong, "flash": flash})
        beat_i += n
    return {"music": str(music), "bpm": b["bpm"], "style": (recipe or {}).get("topic"),
            "music_start": round(music_start, 3), "duration": round(need * period, 3),
            "clips": [c.name for c in clips], "dropped": dropped, "shots": shots,
            "_read_me": "Edit 'shots' (clip = number in 'clips', in = second in that clip, speed 0.5 = slow-mo,"
                        " punch = push-in, flash = white flash on the cut), 'music' or 'music_start', then --resume."}


# ---------------------------------------------------------------- 4. render

GRADE = "eq=contrast=1.10:saturation=1.22:brightness=0.005:gamma=0.97,unsharp=5:5:0.6,vignette=PI/5"


def _shot(k: int, s: dict, frames: int, clip: Path, meta: dict, folder: Path) -> Path:
    target = folder / f"shot_{k:03d}.mp4"
    vertical = meta["height"] >= meta["width"]
    speed = s.get("speed", 1.0)
    pre = f"setpts={1 / speed:.3f}*PTS," if speed != 1.0 else ""
    if vertical:
        base = f"[0:v]{pre}fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}"
    else:
        base = (f"[0:v]{pre}fps={FPS},split[a][b];"
                f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:4,eq=brightness=-0.08[bg];"
                f"[b]scale={W}:-2:flags=lanczos[fg];[bg][fg]overlay=0:(H-h)/2")
    v = base + "," + GRADE
    if s.get("punch"):
        z = 1.12
        v += (f",scale={W * 2}:{H * 2},zoompan=z='1+({z}-1)*on/{frames}':x='iw/2-(iw/zoom/2)'"
              f":y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS}")
    if s.get("flash"):
        v += ",fade=t=in:st=0:d=0.12:color=white"
    v += ",setsar=1,format=yuv420p[v]"
    run(["ffmpeg", "-ss", f"{s['in']:.3f}", "-t", f"{s['src_s'] + 0.3:.3f}", "-i", str(clip),
         "-filter_complex", v, "-map", "[v]", "-frames:v", str(frames), "-an",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-r", str(FPS), str(target)])
    return target


def render(p: dict, clips: list[Path], out: Path, name: str) -> Path:
    work = out / "work"
    folder = work / "shots"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("shot_*.mp4"):
        old.unlink()
    metas = {i: _probe(c) for i, c in enumerate(clips, 1)}
    # frame counts from the CUMULATIVE beat time: rounding each shot alone drifts off the beat by the end
    edges = np.round(np.cumsum([0.0] + [s["out_s"] for s in p["shots"]]) * FPS).astype(int)
    counts = [max(1, int(b - a)) for a, b in zip(edges, edges[1:])]
    log(f"Rendering {len(p['shots'])} shots.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        files = list(pool.map(lambda k: _shot(k, p["shots"][k], counts[k], clips[p["shots"][k]["clip"] - 1],
                                              metas[p["shots"][k]["clip"]], folder), range(len(p["shots"]))))
    listing = folder / "list.txt"
    listing.write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
    joined = work / "montage_video.mp4"
    run(["ffmpeg", "-f", "concat", "-safe", "0", "-i", listing.name, "-c", "copy", str(joined.resolve())], cwd=folder)
    dur = sum(counts) / FPS
    final = out / f"{name}_9x16.mp4"
    run(["ffmpeg", "-i", str(joined), "-ss", f"{p['music_start']:.3f}", "-i", p["music"],
         "-filter_complex", f"[1:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.05,"
                            f"afade=t=out:st={max(0, dur - 1.5):.3f}:d=1.5,loudnorm=I=-14:TP=-1.5:LRA=11,"
                            f"aresample=48000[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ac", "2",
         "-t", f"{dur:.3f}", "-movflags", "+faststart", str(final)])
    return final


# ---------------------------------------------------------------- entry

def run_montage(clips: list[Path], out: Path, name: str, music: Path | None, target_s: float | None,
                resume: bool, direct: bool, style: str | None = None, mood: str | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    plan_p = out / "montage.json"
    if resume:
        if not plan_p.exists():
            raise SystemExit("There is no montage.json yet. Run without --resume first.")
        p = read_json(plan_p)
        log("Using the montage.json in the folder (with your edits, if any).")
    else:
        cache = out / "work" / "measures.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        saved = read_json(cache) if cache.exists() else {}
        key = [[c.name, c.stat().st_size] for c in clips]
        if saved.get("key") == key:
            measures = saved["measures"]
        else:
            log(f"Measuring {len(clips)} clips (sharpness, motion, light — locally).")
            with ThreadPoolExecutor(max_workers=4) as pool:
                measures = list(pool.map(measure, clips))
            write_json(cache, {"key": key, "measures": measures})
        recipe = load_recipe(style)
        moods = [mood] if mood else (recipe or {}).get("moods") or MOODS
        track = pick_music(music, name, moods, (recipe or {}).get("bpm"))
        log(f"Music: {track.parent.name}/{track.name}" + (f" — style '{style}'" if style else ""))
        p = plan(clips, measures, track, target_s, recipe)
        write_json(plan_p, p)
        if p["dropped"]:
            warn("Dropped (dark/blurry all the way): " + ", ".join(p["dropped"]))
    log(f"{len(p['shots'])} shots, {p['duration']:.1f} s at {p['bpm']} bpm — plan: {plan_p}")
    if not (resume or direct):
        log("Plan ready. Edit montage.json if you want and run again with --resume.")
        return
    log(f"Done: {render(p, clips, out, name)}")
