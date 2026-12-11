"""Stage 4 — Planner: the orchestrator. Plain code that runs the bots in a fixed order.

    1. guardian + cutter     (at the same time; both read the raw transcript)
    2. code                  removes every word the guardian (or the term list) marked — no discussion —
                             and drops a hook that plays a marked or cut word, or is too short/long
    3. effects + packaging   (at the same time; both read only the speech that stays)

Each bot owns one part of plan.json (see editor/ai/plan.py) and has its prompt in prompts/<bot>.md.
Every call is logged with its raw reply in videos/edited/<video>/log.jsonl.
The AI only decides by WORD INDEX; timing is computed afterwards in editor/video/cuts.py.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from editor.ai.bots import cutter, effects, guardian, packaging
from editor.ai.bots.base import BotError
from editor.ai.bots.common import folders_with_sound, transcript_for_ai  # noqa: F401  (re-exported)
from editor.ai.plan import Cut, Decisions, Flag, Hook, Keep, Packaging
from editor.core import log, warn
from editor.video.cuts import hook_seconds

HOOK_S = (2.0, 15.0)  # shortest and longest hook, as it plays


def make_plan(words: list[dict], sentences: list[dict], fmt: str, pacing: dict, listed_hits: list[dict],
              no_ai: bool = False, clips: list[dict] | None = None,
              log_path: Path | None = None) -> tuple[Decisions, list[dict], dict]:
    """Return (decisions, anonymity hits, {bot: {version, model}})."""
    if no_ai or not words:
        log("No AI: keeping all the speech and removing only obvious stutters.")
        return plan_without_ai(words, listed_hits), listed_hits, {}

    compilation = bool(clips and len(clips) > 1)
    with ThreadPoolExecutor(2) as pool:
        guard = pool.submit(guardian.run, words, sentences, log_path)
        cut = pool.submit(cutter.run, words, sentences, fmt, pacing, clips, log_path)
        try:
            found, guard_meta = guard.result()
        except BotError as err:
            raise SystemExit(f"{err}\nThe guardian is required: without it nothing renders. "
                             "Try again, or use --no-ai (term list only).") from err
        try:
            cut_result, cut_meta = cut.result()
        except BotError as err:
            raise SystemExit(str(err)) from err
    hits = guardian.merge(listed_hits, found)
    bots = {"guardian": guard_meta, "cutter": cut_meta}

    keeps, cuts = enforce_anonymity(cut_result.keeps, cut_result.cuts, hits)
    kept = {i for k in keeps for i in range(k.first, k.last + 1)}
    hook, flags = cut_result.hook, list(cut_result.flags)
    problem = hook_problem(hook, words, keeps, hits, pacing)
    if problem:
        warn(f"Hook dropped: {problem}.")
        flags.append(Flag(word=hook.first, note=f"gancho descartado: {problem}"))
        hook = None

    fx_reply, fx_meta, pack_reply, pack_meta = effects.EffectsReply(), None, Packaging(), None
    if kept:  # nothing said stays (e.g. gameplay without commentary): no speech to put effects or a title on
        with ThreadPoolExecutor(2) as pool:
            fx = pool.submit(effects.run, words, kept, fmt, pacing, compilation, log_path)
            pack = pool.submit(packaging.run, words, kept, fmt, log_path)
            fx_reply, fx_meta = _optional("effects", fx, (fx_reply, None))
            pack_reply, pack_meta = _optional("packaging", pack, (pack_reply, None))
    bots.update({k: v for k, v in (("effects", fx_meta), ("packaging", pack_meta)) if v})

    dec = Decisions(keeps=keeps, cuts=cuts, hook=hook, flags=flags,
                    summary=cut_result.summary, moments=fx_reply.moments, music=fx_reply.music,
                    packaging=pack_reply)
    return clamp_indices(dec, len(words)), hits, bots


def _optional(name: str, future, fallback):
    """Effects and packaging are nice to have: if they fail, the plan still goes to review without them."""
    try:
        return future.result()
    except BotError as err:
        warn(f"{err} The plan goes on without the {name} part; fill it in plan.json or run again.")
        return fallback


def enforce_anonymity(keeps, cuts: list[Cut], hits: list[dict]):
    """Remove every marked word from the keeps, whatever the cutter decided."""
    marked = {i for h in hits for i in range(h["first"], h["last"] + 1)}
    kept = {i for k in keeps for i in range(k.first, k.last + 1)}
    forced = sorted(kept & marked)
    if not forced:
        return keeps, cuts
    log(f"Guardian: {len(forced)} word(s) the cutter kept were removed for anonymity.")
    new_cuts = list(cuts)
    for h in hits:
        if any(h["first"] <= i <= h["last"] for i in forced):
            new_cuts.append(Cut(first=h["first"], last=h["last"], category="anonymity", by="guardian",
                                reason=h.get("reason") or f"lista: {h['term']}"))
    return cutter.keeps_from(kept - marked), sorted(new_cuts, key=lambda c: c.first)


def hook_problem(hook: Hook | None, words: list[dict], keeps: list[Keep], hits: list[dict],
                 pacing: dict) -> str | None:
    """Why this hook cannot open the video (in Portuguese, for the creator), or None if it can.
    It never quotes the speech: the problem may be the very word that must not show up."""
    if not hook:
        return None
    span = set(range(hook.first, hook.last + 1))
    if any(span & set(range(h["first"], h["last"] + 1)) for h in hits):
        return "toca numa palavra marcada pelo anonimato"
    kept = {i for k in keeps for i in range(k.first, k.last + 1)}
    if keeps and not span <= kept:  # no keeps = the whole video stays (see cuts.py)
        return "toca numa palavra cortada"
    seconds = hook_seconds(words, hook.first, hook.last, pacing)
    if not HOOK_S[0] <= seconds <= HOOK_S[1]:
        return f"dura {seconds:.1f} s (precisa ter de {HOOK_S[0]:.0f} a {HOOK_S[1]:.0f} s)"
    return None


def plan_without_ai(words: list[dict], hits: list[dict]) -> Decisions:
    """Basic plan: everything stays except stutters ("o o", "é é") and anonymity hits."""
    stutter = {a["i"] for a, b in zip(words, words[1:])
               if _normal(a["text"]) == _normal(b["text"]) and len(_normal(a["text"])) <= 4}
    marked = {i for h in hits for i in range(h["first"], h["last"] + 1)}
    cuts = [Cut(first=i, last=i, category="stutter", by="code") for i in sorted(stutter - marked)]
    cuts += [Cut(first=h["first"], last=h["last"], category="anonymity", by="code") for h in hits]
    keeps = cutter.keeps_from({w["i"] for w in words} - stutter - marked)
    return Decisions(keeps=keeps, cuts=sorted(cuts, key=lambda c: c.first),
                     summary=f"No-AI plan at {datetime.now():%Y-%m-%d %H:%M}: "
                             f"{len(stutter | marked)} words cut.")


def _normal(t: str) -> str:
    return re.sub(r"\W+", "", t.lower())


def clamp_indices(dec: Decisions, total: int) -> Decisions:
    """Pull indices back inside the transcript instead of failing on one wrong number."""
    last = total - 1

    def clamp(x: int) -> int:
        return max(0, min(last, x))

    for item in [*dec.keeps, *dec.moments, *([dec.hook] if dec.hook else [])]:
        a, b = clamp(item.first), clamp(item.last)
        if (a, b) != (item.first, item.last):
            warn(f"Index {item.first}-{item.last} outside the transcript; adjusted to {a}-{b}.")
        item.first, item.last = min(a, b), max(a, b)
    return dec
