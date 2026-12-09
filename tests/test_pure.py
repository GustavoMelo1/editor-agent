"""Unit tests for the parts that need neither ffmpeg nor the AI."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from editor import anonymity  # noqa: E402
from editor.video.cuts import compute_segments, simulate_pauses, to_output, words_in_output  # noqa: E402
from editor.ai.planner import clamp_indices, plan_without_ai, transcript_for_ai  # noqa: E402
from editor.ai.plan import Decisions, Hook, Keep, Moment, Plan  # noqa: E402
from editor.video.understand import build_sentences  # noqa: E402

PACING = {"max_pause": 0.5, "pause_kept": 0.3, "word_pad_before": 0.08, "word_pad_after": 0.12,
          "edge_start": 0.4, "edge_end": 0.6, "jump_zoom": 1.08, "punch_zoom": 1.2}
FPS = 30.0


def spoken(*items):
    """items = (text, start, end)."""
    return [{"i": i, "text": t, "start": a, "end": b} for i, (t, a, b) in enumerate(items)]


@pytest.fixture
def words():
    return spoken(
        ("Bah", 1.0, 1.3), ("mano", 1.35, 1.7), ("hoje", 1.8, 2.1),       # 0-2
        ("o", 2.2, 2.3), ("o", 2.35, 2.45),                               # 3-4 stutter
        ("PC", 2.5, 2.9), ("travou", 3.0, 3.5),                          # 5-6
        ("pera", 6.0, 6.3), ("de", 6.35, 6.5), ("novo", 6.55, 6.9),      # 7-9 retake cue (2.5 s pause before)
        ("o", 7.5, 7.6), ("PC", 7.65, 8.0), ("travou", 8.1, 8.6),        # 10-12
    )


def test_long_pause_becomes_cut_and_edges_respect_cut_word(words):
    dec = Decisions(keeps=[Keep(first=0, last=2), Keep(first=10, last=12)])
    segs = compute_segments(words, dec, PACING, FPS, 10.0)
    assert len(segs) == 2
    assert segs[0].source_start == pytest.approx(0.6, abs=1 / FPS)  # edge_start 0.4 before the first word
    assert segs[1].source_start >= 6.9  # must not reach into "novo", which was cut
    assert segs[1].source_end == pytest.approx(9.2, abs=1 / FPS)  # edge_end 0.6
    assert [s.zoom for s in segs] == [1.0, 1.08]  # zoom alternates on the jump cut
    assert segs[1].output_start == pytest.approx(segs[0].duration)


def test_pause_inside_a_keep_is_shortened(words):
    segs = compute_segments(words, Decisions(keeps=[Keep(first=5, last=12)]), PACING, FPS, 10.0)
    assert len(segs) >= 2
    assert sum(s.duration for s in segs) < (9.2 - 2.0) - 2.0  # saved at least ~2 s of pause


def test_segments_are_frame_aligned(words):
    segs = compute_segments(words, Decisions(keeps=[Keep(first=0, last=12)]), PACING, FPS, 10.0)
    for s in segs:
        assert s.source_start * FPS == pytest.approx(round(s.source_start * FPS), abs=0.01)
        assert s.source_end * FPS == pytest.approx(round(s.source_end * FPS), abs=0.01)


def test_hook_comes_first_and_plays_twice(words):
    dec = Decisions(keeps=[Keep(first=0, last=6)], hook=Hook(first=5, last=6))
    segs = compute_segments(words, dec, PACING, FPS, 10.0)
    assert segs[0].kind == "hook"
    assert segs[1].kind == "speech" and segs[1].zoom == 1.0  # a new scene goes back to 100%
    assert len(to_output(3.2, segs)) == 2  # "travou" plays in the teaser and in place


def test_punch_only_on_its_words(words):
    dec = Decisions(keeps=[Keep(first=0, last=6)], moments=[Moment(kind="punch", first=5, last=6)])
    segs = compute_segments(words, dec, PACING, FPS, 10.0)
    punch = [s for s in segs if s.zoom == 1.2]
    assert len(punch) == 1
    assert punch[0].source_start <= 2.45 and punch[0].source_end >= 3.5
    assert any(s.zoom == 1.0 for s in segs)


def test_words_follow_the_cuts(words):
    dec = Decisions(keeps=[Keep(first=0, last=2), Keep(first=10, last=12)])
    out = words_in_output(words, compute_segments(words, dec, PACING, FPS, 10.0))
    assert [w["i"] for w in out] == [0, 1, 2, 10, 11, 12]
    assert all(b["start"] >= a["start"] for a, b in zip(out, out[1:]))


def test_simulate_pauses(words):
    rows = simulate_pauses(words, (0.5, 1.0))
    assert rows[0]["cuts"] >= rows[1]["cuts"]


def test_no_ai_plan_removes_stutter_and_anonymity(words):
    dec = plan_without_ai(words, [{"first": 7, "last": 9, "term": "x", "start": 6.0}])
    kept = {i for k in dec.keeps for i in range(k.first, k.last + 1)}
    assert 3 not in kept and 4 in kept  # first "o" of the stutter goes
    assert not kept & {7, 8, 9}


def test_anonymity_finds_accented_term_and_spoken_email():
    w = spoken(("Meu", 0, .1), ("nome", .1, .2), ("é", .2, .3), ("João", .3, .4), ("Silva", .4, .5),
               ("manda", 1, 1.1), ("joao", 1.1, 1.2), ("arroba", 1.2, 1.3), ("gmail", 1.3, 1.4),
               ("ponto", 1.4, 1.5), ("com", 1.5, 1.6))
    hits = anonymity.find(w, terms=["João Silva"])
    assert {h["term"] for h in hits} == {"joao silva", "email"}
    assert anonymity.leaks(hits, set(range(0, 5))) and not anonymity.leaks(hits, {0, 1, 2})


def test_out_of_range_indices_are_clamped_and_reported():
    assert clamp_indices(Decisions(keeps=[Keep(first=0, last=999)]), total=10).keeps[0].last == 9
    plan = Plan(video="v", format="tech", created_at="x", model="m", source_duration=1,
                decisions=Decisions(keeps=[Keep(first=0, last=20)]))
    assert plan.index_errors(10)


def test_transcript_for_ai_marks_pauses(words):
    sentences = [{"first": 0, "last": 6, "start": 1.0, "end": 3.5}, {"first": 7, "last": 12, "start": 6.0, "end": 8.6}]
    text = transcript_for_ai(words, sentences)
    assert "[0]Bah" in text and "(pause 2.5s)" in text


def test_build_sentences_breaks_on_gap(words):
    s = build_sentences(words)
    assert s[0]["first"] == 0 and any(x["first"] == 7 for x in s)


def test_ass_file(tmp_path, words):
    pytest.importorskip("pysubs2")
    from editor.fx.graphics import write_ass

    style = json.loads((ROOT / "style" / "caption_style.json").read_text(encoding="utf-8"))
    moments = [{"kind": "text", "start": 1.0, "end": 2.5, "text": "PC TRAVOU", "detail": "", "technique": ""},
               {"kind": "broll", "start": 3.0, "end": 4.0, "text": "", "detail": "print do erro", "technique": ""}]
    content = write_ass(words, moments, style, 1920, 1080, False, True, tmp_path / "c.ass").read_text(encoding="utf-8")
    assert "PC TRAVOU" in content and "B-ROLL: print do erro" in content and "BAH" in content


def test_moment_on_a_word_whose_cut_starts_a_hair_late_still_shows_up():
    from editor.fx.graphics import moments_in_output

    # Whisper overlap: "Ah" starts 0.01 s before the previous word ends, so the cut starts after "Ah"'s start
    w = spoken(("então", 10.0, 11.64), ("Ah", 11.63, 11.86), ("mano", 11.9, 12.3))
    dec = Decisions(keeps=[Keep(first=1, last=2)], moments=[Moment(kind="chapter", first=1, last=1, text="A moto")])
    segs = compute_segments(w, dec, PACING, FPS, 20.0)
    assert segs[0].source_start > 11.63  # the cut really starts after the word's own start
    out = moments_in_output(dec.moments, w, segs)
    assert [m["text"] for m in out] == ["A moto"] and out[0]["start"] == pytest.approx(0.0, abs=0.05)
