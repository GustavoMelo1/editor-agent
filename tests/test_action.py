"""Silent stretches: gameplay/B-roll without speech must not be thrown away blindly."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from editor.video import action  # noqa: E402
from editor.video.cuts import compute_segments  # noqa: E402
from editor.ai.plan import ActionKeep, Decisions, Keep  # noqa: E402

CFG = {"mode": "peaks", "min_s": 8, "peak_margin_db": 6, "scene_bonus_db": 3, "min_level_db": -45,
       "merge_gap_s": 1.5, "pad_s": 1.0, "min_clip_s": 2.0, "max_keep_s": 25}
PACING = {"max_pause": 0.5, "pause_kept": 0.3, "edge_start": 0.4, "edge_end": 0.6, "jump_zoom": 1.08}


def words_at(*times):
    return [{"i": i, "text": f"w{i}", "start": a, "end": b} for i, (a, b) in enumerate(times)]


def loudness(duration, base_db, bursts):
    """Fake per-window dB curve: base level with louder bursts."""
    n = int(duration / action.WINDOW_S)
    db = np.full(n, float(base_db))
    for a, b, level in bursts:
        db[int(a / action.WINDOW_S):int(b / action.WINDOW_S)] = level
    return db


def test_silent_stretches_include_the_edges():
    w = words_at((5.0, 6.0), (30.0, 31.0))
    assert action.silent_stretches(w, 50.0, 8) == [(6.0, 30.0), (31.0, 50.0)]
    assert action.silent_stretches([], 12.0, 8) == [(0.0, 12.0)]


def test_peaks_keep_the_bursts_and_drop_the_quiet_part():
    db = loudness(40, -38, [(12, 15, -20), (24, 26.5, -20)])
    picks = action.pick_peaks(db, 3.0, 36.0, [], CFG)
    assert len(picks) == 2
    (s1, e1, _), (s2, e2, _) = picks
    assert s1 <= 12 and e1 >= 15 and s2 <= 24 and e2 >= 26.5
    assert sum(e - s for s, e, _ in picks) < 12


def test_scene_cut_can_tip_a_moderate_peak_over_the_margin():
    db = loudness(30, -38, [(10, 13, -34)])  # only +4 dB: below the 6 dB margin
    assert action.pick_peaks(db, 0.0, 30.0, [], CFG) == []
    assert action.pick_peaks(db, 0.0, 30.0, [11.0], dict(CFG, scene_bonus_db=3, min_clip_s=1.0))


def test_near_silence_keeps_nothing():
    assert action.pick_peaks(loudness(30, -70, [(10, 12, -60)]), 0.0, 30.0, [], CFG) == []


def test_cap_keeps_the_loudest():
    db = loudness(60, -40, [(5, 15, -25), (20, 30, -15), (40, 50, -30)])
    picks = action.pick_peaks(db, 0.0, 60.0, [], dict(CFG, max_keep_s=13))
    assert len(picks) == 1 and picks[0][0] <= 20 <= picks[0][1]


def test_modes_cut_and_keep():
    w = words_at((0.5, 1.0), (30.0, 31.0))
    keeps, rows = action.propose(w, 32.0, None, [], {"mode": "cut", "min_s": 8})
    assert keeps == [] and rows[0]["kept_s"] == 0
    keeps, rows = action.propose(w, 32.0, None, [], {"mode": "keep", "min_s": 8})
    assert len(keeps) == 1 and keeps[0].start == 1.0 and keeps[0].end == 30.0


def test_action_segments_join_the_timeline_in_order_without_zoom_or_overlap():
    w = words_at((0.5, 1.0), (1.1, 2.0), (30.0, 31.0))
    dec = Decisions(keeps=[Keep(first=0, last=2)], action_keeps=[ActionKeep(start=1.5, end=15.0)])
    segs = compute_segments(w, dec, PACING, 30.0, 32.0)
    kinds = [s.kind for s in segs]
    assert "action" in kinds
    assert all(b.source_start >= a.source_end - 1e-6 for a, b in zip(segs, segs[1:]))  # recorded order, no repeats
    assert all(s.zoom == 1.0 for s in segs if s.kind == "action")
    assert segs[-1].source_start >= 29.0  # the last speech still comes after the action


def test_action_keep_must_be_forward():
    with pytest.raises(ValueError):
        ActionKeep(start=5, end=5)
