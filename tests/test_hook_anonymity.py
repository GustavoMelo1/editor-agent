"""The hook plays first, so it obeys the same rules as the rest of the speech.

- it never touches a word the guardian (or the term list) marked, nor a word that was cut;
- every leak check looks at it: the gate in agent.py, review.md and the validator;
- its length (as it plays, pauses shortened) is checked in code: 2 to 15 s.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import pytest  # noqa: E402

import agent  # noqa: E402
import validate  # noqa: E402
from editor.ai import planner  # noqa: E402
from editor.ai.bots import base  # noqa: E402
from editor.ai.plan import Decisions, Plan  # noqa: E402
from editor.ai.review import write_review  # noqa: E402
from editor.core import Reply  # noqa: E402

PACING = {"max_pause": 0.5, "pause_kept": 0.3, "word_pad_before": 0.08, "word_pad_after": 0.12,
          "edge_start": 0.4, "edge_end": 0.6, "jump_zoom": 1.0}
N = 60  # one word every 0.5 s, 0.4 s long; sentences of 10 words
WORDS = [{"i": i, "text": f"w{i}", "start": 1 + i * 0.5, "end": 1.4 + i * 0.5} for i in range(N)]
SENTENCES = [{"first": a, "last": a + 9, "start": WORDS[a]["start"], "end": WORDS[a + 9]["end"]}
             for a in range(0, N, 10)]
MARK = {"first": 14, "last": 15, "category": "employer", "reason": "nome da empresa"}


def plan_with(monkeypatch, hook, hits=(), cut_sentences=(), inner=(), words=WORDS, listed=()):
    sentences = [{"s": k, "action": "cut" if k in cut_sentences else "keep", "category": "filler",
                  "inner_cuts": [{"first": i, "last": i} for i in inner if i // 10 == k]}
                 for k in range(len(SENTENCES))]
    replies = {"cutter": {"sentences": sentences, "hook": {"first": hook[0], "last": hook[1]}},
               "guardian": {"hits": list(hits)}, "effects": {"moments": []}, "packaging": {}}
    prompts = {base.load_prompt(b).system: b for b in replies}
    monkeypatch.setattr(base, "ask", lambda system, *a, **k: Reply(
        text=json.dumps(replies[prompts[system]]), model="fake", input_tokens=1, output_tokens=1))
    return planner.make_plan(words, SENTENCES, "vlog", PACING, list(listed))[0]


# ---------- the planner ----------

def test_clean_hook_stays(monkeypatch):
    dec = plan_with(monkeypatch, (20, 29))
    assert (dec.hook.first, dec.hook.last) == (20, 29)


@pytest.mark.parametrize("hook", [(10, 19), (15, 20), (9, 14)])  # around, starting on and ending on the mark
def test_hook_never_touches_a_guardian_mark(monkeypatch, hook):
    dec = plan_with(monkeypatch, hook, hits=[MARK])
    assert dec.hook is None
    assert any("gancho" in f.note for f in dec.flags)  # the creator is told why the video has no hook


def test_hook_never_touches_a_mark_from_the_term_list(monkeypatch):
    hit = {"first": 14, "last": 15, "term": "segredo", "start": 8.0}
    dec = plan_with(monkeypatch, (10, 19), listed=[hit])
    assert dec.hook is None
    assert "segredo" not in json.dumps([f.model_dump() for f in dec.flags])


def test_hook_next_to_a_mark_stays(monkeypatch):
    assert plan_with(monkeypatch, (16, 25), hits=[MARK]).hook is not None


def test_hook_never_touches_a_cut_sentence(monkeypatch):
    assert plan_with(monkeypatch, (15, 24), cut_sentences=[2]).hook is None


def test_hook_never_touches_an_inner_cut(monkeypatch):
    assert plan_with(monkeypatch, (20, 29), inner=[25]).hook is None


def test_hook_too_short_is_dropped(monkeypatch):
    assert plan_with(monkeypatch, (20, 22)).hook is None  # ~1.6 s


def test_hook_too_long_is_dropped(monkeypatch):
    assert plan_with(monkeypatch, (10, 45)).hook is None  # ~18 s


def test_hook_length_is_measured_as_it_plays(monkeypatch):
    """20 s of silence inside the hook is shortened by the pacing, so it does not count."""
    words = [dict(w) if w["i"] < 25 else {**w, "start": w["start"] + 20, "end": w["end"] + 20} for w in WORDS]
    assert plan_with(monkeypatch, (20, 29), words=words).hook is not None


# ---------- the leak checks: plan.json edited by hand, or made by an older version ----------

def a_plan(hook, keeps=((0, 9), (20, 59)), hook_len=5.0):
    dec = Decisions(keeps=[{"first": a, "last": b, "reason": "x"} for a, b in keeps],
                    hook={"first": hook[0], "last": hook[1]})
    return Plan(video="v", format="vlog", created_at="x", model="fake", source_duration=32.0, decisions=dec,
                segments=[{"source_start": 1.0, "source_end": 1.0 + hook_len, "kind": "hook"},
                          {"source_start": 1.0, "source_end": 30.0}], final_duration=29.0 + hook_len,
                anonymity=[{"first": 14, "last": 15, "term": "employer", "start": 8.0, "source": "ai"}])


def resume(monkeypatch, tmp_path, plan):
    out = tmp_path / "v"
    (out / "work").mkdir(parents=True)
    (out / "work" / "transcript.json").write_text(
        json.dumps({"words": WORDS, "sentences": SENTENCES}), encoding="utf-8")
    (out / "plan.json").write_text(plan.model_dump_json(), encoding="utf-8")
    video = tmp_path / "v.mp4"
    video.touch()

    def rendered(*a, **k):
        raise AssertionError("it rendered")

    monkeypatch.setattr(agent, "OUTPUT", tmp_path)
    monkeypatch.setattr(agent, "ensure_default_sfx", lambda: None)
    monkeypatch.setattr(agent, "prepare_source", lambda *a: video)
    monkeypatch.setattr(agent, "clean_audio", lambda *a, **k: video)
    monkeypatch.setattr(agent, "probe_video", lambda p: {"has_audio": True, "duration": 32.0, "fps": 30.0})
    monkeypatch.setattr(agent.anonymity, "find", lambda words: [])
    monkeypatch.setattr(agent, "cut_and_join", rendered)
    agent.edit(argparse.Namespace(video=[str(video)], name=None, test=None, format="vlog", no_denoise=False,
                                  resume=True, direct=False, transcript=None, scenes=False, no_ai=False,
                                  ignore_anonymity=False))


def test_resume_stops_when_the_hook_leaks(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="anonymity"):
        resume(monkeypatch, tmp_path, a_plan((10, 19)))


def test_resume_stops_when_the_hook_plays_a_cut_word(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="[Hh]ook"):
        resume(monkeypatch, tmp_path, a_plan((16, 25)))  # 16-19 were cut, nothing marked there


def test_resume_renders_a_good_hook(monkeypatch, tmp_path):
    with pytest.raises(AssertionError, match="it rendered"):
        resume(monkeypatch, tmp_path, a_plan((20, 29)))


@pytest.mark.parametrize("hook, status", [((10, 19), "STILL IN THE VIDEO"), ((20, 29), "— cut")])
def test_review_looks_at_the_hook(tmp_path, hook, status):
    path = write_review(a_plan(hook), WORDS, [], PACING, tmp_path / "review.md")
    line = next(x for x in path.read_text(encoding="utf-8").splitlines() if '"employer"' in x)
    assert status in line


def failures(tmp_path, plan):
    (tmp_path / "plan.json").write_text(plan.model_dump_json(), encoding="utf-8")
    rep = validate.Report("t")
    validate.check_plan(rep, tmp_path / "plan.json", WORDS)
    return [c for c in rep.items if validate.FAIL in c]


@pytest.mark.parametrize("plan, expected", [
    (a_plan((10, 19)), "anonymity"),
    (a_plan((16, 25)), "cut"),
    (a_plan((20, 29), hook_len=1.0), "hook"),
    (a_plan((20, 29), hook_len=20.0), "hook"),
])
def test_validator_looks_at_the_hook(tmp_path, plan, expected):
    assert any(expected in str(c) for c in failures(tmp_path, plan))


def test_validator_accepts_a_good_hook(tmp_path):
    assert failures(tmp_path, a_plan((20, 29))) == []
