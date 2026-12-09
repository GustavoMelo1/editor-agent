"""Stage 5 — Graphics: karaoke captions, on-screen text and markers.

Everything is written as .ass today (burned in by ffmpeg at output). Character scenes and
diagrams become REQUESTS in videos/edited/<video>/animation_requests.json — the Motion Canvas project reads
those (Phase 3+). Until it renders, the preview shows a red marker in their place so you see
where each thing would go.
"""

from __future__ import annotations

from pathlib import Path

from editor.core import write_json
from editor.ai.plan import Moment, Segment

SENTENCE_END = (".", "?", "!", "…")
MIN_CAPTION_S = 0.3  # tests/validate.py warns below 0.25 s
POSITION = {"bottom": 2, "middle": 5, "top": 8}  # ASS numpad alignment
MARKER_LABEL = {"broll": "B-ROLL", "character": "CHARACTER", "note": "NOTE"}


def moments_in_output(moments: list[Moment], words: list[dict], segs: list[Segment]) -> list[dict]:
    out = []
    for m in moments:
        start, end = words[m.first]["start"], words[m.last]["end"]
        # anchor on the first word's MIDDLE: Whisper's word edges can overlap the neighbor by a few ms, and the cut
        # then starts just after `start` — anchoring on `start` would drop the moment entirely
        anchor = (start + words[m.first]["end"]) / 2
        for s in segs:
            if not (s.source_start <= anchor < s.source_end):
                continue
            t = s.output_start + max(0.0, start - s.source_start)
            dur = max(1.2, min(end - start, 6.0))
            out.append({"kind": m.kind, "start": round(t, 3), "end": round(t + dur, 3),
                        "text": m.text, "detail": m.detail, "technique": m.technique})
    return sorted(out, key=lambda x: x["start"])


def write_animation_requests(name: str, out_moments: list[dict], out: Path) -> Path | None:
    requests = [m for m in out_moments if m["kind"] in ("character", "broll")]
    if not requests:
        return None
    target = out / "animation_requests.json"  # per video, git-ignored: holds the creator's words
    write_json(target, {"video": name, "requests": requests})
    return target


def ass_safe(text: str) -> str:
    """Text from Whisper or the AI can carry { } or \\, which the .ass format reads as commands
    ("{\\b1}" turns bold, "\\N" breaks the line). Braces become parentheses; backslashes go."""
    return text.replace("{", "(").replace("}", ")").replace("\\", "")


def ass_color_tag(hexa: str) -> str:
    """#RRGGBB → inline ASS color override {\\c&HBBGGRR&}."""
    hexa = hexa.lstrip("#")
    return "{\\c&H" + hexa[4:6].upper() + hexa[2:4].upper() + hexa[0:2].upper() + "&}"


def _color(hexa: str, opacity: float = 1.0):
    import pysubs2

    hexa = hexa.lstrip("#")
    alpha = int(round((1 - opacity) * 255))  # ASS alpha: 0 = opaque, 255 = invisible
    return pysubs2.Color(int(hexa[0:2], 16), int(hexa[2:4], 16), int(hexa[4:6], 16), alpha)


def _align(n: int):
    import pysubs2

    return pysubs2.Alignment(n) if hasattr(pysubs2, "Alignment") else n


def caption_blocks(words: list[dict], per_block: int, max_chars: int) -> list[list[dict]]:
    """Group words into caption blocks: break on size, long gaps and sentence punctuation."""
    blocks, current = [], []
    for w in words:
        if current and (
            len(current) >= per_block
            or len(" ".join(x["text"] for x in current + [w])) > max_chars
            or w["start"] - current[-1]["end"] > 0.6
        ):
            blocks.append(current)
            current = []
        current.append(w)
        if w["text"].endswith(SENTENCE_END):
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def write_ass(out_words: list[dict], out_moments: list[dict], style: dict,
              width: int, height: int, vertical: bool, markers: bool, target: Path) -> Path:
    import pysubs2

    ratio = "9x16" if vertical else "16x9"
    subs = pysubs2.SSAFile()
    subs.info["PlayResX"], subs.info["PlayResY"] = str(width), str(height)

    caption = pysubs2.SSAStyle(
        fontname=style["font"], fontsize=style[f"size_{ratio}"], bold=style.get("bold", True),
        primarycolor=_color(style["color"]), outlinecolor=_color(style["outline_color"]),
        backcolor=_color(style["outline_color"]), outline=style["outline_width"], shadow=style.get("shadow", 0),
        alignment=_align(POSITION[style.get("position", "bottom")]), marginv=style[f"margin_{ratio}"],
    )
    st = style["screen_text"]
    screen = pysubs2.SSAStyle(
        fontname=st["font"], fontsize=st[f"size_{ratio}"], bold=True,
        primarycolor=_color(st["color"]), outlinecolor=_color(st["outline_color"]), outline=st["outline_width"],
        shadow=0, alignment=_align(8), marginv=int(height * 0.08),
    )
    marker = pysubs2.SSAStyle(
        fontname="Arial", fontsize=max(24, height // 30), primarycolor=_color("#FFFFFF"),
        backcolor=_color("#D0021B"), outlinecolor=_color("#D0021B"), borderstyle=3, outline=6, shadow=0,
        alignment=_align(7), marginl=30, marginv=30,
    )
    card = style.get("chapter_card", {})
    chapter = pysubs2.SSAStyle(
        fontname=card.get("font", st["font"]), fontsize=card.get(f"size_{ratio}", 120), bold=True,
        primarycolor=_color(card.get("color", "#FFFFFF")),
        outlinecolor=_color(card.get("box_color", "#000000"), card.get("box_opacity", 0.6)),
        backcolor=_color(card.get("box_color", "#000000"), 0.0), borderstyle=3, outline=28, shadow=0,
        alignment=_align(5),
    )
    subs.styles.update({"Caption": caption, "ScreenText": screen, "Marker": marker, "ChapterCard": chapter})

    if style.get("enabled", True):
        _captions(subs, out_words, style)

    for m in out_moments:
        ms = (int(m["start"] * 1000), int(m["end"] * 1000))
        if m["kind"] == "chapter" and m["text"] and card.get("enabled", True):
            end = ms[0] + int(card.get("seconds", 1.8) * 1000)
            grow = "{\\fad(200,300)\\fscx85\\fscy85\\t(0,250,\\fscx100\\fscy100)}"
            subs.append(pysubs2.SSAEvent(start=ms[0], end=end, style="ChapterCard", text=grow + ass_safe(m["text"]).upper()))
        elif m["kind"] == "text" and m["text"]:
            pop = "{\\fscx70\\fscy70\\t(0,140,\\fscx100\\fscy100)}"
            subs.append(pysubs2.SSAEvent(start=ms[0], end=ms[1], style="ScreenText", text=pop + ass_safe(m["text"])))
        elif markers and m["kind"] in MARKER_LABEL:
            body = m["detail"] or m["text"]
            subs.append(pysubs2.SSAEvent(start=ms[0], end=ms[1], style="Marker",
                                         text=ass_safe(f"{MARKER_LABEL[m['kind']]}: {body}"[:80])))

    target.parent.mkdir(parents=True, exist_ok=True)
    subs.save(str(target))
    return target


def _captions(subs, words: list[dict], style: dict) -> None:
    import pysubs2

    blocks = caption_blocks(words, style["words_per_block"], style["max_chars_per_block"])
    highlight, normal = ass_color_tag(style["highlight_color"]), ass_color_tag(style["color"])
    for k, block in enumerate(blocks):
        block_end = block[-1]["end"]
        next_start = blocks[k + 1][0]["start"] if k + 1 < len(blocks) else None
        if next_start is not None and next_start - block_end < 0.3:
            block_end = next_start  # bridge the gap so the caption does not blink
        if block_end - block[0]["start"] < MIN_CAPTION_S:  # a one-word caption must stay readable
            block_end = block[0]["start"] + MIN_CAPTION_S
            if next_start is not None:
                block_end = max(block_end if next_start >= block_end else next_start, block[-1]["end"])
        texts = [ass_safe(w["text"]).upper() if style.get("uppercase") else ass_safe(w["text"]) for w in block]
        if not style.get("karaoke", True):
            subs.append(pysubs2.SSAEvent(start=int(block[0]["start"] * 1000), end=int(block_end * 1000),
                                         style="Caption", text=" ".join(texts)))
            continue
        for j, w in enumerate(block):
            end = block[j + 1]["start"] if j + 1 < len(block) else block_end
            line = " ".join((highlight + t + normal) if n == j else t for n, t in enumerate(texts))
            subs.append(pysubs2.SSAEvent(start=int(w["start"] * 1000), end=int(end * 1000), style="Caption", text=line))
