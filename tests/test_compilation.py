"""Compilations ("vivências"): several clips joined into one source. No ffmpeg, no AI."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from editor.video import action  # noqa: E402
from editor.video.gather import boundaries  # noqa: E402
from editor.ai.planner import transcript_for_ai  # noqa: E402

CFG = {"mode": "peaks", "min_s": 10, "peak_margin_db": 4, "min_level_db": -50, "merge_gap_s": 2.0,
       "pad_s": 0.5, "min_clip_s": 3.0, "max_keep_s": 15, "per_clip_min_s": 2.0, "per_clip_fallback_s": 3.0}

# clip 1: 0–10 s with speech at 1–4 s · clip 2: 10–16 s, silent landscape · clip 3: 16–30 s, speech at 17–20 s
CLIPS = [{"n": 1, "start": 0.0, "end": 10.0}, {"n": 2, "start": 10.0, "end": 16.0}, {"n": 3, "start": 16.0, "end": 30.0}]
WORDS = [{"i": 0, "text": "olha", "start": 1.0, "end": 2.0}, {"i": 1, "text": "isso.", "start": 3.0, "end": 4.0},
         {"i": 2, "text": "chegamos.", "start": 17.0, "end": 20.0}]
SENTENCES = [{"first": 0, "last": 1, "start": 1.0, "end": 4.0}, {"first": 2, "last": 2, "start": 17.0, "end": 20.0}]


def test_boundaries_are_clip_starts_after_the_first():
    assert boundaries(CLIPS) == [10.0, 16.0]
    assert boundaries(CLIPS[:1]) == []


def test_silent_gap_is_split_at_each_clip():
    # without clips: one 13 s gap (4–17); with clips: 4–10, 10–16 and 16–17 are judged apart
    assert action.silent_stretches(WORDS, 30.0, 10) == [(4.0, 17.0), (20.0, 30.0)]
    split = action.silent_stretches(WORDS, 30.0, 10, [10.0, 16.0], 2.0)
    assert (10.0, 16.0) in split           # the whole silent clip
    assert (4.0, 10.0) in split            # end of clip 1 (touches a clip edge, 6 s ≥ 2 s)
    assert (16.0, 17.0) not in split       # 1 s before speech: too short even at a clip edge
    assert (20.0, 30.0) in split           # end of the video


def test_quiet_whole_clip_still_keeps_its_middle():
    samples = np.full(30 * 16000, 0.01, dtype=np.float32)  # steady ambience: no peak anywhere
    keeps, rows = action.propose(WORDS, 30.0, samples, [10.0, 16.0], CFG, [10.0, 16.0])
    middle = [k for k in keeps if 10.0 <= k.start and k.end <= 16.0]
    assert len(middle) == 1 and abs((middle[0].start + middle[0].end) / 2 - 13.0) < 0.01
    assert abs(middle[0].end - middle[0].start - 3.0) < 0.01
    # partial pieces (end of a clip with speech) do not get the fallback
    assert not [k for k in keeps if k.start >= 4.0 and k.end <= 10.0]


def test_single_video_behaves_as_before():
    samples = np.full(30 * 16000, 0.01, dtype=np.float32)
    keeps, _ = action.propose(WORDS, 30.0, samples, [], CFG)
    assert keeps == []  # no clips → no fallback, same as always


def test_transcript_marks_every_clip_including_silent_ones():
    text = transcript_for_ai(WORDS, SENTENCES, CLIPS)
    lines = text.splitlines()
    assert lines[0].startswith("=== clip 1 ") and lines[0].endswith(" ===") and "no speech" not in lines[0]
    assert any(line.startswith("=== clip 2 ") and "no speech" in line for line in lines)
    clip3 = next(k for k, line in enumerate(lines) if line.startswith("=== clip 3 "))
    assert "chegamos" in lines[clip3 + 1]
    assert transcript_for_ai(WORDS, SENTENCES) == transcript_for_ai(WORDS, SENTENCES, None)
    assert "===" not in transcript_for_ai(WORDS, SENTENCES)


def test_trailing_silent_clips_are_listed():
    clips = CLIPS + [{"n": 4, "start": 30.0, "end": 40.0}]
    assert transcript_for_ai(WORDS, SENTENCES, clips).splitlines()[-1].startswith("=== clip 4 ")
