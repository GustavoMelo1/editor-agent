"""Stage 7 — Output: long 16:9, vertical 9:16, thumbnail and a .otio timeline for DaVinci.

(Stage 8, upload through the YouTube Data API, comes later — Phase 5.)
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from editor.core import FONTS, log, run, warn
from editor.ai.plan import Plan

VERTICAL = (1080, 1920)


def _subtitles(name: str, out: Path) -> str:
    """subtitles filter that also loads the fonts in library/fonts/ (no need to install them in Windows).
    The path is relative to `out` because ffmpeg's filter syntax chokes on the drive colon."""
    try:
        fonts = os.path.relpath(FONTS, out).replace("\\", "/")
    except ValueError:  # output on another drive
        return f"subtitles={name}"
    return f"subtitles={name}:fontsdir={fonts}" if FONTS.exists() else f"subtitles={name}"


def _local_copy(ass: Path, out: Path) -> Path:
    local = out / ass.name
    if ass.resolve() != local.resolve():
        shutil.copy(ass, local)
    return local


def render_long(base: Path, ass: Path, out: Path) -> Path:
    target = out / "long_16x9.mp4"
    local = _local_copy(ass, out)
    log("Burning captions into the 16:9.")
    run(["ffmpeg", "-i", str(base.resolve()), "-vf", _subtitles(local.name, out),
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "copy", target.name], cwd=out)
    local.unlink(missing_ok=True)
    return target


def render_vertical(base: Path, ass: Path, out: Path, mode: str = "blur_fill") -> Path:
    """`blur_fill` keeps the whole screen (good for tech); `center_crop` fills the frame (gameplay/vlog)."""
    target = out / "vertical_9x16.mp4"
    local = _local_copy(ass, out)
    w, h = VERTICAL
    if mode == "center_crop":
        graph = f"[0:v]scale=-2:{h},crop={w}:{h},setsar=1,{_subtitles(local.name, out)}[v]"
    else:
        graph = (
            f"[0:v]split[b][f];"
            f"[b]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=25:2[bg];"
            f"[f]scale={w}:-2[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,{_subtitles(local.name, out)}[v]"
        )
    log(f"Rendering the 9:16 ({mode}).")
    run(["ffmpeg", "-i", str(base.resolve()), "-filter_complex", graph, "-map", "[v]", "-map", "0:a",
         "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-c:a", "copy", target.name], cwd=out)
    local.unlink(missing_ok=True)
    return target


def thumbnail(base: Path, plan: Plan, out: Path, style: dict) -> Path | None:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        warn("Pillow not installed; no thumbnail.")
        return None
    at = 0.5 if plan.decisions.hook else plan.final_duration * 0.3
    frame = out / "thumb_frame.png"
    run(["ffmpeg", "-ss", f"{at:.2f}", "-i", str(base.resolve()), "-frames:v", "1",
         "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720", str(frame)])
    img = Image.open(frame).convert("RGB")
    pack = plan.decisions.packaging
    title = (pack.thumbnail_text or (pack.titles[0] if pack.titles else "")).upper()
    if title:
        draw = ImageDraw.Draw(img)
        font = _font(ImageFont, style.get("thumbnail_font", "arialbd.ttf"), 92, style.get("thumbnail_weight", ""))
        lines = _wrap(title, 18)[:3]
        y = 720 - 60 - len(lines) * 105
        for line in lines:
            draw.text((60, y), line, font=font, fill=style.get("highlight_color", "#FFD400"),
                      stroke_width=8, stroke_fill="#000000")
            y += 105
    target = out / "thumbnail.jpg"
    img.save(target, quality=92)
    frame.unlink(missing_ok=True)
    return target


def _font(ImageFont, name: str, size: int, variation: str = ""):
    """`name` is a file in library/fonts/ or in Windows; `variation` picks a weight of a variable font."""
    library = sorted(p for p in FONTS.rglob("*") if p.name == name) if FONTS.exists() else []  # not a glob: names have [wght]
    for candidate in (*library, name, f"C:/Windows/Fonts/{name}", "C:/Windows/Fonts/arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
        if variation:
            try:
                font.set_variation_by_name(variation)
            except (OSError, ValueError):
                pass
        return font
    return ImageFont.load_default()


def _wrap(text: str, width: int) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        if len(current) + len(word) + 1 > width and current:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return lines + ([current] if current else [])


def otio_timeline(plan: Plan, source: Path, fps: float, out_moments: list[dict], out: Path) -> Path | None:
    """Timeline that opens in DaVinci (File > Import > Timeline). Zoom and B-roll become markers."""
    try:
        import opentimelineio as otio
    except ImportError:
        warn("OpenTimelineIO not installed; no DaVinci timeline.")
        return None

    def rt(seconds: float):
        return otio.opentime.RationalTime(round(seconds * fps), fps)

    timeline = otio.schema.Timeline(name=plan.video)
    track = otio.schema.Track(name="Speech", kind=otio.schema.TrackKind.Video)
    timeline.tracks.append(track)
    media = otio.schema.ExternalReference(target_url=source.resolve().as_uri())
    for k, s in enumerate(plan.segments):
        track.append(otio.schema.Clip(
            name=f"{s.kind}_{k:03d}", media_reference=media,
            source_range=otio.opentime.TimeRange(rt(s.source_start), rt(s.duration)),
            metadata={"editor_agent": {"zoom": s.zoom, "kind": s.kind}},
        ))
    colors = {"broll": otio.schema.MarkerColor.RED, "character": otio.schema.MarkerColor.PURPLE,
              "note": otio.schema.MarkerColor.PINK, "punch": otio.schema.MarkerColor.YELLOW,
              "text": otio.schema.MarkerColor.CYAN, "sfx": otio.schema.MarkerColor.GREEN,
              "chapter": otio.schema.MarkerColor.BLUE}
    for m in out_moments:
        timeline.tracks.markers.append(otio.schema.Marker(
            name=f"{m['kind']}: {m['detail'] or m['text']}"[:60],
            marked_range=otio.opentime.TimeRange(rt(m["start"]), rt(m["end"] - m["start"])),
            color=colors.get(m["kind"], otio.schema.MarkerColor.WHITE),
        ))
    target = out / "timeline.otio"
    otio.adapters.write_to_file(timeline, str(target))
    return target


def chapters(out_moments: list[dict], out: Path) -> Path | None:
    """YouTube chapters for the description (needs at least 2 chapter moments)."""
    caps = [m for m in out_moments if m["kind"] == "chapter" and m["text"]]
    if len(caps) < 2:
        return None
    lines = [] if caps[0]["start"] < 1 else ["00:00 Introdução"]
    for m in caps:
        mm, ss = divmod(int(m["start"]), 60)
        lines.append(f"{mm:02d}:{ss:02d} {m['text']}")
    target = out / "chapters.txt"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
