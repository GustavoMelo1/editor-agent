"""Cutter bot: decides keep or cut for EVERY sentence, with a category and a reason.

Owns: decisions.keeps, decisions.cuts, decisions.hook, decisions.flags, decisions.summary.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel

from editor.ai.bots import base
from editor.ai.bots.common import COMPILATION, identity_and_rules, transcript_for_ai
from editor.ai.plan import Cut, CutCategory, Flag, Hook, Keep
from editor.core import warn


class InnerCut(BaseModel):
    first: int
    last: int
    category: CutCategory = "other"
    reason: str = ""


class SentenceDecision(BaseModel):
    s: int
    action: Literal["keep", "cut"]
    category: Optional[CutCategory] = None
    reason: str = ""
    inner_cuts: list[InnerCut] = []


class CutterReply(BaseModel):
    sentences: list[SentenceDecision]
    hook: Optional[Hook] = None
    flags: list[Flag] = []
    summary: str = ""


class CutterResult(BaseModel):
    keeps: list[Keep]
    cuts: list[Cut] = []
    hook: Optional[Hook] = None
    flags: list[Flag] = []
    summary: str = ""


def run(words: list[dict], sentences: list[dict], fmt: str, pacing: dict, clips: list[dict] | None,
        log_path: Path | None) -> tuple[CutterResult, dict]:
    user = (identity_and_rules()
            + f"\n# Format: {fmt}\nFiller policy: {pacing.get('filler_policy', 'cut retakes and dead air')}\n"
            + (COMPILATION.format(n=len(clips)) if clips and len(clips) > 1 else "")
            + f"\n# Transcript ({len(sentences)} sentences s0 to s{len(sentences) - 1}, "
              f"{len(words)} words [0] to [{len(words) - 1}])\n"
            + transcript_for_ai(words, sentences, clips if clips and len(clips) > 1 else None))
    reply, meta = base.call("cutter", user, CutterReply, log_path)
    return to_result(reply, words, sentences), meta


def to_result(reply: CutterReply, words: list[dict], sentences: list[dict]) -> CutterResult:
    """Sentence decisions → contiguous keeps (by word index) + a cut list that explains every removed word."""
    total = len(words)
    by_s = {d.s: d for d in reply.sentences if 0 <= d.s < len(sentences)}
    kept: set[int] = set()
    cuts: list[Cut] = []
    flags = [f for f in reply.flags if 0 <= f.word < total]

    for k, s in enumerate(sentences):
        d = by_s.get(k)
        span = range(s["first"], s["last"] + 1)
        if d is None:  # silence from the bot = keep, but someone should look
            kept.update(span)
            flags.append(Flag(word=s["first"], note=f"o cortador não decidiu a frase s{k}; ficou no vídeo"))
            continue
        if d.action == "cut":
            cuts.append(Cut(first=s["first"], last=s["last"], category=d.category or "other", reason=d.reason))
            continue
        kept.update(span)
        for c in d.inner_cuts:
            a, b = max(c.first, s["first"]), min(c.last, s["last"])
            if a > b:
                warn(f"Cutter: inner cut {c.first}-{c.last} is outside sentence s{k}; ignored.")
                continue
            kept.difference_update(range(a, b + 1))
            cuts.append(Cut(first=a, last=b, category=c.category, reason=c.reason))

    hook = reply.hook
    if hook and not (0 <= hook.first <= hook.last < total):
        warn(f"Cutter: hook {hook.first}-{hook.last} is outside the transcript; dropped.")
        hook = None
    return CutterResult(keeps=keeps_from(kept), cuts=sorted(cuts, key=lambda c: c.first), hook=hook,
                        flags=flags, summary=reply.summary)


def keeps_from(kept: set[int], reason: str = "speech") -> list[Keep]:
    """A set of word indices → one Keep per run of consecutive indices."""
    keeps: list[Keep] = []
    for i in sorted(kept):
        if keeps and i == keeps[-1].last + 1:
            keeps[-1].last = i
        else:
            keeps.append(Keep(first=i, last=i, reason=reason))
    return keeps
