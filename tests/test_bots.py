"""The bots without calling Claude: a fake `ask` answers with saved replies.

Covers each bot's conversion (reply → its part of plan.json), the orchestrator end to end with
several cuts, the retry + raw log on a broken reply, and the prompt files themselves.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from editor.ai import planner  # noqa: E402
from editor.ai.bots import base, cutter, effects, guardian, packaging  # noqa: E402
from editor.ai.plan import Decisions, Keep, Moment, Music, Packaging  # noqa: E402
from editor.core import PROMPTS, Reply  # noqa: E402
from editor.fx.graphics import ass_safe  # noqa: E402
from editor.video.cuts import compute_segments  # noqa: E402
from editor.video.understand import vocabulary  # noqa: E402

PACING = {"max_pause": 0.5, "pause_kept": 0.3, "word_pad_before": 0.08, "word_pad_after": 0.12,
          "edge_start": 0.4, "edge_end": 0.6, "jump_zoom": 1.08, "punch_zoom": 1.2,
          "filler_policy": "cut retakes", "punch_per_min": 1}

#   s0: "então é tipo"            (filler)          words 0-2
#   s1: "eu fui eu fui no mercado" (inner retake)    words 3-8
#   s2: "pera de novo"            (retake cue)       words 9-11
#   s3: "lá na Empresa X"         (kept by cutter, marked by guardian at 13-15)
#   s4: "e o pão acabou kkkk"                        words 16-19
TEXT = ["então", "é", "tipo", "eu", "fui", "eu", "fui", "no", "mercado", "pera", "de", "novo",
        "lá", "na", "Empresa", "X", "e", "o", "pão", "acabou"]
WORDS = [{"i": i, "text": t, "start": 1.0 + i * 0.6, "end": 1.0 + i * 0.6 + 0.4} for i, t in enumerate(TEXT)]
BOUNDS = [(0, 2), (3, 8), (9, 11), (12, 15), (16, 19)]
SENTENCES = [{"first": a, "last": b, "start": WORDS[a]["start"], "end": WORDS[b]["end"]} for a, b in BOUNDS]

CUTTER_REPLY = {
    "sentences": [
        {"s": 0, "action": "cut", "category": "filler", "reason": "enrolação antes do ponto"},
        {"s": 1, "action": "keep", "reason": "começo da história",
         "inner_cuts": [{"first": 3, "last": 4, "category": "retake", "reason": "repetiu 'eu fui'"}]},
        {"s": 2, "action": "cut", "category": "retake", "reason": "deixa de regravação"},
        {"s": 3, "action": "keep", "reason": "contexto"},
        {"s": 4, "action": "keep", "reason": "piada"},
    ],
    "hook": {"first": 16, "last": 19, "reason": "a virada"},
    "flags": [{"word": 18, "note": "conferir"}],
    "summary": "Ida ao mercado.",
}
GUARDIAN_REPLY = {"hits": [{"first": 13, "last": 15, "category": "employer", "reason": "nome da empresa"}]}
EFFECTS_REPLY = {"moments": [{"kind": "punch", "first": 18, "last": 19},
                             {"kind": "text", "first": 0, "last": 1, "text": "cortado"}],  # on cut words → dropped
                 "music": {"mood": "nao-existe"}}
PACKAGING_REPLY = {"titles": ["O dia em que o pão acabou e eu nem percebi que era só eu na fila do mercado"],
                   "thumbnail_text": "ACABOU O PÃO MANO SÉRIO", "description": "Uma ida ao mercado.\n"}


def fake_ask(replies: dict[str, list[str]], seen: list | None = None):
    """Answer by bot (found by its system prompt), one queued reply per call."""
    prompts = {name: base.load_prompt(name).system for name in replies}

    def ask(system, user, effort="high", max_tokens=32000, images=None, model_choice=None):
        bot = next(n for n, p in prompts.items() if p == system)
        if seen is not None:
            seen.append((bot, user))
        return Reply(text=replies[bot].pop(0), model=model_choice or "fake", input_tokens=10, output_tokens=5)
    return ask


@pytest.fixture
def all_bots(monkeypatch):
    seen = []
    replies = {"cutter": [json.dumps(CUTTER_REPLY)], "guardian": [json.dumps(GUARDIAN_REPLY)],
               "effects": [json.dumps(EFFECTS_REPLY)], "packaging": [json.dumps(PACKAGING_REPLY)]}
    monkeypatch.setattr(base, "ask", fake_ask(replies, seen))
    monkeypatch.setattr(effects, "folders_with_sound", lambda kind: ["calm"] if kind == "music" else [])
    return seen


def kept_of(dec):
    return {i for k in dec.keeps for i in range(k.first, k.last + 1)}


# ---------- prompts ----------

@pytest.mark.parametrize("bot", ["cutter", "guardian", "effects", "packaging", "watcher"])
def test_every_prompt_has_version_and_owner(bot):
    p = base.load_prompt(bot)
    assert p.bot == bot and p.version and p.owns and len(p.system) > 200


def test_prompt_without_version_is_refused(tmp_path):
    (tmp_path / "x.md").write_text("---\nbot: x\n---\nhello", encoding="utf-8")
    with pytest.raises(base.BotError):
        base.load_prompt("x", tmp_path)


def test_only_known_prompts_exist():
    assert {p.stem for p in PROMPTS.glob("*.md")} == {"cutter", "guardian", "effects", "packaging", "watcher"}


# ---------- each bot's conversion ----------

def test_cutter_decides_every_sentence_and_explains_every_cut():
    r = cutter.to_result(cutter.CutterReply.model_validate(CUTTER_REPLY), WORDS, SENTENCES)
    kept = {i for k in r.keeps for i in range(k.first, k.last + 1)}
    assert kept == set(range(5, 9)) | set(range(12, 20))
    removed = set(range(20)) - kept
    explained = {i for c in r.cuts for i in range(c.first, c.last + 1)}
    assert removed == explained
    assert {c.category for c in r.cuts} == {"filler", "retake"}


def test_cutter_silence_keeps_the_sentence_and_flags_it():
    reply = cutter.CutterReply(sentences=[{"s": 0, "action": "cut", "category": "filler"}])
    r = cutter.to_result(reply, WORDS, SENTENCES)
    kept = {i for k in r.keeps for i in range(k.first, k.last + 1)}
    assert kept == set(range(3, 20))
    assert len(r.flags) == 4 and all("não decidiu" in f.note for f in r.flags)


def test_cutter_drops_inner_cut_outside_its_sentence_and_bad_hook():
    reply = cutter.CutterReply(sentences=[{"s": 0, "action": "keep", "inner_cuts": [{"first": 10, "last": 11}]}],
                               hook={"first": 5, "last": 99})
    r = cutter.to_result(reply, WORDS, SENTENCES[:1])
    assert [(k.first, k.last) for k in r.keeps] == [(0, 2)] and r.hook is None


def test_guardian_hits_never_carry_the_sensitive_word():
    hits = guardian.to_hits(guardian.GuardianReply.model_validate(GUARDIAN_REPLY), WORDS)
    assert hits[0]["term"] == "employer" and "Empresa" not in json.dumps(hits)


def test_guardian_merge_skips_hits_already_in_the_list():
    listed = [{"first": 13, "last": 15, "term": "empresa x", "start": 0}]
    found = [{"first": 14, "last": 15, "term": "employer", "start": 0, "source": "ai"},
             {"first": 2, "last": 2, "term": "name", "start": 0, "source": "ai"}]
    merged = guardian.merge(listed, found)
    assert [(h["first"], h["source"]) for h in merged] == [(2, "ai"), (13, "list")]


def test_effects_drops_moments_off_kept_speech_and_unknown_music():
    reply = effects.EffectsReply(moments=[Moment(kind="punch", first=5, last=6), Moment(kind="text", first=0, last=1),
                                          Moment(kind="sfx", first=5, last=5, detail="boom")],
                                 music=Music(mood="tense"))
    out = effects.clean(reply, kept={5, 6}, sfx=["whoosh"], music=["calm"])
    assert [m.kind for m in out.moments] == ["punch"] and out.music is None


def test_packaging_limits():
    p = packaging.clean(Packaging.model_validate(PACKAGING_REPLY | {"titles": ["a" * 90, "b", "c", "d"]}))
    assert len(p.titles) == 3 and len(p.titles[0]) == 70 and p.thumbnail_text == "ACABOU O PÃO MANO"


# ---------- the orchestrator ----------

def test_orchestrator_end_to_end_with_several_cuts(all_bots, tmp_path):
    log_path = tmp_path / "log.jsonl"
    dec, hits, bots = planner.make_plan(WORDS, SENTENCES, "vlog", PACING, [], log_path=log_path)

    assert kept_of(dec) == set(range(5, 9)) | {12} | set(range(16, 20))  # guardian won over the cutter
    assert any(c.category == "anonymity" and c.by == "guardian" for c in dec.cuts)
    assert hits and hits[0]["source"] == "ai"
    assert [m.kind for m in dec.moments] == ["punch"] and dec.music is None
    assert dec.packaging.titles and dec.hook.first == 16
    assert set(bots) == {"cutter", "guardian", "effects", "packaging"}
    assert bots["packaging"]["model"] == "haiku"

    # effects and packaging only ever saw the kept speech
    later = [u for b, u in all_bots if b in ("effects", "packaging")]
    assert later and not any("Empresa" in u or "então" in u for u in later)

    lines = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 4 and all(x["ok"] and x["raw"] and x["version"] for x in lines)

    segs = compute_segments(WORDS, dec, PACING, 30.0, 14.0)  # V3: several pieces from one AI plan
    assert sum(1 for s in segs if s.kind == "speech") >= 3


def test_broken_reply_is_logged_raw_and_retried(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(base, "ask", fake_ask({"guardian": ["não sei, desculpa", '{"hits": []}']}, seen))
    reply, meta = base.call("guardian", "x", guardian.GuardianReply, tmp_path / "log.jsonl")
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert reply.hits == [] and [x["ok"] for x in lines] == [False, True]
    assert lines[0]["raw"] == "não sei, desculpa"
    assert "could not be used" in seen[1][1]


def test_two_broken_replies_stop_with_the_log_path(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "ask", fake_ask({"cutter": ["{", '{"sentences": "x"}']}))
    with pytest.raises(base.BotError, match="log.jsonl"):
        base.call("cutter", "x", cutter.CutterReply, tmp_path / "log.jsonl")


def test_guardian_failure_stops_the_plan(monkeypatch):
    monkeypatch.setattr(base, "ask", fake_ask({"guardian": ["x", "y"], "cutter": [json.dumps(CUTTER_REPLY)]}))
    with pytest.raises(SystemExit, match="guardian"):
        planner.make_plan(WORDS, SENTENCES, "vlog", PACING, [])


def test_packaging_failure_does_not_stop_the_plan(monkeypatch):
    replies = {"cutter": [json.dumps(CUTTER_REPLY)], "guardian": ['{"hits": []}'],
               "effects": ['{"moments": []}'], "packaging": ["x", "y"]}
    monkeypatch.setattr(base, "ask", fake_ask(replies))
    dec, _, bots = planner.make_plan(WORDS, SENTENCES, "vlog", PACING, [])
    assert dec.packaging.titles == [] and "packaging" not in bots


def test_no_ai_plan_explains_its_cuts():
    words = [dict(w) for w in WORDS]
    words[2]["text"] = "é"  # stutter "é é"
    dec = planner.plan_without_ai(words, [{"first": 13, "last": 15, "term": "x", "start": 0}])
    assert {c.category for c in dec.cuts} == {"stutter", "anonymity"}


def test_old_plans_with_top_level_titles_still_load():
    dec = Decisions.model_validate({"keeps": [{"first": 0, "last": 1}], "titles": ["velho"]})
    assert dec.packaging.titles == ["velho"] and dec.keeps == [Keep(first=0, last=1)]


# ---------- captions and Whisper ----------

def test_ass_safe_strips_override_commands():
    assert ass_safe("{\\b1}chave\\N") == "(b1)chaveN"


def test_vocabulary_builds_prompt_and_hotwords(tmp_path):
    f = tmp_path / "v.json"
    f.write_text(json.dumps({"words": ["bah", " ", "BigQuery"]}), encoding="utf-8")
    prompt, hot = vocabulary(f)
    assert hot == "bah, BigQuery" and "BigQuery" in prompt
    assert vocabulary(tmp_path / "missing.json") == (None, "")
