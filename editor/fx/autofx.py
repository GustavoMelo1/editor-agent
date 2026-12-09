"""Automatic sound effects on top of the plan's own moments.

The AI places sfx when it has a reason; this adds the "editor reflex" ones it usually skips:
text entering → pop, punch → impact, chapter → whoosh, end of the hook teaser → whoosh.
Never stacks on an sfx that is already there (±0.5 s) and never goes over the format's sfx_per_min.
Configure in intensity.json: "auto_sfx" (common, the mapping) and per format "auto_sfx": false to turn it off.
"""

from __future__ import annotations

from editor.ai.plan import Segment

PRIORITY = ("hook_end", "chapter", "punch", "text")  # what survives first when the density cap bites
LEAD_S = {"whoosh": 0.25}  # a whoosh starts slightly before the thing it introduces


def add_auto_sfx(out_moments: list[dict], segs: list[Segment], pacing: dict, available: list[str]) -> list[dict]:
    mapping = pacing.get("auto_sfx", {})
    if not mapping or pacing.get("auto_sfx_enabled", True) is False:
        return out_moments
    duration = sum(s.duration for s in segs)
    cap = int(pacing.get("sfx_per_min", 2) * max(duration, 1) / 60 + 0.5)
    existing = [m for m in out_moments if m["kind"] == "sfx"]

    candidates = []
    for m in out_moments:
        category = mapping.get(m["kind"])
        if category:
            candidates.append((m["kind"], category, m["start"]))
    hook_segs = [s for s in segs if s.kind == "hook"]
    if hook_segs and mapping.get("hook_end"):
        end = hook_segs[-1].output_start + hook_segs[-1].duration
        candidates.append(("hook_end", mapping["hook_end"], end))

    added = []
    for kind, category, at in sorted(candidates, key=lambda c: (PRIORITY.index(c[0]) if c[0] in PRIORITY else 99, c[2])):
        if category not in available or len(existing) + len(added) >= cap:
            continue
        start = max(0.0, at - LEAD_S.get(category, 0.0))
        if any(abs(start - x["start"]) < 0.5 for x in existing + added):
            continue
        added.append({"kind": "sfx", "start": round(start, 3), "end": round(start + 0.6, 3), "text": "",
                      "detail": category, "technique": f"auto ({kind})"})
    return sorted(out_moments + added, key=lambda x: x["start"])
