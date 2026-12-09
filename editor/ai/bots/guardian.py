"""Guardian bot: marks speech that could identify the creator. It edits nothing.

Owns: Plan.anonymity. Two sources, merged:
- the term list in style/anonymity.json (editor/anonymity.py, plain code, always runs, never sent to the AI);
- the AI, which catches what the list does not know (a coworker's name, a client, a street).
The orchestrator then removes every marked word from the keeps, whatever the cutter decided.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from editor.ai.bots import base
from editor.ai.bots.common import transcript_for_ai
from editor.core import warn

Category = Literal["name", "email", "phone", "document", "employer", "school", "address", "other"]


class Hit(BaseModel):
    first: int
    last: int
    category: Category = "other"
    reason: str = ""


class GuardianReply(BaseModel):
    hits: list[Hit] = []


def run(words: list[dict], sentences: list[dict], log_path: Path | None) -> tuple[list[dict], dict]:
    user = (f"# Transcript ({len(words)} words, [0] to [{len(words) - 1}])\n"
            + transcript_for_ai(words, sentences))
    reply, meta = base.call("guardian", user, GuardianReply, log_path)
    return to_hits(reply, words), meta


def to_hits(reply: GuardianReply, words: list[dict]) -> list[dict]:
    """Same shape as editor/anonymity.find, so review.md and the leak check treat both alike.
    `term` is the category, never the sensitive word itself."""
    hits = []
    for h in reply.hits:
        a, b = max(0, h.first), min(len(words) - 1, h.last)
        if a > b:
            warn(f"Guardian: mark {h.first}-{h.last} is outside the transcript; ignored.")
            continue
        hits.append({"first": a, "last": b, "term": h.category, "start": words[a]["start"],
                     "source": "ai", "reason": h.reason})
    return hits


def merge(listed: list[dict], found: list[dict]) -> list[dict]:
    """Hits from the term list + hits from the AI, without duplicates."""
    out = [{**h, "source": h.get("source", "list")} for h in listed]
    for h in found:
        if not any(o["first"] <= h["first"] and h["last"] <= o["last"] for o in out):
            out.append(h)
    return sorted(out, key=lambda h: h["first"])
