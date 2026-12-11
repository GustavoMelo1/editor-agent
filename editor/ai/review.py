"""Block 4 — Review: whatever you fix by hand becomes a new rule.

Two parts:
- `write_review`: writes review.md before rendering (cut text struck through, moments, flags).
- `learn`: compares the AI's plan (plan_original.json) with what you left (plan.json)
  + your notes (notes.md) and proposes general rules for style/rules.md.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from editor.core import RULES, ask_json, log, read_json, read_text, timestamp, warn
from editor.video.cuts import simulate_pauses
from editor.ai.plan import Decisions, Plan

RULES_HEADER = ("# Learned rules\n\nEach rule came from one of your corrections. "
                "The planner reads this file before every plan, and it wins over identity and techniques.\n")


def kept_indices(dec: Decisions) -> set[int]:
    kept = set()
    for k in dec.keeps:
        kept.update(range(k.first, k.last + 1))
    return kept


def heard_indices(dec: Decisions) -> set[int]:
    """Every word that plays in the video: the kept speech plus the hook. This is what a leak check looks at."""
    hook = range(dec.hook.first, dec.hook.last + 1) if dec.hook else ()
    return kept_indices(dec) | set(hook)


def _ranges(indices: list[int]) -> list[tuple[int, int]]:
    ranges = []
    for i in sorted(indices):
        if ranges and i == ranges[-1][1] + 1:
            ranges[-1][1] = i
        else:
            ranges.append([i, i])
    return [tuple(r) for r in ranges]


def _text(words: list[dict], first: int, last: int) -> str:
    return " ".join(w["text"] for w in words[first:last + 1])


def _why(dec: Decisions, first: int, last: int) -> tuple[str, str]:
    """The cut entries that explain a removed stretch: ("category: reason", "bot")."""
    found = [c for c in dec.cuts if c.first <= last and c.last >= first]
    if not found:
        return "—", "hand / plan.json"  # removed by editing keeps, with no cut entry
    why = "; ".join(f"{c.category}: {c.reason}" if c.reason else c.category for c in found)
    return why[:160].replace("|", "/"), ", ".join(sorted({c.by for c in found}))


def write_review(plan: Plan, words: list[dict], out_moments: list[dict], pacing: dict, target: Path) -> Path:
    dec = plan.decisions
    kept = kept_indices(dec)
    removed = _ranges([w["i"] for w in words if w["i"] not in kept])

    md = [f"# Review — {plan.video} ({plan.format})", ""]
    md.append(f"- Raw: **{timestamp(plan.source_duration)}** → edited: **{timestamp(plan.final_duration)}** "
              f"({len(plan.segments)} pieces, plan by `{plan.model}`)")
    md.append(f"- AI summary: {dec.summary or '—'}")
    if plan.bots:
        md.append("- Bots: " + ", ".join(f"{b} v{m.get('version')} ({m.get('model')})" for b, m in plan.bots.items()))
    pack = dec.packaging
    if pack.titles:
        md.append("- Suggested titles: " + " · ".join(pack.titles))
    if pack.thumbnail_text:
        md.append(f"- Thumbnail text: {pack.thumbnail_text}")
    if pack.description:
        md.append("- Description: " + pack.description.replace("\n", " / "))
    if plan.anonymity:
        md.append(f"- ⚠ Anonymity: {len(plan.anonymity)} hit(s) found in the speech — see below.")
    md.append("")

    if dec.hook:
        h = dec.hook
        md += ["## Hook (opens the video)", f"> {_text(words, h.first, h.last)}", f"Reason: {h.reason}", ""]

    md += ["## Text (struck through = cut)", ""]
    cut_at = {first: last for first, last in removed}
    i, line = 0, []
    while i < len(words):
        if i in cut_at:
            line.append(f"~~{_text(words, i, cut_at[i])}~~")
            i = cut_at[i] + 1
        else:
            line.append(words[i]["text"])
            i += 1
    md += [" ".join(line), ""]

    md += ["## Cuts", "", "| Where (raw) | What was removed | Why | By |", "|---|---|---|---|"]
    for first, last in removed:
        why = _why(dec, first, last)
        md.append(f"| {timestamp(words[first]['start'])} | {_text(words, first, last)[:120]} "
                  f"| {why[0]} | {why[1]} |")
    md.append("")

    if out_moments:
        md += ["## Moments", "", "| When (edited) | Kind | What | Technique |", "|---|---|---|---|"]
        for m in out_moments:
            md.append(f"| {timestamp(m['start'])} | {m['kind']} | {(m['text'] or m['detail'])[:80]} | {m['technique']} |")
        md.append("")

    if dec.flags:
        md += ["## Flags (the AI was unsure)", ""]
        for f in dec.flags:
            w = words[f.word] if 0 <= f.word < len(words) else None
            md.append(f"- [{timestamp(w['start']) if w else '?'}] word {f.word}: {f.note}")
        md.append("")

    if plan.clips:
        spans = [(a.start, a.end) for a in dec.action_keeps]
        md += [f"## Clips ({len(plan.clips)} joined in order)", "",
               "| Clip | Where (joined raw) | Length | Speech kept | Silent shots kept |", "|---|---|---|---|---|"]
        for c in plan.clips:
            said = sum(1 for w in words if c["start"] <= w["start"] < c["end"] and w["i"] in kept)
            shots = sum(max(0.0, min(b, c["end"]) - max(a, c["start"])) for a, b in spans)
            flag = " ⚠ nothing kept" if not said and shots < 0.5 else ""
            md.append(f"| {c['n']} | {timestamp(c['start'])} | {c['end'] - c['start']:.0f} s "
                      f"| {said} words | {shots:.1f} s{flag} |")
        md.append("")

    if plan.silent_stretches:
        md += ["## Stretches without speech (check them)", "",
               "Kept parts are `decisions.action_keeps` in plan.json (seconds of the raw video): "
               "edit, delete or add entries, then `--resume`.", "",
               "| Raw stretch | Length | Mode | Kept |", "|---|---|---|---|"]
        for r in plan.silent_stretches:
            kept = ", ".join(f"{timestamp(a)}–{timestamp(b)}" for a, b in r["kept"]) or "nothing"
            md.append(f"| {timestamp(r['start'])}–{timestamp(r['end'])} | {r['end'] - r['start']:.0f} s "
                      f"| {r['mode']} | {kept} ({r['kept_s']} s) |")
        md.append("")

    if plan.anonymity:
        md += ["## Anonymity", ""]
        heard = heard_indices(dec)
        for a in plan.anonymity:
            status = "STILL IN THE VIDEO" if any(i in heard for i in range(a["first"], a["last"] + 1)) else "cut"
            note = f" ({a['reason']})" if a.get("reason") else ""
            md.append(f"- [{timestamp(a['start'])}] \"{a['term']}\"{note} — {status}")
        md.append("")

    md += ["## What if the max pause were different?", "", "| max_pause | cuts | saves |", "|---|---|---|"]
    for s in simulate_pauses(words, kept=pacing.get("pause_kept", 0.3)):
        current = " ← current" if abs(s["max_pause"] - pacing.get("max_pause", 0)) < 1e-6 else ""
        md.append(f"| {s['max_pause']} s{current} | {s['cuts']} | {s['saves_s']} s |")
    md += ["", "---",
           "To change it: edit `plan.json` (only the `decisions` part) and run again with `--resume`.",
           "After publishing, write what you thought in `notes.md` and run `python agent.py review <this folder>`."]
    target.write_text("\n".join(md), encoding="utf-8")
    return target


# ---------- learning from corrections ----------

SYSTEM_RULES = """You help a creator teach their automatic video editor.
You receive what the AI had decided, what the creator changed by hand, and the creator's notes.
Turn that into GENERAL RULES that apply to future videos — never rules about this video
("at 3:12 cut X" is useless; "do not cut a short joke right after an explanation" is useful).
If a change looks like a one-off, it does not become a rule. One good rule beats five weak ones.
Write the rules in Brazilian Portuguese (the creator reads them).
Reply only with JSON: {"rules": [{"rule": "...", "format": "all|gameplay|tech|vlog", "why": "...", "example": "short real excerpt"}]}"""


def differences(original: Plan, final: Plan, words: list[dict]) -> dict:
    a, b = kept_indices(original.decisions), kept_indices(final.decisions)
    restored = [_text(words, f, l) for f, l in _ranges(list(b - a))]
    removed = [_text(words, f, l) for f, l in _ranges(list(a - b))]

    def key(m):
        return (m.kind, m.first)

    def spans(d):
        return {(round(x.start, 1), round(x.end, 1)) for x in d.action_keeps}

    action_added = sorted(spans(final.decisions) - spans(original.decisions))
    action_removed = sorted(spans(original.decisions) - spans(final.decisions))
    mo = {key(m): m for m in original.decisions.moments}
    mf = {key(m): m for m in final.decisions.moments}
    dropped = [mo[k].model_dump() | {"speech": _text(words, mo[k].first, mo[k].last)} for k in mo.keys() - mf.keys()]
    added = [mf[k].model_dump() | {"speech": _text(words, mf[k].first, mf[k].last)} for k in mf.keys() - mo.keys()]
    changed = [{"before": mo[k].model_dump(), "after": mf[k].model_dump()} for k in mo.keys() & mf.keys() if mo[k] != mf[k]]

    def dump(x):
        return x.model_dump() if x else None

    return {
        "format": final.format,
        "speech_you_kept_that_ai_cut": restored,
        "speech_you_cut_that_ai_kept": removed,
        "moments_removed": dropped,
        "moments_added": added,
        "moments_changed": changed,
        "action_keeps_you_added_s": action_added,
        "action_keeps_you_removed_s": action_removed,
        "hook": {"before": dump(original.decisions.hook), "after": dump(final.decisions.hook)},
        "music": {"before": dump(original.decisions.music), "after": dump(final.decisions.music)},
    }


def learn(folder: Path, no_ai: bool = False, accept_all: bool = False) -> None:
    folder = Path(folder)
    original_p, final_p = folder / "plan_original.json", folder / "plan.json"
    if not original_p.exists() or not final_p.exists():
        raise SystemExit(f"Need plan_original.json and plan.json in {folder}.")
    original, final = Plan.model_validate(read_json(original_p)), Plan.model_validate(read_json(final_p))
    words = read_json(folder / "work" / "transcript.json")["words"]
    notes = read_text(folder / "notes.md").strip()

    diff = differences(original, final, words)
    (folder / "differences.json").write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    changed = (any(diff[k] for k in diff if k.startswith(("speech_", "moments_", "action_")))
               or diff["hook"]["before"] != diff["hook"]["after"]
               or diff["music"]["before"] != diff["music"]["after"])
    if not changed and not notes:
        log("You did not change the plan and there is no notes.md — nothing to learn. Good sign.")
        return
    log(f"Differences saved to {folder / 'differences.json'}.")
    if no_ai:
        log("No AI: read differences.json and write the rules into style/rules.md yourself.")
        return

    user = (f"# Existing rules (do not repeat)\n{read_text(RULES)}\n\n"
            f"# What changed\n{json.dumps(diff, ensure_ascii=False, indent=2)}\n\n"
            f"# Creator's notes\n{notes or '(no notes)'}")
    proposals = ask_json(SYSTEM_RULES, user, effort="medium").get("rules", [])
    if not proposals:
        log("The AI found no general rule in these changes.")
        return

    accepted = []
    for r in proposals:
        print(f"\n[{r.get('format', 'all')}] {r['rule']}\n  why: {r.get('why', '')}\n  e.g.: {r.get('example', '')}")
        if accept_all or input("Keep this rule? [y/N] ").strip().lower().startswith(("y", "s")):
            accepted.append(r)
    if not accepted:
        log("No rule kept.")
        return

    rules_p = RULES
    text = read_text(rules_p, RULES_HEADER).rstrip() + f"\n\n## {date.today():%Y-%m-%d} — {final.video}\n"
    for r in accepted:
        text += f"- **[{r.get('format', 'all')}]** {r['rule']} _(why: {r.get('why', '')}; e.g.: \"{r.get('example', '')}\")_\n"
    rules_p.write_text(text, encoding="utf-8")
    log(f"{len(accepted)} new rule(s) in style/rules.md.")
    if len(accepted) < len(proposals):
        warn(f"{len(proposals) - len(accepted)} proposal(s) discarded.")
