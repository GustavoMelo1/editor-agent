"""Stage 4 — Planner: reads identity + rules + transcript and writes the plan's decisions.

The AI only decides by WORD INDEX. Timing, padding, frames and jump-cut zoom are
computed afterwards in editor/video/cuts.py.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from pydantic import ValidationError

from editor.core import AUDIO_EXT, IDENTITY, MUSIC, RULES, SFX, TECHNIQUES, ask_json, log, model, read_text, timestamp, warn
from editor.ai.plan import Decisions, Keep

VISIBLE_PAUSE = 0.7  # pauses longer than this are shown to the AI

SYSTEM = """You are the video editor for an anonymous Brazilian YouTube channel (tech, gameplay and vlog).
You receive the raw video's transcript, word by word, each word tagged with an index [n].
The speech is in Brazilian Portuguese. Everything the audience sees (on-screen text, titles,
chapter names, character lines) must be written in Brazilian Portuguese, in the creator's voice.
Internal fields (reason, note, summary, detail) may be in Portuguese too, so the creator can read them.

You decide WHAT stays and WHAT happens on top of the speech. A script computes where each cut lands,
so never write times in seconds: only word indices. Long stretches without speech (gameplay with no
commentary, B-roll) are handled by a separate audio detector — do not try to keep or cut them.

How to decide what stays:
1. Read everything as a story before deciding.
2. Retake: keep the best complete take (almost always the last). Cut the cue too ("pera, de novo").
3. False start: cut the abandoned sentence and the restart cue.
4. Note to the editor spoken during recording ("aqui entra o print"): cut it and turn it into a `note` or `broll` moment.
5. Keep the creator's voice: jokes, asides, laughs, a dramatic pause before a conclusion.
6. Long pauses are NOT your job: give the whole thought as one keep; the script shortens pauses.
7. Keep the recorded order. Only exception: the `hook`, repeated at the start as a teaser.
8. When in doubt, KEEP it and add a `flag`. A wrong cut is invisible; a flag costs 5 seconds to check.
9. Filler (long intro, "antes de começar...", repeating what was said): cut according to the format's filler_policy.
10. Anything that identifies the creator (name, email, employer, university) ALWAYS leaves the video.

Moments (all by word index):
- punch: strong zoom only on the punchline (conclusion, twist, strong opinion). Few — see density.
- text: short on-screen text (max 6 words), reinforces the idea, does not repeat the caption.
- sfx: sound effect on a joke, reveal or transition; `detail` = a category from the available list.
- broll: where a supporting image fits; `detail` = what to show, concretely (a screenshot of what, from where).
- character: mascot scene; `detail` = pose/expression, `text` = what it says/thinks.
- chapter: chapter start, `text` = short name.
- note: a note for the creator to review.
Each moment names the `technique` from the techniques list or identity that justifies it ("" for basic rules).
Titles: up to 3 options, max 70 characters each.

Reply ONLY with a JSON object matching the schema, with no commentary outside it."""


def transcript_for_ai(words: list[dict], sentences: list[dict], clips: list[dict] | None = None) -> str:
    """Word-indexed transcript. With several clips, a "=== clip n ===" line marks where each one starts
    (clips with no speech show up as an empty clip, so the AI knows they exist)."""
    lines = []
    pending = list(clips or [])
    for k, s in enumerate(sentences):
        new_clip = False
        while pending and pending[0]["start"] <= s["start"] + 0.01:
            c = pending.pop(0)
            silent = bool(pending) and pending[0]["start"] <= s["start"] + 0.01
            lines.append(_clip_line(c, silent))
            new_clip = new_clip or not silent
        if k and not new_clip and s["start"] - sentences[k - 1]["end"] > VISIBLE_PAUSE:
            lines.append(f"(pause {s['start'] - sentences[k - 1]['end']:.1f}s)")
        parts = [f"[{w['i']}]{w['text']}" for w in words[s["first"]:s["last"] + 1]]
        lines.append(f"({timestamp(s['start'])}) " + " ".join(parts))
    lines += [_clip_line(c, True) for c in pending]
    return "\n".join(lines)


def _clip_line(c: dict, silent: bool) -> str:
    return f"=== clip {c['n']} ({timestamp(c['start'])}, {c['end'] - c['start']:.0f}s)" + (" — no speech ===" if silent else " ===")


COMPILATION = """
# This video is a COMPILATION of {n} clips recorded separately (a "vivências" edit), joined in recording order
The transcript marks each clip with "=== clip n ===". Edit it as one story, not as {n} separate videos:
- Every clip was chosen by the creator. Clips with no speech are shots (landscape, action, ambience) that an
  audio detector keeps separately — do not try to keep or cut them, but you may place moments on the speech around them.
- Speech inside a clip follows the normal rules (retakes, false starts, filler).
- The hook should be the strongest moment of the whole trip/day, not necessarily from the first clip.
- Use `chapter` moments when the place or the day changes (short names), and pick a `music` mood that fits the whole.
- Keep the clip order (it is the order things happened).
"""


def folders_with_sound(kind: str) -> list[str]:
    """Only offer the AI categories that have at least one audio file."""
    base = {"sfx": SFX, "music": MUSIC}[kind]
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir()
                  if p.is_dir() and any(f.suffix.lower() in AUDIO_EXT for f in p.iterdir()))


def _context(fmt: str, pacing: dict, sfx: list[str], music: list[str]) -> str:
    identity = read_text(IDENTITY, "(identity not written yet — Phase 2)")
    rules = read_text(RULES, "(no learned rules yet)")
    techniques = read_text(TECHNIQUES, "(techniques not generated yet — Phase 1)")
    return f"""# Editing identity
{identity}

# Rules learned from the creator's corrections (these win over everything else)
{rules}

# Techniques measured from reference channels
{techniques}

# Format of this video: {fmt}
Intensity and target density (per minute of final video):
{json.dumps(pacing, ensure_ascii=False, indent=2)}

Available sfx categories: {", ".join(sfx) or "(none yet — do not add sfx)"}
Available music moods: {", ".join(music) or "(none yet — music = null)"}
"""


def make_plan(words: list[dict], sentences: list[dict], fmt: str, pacing: dict,
              anonymity_hits: list[dict], no_ai: bool = False,
              clips: list[dict] | None = None) -> tuple[Decisions, str]:
    """Return (decisions, model used)."""
    if no_ai or not words:
        log("No AI: keeping all the speech and removing only obvious stutters.")
        return plan_without_ai(words, anonymity_hits), "no-ai"

    user = (
        _context(fmt, pacing, folders_with_sound("sfx"), folders_with_sound("music"))
        + (COMPILATION.format(n=len(clips)) if clips and len(clips) > 1 else "")
        + "\n# Stretches that identify the creator (MUST be cut)\n"
        + (json.dumps(anonymity_hits, ensure_ascii=False) if anonymity_hits else "none")
        + f"\n\n# Transcript ({len(words)} words, indices 0 to {len(words) - 1})\n"
        + transcript_for_ai(words, sentences, clips if clips and len(clips) > 1 else None)
        + "\n\n# Reply schema\n"
        + json.dumps(Decisions.model_json_schema(), ensure_ascii=False)
    )

    log(f"Asking the AI for the plan ({model()}).")
    raw = ask_json(SYSTEM, user, effort="high")
    try:
        dec = Decisions.model_validate(raw)
    except ValidationError as err:
        warn("The plan came back in the wrong shape; asking again with the error.")
        raw = ask_json(SYSTEM, user + f"\n\nYour previous reply failed validation:\n{err}\nFix it.")
        dec = Decisions.model_validate(raw)
    return clamp_indices(dec, len(words)), model()


def plan_without_ai(words: list[dict], hits: list[dict]) -> Decisions:
    """Basic plan: everything stays except stutters ("o o", "é é") and anonymity hits."""
    cut = set()
    for a, b in zip(words, words[1:]):
        if _normal(a["text"]) == _normal(b["text"]) and len(_normal(a["text"])) <= 4:
            cut.add(a["i"])
    for h in hits:
        cut.update(range(h["first"], h["last"] + 1))

    keeps, start = [], None
    for w in words:
        if w["i"] in cut:
            if start is not None:
                keeps.append(Keep(first=start, last=w["i"] - 1, reason="speech"))
                start = None
        elif start is None:
            start = w["i"]
    if start is not None:
        keeps.append(Keep(first=start, last=words[-1]["i"], reason="speech"))
    return Decisions(keeps=keeps, summary=f"No-AI plan at {datetime.now():%Y-%m-%d %H:%M}: {len(cut)} words cut.")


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
