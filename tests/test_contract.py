"""Unit tests from the validation scope, adapted to the agent's real functions.

If the agent is rewritten with other names, adjust only this file: tests/validate.py
keeps working because it looks at the output, not the code."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from editor.video.cuts import compute_segments, merge_overlapping, words_in_output  # noqa: E402
from editor.fx.graphics import POSITION, ass_color_tag, caption_blocks, write_ass  # noqa: E402
from editor.ai.plan import Decisions, Keep  # noqa: E402

PACING = {"max_pause": 0.5, "pause_kept": 0.3, "word_pad_before": 0.0, "word_pad_after": 0.0,
          "edge_start": 0.0, "edge_end": 0.0, "jump_zoom": 1.0}
FPS = 30.0


def words_at(*times):
    return [{"i": i, "text": f"w{i}", "start": a, "end": b} for i, (a, b) in enumerate(times)]


# ---------- cut validation
def test_keeps_sorted_and_without_overlap():
    assert merge_overlapping(sorted([(5, 8, None, None), (0, 6, None, None)])) == [(0, 8, None, None)]
    assert merge_overlapping([(0, 2, None, None), (3, 4, None, None)]) == [(0, 4, None, None)]  # adjacent join


def test_keeps_outside_the_transcript_are_clamped():
    w = words_at((1, 2), (3, 4))
    segs = compute_segments(w, Decisions(keeps=[Keep(first=0, last=50)]), PACING, FPS, 10.0)
    assert segs[-1].source_end <= 10.0 and segs[0].source_start >= 0.0


def test_too_short_segment_disappears():
    w = words_at((1.0, 1.02), (2.0, 3.0), (4.0, 6.0))  # first word shorter than 2 frames; middle one is cut
    dec = Decisions(keeps=[Keep(first=0, last=0), Keep(first=2, last=2)])
    segs = compute_segments(w, dec, PACING, FPS, 10.0)
    assert len(segs) == 1 and segs[0].source_start == pytest.approx(4.0, abs=1 / FPS)


def test_empty_plan_keeps_the_whole_video():
    assert [(s.source_start, s.source_end) for s in compute_segments([], Decisions(keeps=[]), PACING, FPS, 12.5)] \
        == [(0.0, 12.5)]
    w = words_at((1, 2), (2.1, 3))
    segs = compute_segments(w, Decisions(keeps=[]), PACING, FPS, 10.0)
    assert sum(s.duration for s in segs) == pytest.approx(2.0, abs=2 / FPS)


def test_keeps_accept_numeric_text():
    assert Keep.model_validate({"first": "1", "last": "3"}).last == 3


# ---------- captions
def test_ass_color_becomes_bgr():
    assert ass_color_tag("#FFD400") == "{\\c&H00D4FF&}"
    assert ass_color_tag("#ffffff") == "{\\c&HFFFFFF&}"


def test_blocks_break_on_punctuation_and_size():
    w = [{"text": t, "start": i, "end": i + 0.5} for i, t in enumerate(["oi.", "a", "b", "c"])]
    w = [dict(x, start=i * 0.4, end=i * 0.4 + 0.3) for i, x in enumerate(w)]  # no long gaps
    assert [" ".join(x["text"] for x in b) for b in caption_blocks(w, per_block=2, max_chars=40)] == ["oi.", "a b", "c"]


def _style(**over):
    style = json.loads((ROOT / "style" / "caption_style.json").read_text(encoding="utf-8"))
    style.update(over)
    return style


def test_captions_remap_time_after_cuts(tmp_path):
    w = words_at((1.0, 1.5), (3.0, 3.5), (6.0, 6.5))
    w[0]["text"], w[1]["text"], w[2]["text"] = "fica", "sai", "volta"
    dec = Decisions(keeps=[Keep(first=0, last=0), Keep(first=2, last=2)])
    out = words_in_output(w, compute_segments(w, dec, PACING, FPS, 10.0))
    path = write_ass(out, [], _style(words_per_block=1, karaoke=False), 1920, 1080, False, False, tmp_path / "c.ass")
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.startswith("Dialogue")]
    assert len(lines) == 2                       # "sai" was cut
    assert "0:00:00.00,0:00:00.50" in lines[0]   # first keep starts at 1.0 → output 0.0
    assert "0:00:00.50,0:00:01.00" in lines[1]   # 6.0 - 6.0 + 0.5 from the first keep
    assert lines[0].endswith("FICA")             # uppercase


@pytest.mark.parametrize("position", ["bottom", "middle", "top"])
def test_caption_position_becomes_alignment(tmp_path, position):
    txt = write_ass([], [], _style(position=position), 100, 100, False, False, tmp_path / "c.ass").read_text(encoding="utf-8")
    fmt = next(l for l in txt.splitlines() if l.startswith("Format:") and "Alignment" in l)
    caption = next(l for l in txt.splitlines() if l.startswith("Style: Caption"))
    fields = [f.strip() for f in fmt[7:].split(",")]
    values = [v.strip() for v in caption[6:].split(",")]
    assert values[fields.index("Alignment")] == str(POSITION[position])


# ---------- project configs
def test_caption_style_has_every_field():
    cfg = json.loads((ROOT / "style" / "caption_style.json").read_text(encoding="utf-8"))
    for field in ("font", "size_16x9", "size_9x16", "color", "highlight_color", "outline_color", "outline_width",
                  "bold", "uppercase", "karaoke", "words_per_block", "max_chars_per_block", "position",
                  "margin_16x9", "margin_9x16", "screen_text"):
        assert field in cfg, field
    assert cfg["position"] in POSITION
    for color in (cfg["color"], cfg["highlight_color"], cfg["outline_color"]):
        assert color.startswith("#") and len(color) == 7


def test_intensity_has_every_format():
    cfg = json.loads((ROOT / "style" / "intensity.json").read_text(encoding="utf-8"))
    for fmt in ("gameplay", "tech", "vlog"):
        for field in ("max_pause", "pause_kept", "jump_zoom", "punch_zoom", "vertical"):
            assert field in cfg["formats"][fmt], (fmt, field)


def test_identity_guide_is_not_empty():
    assert len((ROOT / "style" / "identity.md").read_text(encoding="utf-8").strip()) > 200


def test_short_caption_is_extended_but_never_overlaps_the_next(tmp_path):
    w = [{"i": 0, "text": "oi.", "start": 1.0, "end": 1.1}, {"i": 1, "text": "tchau.", "start": 2.0, "end": 2.5},
         {"i": 2, "text": "a.", "start": 3.0, "end": 3.05}, {"i": 3, "text": "b", "start": 3.15, "end": 3.6}]
    txt = write_ass(w, [], _style(karaoke=False), 100, 100, False, False, tmp_path / "c.ass").read_text(encoding="utf-8")
    lines = [l for l in txt.splitlines() if l.startswith("Dialogue")]
    assert "0:00:01.00,0:00:01.30" in lines[0]  # extended to 0.3 s
    assert "0:00:03.00,0:00:03.15" in lines[2]  # extended only up to the next caption
