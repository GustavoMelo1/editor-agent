"""Inputs the bots share: the transcript as the AI sees it, and the channel's style files."""

from __future__ import annotations

import json

from editor.core import AUDIO_EXT, IDENTITY, MUSIC, RULES, SFX, TECHNIQUES, read_text, timestamp

VISIBLE_PAUSE = 0.7  # pauses longer than this are shown to the AI


def transcript_for_ai(words: list[dict], sentences: list[dict], clips: list[dict] | None = None) -> str:
    """Sentence-numbered, word-indexed transcript:  s3 (00:12) [40]Bah [41]mano ...

    With several clips, a "=== clip n ===" line marks where each one starts (clips with no speech show up
    as an empty clip, so the AI knows they exist)."""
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
        lines.append(f"s{k} ({timestamp(s['start'])}) " + " ".join(parts))
    lines += [_clip_line(c, True) for c in pending]
    return "\n".join(lines)


def _clip_line(c: dict, silent: bool) -> str:
    return f"=== clip {c['n']} ({timestamp(c['start'])}, {c['end'] - c['start']:.0f}s)" + (" — no speech ===" if silent else " ===")


def kept_transcript(words: list[dict], kept: set[int], indexed: bool = True) -> str:
    """Only the speech that stays, one line per continuous stretch ("…" marks a cut)."""
    lines, line = [], []
    for w in words:
        if w["i"] in kept:
            line.append(f"[{w['i']}]{w['text']}" if indexed else w["text"])
        elif line:
            lines.append(" ".join(line))
            line = []
    if line:
        lines.append(" ".join(line))
    return "\n…\n".join(lines)


COMPILATION = """
# This video is a COMPILATION of {n} clips recorded separately (a "vivências" edit), joined in recording order
The transcript marks each clip with "=== clip n ===". Edit it as one story, not as {n} separate videos:
- Every clip was chosen by the creator. Clips with no speech are shots (landscape, action, ambience) that an
  audio detector keeps separately — do not try to keep or cut them.
- Speech inside a clip follows the normal rules (retakes, false starts, filler).
- The hook should be the strongest moment of the whole trip/day, not necessarily from the first clip.
- Keep the clip order (it is the order things happened).
"""


def folders_with_sound(kind: str) -> list[str]:
    """Only offer the AI categories that have at least one audio file."""
    base = {"sfx": SFX, "music": MUSIC}[kind]
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir()
                  if p.is_dir() and any(f.suffix.lower() in AUDIO_EXT for f in p.iterdir()))


def identity_and_rules() -> str:
    identity = read_text(IDENTITY, "(identity not written yet — Phase 2)")
    rules = read_text(RULES, "(no learned rules yet)")
    return f"""# Editing identity
{identity}

# Learned rules (from the creator's corrections; these win over everything else)
{rules}
"""


def techniques() -> str:
    return "# Techniques measured from reference channels\n" + \
        read_text(TECHNIQUES, "(techniques not generated yet — Phase 1)") + "\n"


def density(fmt: str, pacing: dict) -> str:
    keys = [k for k in pacing if k.endswith("_per_min")]
    return (f"# Format: {fmt}\nTarget density per minute of final video:\n"
            + json.dumps({k: pacing[k] for k in keys}, ensure_ascii=False, indent=2) + "\n")
