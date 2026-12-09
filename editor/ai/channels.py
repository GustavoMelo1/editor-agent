"""Analyzer — studies the reference channels and writes the techniques list.

Usage:
    python agent.py analyze --format gameplay           # the 5 gameplay channels, 3 most-viewed videos each
    python agent.py analyze --format tech --channel @Fireship --videos 2
    python agent.py analyze --format vlog --frames      # also sends hook frames to the AI (on-screen text/zoom/B-roll)
    python agent.py analyze --format tech --summarize-only   # rebuild techniques.md from saved measurements

Rules (see README): videos download in low quality, stay on your PC only and are DELETED after
measuring (--keep to not delete). From references we take only structure and pacing.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

from editor.core import (DOWNLOADS, FORMATS, INTENSITY, MEASUREMENTS, RECIPES, REFERENCE_CHANNELS, TECHNIQUES, ask_json,
                           log, probe_video, read_json, read_text, run, warn, write_json)

HOOK_WINDOW = 60.0


# ---------- 1. find and download ----------

def most_viewed(handle: str, count: int) -> tuple[list[dict], str]:
    from yt_dlp import YoutubeDL

    url = f"https://www.youtube.com/{handle}/videos"
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True, "playlistend": 300}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    name = info.get("channel") or info.get("uploader") or handle
    entries = [e for e in info.get("entries") or [] if e and e.get("id")]
    if not entries:
        raise RuntimeError("channel has no videos (did the handle change?)")
    if all(e.get("view_count") is None for e in entries):
        warn(f"{handle}: the listing has no view counts; using the most recent videos.")
    entries.sort(key=lambda e: e.get("view_count") or 0, reverse=True)
    return [{"id": e["id"], "title": e.get("title", ""), "views": e.get("view_count"),
             "url": f"https://www.youtube.com/watch?v={e['id']}"} for e in entries[:count]], name


def download(video: dict, folder: Path) -> Path:
    from yt_dlp import YoutubeDL

    folder.mkdir(parents=True, exist_ok=True)
    existing = next(folder.glob(f"{video['id']}.*"), None)
    if existing:
        return existing
    opts = {"format": "18/b[height<=360]/worst", "outtmpl": str(folder / "%(id)s.%(ext)s"),
            "quiet": True, "no_warnings": True}
    with YoutubeDL(opts) as ydl:
        ydl.download([video["url"]])
    return next(folder.glob(f"{video['id']}.*"))


# ---------- 2. measure ----------

def measure_cuts(path: Path, duration: float) -> dict:
    from scenedetect import ContentDetector, detect

    scenes = detect(str(path), ContentDetector())
    cuts = [start.get_seconds() for start, _ in scenes][1:]
    takes = [end.get_seconds() - start.get_seconds() for start, end in scenes] or [duration]
    minutes = max(duration / 60, 1e-6)
    per_minute = [0] * (int(duration // 60) + 1)
    for c in cuts:
        per_minute[int(c // 60)] += 1
    in_hook = sum(1 for c in cuts if c < HOOK_WINDOW)
    ordered = sorted(takes)
    return {
        "cuts_total": len(cuts),
        "cuts_per_minute": round(len(cuts) / minutes, 1),
        "cuts_per_minute_in_hook": round(in_hook / (min(duration, HOOK_WINDOW) / 60), 1),
        "cuts_per_minute_over_time": per_minute,
        "take_mean_s": round(statistics.mean(takes), 2),
        "take_median_s": round(statistics.median(takes), 2),
        "take_p90_s": round(ordered[max(0, int(len(ordered) * 0.9) - 1)], 2),
        "_cuts": cuts,
    }


def transcribe_ends(path: Path, duration: float, work: Path, whisper_model: str) -> dict:
    from faster_whisper import WhisperModel

    whisper = WhisperModel(whisper_model, device="cpu", compute_type="int8")
    result = {}
    windows = {"start": (0.0, min(HOOK_WINDOW, duration)), "end": (max(0.0, duration - HOOK_WINDOW), duration)}
    for name, (a, b) in windows.items():
        wav = work / f"{path.stem}_{name}.wav"
        run(["ffmpeg", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        segments, _ = whisper.transcribe(str(wav), vad_filter=True, word_timestamps=True)
        lines, count, first = [], 0, None
        for s in segments:
            lines.append(f"({s.start + a:5.1f}s) {s.text.strip()}")
            count += len(s.words or [])
            if first is None and s.words:
                first = round(s.words[0].start + a, 2)
        result[name] = {"text": "\n".join(lines), "words_per_minute": round(count / ((b - a) / 60), 0),
                        "first_speech_s": first}
        wav.unlink(missing_ok=True)
    return result


def look_at_frames(path: Path, cuts: list[float], work: Path, title: str) -> str:
    """Optional (--frames): 1 frame per take in the hook → the AI describes on-screen text, zoom and B-roll."""
    points = [0.5] + [c + 0.3 for c in cuts if c < HOOK_WINDOW]
    points = points[:: max(1, len(points) // 12)][:12]
    frames = []
    for k, t in enumerate(points):
        f = work / f"{path.stem}_f{k:02d}.jpg"
        run(["ffmpeg", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "5", str(f)])
        frames.append(f)
    times = ", ".join(f"{t:.1f}s" for t in points)
    reply = ask_json(
        "You analyze the visual language of YouTube videos so an editor can learn structure (not content).",
        f"Frames from the first minute of \"{title}\", at {times}. For each frame: shot type "
        "(face, screen, gameplay, B-roll, animation, screenshot), whether there is on-screen text (what style), "
        'whether it looks like a zoom/punch-in. Reply JSON: {"frames": [{"t": 0.5, "shot": "...", '
        '"screen_text": "...", "zoom": false}], "visual_pattern": "2-3 sentences about the hook\'s pattern"}',
        effort="low", max_tokens=4000, images=frames,
    )
    for f in frames:
        f.unlink(missing_ok=True)
    return json.dumps(reply, ensure_ascii=False)


def analyze_video(channel: dict, video: dict, fmt: str, args) -> dict | None:
    target = MEASUREMENTS / fmt / f"{channel['handle'].lstrip('@')}__{video['id']}.json"
    if target.exists() and not args.redo:
        log(f"  {video['title'][:60]} — already measured.")
        return read_json(target)

    log(f"  downloading {video['title'][:60]} ({video['views'] or '?'} views)")
    folder = DOWNLOADS / channel["handle"].lstrip("@")
    path = download(video, folder)
    try:
        duration = probe_video(path)["duration"]
        log("    measuring cuts")
        cuts = measure_cuts(path, duration)
        log("    transcribing the hook and the ending")
        ends = transcribe_ends(path, duration, folder, args.whisper)
        visual = look_at_frames(path, cuts["_cuts"], folder, video["title"]) if args.frames else ""
    finally:
        if not args.keep:
            path.unlink(missing_ok=True)
    cuts.pop("_cuts")
    measurement = {"channel": channel["name"], "handle": channel["handle"], "format": fmt, "steal": channel["steal"],
                   **video, "duration_s": round(duration, 1), "pacing": cuts, "hook": ends["start"],
                   "ending": ends["end"], "visual": visual}
    write_json(target, measurement)
    return measurement


# ---------- 3. summarize ----------

SYSTEM_SUMMARY = """You are an experienced video editor building a list of techniques for a small anonymous
Brazilian channel that is edited by an automatic agent.
You receive real measurements (cuts per minute, take length, words per minute) and the transcript
of the first and last minute of the most-viewed videos of reference channels.

Rules:
- Structure and pacing only. Never other people's lines, scenes or video ideas. Quotes only short (max 12 words), as evidence.
- Every technique must be applicable by an agent that edits from the transcript: say HOW it applies it
  (which plan.json field: keeps, hook, punch, text, sfx, broll, character, chapter, music).
- Separate what needs a big team's production (hard to copy alone) from what a solo creator can do.
- Use the measured numbers as evidence; do not invent numbers.
- Write descriptions in Brazilian Portuguese (the creator reads them); keep technique names short.
Reply only with JSON."""

SUMMARY_SHAPE = """{
  "recipe": {"cuts_per_minute": {"min": 0, "target": 0, "max": 0}, "take_mean_s": 0,
             "cuts_per_minute_in_hook": 0, "words_per_minute": 0, "first_speech_s": 0,
             "hook_structure": "...", "ending_structure": "...", "observations": ["..."]},
  "techniques": [{"name": "short and memorable", "channel": "...", "what_it_is": "...",
                  "how_the_agent_applies_it": "...", "plan_field": "hook|punch|text|sfx|broll|character|chapter|music|keeps",
                  "solo_difficulty": "easy|medium|hard",
                  "example": {"video": "title", "at": "mm:ss", "evidence": "measurement or short quote"}}],
  "intensity_suggestion": {"max_pause": 0, "pause_kept": 0, "jump_zoom": 0, "punch_zoom": 0,
                           "punch_per_min": 0, "text_per_min": 0, "sfx_per_min": 0}
}"""


def summarize(fmt: str) -> None:
    data = [read_json(p) for p in sorted((MEASUREMENTS / fmt).glob("*.json"))]
    if not data:
        raise SystemExit(f"No measurements for {fmt}. Run without --summarize-only first.")
    log(f"Summarizing {len(data)} {fmt} videos with the AI.")
    user = (f"Format: {fmt}\nCurrent agent intensity:\n"
            f"{json.dumps(read_json(INTENSITY)['formats'][fmt], ensure_ascii=False)}\n\n"
            f"Measurements:\n{json.dumps(data, ensure_ascii=False, indent=1)}\n\nReply shape:\n{SUMMARY_SHAPE}")
    summary = ask_json(SYSTEM_SUMMARY, user, effort="high")
    write_json(RECIPES / f"{fmt}.json", {"format": fmt, "videos": len(data), **summary})
    write_techniques(fmt, summary, data)
    log(f"Recipe in references/recipes/{fmt}.json and style/techniques.md updated. Intensity suggestion (your call):")
    print(json.dumps(summary.get("intensity_suggestion", {}), ensure_ascii=False, indent=2))


def write_techniques(fmt: str, summary: dict, data: list[dict], path: Path | None = None) -> None:
    r = summary.get("recipe", {})
    cpm = r.get("cuts_per_minute", {})
    lines = [f"## {fmt.upper()}", "",
             f"_{len(data)} videos from {len({m['handle'] for m in data})} channels._", "",
             f"**Pacing:** {cpm.get('min', '?')}–{cpm.get('max', '?')} cuts/min (target {cpm.get('target', '?')}), "
             f"mean take {r.get('take_mean_s', '?')} s, hook at {r.get('cuts_per_minute_in_hook', '?')} cuts/min, "
             f"{r.get('words_per_minute', '?')} words/min, first speech at {r.get('first_speech_s', '?')} s.", "",
             f"**Hook:** {r.get('hook_structure', '')}", "",
             f"**Ending:** {r.get('ending_structure', '')}", ""]
    lines += [f"- {obs}" for obs in r.get("observations", [])]
    lines += ["", "| Technique | Channel | What it is | How the agent applies it | Field | Solo | Example |",
              "|---|---|---|---|---|---|---|"]
    for t in summary.get("techniques", []):
        ex = t.get("example", {})
        lines.append(f"| **{t['name']}** | {t.get('channel', '')} | {t.get('what_it_is', '')} "
                     f"| {t.get('how_the_agent_applies_it', '')} | {t.get('plan_field', '')} | {t.get('solo_difficulty', '')} "
                     f"| {ex.get('video', '')} {ex.get('at', '')} — {ex.get('evidence', '')} |")
    section = "\n".join(lines)

    path = path or TECHNIQUES
    text = read_text(path, "# Techniques\n")
    start, end = f"<!-- format:{fmt} -->", f"<!-- /format:{fmt} -->"
    block = f"{start}\n{section}\n{end}"
    if start in text:
        text = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: block, text, flags=re.S)
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    path.write_text(text, encoding="utf-8")


# ---------- main ----------

def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="agent.py analyze", description="Study the reference channels and write techniques.md.")
    p.add_argument("--format", required=True, choices=FORMATS)
    p.add_argument("--channel", help="one channel only (handle, e.g. @Fireship)")
    p.add_argument("--videos", type=int, default=3, help="how many most-viewed videos per channel")
    p.add_argument("--whisper", default="base")
    p.add_argument("--frames", action="store_true", help="send hook frames to the AI (costs more)")
    p.add_argument("--keep", action="store_true", help="do not delete the downloaded videos")
    p.add_argument("--redo", action="store_true", help="measure again even if a measurement exists")
    p.add_argument("--summarize-only", action="store_true", help="only rebuild techniques.md from saved measurements")
    p.add_argument("--no-ai", action="store_true", help="measure only, do not summarize")
    args = p.parse_args(argv)

    if not args.summarize_only:
        channels = [c for c in read_json(REFERENCE_CHANNELS)["channels"] if c["format"] == args.format]
        if args.channel:
            channels = [c for c in channels if c["handle"].lower() == args.channel.lower()]
        problems = []
        for channel in channels:
            log(f"{channel['name']} ({channel['handle']})")
            try:
                videos, real_name = most_viewed(channel["handle"], args.videos)
            except Exception as err:  # yt-dlp raises many types
                problems.append(f"{channel['handle']}: {err}")
                warn(f"Could not list {channel['handle']} — check the handle in references.json.")
                continue
            if real_name.lower().replace(" ", "") != channel["name"].lower().replace(" ", ""):
                warn(f"{channel['handle']} is called '{real_name}' on YouTube (expected '{channel['name']}'). Check it.")
            for v in videos:
                try:
                    analyze_video(channel, v, args.format, args)
                except Exception as err:
                    problems.append(f"{channel['handle']} / {v['id']}: {err}")
                    warn(f"Failed on {v['title'][:50]}: {err}")
        if problems:
            warn("Problems in this run:\n  " + "\n  ".join(problems))

    if not args.no_ai:
        summarize(args.format)


if __name__ == "__main__":
    main()
