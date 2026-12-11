"""Turn decisions (word indices) into segments with exact timings.

The AI decides WHAT stays; this file decides WHERE each cut lands:
1. Each keep becomes pieces; a pause longer than `max_pause` is shortened to `pause_kept`
   (40% of the air before the cut, 60% after).
2. Edges: padding before/after each word, never reaching into a word that was cut.
   The first and last keep of the video get a bigger edge (`edge_start`/`edge_end`).
3. Snap to frames (start rounds down, end rounds up) and merge pieces that touch.
4. Zoom: each jump cut alternates 100% / `jump_zoom`; a new scene goes back to 100%;
   `punch` gives a strong zoom only on the words of the punchline.
An empty plan keeps the whole video.
"""

from __future__ import annotations

import math

from editor.ai.plan import Decisions, Segment

MIN_FRAMES = 2


def compute_segments(words: list[dict], dec: Decisions, pacing: dict, fps: float, duration: float,
                     scenes: list[float] | None = None) -> list[Segment]:
    n = len(words)
    if n == 0:
        return [Segment(source_start=0.0, source_end=round(duration, 4))]

    ranges = [(k.first, k.last, k.pad_before, k.pad_after) for k in dec.keeps
              if k.first <= n - 1 and k.last >= 0]
    if not ranges:
        ranges = [(0, n - 1, None, None)]
    keeps = merge_overlapping(sorted((max(0, a), min(n - 1, b), pb, pa) for a, b, pb, pa in ranges))

    hook: list[tuple[float, float, str]] = []
    if dec.hook and 0 <= dec.hook.first <= dec.hook.last < n:
        for start, end in _pieces(words, dec.hook.first, dec.hook.last, None, None, pacing, duration, False, False):
            hook.append((start, end, "hook"))

    body: list[tuple[float, float, str]] = []
    for k, (first, last, pb, pa) in enumerate(keeps):
        for start, end in _pieces(words, first, last, pb, pa, pacing, duration, k == 0, k == len(keeps) - 1):
            body.append((start, end, "speech"))
    for a in dec.action_keeps:
        body.append((max(0.0, a.start), min(duration, a.end), "action"))

    # the hook plays first; everything else in recorded order, trimmed so nothing plays twice
    pieces = _snap_and_merge(hook, fps, duration) + _no_overlap(_snap_and_merge(sorted(body), fps, duration), fps)
    segs = _alternate_zoom(pieces, pacing.get("jump_zoom", 1.0), scenes or [])
    for m in dec.moments:
        if m.kind == "punch" and 0 <= m.first <= m.last < n:
            t0 = words[m.first]["start"] - 0.05
            t1 = words[m.last]["end"] + 0.15
            segs = _apply_punch(segs, t0, t1, pacing.get("punch_zoom", 1.15), fps)

    t = 0.0
    for s in segs:
        s.output_start = round(t, 4)
        t += s.duration
    return segs


def hook_seconds(words: list[dict], first: int, last: int, pacing: dict) -> float:
    """How long the hook plays: same pieces as compute_segments, so shortened pauses do not count."""
    return sum(end - start for start, end in
               _pieces(words, first, last, None, None, pacing, math.inf, False, False))


def merge_overlapping(keeps: list[tuple]) -> list[tuple]:
    """Sorted (first, last, pad_before, pad_after) ranges → no overlaps, adjacent ones joined."""
    out: list[list] = []
    for first, last, pb, pa in keeps:
        if out and first <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], last)
            out[-1][3] = pa if pa is not None else out[-1][3]
        else:
            out.append([first, last, pb, pa])
    return [tuple(x) for x in out]


def _pieces(words, first, last, pad_before, pad_after, pacing, duration, is_first, is_last):
    n = len(words)
    max_pause = pacing.get("max_pause", 0.5)
    kept = pacing.get("pause_kept", 0.3)
    pre = pacing.get("word_pad_before", 0.08)
    post = pacing.get("word_pad_after", 0.12)

    if pad_before is None:
        pad_before = pacing.get("edge_start", 0.4) if is_first else pre
    if pad_after is None:
        pad_after = pacing.get("edge_end", 0.6) if is_last else post

    limit_before = words[first - 1]["end"] + 0.02 if first > 0 else 0.0
    limit_after = words[last + 1]["start"] - 0.02 if last + 1 < n else duration

    start = max(words[first]["start"] - pad_before, limit_before, 0.0)
    pieces = []
    for a, b in zip(words[first:last], words[first + 1:last + 1]):
        if b["start"] - a["end"] <= max_pause:
            continue
        piece_end = a["end"] + max(post, kept * 0.4)
        next_start = b["start"] - max(pre, kept * 0.6)
        if next_start <= piece_end:
            continue
        pieces.append((start, piece_end))
        start = next_start
    end = min(words[last]["end"] + pad_after, limit_after, duration)
    pieces.append((start, max(end, start)))
    return pieces


def _snap_and_merge(pieces, fps, duration):
    frame = 1.0 / fps
    out: list[list] = []
    for start, end, kind in pieces:
        start = max(0.0, math.floor(start * fps) / fps)
        end = min(duration, math.ceil(end * fps) / fps)
        if end - start < MIN_FRAMES * frame:
            continue
        prev = out[-1] if out else None
        if prev and prev[2] == kind and prev[0] <= start <= prev[1] + frame:
            prev[1] = max(prev[1], end)
        else:
            out.append([start, end, kind])
    return out


def _no_overlap(pieces, fps):
    """Sorted pieces of different kinds (speech padding vs. an action keep) may overlap: trim the later one."""
    out: list[list] = []
    for start, end, kind in pieces:
        if out and start < out[-1][1]:
            start = out[-1][1]
        if end - start >= MIN_FRAMES / fps:
            out.append([start, end, kind])
    return out


def _alternate_zoom(pieces, jump_zoom, scenes):
    segs: list[Segment] = []
    zoom = 1.0
    for k, (start, end, kind) in enumerate(pieces):
        prev = pieces[k - 1] if k else None
        new_scene = prev is None or prev[2] != kind or any(prev[1] <= c <= start for c in scenes)
        if kind == "action":
            zoom = 1.0  # never zoom game footage: HUD and action stay whole
        else:
            zoom = 1.0 if new_scene else (jump_zoom if zoom == 1.0 else 1.0)
        segs.append(Segment(source_start=round(start, 4), source_end=round(end, 4), zoom=zoom, kind=kind))
    return segs


def _apply_punch(segs, t0, t1, zoom, fps):
    t0 = math.floor(t0 * fps) / fps
    t1 = math.ceil(t1 * fps) / fps
    out = []
    for s in segs:
        if s.source_end <= t0 or s.source_start >= t1:
            out.append(s)
            continue
        marks = [s.source_start, max(s.source_start, t0), min(s.source_end, t1), s.source_end]
        for a, b, z, fx in ((marks[0], marks[1], s.zoom, s.effect), (marks[1], marks[2], zoom, "punch"),
                            (marks[2], marks[3], s.zoom, s.effect)):
            if b - a >= MIN_FRAMES / fps:
                out.append(Segment(source_start=round(a, 4), source_end=round(b, 4), zoom=z, kind=s.kind, effect=fx))
    return out


# ---------- output timeline ----------

def to_output(t: float, segs: list[Segment]) -> list[float]:
    """Where an instant of the raw video shows up in the edit (can be twice because of the hook)."""
    return [s.output_start + (t - s.source_start) for s in segs if s.source_start <= t < s.source_end]


def words_in_output(words: list[dict], segs: list[Segment]) -> list[dict]:
    out = []
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        for s in segs:
            if s.source_start <= mid < s.source_end:
                start = s.output_start + max(0.0, w["start"] - s.source_start)
                end = s.output_start + min(s.duration, w["end"] - s.source_start)
                out.append({"i": w["i"], "text": w["text"], "start": round(start, 3), "end": round(end, 3)})
    return sorted(out, key=lambda w: w["start"])


def simulate_pauses(words: list[dict], values=(0.35, 0.5, 0.75, 1.0), kept: float = 0.3) -> list[dict]:
    """'What if max_pause were X?' → how many cuts and how many seconds saved."""
    gaps = [b["start"] - a["end"] for a, b in zip(words, words[1:])]
    return [{"max_pause": v, "cuts": sum(1 for g in gaps if g > v),
             "saves_s": round(sum(g - kept for g in gaps if g > v), 1)} for v in values]
