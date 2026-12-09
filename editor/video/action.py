"""Silent stretches: long parts with no speech (gameplay without commentary, vlog B-roll).

Editing from the transcript alone would drop them entirely. Instead, for each stretch longer
than `silent.min_s`:
- `cut`   → drop it (tech), but it still shows up in review.md as a flag;
- `keep`  → keep all of it;
- `peaks` → keep only the action: windows where the game/ambient audio is clearly louder than
            the stretch's own baseline, boosted near scene cuts, merged, padded and capped.

The result becomes `decisions.action_keeps` (in seconds, because there are no words to index).
It is a proposal: edit or delete entries in plan.json and run --resume.
"""

from __future__ import annotations

import numpy as np

from editor.ai.plan import ActionKeep

WINDOW_S = 0.5
SAMPLE_RATE = 16000


def silent_stretches(words: list[dict], duration: float, min_s: float, clip_starts: list[float] | None = None,
                     clip_min_s: float | None = None) -> list[tuple[float, float]]:
    """(start, end) of every gap without speech longer than min_s, including before the first and after the last word.

    With several clips joined (`clip_starts`), a gap is split at each clip start: every clip is judged on its own.
    A piece that touches a clip edge only needs `clip_min_s` (a 5 s sunset clip is a shot, not dead air).
    """
    edges = [0.0] + [x for w in words for x in (w["start"], w["end"])] + [duration]
    gaps = [(edges[k], edges[k + 1]) for k in range(0, len(edges) - 1, 2)]
    if not clip_starts:
        return [(round(a, 3), round(b, 3)) for a, b in gaps if b - a >= min_s]
    cuts = sorted(clip_starts)
    short = min_s if clip_min_s is None else clip_min_s
    out = []
    for a, b in gaps:
        marks = [a] + [c for c in cuts if a < c < b] + [b]
        for x, y in zip(marks, marks[1:]):
            at_clip_edge = x in cuts or y in cuts
            if y - x >= (short if at_clip_edge else min_s):
                out.append((round(x, 3), round(y, 3)))
    return out


def _whole_clip(start: float, end: float, clip_starts: list[float], duration: float) -> bool:
    edges = {0.0, round(duration, 3), *(round(c, 3) for c in clip_starts)}
    return round(start, 3) in edges and round(end, 3) in edges


def window_loudness(samples: np.ndarray) -> np.ndarray:
    """RMS level in dB for each WINDOW_S window of 16 kHz mono audio."""
    size = int(WINDOW_S * SAMPLE_RATE)
    n = len(samples) // size
    if n == 0:
        return np.zeros(0)
    frames = samples[: n * size].reshape(n, size).astype(np.float64)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    return 20 * np.log10(np.maximum(rms, 1e-6))


def pick_peaks(db: np.ndarray, start: float, end: float, scenes: list[float], cfg: dict) -> list[tuple[float, float, float]]:
    """Inside [start, end): windows louder than baseline + margin → merged, padded, capped. Returns (start, end, score)."""
    first, last = int(start / WINDOW_S), min(len(db), int(end / WINDOW_S))
    if last - first < 2:
        return []
    part = db[first:last]
    baseline = float(np.median(part))
    margin = cfg.get("peak_margin_db", 6.0)
    score = part - baseline
    for c in scenes:  # a scene cut inside the stretch hints at action (a kill, a crash, a new place)
        k = int(c / WINDOW_S) - first
        if 0 <= k < len(score):
            score[max(0, k - 1):k + 2] += cfg.get("scene_bonus_db", 3.0)
    hot = score >= margin
    if float(np.max(part)) < cfg.get("min_level_db", -45.0):
        return []  # the whole stretch is near silence: nothing to show

    runs, k = [], 0
    while k < len(hot):
        if hot[k]:
            j = k
            while j + 1 < len(hot) and hot[j + 1]:
                j += 1
            runs.append([k, j])
            k = j + 1
        else:
            k += 1

    gap = int(cfg.get("merge_gap_s", 1.5) / WINDOW_S)
    merged: list[list[int]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])

    pad = cfg.get("pad_s", 1.0)
    picks = []
    for a, b in merged:
        s = max(start, (first + a) * WINDOW_S - pad)
        e = min(end, (first + b + 1) * WINDOW_S + pad)
        if e - s >= cfg.get("min_clip_s", 2.0):
            picks.append((round(s, 3), round(e, 3), round(float(np.mean(score[a:b + 1])), 1)))

    cap = cfg.get("max_keep_s", 20.0)
    chosen, total = [], 0.0
    for p in sorted(picks, key=lambda p: -p[2]):  # loudest first until the cap
        if total + (p[1] - p[0]) <= cap:
            chosen.append(p)
            total += p[1] - p[0]
    return sorted(chosen)


def propose(words: list[dict], duration: float, samples: np.ndarray | None, scenes: list[float],
            cfg: dict, clip_starts: list[float] | None = None) -> tuple[list[ActionKeep], list[dict]]:
    """Return (action_keeps, report rows for review.md).

    `clip_starts` (compilations): every clip is judged on its own, and a whole clip without speech that has
    no clear peak (a calm landscape) still keeps `per_clip_fallback_s` from its middle — the creator chose that clip.
    """
    mode = cfg.get("mode", "cut")
    stretches = silent_stretches(words, duration, cfg.get("min_s", 10.0), clip_starts, cfg.get("per_clip_min_s"))
    db = window_loudness(samples) if samples is not None and mode == "peaks" else np.zeros(0)
    fallback = cfg.get("per_clip_fallback_s", 0.0)
    keeps, rows = [], []
    for start, end in stretches:
        if mode == "keep":
            picks = [(start, end, 0.0)]
        elif mode == "peaks":
            picks = pick_peaks(db, start, end, scenes, cfg)
            if not picks and fallback > 0 and clip_starts is not None and _whole_clip(start, end, clip_starts, duration):
                mid, half = (start + end) / 2, min(fallback, end - start) / 2
                picks = [(round(mid - half, 3), round(mid + half, 3), 0.0)]
        else:
            picks = []
        for s, e, sc in picks:
            keeps.append(ActionKeep(start=s, end=e, reason=f"{mode}: {'action peak' if mode == 'peaks' else 'silent stretch'}",
                                    score_db=sc))
        rows.append({"start": start, "end": end, "mode": mode,
                     "kept": [(s, e) for s, e, _ in picks], "kept_s": round(sum(e - s for s, e, _ in picks), 1)})
    return keeps, rows
