"""Generated sound effects, automatic sfx, smooth punch-in and chapter cards."""
import json
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from editor.fx import sfxgen  # noqa: E402
from editor.fx.autofx import add_auto_sfx  # noqa: E402
from editor.video.cuts import compute_segments  # noqa: E402
from editor.ai.plan import Decisions, Hook, Keep, Moment, Segment  # noqa: E402

PACING = {"max_pause": 0.5, "pause_kept": 0.3, "edge_start": 0.4, "edge_end": 0.6, "jump_zoom": 1.08,
          "punch_zoom": 1.2, "sfx_per_min": 6,
          "auto_sfx": {"text": "pop", "punch": "impact", "chapter": "whoosh", "hook_end": "whoosh"}}
ALL = ["pop", "impact", "whoosh"]


def test_generated_library_is_valid_audio(tmp_path):
    files = sfxgen.generate(tmp_path)
    assert {f.parent.name for f in files} == set(sfxgen.LIBRARY)
    for f in files:
        with wave.open(str(f)) as w:
            assert w.getframerate() == 48000 and w.getnchannels() == 1
            assert 0.05 < w.getnframes() / 48000 < 2.0


def moment(kind, start, **kw):
    return {"kind": kind, "start": start, "end": start + 1.5, "text": kw.get("text", ""),
            "detail": kw.get("detail", ""), "technique": ""}


def test_auto_sfx_maps_kinds_and_leads_the_whoosh():
    segs = [Segment(source_start=0, source_end=60)]
    out = add_auto_sfx([moment("text", 10.0), moment("chapter", 20.0), moment("punch", 30.0)], segs, PACING, ALL)
    sfx = {(m["detail"], m["start"]) for m in out if m["kind"] == "sfx"}
    assert sfx == {("pop", 10.0), ("whoosh", 19.75), ("impact", 30.0)}


def test_auto_sfx_never_stacks_and_respects_the_cap():
    segs = [Segment(source_start=0, source_end=60)]
    existing = [moment("sfx", 10.2, detail="ding"), moment("text", 10.0)]
    out = add_auto_sfx(existing, segs, PACING, ALL)
    assert [m["detail"] for m in out if m["kind"] == "sfx"] == ["ding"]  # pop would land on top of the ding
    many = [moment("text", float(t)) for t in range(0, 60, 2)]
    out = add_auto_sfx(many, segs, dict(PACING, sfx_per_min=3), ALL)
    assert sum(m["kind"] == "sfx" for m in out) == 3


def test_auto_sfx_whoosh_after_hook_and_only_available_categories():
    segs = [Segment(source_start=50, source_end=53, kind="hook"), Segment(source_start=0, source_end=40, output_start=3)]
    out = add_auto_sfx([moment("text", 5.0)], segs, PACING, ["whoosh"])
    assert [(m["detail"], m["start"]) for m in out if m["kind"] == "sfx"] == [("whoosh", 2.75)]  # no pop folder


def test_auto_sfx_can_be_turned_off():
    out = add_auto_sfx([moment("text", 5.0)], [Segment(source_start=0, source_end=60)],
                       dict(PACING, auto_sfx_enabled=False), ALL)
    assert not any(m["kind"] == "sfx" for m in out)


def test_punch_segments_are_marked_for_the_smooth_ramp():
    w = [{"i": i, "text": t, "start": a, "end": b} for i, (t, a, b) in
         enumerate([("isso", 1.0, 1.4), ("muda", 1.5, 1.9), ("tudo", 2.0, 2.5), ("mano", 2.6, 3.0)])]
    dec = Decisions(keeps=[Keep(first=0, last=3)], moments=[Moment(kind="punch", first=1, last=2)])
    segs = compute_segments(w, dec, PACING, 30.0, 5.0)
    punch = [s for s in segs if s.effect == "punch"]
    assert len(punch) == 1 and punch[0].zoom == 1.2
    assert all(s.effect == "" for s in segs if s is not punch[0])


def test_ramp_filter_is_a_valid_expression():
    from editor.video.assemble import _punch_ramp

    f = _punch_ramp(1920, 1080, 60.0, 1.2, 0.3)
    assert "zoompan" in f and "s=1920x1080" in f and "/18," in f  # 0.3 s at 60 fps = 18 frames
    assert "\\" not in f


def test_chapter_card_in_ass(tmp_path):
    pytest.importorskip("pysubs2")
    from editor.fx.graphics import write_ass

    style = json.loads((ROOT / "style" / "caption_style.json").read_text(encoding="utf-8"))
    out = write_ass([], [moment("chapter", 3.0, text="O salto")], style, 1920, 1080, False, False, tmp_path / "c.ass")
    text = out.read_text(encoding="utf-8")
    line = next(l for l in text.splitlines() if l.startswith("Dialogue") and "ChapterCard" in l)
    assert "O SALTO" in line and "\\fad(200,300)" in line and "0:00:03.00,0:00:04.80" in line
    assert "Style: ChapterCard" in text
