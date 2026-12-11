"""Shared helpers: paths, JSON, ffmpeg and the Claude client."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FORMATS = ("gameplay", "tech", "vlog")
AUDIO_EXT = (".wav", ".mp3", ".ogg", ".flac", ".m4a")

# ---------- project layout (the only place that knows where things live) ----------
STYLE = ROOT / "style"          # the channel's style: everything the planner reads
IDENTITY = STYLE / "identity.md"
RULES = STYLE / "rules.md"
TECHNIQUES = STYLE / "techniques.md"
INTENSITY = STYLE / "intensity.json"
CAPTION_STYLE = STYLE / "caption_style.json"
REFERENCE_CHANNELS = STYLE / "references.json"
ANONYMITY = STYLE / "anonymity.json"      # git-ignored; template: anonymity.example.json
VOCABULARY = STYLE / "vocabulary.json"    # slang and technical terms Whisper should spell right
PROMPTS = ROOT / "prompts"                # one versioned prompt per bot (editor/ai/bots/)

LIBRARY = ROOT / "library"
SFX = LIBRARY / "effects" / "sfx"
MUSIC = LIBRARY / "effects" / "music"
FONTS = LIBRARY / "fonts"
CATALOG = LIBRARY / "catalog.json"   # every library file: what it is, when to use it, license, sync_s
CHARACTER = LIBRARY / "character"

REFERENCES = ROOT / "references"        # what agent.py analyze produces
DOWNLOADS = REFERENCES / "downloads"  # reference videos, deleted after measuring (git-ignored)
MEASUREMENTS = REFERENCES / "measurements"  # git-ignored: holds other channels' transcripts
RECIPES = REFERENCES / "recipes"

INBOX = ROOT / "videos" / "inbox"   # drop anything here; `agent.py inbox` routes it
INPUT = ROOT / "videos" / "raw"
OUTPUT = ROOT / "videos" / "edited"
TOOLS = ROOT / ".tools"

# Default model for the planner. Override with EDITOR_MODEL in .env (claude-sonnet-5-5 is half the price).
DEFAULT_MODEL = "claude-opus-5-5"


def load_env() -> None:
    """Read .env from the project root, if present, without extra dependencies."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Whisper model cache on Windows without symlinks


def add_local_tools_to_path() -> None:
    """Find ffmpeg in .tools/ without touching the system PATH (e.g. .tools/ffmpeg/bin/ffmpeg.exe).

    Unzip any ffmpeg build into .tools/ and it is picked up, whatever the folder name inside.
    """
    tools = TOOLS
    if not tools.exists():
        return
    found = {p.parent for p in tools.rglob("ffmpeg.exe")} | {p.parent for p in tools.rglob("ffmpeg") if p.is_file()}
    for folder in sorted(found):
        if str(folder) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


add_local_tools_to_path()


def add_claude_to_path() -> None:
    """Claude Code's installer puts `claude` in ~/.local/bin, which Windows does not add to the PATH by itself."""
    folder = Path.home() / ".local" / "bin"
    if not shutil.which("claude") and any(folder.glob("claude*")):
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + str(folder)


add_claude_to_path()


def add_nvidia_dlls() -> None:
    """Windows: make pip's nvidia-cublas-cu12 / nvidia-cudnn-cu12 DLLs visible to CTranslate2 (Whisper on the GPU)."""
    if os.name != "nt":
        return
    for base in {Path(p) for p in sys.path if p.endswith("site-packages")}:
        for bin_dir in (base / "nvidia").glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_dir))
            except OSError:
                continue
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


add_nvidia_dlls()

# A cp1252 Windows console crashes on "→" and accents when output is piped to a file.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def log(msg: str) -> None:
    print(f"[editor] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[editor] WARNING: {msg}", file=sys.stderr, flush=True)


# ---------- files ----------

def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def read_text(path: Path, default: str = "") -> str:
    path = Path(path)
    return path.read_text(encoding="utf-8") if path.exists() else default


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()
    return t or "video"


def timestamp(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60)
    return f"{int(m):02d}:{s:04.1f}"


# ---------- ffmpeg ----------

def require(program: str) -> str:
    path = shutil.which(program)
    if not path:
        raise SystemExit(f"'{program}' not found. Unzip an ffmpeg build into .tools/ (see Phase 0 in the README).")
    return path


def run(cmd: list[str], cwd: Path | None = None, quiet: bool = True) -> subprocess.CompletedProcess:
    cmd = [str(c) for c in cmd]
    if cmd and cmd[0] in ("ffmpeg", "ffprobe"):
        require(cmd[0])
        if cmd[0] == "ffmpeg" and quiet:
            cmd = [cmd[0], "-hide_banner", "-loglevel", "error", "-y", *cmd[1:]]
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stderr[-3000:]}")
    return proc


def probe_video(path: Path) -> dict:
    """Duration, fps, size and whether there is audio."""
    proc = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    data = json.loads(proc.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise SystemExit(f"{path} has no video stream.")
    num, den = (video.get("avg_frame_rate") or video.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    return {
        "duration": float(data["format"]["duration"]),
        "fps": round(fps, 3) or 30.0,
        "width": int(video["width"]),
        "height": int(video["height"]),
        "has_audio": any(s["codec_type"] == "audio" for s in data["streams"]),
    }


# ---------- Claude ----------

CLI_TIMEOUT_S = 1800


def backend() -> str:
    """Which way to reach Claude.

    api        → Anthropic API with ANTHROPIC_API_KEY (pay per token)
    claude-cli → `claude -p`, the Claude Code CLI on your Claude subscription (Pro/Max): no key, no extra bill,
                 counts against the plan's usage limits
    auto (default) → api if a key is set, otherwise claude-cli if the `claude` command exists
    """
    choice = os.environ.get("EDITOR_BACKEND", "auto").strip().lower()
    if choice in ("api", "claude-cli"):
        return choice
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "api"
    if shutil.which("claude"):
        return "claude-cli"
    raise SystemExit("No way to reach Claude: set ANTHROPIC_API_KEY in .env, or install Claude Code "
                     "(the `claude` command) and log in with your subscription. Or run with --no-ai.")


MODEL_ALIASES = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5"}


def model(choice: str | None = None) -> str:
    """The model for a call. `choice` is a bot's own pick (an alias like "haiku" or a full id);
    without it, the project default (EDITOR_CLI_MODEL / EDITOR_MODEL in .env)."""
    if backend() == "claude-cli":
        return choice or os.environ.get("EDITOR_CLI_MODEL", "sonnet")  # the CLI takes the aliases itself
    if choice:
        return MODEL_ALIASES.get(choice, choice)
    return os.environ.get("EDITOR_MODEL", DEFAULT_MODEL)


@dataclass
class Reply:
    """What came back from one call, before any parsing (so it can be logged even if it is broken)."""
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


def ask(system: str, user: str, effort: str = "high", max_tokens: int = 32000,
        images: list[Path] | None = None, model_choice: str | None = None) -> Reply:
    """Send text to Claude and return the raw reply.

    From the creator's own videos only text is sent (transcript, identity). Images are sent only
    by the analyzer with --frames and by the watcher bot, and they are small frames from REFERENCE videos.
    """
    started = time.monotonic()
    name = model(model_choice)
    if backend() == "claude-cli":
        reply = _ask_cli(system, user, effort, images, name)
    else:
        reply = _ask_api(system, user, effort, max_tokens, images, name)
    reply.seconds = round(time.monotonic() - started, 1)
    return reply


def ask_json(system: str, user: str, effort: str = "high", max_tokens: int = 32000,
             images: list[Path] | None = None) -> Any:
    """`ask` + the JSON in the reply (for one-off calls; the bots use editor/ai/bots/base.py)."""
    return extract_json(ask(system, user, effort, max_tokens, images).text)


def _ask_api(system: str, user: str, effort: str, max_tokens: int, images: list[Path] | None, name: str) -> Reply:
    try:
        import anthropic
    except ImportError as err:
        raise SystemExit("The 'anthropic' package is missing (pip install -r requirements.txt), or use --no-ai.") from err

    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        warn("ANTHROPIC_API_KEY is not set in .env; trying the 'ant auth login' profile, if any.")

    content: list[dict] = []
    for img in images or []:
        data = base64.standard_b64encode(Path(img).read_bytes()).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": user})

    client = anthropic.Anthropic()
    # fallbacks="default": if the model declines by mistake, the API retries on another model in the same call.
    with client.beta.messages.stream(
        model=name,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": effort},
        system=system,
        messages=[{"role": "user", "content": content}],
    ) as stream:
        reply = stream.get_final_message()

    if reply.stop_reason == "refusal":
        raise RuntimeError("The model declined the request. Run with --no-ai or adjust the transcript.")
    if reply.stop_reason == "max_tokens":
        raise RuntimeError("The model's reply hit the token limit. Try a shorter clip (--test).")

    usage = reply.usage
    log(f"AI: {usage.input_tokens} input tokens, {usage.output_tokens} output tokens ({reply.model}).")
    text = "".join(b.text for b in reply.content if b.type == "text")
    return Reply(text, reply.model, usage.input_tokens, usage.output_tokens)


def _ask_cli(system: str, user: str, effort: str, images: list[Path] | None, name: str) -> Reply:
    """Same request through `claude -p` (your Claude Code login). No tools, custom system prompt, run
    from an empty folder so no project context is loaded — only what we send counts against the plan."""
    import tempfile

    exe = shutil.which("claude")
    if not exe:
        raise SystemExit("EDITOR_BACKEND=claude-cli but the `claude` command was not found.")
    tools = ""
    with tempfile.TemporaryDirectory(prefix="editor-agent-") as tmp:
        if images:  # the CLI reads image files with its Read tool
            for img in images:
                shutil.copy(img, Path(tmp) / Path(img).name)
            user += "\n\nRead these image files from the current folder, in order: " + \
                    ", ".join(Path(i).name for i in images)
            tools = "Read"
        cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence", "--model", name,
               "--effort", effort, "--system-prompt", system, "--tools", tools]
        if tools:
            cmd += ["--allowedTools", tools]
        try:
            proc = subprocess.run(cmd, input=user, cwd=tmp, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT_S)
        except subprocess.TimeoutExpired as err:
            raise RuntimeError(f"`claude -p` did not answer in {CLI_TIMEOUT_S // 60} minutes.") from err
    try:
        reply = json.loads(proc.stdout)
    except json.JSONDecodeError as err:
        raise RuntimeError(f"`claude -p` failed (code {proc.returncode}): {(proc.stderr or proc.stdout)[-1500:]}") from err
    if reply.get("is_error"):
        raise RuntimeError(f"`claude -p` returned an error: {str(reply.get('result'))[:1500]}\n"
                           "If it is a usage limit, wait for the plan's reset or run with --no-ai.")
    usage = reply.get("usage", {})
    tokens_in = usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
    log(f"AI via Claude Code ({name}): {tokens_in} input tokens, {usage.get('output_tokens', 0)} output tokens "
        "(on your plan, no extra bill).")
    return Reply(reply.get("result") or "", name, tokens_in, usage.get("output_tokens", 0))


def extract_json(text: str) -> Any:
    """Find the first JSON object/array in the text (accepts a ```json block)."""
    block = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if block:
        text = block.group(1)
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("The model did not return JSON.")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj
