"""Effects bot (retention): what happens on top of the speech that stays.

Owns: decisions.moments, decisions.music. It only sees the kept speech, so it cannot place an
effect on a word that was cut; the code still drops any moment that lands outside the kept words.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from editor.ai.bots import base
from editor.ai.bots.common import density, folders_with_sound, identity_and_rules, kept_transcript, techniques
from editor.ai.plan import Moment, Music
from editor.core import warn


class EffectsReply(BaseModel):
    moments: list[Moment] = []
    music: Optional[Music] = None


def run(words: list[dict], kept: set[int], fmt: str, pacing: dict, compilation: bool,
        log_path: Path | None) -> tuple[EffectsReply, dict]:
    sfx, music = folders_with_sound("sfx"), folders_with_sound("music")
    user = (identity_and_rules() + "\n" + techniques() + "\n" + density(fmt, pacing)
            + (f"\nThis video is a compilation of clips ({'vivências' if fmt == 'vlog' else fmt}): "
               "use `chapter` when the place or the day changes.\n" if compilation else "")
            + f"\nAvailable sfx categories: {', '.join(sfx) or '(none yet — do not add sfx)'}"
            + f"\nAvailable music moods: {', '.join(music) or '(none yet — music = null)'}\n"
            + "\n# Speech that stays (word indices; … marks a cut)\n" + kept_transcript(words, kept))
    reply, meta = base.call("effects", user, EffectsReply, log_path)
    return clean(reply, kept, sfx, music), meta


def clean(reply: EffectsReply, kept: set[int], sfx: list[str], music: list[str]) -> EffectsReply:
    moments = []
    for m in reply.moments:
        if m.first > m.last or not any(i in kept for i in range(m.first, m.last + 1)):
            warn(f"Effects: {m.kind} on words {m.first}-{m.last} is not on kept speech; dropped.")
            continue
        if m.kind == "sfx" and m.detail not in sfx:
            warn(f"Effects: sfx category '{m.detail}' does not exist; dropped.")
            continue
        moments.append(m)
    mus = reply.music if reply.music and reply.music.mood in music else None
    if reply.music and not mus:
        warn(f"Effects: music mood '{reply.music.mood}' does not exist; no music.")
    return EffectsReply(moments=moments, music=mus)
