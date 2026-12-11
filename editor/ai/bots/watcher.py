"""Watcher bot ("olheiro"): looks at a reference video and explains how it WORKS.

Owns: nothing in plan.json. It writes the measurements and the pictures of one reference (references/measurements/visual/,
git-ignored: to look at, never to use in a video) and a draft entry in style/inspiration.md. No other bot reads either of them: a technique only reaches the videos
after the creator approves it and it moves to style/identity.md. A reference explains; it is never a recipe to copy.

Runs inside `agent.py learn` and `agent.py inbox`, BEFORE the reference is deleted. `watch` says whether the video
may be deleted: no when the AI failed or was skipped, so it can still be watched later.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from editor.ai.bots import base
from editor.core import MEASUREMENTS, STYLE, log, probe_video, read_json, warn, write_json

VISUAL = MEASUREMENTS / "visual"
INSPIRATION = STYLE / "inspiration.md"
COPIED_WORDS = 5  # this many words in a row from the reference's speech = a copied line

Scene = Literal["face", "screen", "gameplay", "broll", "meme", "animation", "screenshot", "other", "cannot_see"]
TextKind = Literal["caption", "title", "number", "label", "arrow", "emoji"]
Entry = Literal["none", "already_there", "pop", "slide", "fade", "typed", "counts", "cannot_see"]
Effect = Literal["none", "zoom", "text", "counter", "flash", "meme_cut", "particles", "morph", "freeze",
                 "split_screen", "cannot_see"]
Role = Literal["hook", "context", "explain", "question", "turn", "payoff", "close"]
ROLE_PT = {"hook": "prender", "context": "situar", "explain": "explicar", "question": "abrir dúvida",
           "turn": "virar", "payoff": "entregar", "close": "fechar"}


class Row(BaseModel):
    n: int
    scene: Scene
    text: list[TextKind] = []
    text_entry: Entry = "none"
    effect: Effect = "none"


class Stretch(BaseModel):
    start: float
    end: float
    role: Role
    speech: str = Field("", description="What the speech DOES (asks, jokes, explains), never what it says.")
    screen: str = Field("", description="What changes on screen, as a technique.")
    sound: str = ""


class Works(BaseModel):
    at: float
    technique: str
    why: str


class Idea(BaseModel):
    technique: str
    ours: Annotated[list[str], Field(min_length=2, max_length=3)]


class WatcherReply(BaseModel):
    rows: list[Row]
    map: Annotated[list[Stretch], Field(min_length=1)]
    works: Annotated[list[Works], Field(min_length=1, max_length=5)]
    ideas: Annotated[list[Idea], Field(min_length=1, max_length=3)]


def run(numbers: dict, rows: list[dict], lines: list[dict], sheets: list[Path],
        log_path: Path | None) -> tuple[WatcherReply, dict]:
    heard = "\n".join(f"({x['start']}–{x['end']}) {x['text']}" for x in lines) or "(no speech)"
    user = (f"# The whole video in numbers\n{json.dumps(numbers, ensure_ascii=False)}\n"
            f"\n# Rows ({len(rows)})\nEach row is one line of the sheets, left to right in time. Measured in code; "
            "`loud_db` is against the video's usual volume.\n"
            + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
            + f"\n\n# Speech (only for you to understand the video; never repeat it)\n{heard}")
    reply, meta = base.call("watcher", user, WatcherReply, log_path, images=sheets)
    return clean(reply, rows, lines), meta


def clean(reply: WatcherReply, rows: list[dict], lines: list[dict]) -> WatcherReply:
    """Only rows that exist, and no line or @name of the reference in the free text."""
    known = {r["n"] for r in rows}
    reply.rows = [r for r in reply.rows if r.n in known]
    spoken = f" {' '.join(_words(' '.join(x['text'] for x in lines)))} "

    def safe(text: str) -> str:
        w = _words(text)
        if any(f" {' '.join(w[i:i + COPIED_WORDS])} " in spoken for i in range(len(w) - COPIED_WORDS + 1)):
            return "(removido: repetia a fala da referência)"
        return re.sub(r"@\w[\w.]*", "(perfil)", text).strip()

    for s in reply.map:
        s.speech, s.screen, s.sound = safe(s.speech), safe(s.screen), safe(s.sound)
    for x in reply.works:
        x.technique, x.why = safe(x.technique), safe(x.why)
    for i in reply.ideas:
        i.technique, i.ours = safe(i.technique), [safe(o) for o in i.ours]
    return reply


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def watch(video: Path, topic: str, ref: str, cuts: list[float] | None = None, no_ai: bool = False) -> bool:
    """Watch one reference. True = everything is saved and the video may be deleted. Never raises."""
    try:
        return _watch(video, topic, ref, cuts, no_ai)
    except (Exception, SystemExit) as err:  # SystemExit: no way to reach Claude
        warn(f"Watcher: could not watch {ref}: {err} The video stays; run `learn {topic}` to try again.")
        return False


def _watch(video: Path, topic: str, ref: str, cuts: list[float] | None, no_ai: bool) -> bool:
    from editor.montage import look

    target = VISUAL / topic / f"{ref}.json"
    digest = hashlib.sha1(video.read_bytes()).hexdigest()[:12]
    old = read_json(target) if target.exists() else {}
    if old.get("digest") != digest:
        old = {}
    name = ref if re.fullmatch(r"ref\d+", ref) else digest[:6]  # never the file's name: it may carry a @profile
    pictures = VISUAL / topic / name
    done = old.get("ai") and old.get("version") == base.load_prompt("watcher").version
    if done and any(pictures.glob("frame_*.jpg")):
        return True

    if old.get("look"):
        seen = old["look"]
    else:
        log(f"Watcher: measuring {ref}.")
        if cuts is None:
            from editor.montage.references import detect_cuts
            cuts = detect_cuts(video)
        seen = look.look_at(video, probe_video(video)["duration"], cuts)
    numbers = look.summary(seen)
    data = {"digest": digest, "topic": topic, "summary": numbers, "look": seen}
    rows = look.rows_of(seen)
    pictures.mkdir(parents=True, exist_ok=True)
    sheets = look.strips(video, rows, seen["crop"], pictures)
    look.stills(video, rows, seen["crop"], pictures)
    log(f"Watcher: pictures of {name} in {pictures}.")
    if done:
        return True
    write_json(target, data)
    if no_ai:
        log(f"Watcher: {ref} measured without AI; the video stays so it can be watched later.")
        return False

    from editor.video.understand import decode_16k
    samples = decode_16k(video) if probe_video(video)["has_audio"] else look.np.zeros(0, look.np.float32)
    samples = samples[: int(look.MAX_S * 16000)]
    for r, db in zip(rows, look.loudness(samples, rows)):
        t = seen["takes"][r["take"]]
        r.update(movement=t["movement"], jump_zoom=t["jump_zoom"], starts_with=t["transition"], text=t["text"],
                 loud_db=db)
    reply, meta = run(numbers, rows, look.speech(samples), sheets, VISUAL / topic / "log.jsonl")

    with INSPIRATION.open("a", encoding="utf-8") as f:
        f.write(entry(topic, name, numbers, reply))
    write_json(target, {**data, **meta, "ai": reply.model_dump()})
    return True


def entry(topic: str, name: str, numbers: dict, reply: WatcherReply) -> str:
    """The draft for style/inspiration.md, in Portuguese: the creator reads it and decides."""
    def cell(text: str) -> str:
        return text.replace("|", "/").replace("\n", " ")

    def span(a: float, b: float) -> str:
        return f"{a:.0f}" if round(a) == round(b) else f"{a:.0f}–{b:.0f}"

    out = [f"\n### {name} — {topic}, {date.today().isoformat()} (olheiro — rascunho, nada aprovado)\n",
           f"**Números:** {numbers['takes']} takes · {numbers['zooms_per_min']} zooms/min · "
           f"texto em {(numbers['takes_with_text'] or 0):.0%} dos takes\n",
           "**Como o vídeo funciona:**\n", "| Segundo | Função | Fala | Tela | Som |", "|---|---|---|---|---|"]
    out += [f"| {span(s.start, s.end)} | {ROLE_PT[s.role]} | {cell(s.speech)} | {cell(s.screen)} | {cell(s.sound)} |"
            for s in reply.map]
    out += ["\n**Por que prende:**\n"] + [f"- ({x.at:.0f} s) {x.technique} — {x.why}" for x in reply.works]
    out += ["\n**Versões nossas (escolher):**\n"]
    for i in reply.ideas:
        out += [f"- {i.technique}"] + [f"  - [ ] {o}" for o in i.ours]
    return "\n".join(out) + "\n"
