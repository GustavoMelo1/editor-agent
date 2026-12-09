"""plan.json: the contract between the stages.

Two halves:
- `decisions`: WHAT stays and what happens, always by word index into the transcript.
  Written by the AI (or by you, editing the JSON by hand).
- `segments`: WHERE each cut lands, in seconds. Always computed by editor/video/cuts.py,
  never by the AI. Edit the decisions and the timings recompute themselves.

Each part of `decisions` has ONE owner (editor/ai/bots/). A bot never writes another bot's part;
the orchestrator (editor/ai/planner.py, plain code) puts the pieces together:
    cutter    → keeps, cuts, hook, flags, summary
    guardian  → Plan.anonymity (the code then removes those words from keeps, no discussion)
    effects   → moments, music
    packaging → packaging (titles, thumbnail text, description)
    code      → action_keeps (editor/video/action.py), segments (editor/video/cuts.py)
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

MomentKind = Literal["punch", "text", "sfx", "broll", "character", "note", "chapter"]
CutCategory = Literal["filler", "repetition", "retake", "false_start", "tangent", "editor_note",
                      "anonymity", "stutter", "other"]


class Keep(BaseModel):
    """A stretch of speech that stays. `first` and `last` are word indices, inclusive."""

    first: int
    last: int
    reason: str = ""
    pad_before: Optional[float] = Field(None, description="Seconds of air before the first word (overrides the default).")
    pad_after: Optional[float] = Field(None, description="Seconds of air after the last word.")

    @model_validator(mode="after")
    def _order(self):
        if self.last < self.first:
            raise ValueError(f"keep with last ({self.last}) < first ({self.first})")
        return self


class Cut(BaseModel):
    """A stretch of speech that LEAVES the video, and why. Only for reading and auditing:
    what stays is decided by `keeps`. `by` = the bot (or "code") that cut it."""

    first: int
    last: int
    category: CutCategory = "other"
    reason: str = ""
    by: str = "cutter"


class Hook(BaseModel):
    """A stretch repeated at the very start as a teaser (it also stays in its original place)."""

    first: int
    last: int
    reason: str = ""


class Moment(BaseModel):
    """Something that happens on top of the speech.

    punch     → strong zoom only during these words
    text      → on-screen text (`text` field)
    sfx       → sound effect; `detail` = category (folder in library/effects/sfx/)
    broll     → B-roll marker; `detail` = what to show
    character → mascot scene; `detail` = pose/expression, `text` = line/thought
    note      → a note for the creator at this point (becomes a timeline marker)
    chapter   → chapter start; `text` = name
    """

    kind: MomentKind
    first: int
    last: int
    text: str = ""
    detail: str = ""
    technique: str = Field("", description="Name of the technique from techniques.md that justifies the moment.")


class ActionKeep(BaseModel):
    """A stretch WITHOUT speech that stays (game action, B-roll). In seconds of the raw video,
    because there are no words to index. Proposed by editor/video/action.py; edit or delete freely."""

    start: float
    end: float
    reason: str = ""
    score_db: float = 0.0

    @model_validator(mode="after")
    def _order(self):
        if self.end <= self.start:
            raise ValueError(f"action keep with end ({self.end}) <= start ({self.start})")
        return self


class Music(BaseModel):
    mood: str = Field(..., description="A folder in library/effects/music/ (e.g. calm, tense, upbeat).")
    volume_db: Optional[float] = None


class Flag(BaseModel):
    word: int
    note: str


class Packaging(BaseModel):
    titles: list[str] = Field([], description="Up to 3 title options, max 70 characters each.")
    thumbnail_text: str = Field("", description="Max 4 words, written on the thumbnail.")
    description: str = Field("", description="Video description, 2 to 4 short lines.")


class Decisions(BaseModel):
    keeps: list[Keep]
    cuts: list[Cut] = []
    action_keeps: list[ActionKeep] = []
    hook: Optional[Hook] = None
    moments: list[Moment] = []
    music: Optional[Music] = None
    packaging: Packaging = Packaging()
    flags: list[Flag] = []
    summary: str = ""

    @model_validator(mode="before")
    @classmethod
    def _old_titles(cls, data):
        """Plans written before the bots had `titles` at the top level."""
        if isinstance(data, dict) and data.get("titles") and not data.get("packaging"):
            data = {**data, "packaging": {"titles": data["titles"]}}
        return data


class Segment(BaseModel):
    source_start: float
    source_end: float
    output_start: float = 0.0
    zoom: float = 1.0
    kind: Literal["speech", "hook", "action"] = "speech"
    effect: str = ""  # "punch" → the zoom ramps in smoothly instead of jumping

    @property
    def duration(self) -> float:
        return self.source_end - self.source_start


class Plan(BaseModel):
    version: int = 1
    video: str
    format: str
    created_at: str
    model: str
    source_duration: float
    decisions: Decisions
    segments: list[Segment] = []
    final_duration: float = 0.0
    anonymity: list[dict] = []
    silent_stretches: list[dict] = []
    clips: list[dict] = []  # compilation: where each clip starts/ends in the joined source (seconds)
    bots: dict[str, dict] = {}  # which bot ran with which prompt version and model: {"cutter": {"version": "1.0", ...}}

    def index_errors(self, total_words: int) -> list[str]:
        """Word indices outside the transcript (the AI sometimes gets the last number wrong)."""
        errors = []
        d = self.decisions
        items = [("keep", k.first, k.last) for k in d.keeps] + [("moment " + m.kind, m.first, m.last) for m in d.moments]
        if d.hook:
            items.append(("hook", d.hook.first, d.hook.last))
        for name, first, last in items:
            if not (0 <= first <= last < total_words):
                errors.append(f"{name} {first}-{last} outside 0-{total_words - 1}")
        for a in d.action_keeps:
            if a.start < 0 or a.end > self.source_duration + 0.05:
                errors.append(f"action keep {a.start}-{a.end}s outside the video (0-{self.source_duration:.1f}s)")
        return errors
