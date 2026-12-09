"""Packaging bot: titles, thumbnail text and description. Runs on a cheaper model (see prompts/packaging.md).

Owns: decisions.packaging.
"""

from __future__ import annotations

from pathlib import Path

from editor.ai.bots import base
from editor.ai.bots.common import identity_and_rules, kept_transcript
from editor.ai.plan import Packaging

MAX_TITLE = 70
MAX_THUMB_WORDS = 4


def run(words: list[dict], kept: set[int], fmt: str, log_path: Path | None) -> tuple[Packaging, dict]:
    user = (identity_and_rules() + f"\n# Format: {fmt}\n"
            + "\n# Speech that stays in the edited video\n" + kept_transcript(words, kept, indexed=False))
    reply, meta = base.call("packaging", user, Packaging, log_path)
    return clean(reply), meta


def clean(p: Packaging) -> Packaging:
    titles = [t.strip() for t in p.titles if t.strip()][:3]
    titles = [t if len(t) <= MAX_TITLE else t[:MAX_TITLE - 1].rstrip() + "…" for t in titles]
    thumb = " ".join(p.thumbnail_text.split()[:MAX_THUMB_WORDS])
    return Packaging(titles=titles, thumbnail_text=thumb, description=p.description.strip())
