"""Inbox — drop any video in videos/inbox/ and `python agent.py inbox` decides where it goes.

For every file:
1. Where did it come from? Container tags and the file name: a TikTok/Instagram/YouTube download is a
   REFERENCE (someone else's edit); a phone, WhatsApp or video-editor export is the creator's OWN footage.
2. What is it about? 6 frames scored locally with SigLIP against each topic's prompts (nothing leaves the PC),
   plus how much speech it has (faster-whisper tiny on the first 90 s).
3. Route it:
   - reference → references/edits/<topic>/, measured (structure only), a contact sheet of frames kept in
     references/measurements/edits/<topic>/ for style review, draft entries in style/inspiration.md (one of them
     by the watcher bot: how the video works), and the video deleted (project rule). The topic's montage recipe is rebuilt.
   - own footage → videos/raw/<date>-<topic>/ (one folder per topic per run) and the command to run next.
     Nothing is rendered: the review gate stays.
   - unsure → stays in the inbox; the report says why.
The report goes to videos/inbox/_report.md.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import numpy as np

from editor.core import INBOX, INPUT, MEASUREMENTS, ROOT, log, require, run, warn, write_json

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".m4v", ".webm", ".3gp", ".avi")
AUDIO_ONLY_EXT = (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".flac")
SOCIAL = ("tiktok", "instagram", "youtube")
OWN = ("whatsapp", "phone", "editor", "voice-note")

# what each topic looks like, for SigLIP. A new folder in references/edits/ without prompts uses its own name.
TOPIC_PROMPTS = {
    "ensinamentos": ["a minimalist animated explainer with simple figures and icons", "a cartoon infographic animation"],
    "gameplay": ["a video game screenshot", "a first person shooter video game"],
    "vivencias": ["a phone video of friends having fun outdoors", "a selfie video of people on a trip"],
    "praia": ["a beach with sea and sand", "people at the beach"],
    "tech": ["a computer screen with code", "a desk setup with a computer"],
}
# what kind of picture it is (for the identity notes)
LOOKS = {
    "animation": ["a minimalist 2D animation with simple shapes and icons", "a cartoon drawing"],
    "real footage": ["a real photo taken with a phone camera", "a real scene with real people"],
    "screen recording": ["a screenshot of a computer or phone screen", "a video game screenshot"],
    "text on screen": ["large text on a plain background"],
}
FORMAT_FOR_TOPIC = {"gameplay": "gameplay", "tech": "tech"}   # everything else edits as vlog
SPEECH_WPM = 60          # above this, the talking pipeline; below, the montage
MIN_TOPIC_MARGIN = 0.10  # top topic must beat the second by this much, or it is flagged


# ---------------------------------------------------------------- 1. where it came from

def probe(path: Path) -> dict:
    data = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
                           "-show_streams", str(path)]).stdout)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    tags = {k.lower(): str(val) for k, val in data["format"].get("tags", {}).items()}
    for s in data["streams"]:
        tags.update({f"stream.{k.lower()}": str(val) for k, val in s.get("tags", {}).items()})
    return {"duration": float(data["format"].get("duration", 0)), "tags": tags,
            "width": int(v["width"]) if v else 0, "height": int(v["height"]) if v else 0,
            "has_audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def source(name: str, tags: dict) -> str:
    """tiktok | instagram | youtube | whatsapp | phone | editor | unknown — from tags first, then the name."""
    blob = " ".join(f"{k}={v}" for k, v in tags.items()).lower()
    low = name.lower()
    if "aigc_info" in tags or "vid_md5" in tags or re.search(r"comment=vid:", blob) or \
            any(k in low for k in ("tiktok", "snaptik", "ssstik", "musicaldown")):
        return "tiktok"
    if any(k in low for k in ("instagram", "reel", "igram", "snapinsta")):
        return "instagram"
    if "youtube" in low or "shorts" in low or re.search(r"\[[\w-]{11}\]", name):
        return "youtube"
    if any(k in low for k in ("whatsapp audio", "ptt-", "aud-", "gravação", "gravacao", "recording", "voice")):
        return "voice-note"
    if low.startswith("whatsapp") or low.startswith("vid-") and "-wa" in low:
        return "whatsapp"
    if any(k in blob for k in ("com.apple.quicktime.make", "com.android.version", "location", "com.apple.quicktime.model")) \
            or re.match(r"(vid|img|mvimg|pxl)_?\d{8}", low):
        return "phone"
    if any(k in blob for k in ("clipchamp", "capcut", "premiere", "davinci", "kdenlive", "inshot", "vn video")):
        return "editor"
    return "unknown"


def kind_of(src: str) -> str:
    return "reference" if src in SOCIAL else "own" if src in OWN else "unsure"


# ---------------------------------------------------------------- 2. what it is about

def frames(path: Path, duration: float, n: int = 6) -> list:
    from PIL import Image
    import io
    out = []
    for k in range(n):
        t = duration * (k + 0.5) / n
        png = subprocess.run([require("ffmpeg"), "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                              "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
        if png:
            out.append(Image.open(io.BytesIO(png)).convert("RGB"))
    return out


class Looker:
    """SigLIP, loaded once. Scores frames against each topic's prompts (local, GPU if there is one)."""

    def __init__(self):
        import open_clip
        import torch
        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model, self.pre = open_clip.create_model_from_pretrained("hf-hub:timm/ViT-B-16-SigLIP")
        self.tok = open_clip.get_tokenizer("hf-hub:timm/ViT-B-16-SigLIP")
        self.model = self.model.to(self.device).eval()

    def topics(self, images: list, topics: list[str]) -> dict[str, float]:
        return self.rank(images, {t: TOPIC_PROMPTS.get(t, [f"a video about {t}"]) for t in topics})

    def rank(self, images: list, labels: dict[str, list[str]]) -> dict[str, float]:
        """Share of each label (softmax over the best prompt of each), averaged over the frames."""
        if not images:
            return {}
        topics = list(labels)
        prompts, owner = [], []
        for t in topics:
            for p in labels[t]:
                prompts.append(p)
                owner.append(t)
        with self.torch.no_grad():
            text = self.model.encode_text(self.tok(prompts).to(self.device))
            img = self.model.encode_image(self.torch.stack([self.pre(i) for i in images]).to(self.device))
            text = text / text.norm(dim=-1, keepdim=True)
            img = img / img.norm(dim=-1, keepdim=True)
            sim = (img @ text.T).mean(0).cpu().numpy()          # mean over frames, per prompt
        best = {t: max(s for s, o in zip(sim, owner) if o == t) for t in topics}
        z = np.array(list(best.values())) * 100
        p = np.exp(z - z.max())
        p /= p.sum()
        return dict(sorted(zip(best, p.round(3).tolist()), key=lambda kv: -kv[1]))


def speech_stats(path: Path, model) -> dict:
    """How the voice is used: pace, pauses, when it starts (first 90 s). A nonstop read with no pauses is a
    hint of a synthetic voice; a real narration breathes."""
    raw = subprocess.run([require("ffmpeg"), "-v", "error", "-t", "90", "-i", str(path), "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True).stdout
    audio = np.frombuffer(raw, np.float32)
    secs = len(audio) / 16000
    if secs < 1:
        return {"wpm": 0.0}
    segs = list(model.transcribe(audio, language="pt", vad_filter=True, word_timestamps=True)[0])
    words = [w for s in segs for w in (s.words or [])]
    if not words:
        return {"wpm": 0.0, "speech_share": 0.0}
    gaps = [b.start - a.end for a, b in zip(words, words[1:])]
    spoken = sum(w.end - w.start for w in words)
    return {"wpm": round(len(words) / (secs / 60), 1),
            "speech_share": round(min(1.0, spoken / secs), 2),
            "pauses_per_min": round(sum(g > 0.35 for g in gaps) / (secs / 60), 1),
            "longest_pause_s": round(max(gaps, default=0), 2),
            "first_word_s": round(words[0].start, 2)}


def speech_wpm(path: Path, model) -> float:
    return speech_stats(path, model)["wpm"]


def visual_stats(images: list, looker: "Looker | None") -> dict:
    """Light, color and look of the frames (local)."""
    if not images:
        return {}
    from PIL import Image
    small = [i.resize((96, 96)) for i in images]
    hsv = np.concatenate([np.asarray(i.convert("HSV"), np.float32).reshape(-1, 3) for i in small])
    strip = Image.new("RGB", (96 * len(small), 96))
    for k, i in enumerate(small):
        strip.paste(i, (96 * k, 0))
    q = strip.quantize(colors=5)
    counts = sorted(q.getcolors(), reverse=True)
    pal = q.getpalette()
    palette = [f"#{pal[3 * c]:02x}{pal[3 * c + 1]:02x}{pal[3 * c + 2]:02x}" for _, c in counts[:4]]
    out = {"brightness": round(float(hsv[:, 2].mean()) / 255, 2), "saturation": round(float(hsv[:, 1].mean()) / 255, 2),
           "palette": palette}
    if looker:
        out["look"] = looker.rank(images, LOOKS)
    return out


def highlights(fp: dict) -> list[str]:
    """What stands out — a guess at why this reference was sent (the creator can say otherwise)."""
    out = []
    v, a, e = fp.get("visual", {}), fp.get("voice", {}), fp.get("edit", {})
    if not v:
        out.append("audio only: it is here for the sound (voice or music)")
    look = next(iter(v.get("look", {})), None)
    if look == "animation":
        out.append("visual: animated (no camera) — a look to learn from, not to copy")
    if v and v.get("saturation", 1) < 0.15:
        out.append(f"visual: almost monochrome ({', '.join(v['palette'][:2])})")
    if a.get("wpm", 0) >= 165 and a.get("pauses_per_min", 99) < 4:
        out.append("voice: fast and nonstop (sounds read/synthetic) — ours should breathe")
    elif a.get("wpm", 0) >= 60:
        out.append(f"voice: {a['wpm']} words/min, {a.get('pauses_per_min', 0)} pauses/min")
    if a.get("first_word_s", 99) < 0.5:
        out.append("hook: speech from the first second")
    if e.get("cuts") is not None and e.get("duration"):
        per_min = e["cuts"] / (e["duration"] / 60)
        if per_min >= 20:
            out.append(f"edit: fast ({per_min:.0f} cuts/min)")
        elif per_min <= 8:
            out.append(f"edit: few hard cuts ({per_min:.0f}/min) — scenes change inside the shot")
        if (e.get("cuts_on_beat") or 0) >= 0.6:
            out.append("edit: cuts locked to the beat")
    return out


# ---------------------------------------------------------------- 3. route

def decide(kind: str, topic_scores: dict[str, float], wpm: float, forced_topic: str | None = None) -> dict:
    """Pure decision from the measurements (unit-tested). A topic folder in the inbox wins over the guess."""
    ranked = list(topic_scores.items())
    if forced_topic:
        topic, sure = forced_topic, True
    else:
        topic = ranked[0][0] if ranked else "unsorted"
        sure = (ranked[0][1] - ranked[1][1] if len(ranked) > 1 else 1.0) >= MIN_TOPIC_MARGIN
    out = {"kind": kind, "topic": topic, "topic_sure": sure}
    if kind == "own":
        if wpm >= SPEECH_WPM:
            out["pipeline"] = "talking"
            out["format"] = FORMAT_FOR_TOPIC.get(topic, "vlog")
        else:
            out["pipeline"] = "montage"
    return out


def _free(target: Path) -> Path:
    k = 2
    out = target
    while out.exists():
        out = target.with_name(f"{target.stem}-{k}{target.suffix}")
        k += 1
    return out


def _next_ref_name(folder: Path, topic: str) -> str:
    done = list((MEASUREMENTS / "edits" / topic).glob("ref*.json")) + list(folder.glob("ref*.*"))
    nums = [int(m.group(1)) for p in done if (m := re.match(r"ref(\d+)", p.stem))]
    return f"ref{max(nums, default=0) + 1:02d}"


def _contact_sheet(video: Path, duration: float, target: Path) -> None:
    every = max(1.0, duration / 12)
    run(["ffmpeg", "-i", str(video), "-vf", f"fps=1/{every:.2f},scale=384:-1,tile=4x3", "-frames:v", "1", str(target)])


def _inspiration_entry(topic: str, ref: str, fp: dict) -> str:
    v, a, e, m = fp.get("visual", {}), fp.get("voice", {}), fp.get("edit", {}), fp.get("music", {})
    lines = [f"\n### {ref} — {topic}, {date.today().isoformat()} (auto — to review)\n"]
    lines.append("**Stands out:** " + (" · ".join(fp["highlights"]) or "nothing obvious — tell me why you sent it") + "\n")
    if v:
        look = ", ".join(f"{k} {p:.0%}" for k, p in list(v.get("look", {}).items())[:2])
        lines.append(f"- **Visual:** brightness {v['brightness']} · saturation {v['saturation']} · palette "
                     f"{' '.join(v['palette'])}" + (f" · look: {look}" if look else ""))
    if a and not a.get("wpm"):
        lines.append("- **Voice:** no speech")
    elif a:
        lines.append(f"- **Voice:** {a.get('wpm', 0)} words/min · speech {a.get('speech_share', 0):.0%} of the time · "
                     f"{a.get('pauses_per_min', 0)} pauses/min (longest {a.get('longest_pause_s', 0)} s) · "
                     f"first word at {a.get('first_word_s', '—')} s")
    if m:
        lines.append(f"- **Music:** ~{m.get('bpm')} bpm · loudness {m.get('lufs')} LUFS")
    if e:
        q = ", ".join("—" if s is None else f"{s} s" for s in e.get("shot_by_quarter_s", []))
        lines.append(f"- **Edit:** {e['duration']:.0f} s · {e['cuts']} cuts · shot median {e['shot_median_s']} s "
                     f"(by quarter: {q}) · cuts on beat {e['cuts_on_beat']} · {e['flashes_per_10s']} flashes/10 s · "
                     f"biggest music rise at {e['drop_at']} of the video")
    lines.append("\n**Take:** _to review_\n\n**Do differently:** _to review_\n")
    return "\n".join(lines)


def _lufs(path: Path) -> float | None:
    proc = subprocess.run([require("ffmpeg"), "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                          capture_output=True, text=True, errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", proc.stderr)
    return float(found[-1]) if found else None


def handle_reference(path: Path, topic: str, fp: dict, is_video: bool, no_ai: bool = False) -> str:
    from editor.ai.bots import watcher
    from editor.montage import references
    from editor.montage.build import beats
    folder = references.EDITS / topic
    folder.mkdir(parents=True, exist_ok=True)
    ref = _next_ref_name(folder, topic)
    target = folder / f"{ref}{path.suffix.lower()}"
    shutil.move(str(path), str(target))
    out = MEASUREMENTS / "edits" / topic
    out.mkdir(parents=True, exist_ok=True)
    fp["music"] = {"bpm": beats(target)["bpm"], "lufs": _lufs(target)}
    if is_video:
        edit = references.measure_edit(target)
        cuts = edit.pop("_cuts", None)
        fp["edit"] = edit
        _contact_sheet(target, edit["duration"], out / f"{ref}.jpg")   # for style review; git-ignored
    fp["highlights"] = highlights(fp)
    # the montage recipe reads the flat edit numbers; the rest is the fingerprint
    write_json(out / f"{ref}.json", {"file": target.name, **fp.get("edit", {}), "fingerprint": fp})
    with open(ROOT / "style" / "inspiration.md", "a", encoding="utf-8") as f:
        f.write(_inspiration_entry(topic, ref, fp))
    if not is_video or watcher.watch(target, topic, ref, cuts, no_ai):
        target.unlink()  # project rule: reference videos are deleted after measuring
    if is_video:
        references.write_recipe(topic)
    return f"{ref}: " + (" · ".join(fp["highlights"][:2]) or "measured")


def handle_own(path: Path, topic: str, batch: dict[str, Path]) -> Path:
    folder = batch.setdefault(topic, _free(INPUT / f"{date.today().isoformat()}-{topic}"))
    folder.mkdir(parents=True, exist_ok=True)
    target = _free(folder / path.name)
    shutil.move(str(path), str(target))
    return folder


def next_command(folder: Path, decisions: list[dict]) -> str:
    rel = folder.relative_to(ROOT)
    talking = [d for d in decisions if d.get("pipeline") == "talking"]
    if len(talking) * 2 >= len(decisions):
        fmt = max(set(d["format"] for d in talking), key=lambda f: sum(d["format"] == f for d in talking))
        return f"python agent.py {rel} --format {fmt}"
    return f"python agent.py montage {rel} --style {decisions[0]['topic']}"


def inbox_files() -> list[tuple[Path, str | None]]:
    """(file, topic folder or None). Files at the root get a guessed topic; files in a subfolder take its name."""
    out = []
    for p in sorted(INBOX.rglob("*")):
        if p.is_file() and p.suffix.lower() in VIDEO_EXT + AUDIO_ONLY_EXT:
            rel = p.relative_to(INBOX)
            out.append((p, rel.parts[0].lower() if len(rel.parts) > 1 else None))
    return out


def run_inbox(dry_run: bool = False, no_ai: bool = False) -> Path | None:
    INBOX.mkdir(parents=True, exist_ok=True)
    files = inbox_files()
    if not files:
        log(f"The inbox is empty: drop videos or audio in {INBOX} (or in a topic folder inside it) and run again.")
        return None
    from editor.montage import references
    topics = sorted(set(TOPIC_PROMPTS) | set(references.topics()))
    log(f"{len(files)} file(s) in the inbox. Loading the local models (SigLIP + Whisper tiny).")
    try:
        looker = Looker()
    except Exception as err:  # torch/open_clip missing: route by source only
        warn(f"SigLIP unavailable ({err}); topics will be 'unsorted' unless a topic folder is used.")
        looker = None
    from faster_whisper import WhisperModel
    whisper = WhisperModel("tiny", device="cpu", compute_type="int8")

    rows, batch, own_decisions = [], {}, {}
    for f, forced in files:
        meta = probe(f)
        is_video = meta["width"] > 0 and f.suffix.lower() in VIDEO_EXT
        src = source(f.name, meta["tags"])
        kind = kind_of(src)
        if kind == "unsure" and forced and is_video:
            kind = "reference"   # dropped in a topic folder and not from a phone: treat it as a reference
        if kind == "unsure" and not is_video:
            kind = "reference"   # an audio file that is not a voice note: a sound to learn from
        images = frames(f, meta["duration"]) if is_video else []
        scores = looker.topics(images, topics) if (looker and images and not forced) else {}
        voice = speech_stats(f, whisper) if meta["has_audio"] else {"wpm": 0.0}
        d = decide(kind, scores, voice["wpm"], forced)
        row = {"file": str(f.relative_to(INBOX)), "source": src, "wpm": voice["wpm"],
               "scores": dict(list(scores.items())[:3]), **d}
        if dry_run or kind == "unsure":
            row["action"] = "stays in the inbox" + ("" if dry_run else ": could not tell if it is yours or a reference "
                                                    "(put it in a topic folder, or rename it with 'tiktok' or 'whatsapp')")
        elif kind == "reference":
            fp = {"visual": visual_stats(images, looker), "voice": voice} if is_video else {"voice": voice}
            fp = {k: v for k, v in fp.items() if v}
            row["action"] = handle_reference(f, d["topic"], fp, is_video, no_ai)
        else:
            folder = handle_own(f, d["topic"], batch)
            own_decisions.setdefault(folder, []).append(d)
            row["action"] = f"moved to {folder.relative_to(ROOT)}"
        if not d["topic_sure"]:
            row["action"] += " — topic unsure, check it"
        rows.append(row)
        log(f"{row['file']}: {src} → {d['kind']} / {d['topic']} — {row['action']}")

    for sub in sorted((p for p in INBOX.iterdir() if p.is_dir()), reverse=True):
        if not any(sub.rglob("*")):
            sub.rmdir()   # topic folders emptied by this run
    report = INBOX / "_report.md"
    lines = [f"# Inbox — {date.today().isoformat()}\n", "| File | Source | Kind | Topic | Speech | Action |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        top = ", ".join(f"{t} {p:.0%}" for t, p in r["scores"].items()) or r["topic"] + " (folder)"
        lines.append(f"| {r['file']} | {r['source']} | {r['kind']} | {top} | {r['wpm']} wpm | {r['action']} |")
    if own_decisions:
        lines += ["", "## Next (your footage — plans and stops at the review gate)", ""]
        lines += [f"- `{next_command(folder, ds)}`" for folder, ds in own_decisions.items()]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for folder, ds in own_decisions.items():
        log(f"Next: {next_command(folder, ds)}")
    log(f"Report: {report}")
    return report
