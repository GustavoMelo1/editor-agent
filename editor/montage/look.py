"""What a reference video looks like, measured in code (no AI): the numbers and pictures the watcher bot reads.

Per take (between two cuts): camera/zoom movement, on-screen text (where, how big, how many words — never WHICH
words), light, and how the take starts (cut, fade, flash). Plus the strips: pictures with 4 frames of each stretch
side by side, because one loose frame does not show a zoom or a text coming in.

Ignored on purpose: black bars, watermarks (text that stays through the whole video) and the platform's end card.
Dissolves are not detected (they count as a cut). Only the first MAX_S seconds are looked at.
"""

from __future__ import annotations

import re
import statistics
import subprocess
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from editor.core import log, require, warn

FPS, LONG_SIDE, MAX_S = 10, 320, 180.0
MAX_OCR = 120                      # frames read by the OCR per video
ROW_S = 5.0                        # a long take becomes several rows of at most this
ROWS_PER_SHEET, MAX_SHEETS = 6, 10
PLATFORM = re.compile(r"tiktok|instagram|youtube|kwai|capcut|^@")


# ---------------------------------------------------------------- reading the video

def grab(path: Path, t: float):
    """One frame (BGR) or None."""
    png = subprocess.run([require("ffmpeg"), "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path),
                          "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True).stdout
    return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR) if png else None


def small_frames(path: Path, seconds: float) -> np.ndarray:
    """(n, h, w, 3) at FPS frames per second, long side LONG_SIDE."""
    first = grab(path, 0)
    if first is None:
        raise RuntimeError(f"could not read frames of {path.name}")
    h, w = first.shape[:2]
    k = LONG_SIDE / max(h, w)
    h, w = int(h * k) // 2 * 2, int(w * k) // 2 * 2
    raw = subprocess.run([require("ffmpeg"), "-v", "error", "-t", f"{seconds:.2f}", "-i", str(path), "-vf",
                          f"fps={FPS},scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                         capture_output=True).stdout
    n = len(raw) // (h * w * 3)
    if not n:
        raise RuntimeError(f"could not read frames of {path.name}")
    return np.frombuffer(raw, np.uint8)[: n * h * w * 3].reshape(n, h, w, 3)


def black_bars(frames: np.ndarray) -> tuple[float, float, float, float]:
    """(top, bottom, left, right) of the picture without symmetric black bars, as fractions."""
    top = frames[:: max(1, len(frames) // 60)].max(axis=(0, 3))

    def edges(line):
        lit = np.flatnonzero(line > 18)
        if not len(lit):
            return 0.0, 1.0
        n = len(line)
        a, b = lit[0] / n, 1 - (lit[-1] + 1) / n
        return (float(a), float(1 - b)) if min(a, b) >= 0.05 and abs(a - b) <= 0.03 else (0.0, 1.0)
    return (*edges(top.max(axis=1)), *edges(top.max(axis=0)))


def crop(img, box):
    h, w = img.shape[-3:-1]
    a, b, c, d = int(box[0] * h), int(box[1] * h), int(box[2] * w), int(box[3] * w)
    return img[..., a:b, c:d, :]


# ---------------------------------------------------------------- movement

def pair_motion(a, b):
    """Between two gray frames: (log of the scale, dx, dy as fractions of the size, share of points that agree)."""
    pts = cv2.goodFeaturesToTrack(a, 200, 0.01, 6)
    if pts is None or len(pts) < 12:
        return None
    moved, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(21, 21), maxLevel=3)
    if moved is None:
        return None
    good = ok.ravel() == 1
    if good.sum() < 12:
        return None
    m, inliers = cv2.estimateAffinePartial2D(pts[good], moved[good], method=cv2.RANSAC, ransacReprojThreshold=1.5)
    if m is None:
        return None
    h, w = a.shape
    cx, cy = m @ np.array([w / 2, h / 2, 1.0]) - (w / 2, h / 2)
    agree = float(inliers.sum()) / len(pts)   # lost points count against it
    return float(np.log(max(1e-6, np.hypot(m[0, 0], m[1, 0])))), cx / w, cy / h, agree


def movement(gray: np.ndarray) -> str:
    """zoom_in | zoom_out | punch | pan | static | unsure, for the frames of ONE take.

    Trusts the picture only when most points move together: a shaking phone, gameplay and people
    moving around come out as `unsure`, never as an editing zoom."""
    if len(gray) < 4:
        return "unsure"
    diffs = [float(cv2.absdiff(a, b).mean()) for a, b in zip(gray, gray[1:])]
    if np.percentile(diffs, 95) < 0.8 and max(diffs) < 2:
        return "static"
    pairs = [pair_motion(a, b) for a, b in zip(gray, gray[1:])]
    good = [p for p in pairs if p and p[3] >= 0.6]
    if len(good) < 0.6 * len(pairs):
        return "unsure"
    s, dx, dy = (np.array([p[i] for p in good]) for i in range(3))

    def steady(v):
        return abs(v.sum()) / (np.abs(v).sum() + 1e-9)
    total = float(s.sum())
    if len(s) >= 8:  # punch: the whole change in at most 0.4 s, still before and after
        windows = np.array([s[i:i + 4].sum() for i in range(len(s) - 3)])
        best = float(windows[np.argmax(np.abs(windows))])
        if abs(best) >= np.log(1.07) and np.abs(s).sum() - abs(best) < 0.35 * abs(best):
            return "punch"
    if abs(total) >= np.log(1.05) and steady(s) >= 0.7:
        return "zoom_in" if total > 0 else "zoom_out"
    for v in (dx, dy):
        if abs(v.sum()) >= 0.12 and steady(v) >= 0.7:
            return "pan"
    return "static" if np.abs(s).sum() + np.abs(dx).sum() + np.abs(dy).sum() < 0.25 else "unsure"


def is_jump_zoom(before, after) -> bool:
    """The same picture, suddenly bigger or smaller across a cut."""
    p = pair_motion(before, after)
    return bool(p and p[3] >= 0.5 and np.log(1.04) <= abs(p[0]) <= np.log(1.8))


def transition(luma: np.ndarray, cut: float) -> str:
    """cut | fade | flash, from the brightness around the cut."""
    i = int(round(cut * FPS))
    near = luma[max(0, i - 3):i + 4]
    before, after = luma[max(0, i - 12):max(0, i - 6)], luma[i + 6:i + 12]
    if not len(near) or not len(before) or not len(after):
        return "cut"
    # against BOTH sides: going from a bright picture to a dark one is still just a cut
    if near.max() > max(before.max(), after.max()) + 45:
        return "flash"
    sides = min(np.median(before), np.median(after))
    if sides > 25 and near.min() < 0.25 * sides:
        return "fade"
    return "cut"


# ---------------------------------------------------------------- text

_OCR = None


def read_text_boxes(img) -> list[dict]:
    """[{"text", "y", "x" (center, 0–1), "h" (height, 0–1)}] — in memory only, the text is never saved."""
    global _OCR
    if _OCR is None:
        from rapidocr import RapidOCR
        _OCR = RapidOCR(params={"Global.log_level": "error"})
    h, w = img.shape[:2]
    k = min(1.0, 960 / max(h, w))
    out = _OCR(cv2.resize(img, (int(w * k), int(h * k))) if k < 1 else img)
    if out.boxes is None:
        return []
    h, w = h * k, w * k
    return [{"text": t, "x": float(b[:, 0].mean()) / w, "y": float(b[:, 1].mean()) / h,
             "h": float(b[:, 1].max() - b[:, 1].min()) / h}
            for b, t, s in zip(np.asarray(out.boxes), out.txts, out.scores) if s >= 0.6 and len(t.strip()) >= 2]


def _key(text: str) -> str:
    return re.sub(r"[^\w@]+", "", text.lower())


def watermarks(per_frame: list[list[dict]]) -> set[str]:
    """Text that is there in most of the video, wherever it sits (TikTok's jumps between corners)."""
    seen = Counter(k for boxes in per_frame for k in {_key(b["text"]) for b in boxes})
    need = max(3, 0.5 * len(per_frame))
    return {k for k, n in seen.items() if n >= need}


def text_of(boxes: list[dict], marks: set[str]) -> dict:
    """Numbers about the text in one frame."""
    real = [b for b in boxes if _key(b["text"]) not in marks and not PLATFORM.search(_key(b["text"]))]
    if not real:
        return {"present": False}
    y = float(np.average([b["y"] for b in real], weights=[b["h"] for b in real]))
    return {"present": True, "zone": "top" if y < 0.33 else "bottom" if y > 0.67 else "middle",
            "size": round(max(b["h"] for b in real), 3), "words": sum(len(b["text"].split()) for b in real)}


# ---------------------------------------------------------------- the whole video

def look_at(path: Path, duration: float, cuts: list[float]) -> dict:
    """Every measurement, take by take."""
    seconds = min(duration, MAX_S)
    if duration > MAX_S:
        warn(f"{path.name}: {duration:.0f} s long; looking only at the first {MAX_S:.0f} s.")
    frames = small_frames(path, seconds)
    box = black_bars(frames)
    frames = np.ascontiguousarray(crop(frames, box))
    gray = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames])
    luma = gray.reshape(len(gray), -1).mean(axis=1)
    edges = [0.0, *[c for c in cuts if 0.05 < c < seconds - 0.05], seconds]

    # the text first: it needs the whole video to tell a watermark apart
    times = [(k, t) for k, (a, b) in enumerate(zip(edges, edges[1:]))
             for t in ([(a + b) / 2] if b - a <= 4 else list(np.arange(a + 1, b, 2)))]
    if len(times) > MAX_OCR:
        times = [times[i] for i in np.linspace(0, len(times) - 1, MAX_OCR).astype(int)]
    read = []
    for k, t in times:
        img = grab(path, t)
        read.append((k, read_text_boxes(np.ascontiguousarray(crop(img, box))) if img is not None else []))
    marks = watermarks([b for _, b in read])

    takes = []
    for k, (a, b) in enumerate(zip(edges, edges[1:])):
        i, j = int(np.ceil(a * FPS)) + (1 if k else 0), max(int(b * FPS), int(a * FPS) + 1)
        i, j = min(i, len(gray) - 1), min(j, len(gray))
        part = gray[i:j] if j > i else gray[i:i + 1]
        hsv = cv2.cvtColor(frames[min(len(frames) - 1, (i + j) // 2)], cv2.COLOR_BGR2HSV)
        mine = [x for kk, x in read if kk == k]
        # the frame with the most text speaks for the take (joining frames would count the same words twice)
        best = max(mine, key=lambda x: text_of(x, marks).get("words", 0), default=[])
        take = {"start": round(a, 2), "end": round(b, 2), "movement": movement(part),
                "jump_zoom": bool(k and i >= 3 and is_jump_zoom(gray[i - 3], part[0])),
                "transition": transition(luma, a) if k else "start",
                "text": text_of(best, marks), "text_sampled": bool(mine),
                "brightness": round(float(hsv[..., 2].mean()) / 255, 2),
                "saturation": round(float(hsv[..., 1].mean()) / 255, 2)}
        if k and k == len(edges) - 2 and b - a <= 8 and any(
                PLATFORM.search(_key(x["text"])) and 0.25 < x["x"] < 0.75 and 0.2 < x["y"] < 0.8
                for boxes in mine for x in boxes):
            take["end_card"] = True
        takes.append(take)
    return {"looked_at_s": round(seconds, 2), "crop": [round(x, 3) for x in box], "fixed_texts": len(marks),
            "takes": takes}


def summary(look: dict) -> dict:
    """The numbers of the whole video."""
    takes = [t for t in look["takes"] if not t.get("end_card")]
    minutes = max(sum(t["end"] - t["start"] for t in takes), 1) / 60
    moves = Counter(t["movement"] for t in takes)
    read = [t for t in takes if t["text_sampled"]]
    with_text = [t["text"] for t in read if t["text"]["present"]]
    jumps = sum(t["jump_zoom"] for t in takes)
    return {
        "takes": len(takes),
        "zooms_per_min": round((moves["zoom_in"] + moves["zoom_out"] + moves["punch"] + jumps) / minutes, 1),
        "movement": dict(moves),
        "jump_zooms": jumps,
        "transitions": dict(Counter(t["transition"] for t in takes if t["transition"] != "start")),
        "takes_with_text": round(len(with_text) / len(read), 2) if read else None,
        "text_zones": dict(Counter(t["zone"] for t in with_text)),
        "text_size_median": round(statistics.median(t["size"] for t in with_text), 3) if with_text else None,
        "brightness": round(statistics.mean(t["brightness"] for t in takes), 2) if takes else None,
        "saturation": round(statistics.mean(t["saturation"] for t in takes), 2) if takes else None,
    }


# ---------------------------------------------------------------- what the AI gets

def rows_of(look: dict, limit: int = ROWS_PER_SHEET * MAX_SHEETS) -> list[dict]:
    """Stretches of at most ROW_S seconds. Too many: all of the first 5 s, the rest spread over the video."""
    rows = []
    for k, t in enumerate(look["takes"]):
        if t.get("end_card"):
            continue
        n = max(1, int(np.ceil((t["end"] - t["start"]) / ROW_S - 1e-6)))
        step = (t["end"] - t["start"]) / n
        rows += [{"start": round(t["start"] + i * step, 2), "end": round(t["start"] + (i + 1) * step, 2), "take": k}
                 for i in range(n)]
    if len(rows) > limit:
        first = [r for r in rows if r["start"] < 5][:limit // 2]
        rest = rows[len(first):]
        rows = first + [rest[i] for i in np.linspace(0, len(rest) - 1, limit - len(first)).astype(int)]
    return [{"n": n, **r} for n, r in enumerate(rows)]


def strips(path: Path, rows: list[dict], box, folder: Path) -> list[Path]:
    """Sheets of up to 6 rows; each row = 4 frames of one stretch (in, +0.3 s, middle, out), time written on top."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.load_default(size=15)
    sheets = []
    for s in range(0, len(rows), ROWS_PER_SHEET):
        lines = []
        for r in rows[s:s + ROWS_PER_SHEET]:
            a, b = r["start"], r["end"]
            at = [a + 0.05, min(a + 0.35, (a + b) / 2), (a + b) / 2, max(a, b - 0.15)]
            lines.append((r["n"], [(t, grab(path, t)) for t in at]))
        shape = next((crop(f, box).shape for _, cells in lines for _, f in cells if f is not None), None)
        if shape is None:
            continue
        k = 320 / max(shape[:2])
        w, h = max(1, int(shape[1] * k)), max(1, int(shape[0] * k))
        sheet = Image.new("RGB", (4 * (w + 4), len(lines) * (h + 24)), "#202020")
        draw = ImageDraw.Draw(sheet)
        for y, (n, cells) in enumerate(lines):
            for x, (t, f) in enumerate(cells):
                left, top = x * (w + 4), y * (h + 24)
                draw.text((left + 3, top + 3), f"row {n}  {t:.1f}s", fill="white", font=font)
                if f is not None:
                    small = cv2.resize(np.ascontiguousarray(crop(f, box)), (w, h), interpolation=cv2.INTER_AREA)
                    sheet.paste(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)), (left, top + 22))
        target = folder / f"sheet_{len(sheets) + 1:02d}.jpg"
        sheet.save(target, quality=85)
        sheets.append(target)
    return sheets


def stills(path: Path, rows: list[dict], box, folder: Path) -> list[Path]:
    """One clean, bigger picture per row (its middle): what we look at when drawing our own."""
    out = []
    for r in rows:
        t = (r["start"] + r["end"]) / 2
        img = grab(path, t)
        if img is None:
            continue
        img = np.ascontiguousarray(crop(img, box))
        k = min(1.0, 1280 / max(img.shape[:2]))
        if k < 1:
            img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        target = folder / f"frame_{t:06.1f}s.jpg"
        target.write_bytes(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes())
        out.append(target)
    return out


def loudness(samples: np.ndarray, rows: list[dict]) -> list[float | None]:
    """dB of each row against the video's median row: +6 = a loud moment."""
    db = []
    for r in rows:
        x = samples[int(r["start"] * 16000): int(r["end"] * 16000)]
        db.append(20 * float(np.log10(np.sqrt(np.mean(x ** 2)) + 1e-5)) if len(x) else None)
    known = [d for d in db if d is not None]
    mid = statistics.median(known) if known else 0
    return [None if d is None else round(d - mid, 1) for d in db]


_WHISPER = None


def speech(samples: np.ndarray) -> list[dict]:
    """[{"start", "end", "text"}]: what is said, used only during the analysis and never saved."""
    global _WHISPER
    if not len(samples):
        return []
    from faster_whisper import WhisperModel

    from editor.video.understand import _device

    def go(device, compute):
        global _WHISPER
        if _WHISPER is None:
            _WHISPER = WhisperModel("small", device=device, compute_type=compute)
        found, _ = _WHISPER.transcribe(samples, vad_filter=True, condition_on_previous_text=False)
        return [{"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()} for s in found]
    try:
        return go(*_device())
    except Exception as err:  # CUDA without its DLLs, or out of memory
        log(f"Whisper on the GPU failed ({str(err)[:80]}); using the CPU.")
        _WHISPER = None
        return go("cpu", "int8")
