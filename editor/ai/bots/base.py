"""What every bot shares: its versioned prompt, one call to Claude, the log and one retry.

A bot = a prompt in prompts/<bot>.md + a pydantic schema for its reply + a function that turns the
reply into its own part of plan.json. This file does the part that is the same for all of them:

- the prompt file starts with front matter (bot, version, model, effort, owns), then the system prompt;
- every attempt goes to videos/edited/<video>/log.jsonl with the RAW reply, before any parsing,
  so a broken answer can always be read afterwards;
- a reply that is not valid JSON, or does not match the schema, is sent back once with the error.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from editor.core import PROMPTS, ask, extract_json, log

T = TypeVar("T", bound=BaseModel)
_LOG_LOCK = threading.Lock()  # effects and packaging run at the same time


class BotError(RuntimeError):
    pass


@dataclass
class Prompt:
    bot: str
    version: str
    system: str
    model: str | None = None   # alias ("haiku", "sonnet", "opus") or full id; None = the project default
    effort: str = "high"
    owns: list[str] = field(default_factory=list)


def load_prompt(bot: str, folder: Path = PROMPTS) -> Prompt:
    path = folder / f"{bot}.md"
    if not path.exists():
        raise BotError(f"Missing prompt for the '{bot}' bot: {path}")
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise BotError(f"{path} must start with front matter (---, bot, version, ---).")
    _, head, body = text.split("---", 2)
    meta = {}
    for line in head.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    if not meta.get("version"):
        raise BotError(f"{path} has no version in its front matter.")
    return Prompt(bot=meta.get("bot", bot), version=meta["version"], system=body.strip(),
                  model=meta.get("model") or None, effort=meta.get("effort", "high"),
                  owns=[o.strip() for o in meta.get("owns", "").split(",") if o.strip()])


def write_log(path: Path | None, entry: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **entry}, ensure_ascii=False)
    with _LOG_LOCK, path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def call(bot: str, user: str, schema: type[T], log_path: Path | None = None,
         images: list[Path] | None = None) -> tuple[T, dict]:
    """Run one bot. Returns (validated reply, {"version", "model"}) or raises BotError."""
    prompt = load_prompt(bot)
    base = (user + "\n\n# Reply schema\n" + json.dumps(schema.model_json_schema(), ensure_ascii=False)
            + "\n\nReply ONLY with one JSON object matching the schema, with no commentary outside it.")
    message = base
    log(f"Bot '{bot}' v{prompt.version} is working.")
    for attempt in (1, 2):
        entry = {"bot": bot, "version": prompt.version, "attempt": attempt}
        try:
            reply = ask(prompt.system, message, effort=prompt.effort, model_choice=prompt.model, images=images)
        except Exception as err:
            write_log(log_path, {**entry, "ok": False, "error": f"call failed: {err}"})
            raise BotError(f"Bot '{bot}': the call to Claude failed: {err}") from err
        entry.update(model=reply.model, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                     seconds=reply.seconds)
        try:
            result = schema.model_validate(extract_json(reply.text))
        except (ValueError, ValidationError) as err:
            write_log(log_path, {**entry, "ok": False, "error": str(err)[:2000], "raw": reply.text})
            message = (base + f"\n\nYour previous reply could not be used:\n{str(err)[:2000]}\n"
                       f"Start of your previous reply:\n{reply.text[:2000]}\n\nReply again, JSON only.")
            continue
        write_log(log_path, {**entry, "ok": True, "raw": reply.text})
        return result, {"version": prompt.version, "model": reply.model}
    where = f" The raw replies are in {log_path}." if log_path else ""
    raise BotError(f"Bot '{bot}' answered twice in the wrong shape.{where}")
