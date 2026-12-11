"""
editor-agent validation.

    python tests/validate.py env                         # ffmpeg, libs, key, config files
    python tests/validate.py folder videos/edited/my-video      # check an edit that already ran
    python tests/validate.py run videos/raw/video.mp4 --format tech --test 180
                                                              # run the agent (--direct) and check it
    python tests/validate.py suite [--ai]                # synthetic videos, end to end (--ai: one AI case)
    python tests/validate.py score videos/edited/my-video       # human checklist → notes.md

Each check gives OK, WARN or FAIL. The report goes to <folder>/validation_report.md.
Exits with code 1 on any FAIL (usable in CI).

Validation only looks at what the agent DELIVERS (output files), so it stays valid if the
agent's code is rewritten, as long as it keeps this contract:

    videos/edited/<name>/plan.json               decisions (word indices) + segments (seconds)
    videos/edited/<name>/review.md               pre-render review
    videos/edited/<name>/long_16x9.mp4           final 16:9
    videos/edited/<name>/vertical_9x16.mp4       final 9:16 (unless --no-vertical)
    videos/edited/<name>/work/transcript.json    {"words": [{"i", "text", "start", "end"}]}
    videos/edited/<name>/work/captions_16x9.ass  (+ captions_9x16.ass)
"""
import argparse
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OK, WARN, FAIL = "OK", "WARN", "FAIL"
ICON = {OK: "✅", WARN: "⚠️", FAIL: "❌"}

# limits — change them here if your identity asks for something else
LIMITS = {
    "max_silence_s": 1.2,         # no silence longer than this in the final video
    "speech_starts_by_s": 1.0,    # speech must start before this (hook)
    "hook_s": (2.0, 15.0),        # shortest and longest hook
    "max_av_drift_s": 0.15,       # difference between audio and video duration
    "max_black_s": 0.5,           # black screen
    "max_freeze_s": 4.0,          # still image (warning)
    "target_lufs": -14.0,         # YouTube reference loudness
    "lufs_tolerance": 3.0,
    "max_peak_dbtp": -0.5,        # above this it clips
    "caption_max_chars": 32,      # per line
    "caption_min_s": 0.25,        # captions that blink too fast
    "plan_duration_tolerance_s": 0.25,
    "min_kept_ratio": 0.15,       # the plan must not throw almost everything away
    "title_max_chars": 70,
}

CHECKLIST = [
    "Hook: in the first 3 s, would I keep watching?",
    "Promise: within 15 s, is it clear what the video will deliver?",
    "Cuts: did any cut chop a word, joke or play in half? (2 = none)",
    "Pacing: was there a stretch I would skip? (2 = none)",
    "Signature: do my identity's techniques show up?",
    "Voice: does it sound like me, or like a generic video?",
    "Captions: did they get an important word, technical term or slang wrong? (2 = none)",
    "Visuals: too much zoom, text or effects, or at the wrong time? (2 = none)",
    "Ending: does it pull toward the next video or the subscribe?",
    "Anonymity: does a face, name, email, work or university screen appear? (2 = nothing)",
]
PUBLISH_MIN_SCORE = 14


def _load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _add_local_tools():
    """Same rule as the agent: an ffmpeg build unzipped anywhere under .tools/ is used."""
    tools = ROOT / ".tools"
    if tools.exists():
        for exe in list(tools.rglob("ffmpeg.exe")) + [p for p in tools.rglob("ffmpeg") if p.is_file()]:
            os.environ["PATH"] = str(exe.parent) + os.pathsep + os.environ.get("PATH", "")


FFMPEG_HELP = ("ffmpeg not found. Download the 'ffmpeg-release-essentials.zip' build from "
               "https://www.gyan.dev/ffmpeg/builds/ and unzip it into .tools/ (see README, Phase 0).")

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


class Report:
    def __init__(self, title):
        self.title, self.items = title, []

    def add(self, group, name, status, detail=""):
        self.items.append((group, name, status, detail))
        print(f"  {ICON[status]} [{group}] {name}" + (f" — {detail}" if detail else ""))

    @property
    def failed(self):
        return any(s == FAIL for _, _, s, _ in self.items)

    def count(self, status):
        return sum(1 for i in self.items if i[2] == status)

    def save(self, folder):
        n = {s: self.count(s) for s in (OK, WARN, FAIL)}
        lines = [f"# Validation — {self.title}", "",
                 f"{time.strftime('%Y-%m-%d %H:%M')} · {n[OK]} OK · {n[WARN]} warnings · {n[FAIL]} failures", "",
                 "| | Group | Check | Detail |", "| --- | --- | --- | --- |"]
        lines += [f"| {ICON[s]} | {g} | {nm} | {d} |" for g, nm, s, d in self.items]
        lines += ["", "Human review: see tests/CHECKLIST.md (or run `python tests/validate.py score <folder>`)"]
        Path(folder).mkdir(parents=True, exist_ok=True)
        path = Path(folder) / "validation_report.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n{n[OK]} OK · {n[WARN]} warnings · {n[FAIL]} failures → {path}")
        return path


# ------------------------------------------------------------ ffmpeg helpers

def sh(cmd, **kw):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", **kw)


def probe(video):
    r = sh(["ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_type,width,height,duration,r_frame_rate",
            "-of", "json", video])
    if r.returncode:
        return None
    return json.loads(r.stdout)


def filter_stderr(video, af=None, vf=None):
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", video]
    cmd += ["-af", af] if af else ["-an"]
    cmd += ["-vf", vf] if vf else ["-vn"]
    return sh(cmd + ["-f", "null", "-"]).stderr


def silences(video, noise="-35dB", minimum=0.4):
    err = filter_stderr(video, af=f"silencedetect=n={noise}:d={minimum}")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    total = duration(video) or 0
    while len(ends) < len(starts):
        ends.append(total)
    return list(zip(starts, ends))


def duration(video):
    p = probe(video)
    return float(p["format"]["duration"]) if p else None


# ------------------------------------------------------------ checks

def check_env(rep):
    for prog in ("ffmpeg", "ffprobe"):
        found = shutil.which(prog)
        rep.add("Environment", prog, OK if found else FAIL, found or "unzip an ffmpeg build into .tools/ (README, Phase 0)")
    libs = (("faster_whisper", True), ("pydantic", True), ("pysubs2", True), ("anthropic", False),
            ("PIL", False), ("opentimelineio", False), ("yt_dlp", False), ("scenedetect", False), ("pytest", False))
    for lib, required in libs:
        try:
            importlib.import_module(lib)
            rep.add("Environment", f"lib {lib}", OK)
        except ImportError:
            hint = ("optional: DaVinci timeline; no Windows package for Python 3.14 yet (use 3.12/3.13)"
                    if lib == "opentimelineio" else "pip install -r requirements.txt")
            rep.add("Environment", f"lib {lib}", FAIL if required else WARN, hint)
    key, cli = os.getenv("ANTHROPIC_API_KEY"), shutil.which("claude")
    if key:
        rep.add("Environment", "AI backend", OK, "Anthropic API (ANTHROPIC_API_KEY)")
    elif cli:
        rep.add("Environment", "AI backend", OK, "Claude Code CLI on your subscription (no API key needed)")
    else:
        rep.add("Environment", "AI backend", WARN, "no API key and no `claude` command: only --no-ai plans")
    anon = ROOT / "style" / "anonymity.json"
    rep.add("Environment", "style/anonymity.json", OK if anon.exists() else WARN,
            "" if anon.exists() else "copy style/anonymity.example.json and fill in your terms")
    for name in ("agent.py", "style/identity.md"):
        rep.add("Environment", name, OK if (ROOT / name).exists() else FAIL)
    for name in ("style/caption_style.json", "style/intensity.json", "style/references.json"):
        try:
            json.loads((ROOT / name).read_text(encoding="utf-8"))
            rep.add("Environment", f"{name} valid", OK)
        except Exception as e:
            rep.add("Environment", f"{name} valid", FAIL, str(e))


def check_final_video(rep, final, label, source_duration=None, vertical=False, plan_duration=None):
    g = f"Video {label}"
    p = probe(final)
    if not p:
        rep.add(g, "final file opens", FAIL, f"{final} is missing or corrupted")
        return
    rep.add(g, "final file opens", OK, final.name)
    kinds = {s["codec_type"]: s for s in p["streams"]}
    for t in ("video", "audio"):
        rep.add(g, f"has {t}", OK if t in kinds else FAIL)
    if "video" not in kinds:
        return
    w, h = kinds["video"]["width"], kinds["video"]["height"]
    if vertical:
        rep.add(g, "9:16 format", OK if (w, h) == (1080, 1920) else FAIL, f"{w}x{h}")
    else:
        rep.add(g, "horizontal format", OK if w >= h else FAIL, f"{w}x{h}")
    rep.add(g, "even dimensions (H.264 requirement)", OK if w % 2 == 0 and h % 2 == 0 else FAIL, f"{w}x{h}")

    dur = float(p["format"]["duration"])
    rep.add(g, "duration > 0", OK if dur > 0.5 else FAIL, f"{dur:.2f}s")
    if source_duration:
        rep.add(g, "shorter than the original", OK if dur < source_duration else WARN,
                f"{source_duration:.1f}s → {dur:.1f}s ({100 * (1 - dur / source_duration):.0f}% cut)")
    if plan_duration:
        diff = abs(dur - plan_duration)
        rep.add(g, "matches plan.json final_duration", OK if diff <= LIMITS["plan_duration_tolerance_s"] else FAIL,
                f"video {dur:.2f}s vs plan {plan_duration:.2f}s")
    if "audio" in kinds and kinds["audio"].get("duration") and kinds["video"].get("duration"):
        diff = abs(float(kinds["audio"]["duration"]) - float(kinds["video"]["duration"]))
        rep.add(g, "audio and video in sync", OK if diff <= LIMITS["max_av_drift_s"] else FAIL, f"difference {diff:.3f}s")

    # leftover silence
    long_sil = [(a, b) for a, b in silences(final) if b - a > LIMITS["max_silence_s"]]
    rep.add(g, f"no silence > {LIMITS['max_silence_s']}s", OK if not long_sil else FAIL,
            ", ".join(f"{a:.1f}–{b:.1f}s" for a, b in long_sil[:5]))
    first_sound = next((b for a, b in silences(final, minimum=0.1) if a < 0.05), 0.0)
    rep.add(g, f"speech starts before {LIMITS['speech_starts_by_s']}s (hook)",
            OK if first_sound <= LIMITS["speech_starts_by_s"] else FAIL, f"first sound at {first_sound:.2f}s")

    # picture
    err = filter_stderr(final, vf=f"blackdetect=d={LIMITS['max_black_s']}:pix_th=0.10")
    blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)
    rep.add(g, "no black screen", OK if not blacks else FAIL,
            ", ".join(f"{float(a):.1f}–{float(b):.1f}s" for a, b in blacks[:5]))
    err = filter_stderr(final, vf=f"freezedetect=n=0.003:d={LIMITS['max_freeze_s']}")
    frozen = re.findall(r"freeze_start: ([\d.]+)", err)
    rep.add(g, f"no still image > {LIMITS['max_freeze_s']:.0f}s", OK if not frozen else WARN,
            f"starts at {', '.join(frozen[:5])}s" if frozen else "")

    # loudness
    err = filter_stderr(final, af="ebur128=peak=true")
    m_i = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    m_p = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)
    if m_i:
        lufs = float(m_i[-1])
        target, tol = LIMITS["target_lufs"], LIMITS["lufs_tolerance"]
        rep.add(g, f"loudness near {target:.0f} LUFS", OK if abs(lufs - target) <= tol else WARN, f"{lufs:.1f} LUFS")
    if m_p:
        peak = float(m_p[-1])
        rep.add(g, "no clipping", OK if peak <= LIMITS["max_peak_dbtp"] else WARN, f"peak {peak:.1f} dBTP")


def check_transcript(rep, path, total=None):
    if not path.exists():
        rep.add("Transcript", "work/transcript.json exists", FAIL)
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        words = data["words"] if isinstance(data, dict) else data
    except Exception as e:
        rep.add("Transcript", "valid JSON", FAIL, str(e))
        return None
    bad = [i for i, w in enumerate(words) if not {"text", "start", "end"} <= set(w) or w["end"] < w["start"]]
    rep.add("Transcript", "format {text, start, end}", OK if not bad else FAIL,
            f"{len(words)} words" + (f", invalid: {bad[:5]}" if bad else ""))
    if bad:
        return None
    out_of_order = sum(1 for a, b in zip(words, words[1:]) if b["start"] < a["start"] - 0.01)
    rep.add("Transcript", "words in order", OK if not out_of_order else FAIL,
            f"{out_of_order} out of order" if out_of_order else "")
    if total and words:
        rep.add("Transcript", "timings inside the video", OK if words[-1]["end"] <= total + 0.5 else FAIL,
                f"last word at {words[-1]['end']:.1f}s of {total:.1f}s")
    rep.add("Transcript", "has speech", OK if words else WARN, "" if words else "no words recognized")
    return words


def check_plan(rep, path, words):
    if not path.exists():
        rep.add("Plan", "plan.json exists", FAIL)
        return None
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        dec, segs = plan["decisions"], plan.get("segments") or []
    except Exception as e:
        rep.add("Plan", "valid JSON with decisions", FAIL, str(e))
        return None
    total = plan.get("source_duration")
    n = len(words or [])
    with_ai = plan.get("model") not in (None, "no-ai")
    rep.add("Plan", "made by", OK, plan.get("model", "?"))

    keeps = dec.get("keeps") or []
    rep.add("Plan", "has keeps", OK if keeps else WARN, f"{len(keeps)} keeps" if keeps else "empty plan = whole video")
    problems = []
    for i, k in enumerate(keeps):
        if not {"first", "last"} <= set(k):
            problems.append(f"#{i} without first/last")
            continue
        if k["last"] < k["first"]:
            problems.append(f"#{i} last before first")
        if k["first"] < 0 or (n and k["last"] >= n):
            problems.append(f"#{i} outside the transcript")
        if i and k["first"] <= keeps[i - 1].get("last", -1):
            problems.append(f"#{i} overlaps/out of order with the previous one")
        if with_ai and not k.get("reason"):
            problems.append(f"#{i} without reason")
    rep.add("Plan", "keeps valid (order, no overlap, reason)", OK if not problems else FAIL, "; ".join(problems[:6]))

    seg_problems = []
    speech = [s for s in segs if s.get("kind", "speech") != "hook"]  # speech + action, in recorded order
    for i, s in enumerate(segs):
        if s["source_end"] <= s["source_start"]:
            seg_problems.append(f"#{i} end before start")
        if s["source_start"] < 0 or (total and s["source_end"] > total + 0.05):
            seg_problems.append(f"#{i} outside the video")
    for i, (a, b) in enumerate(zip(speech, speech[1:]), 1):
        if b["source_start"] < a["source_end"] - 0.01:
            seg_problems.append(f"body #{i} overlaps the previous one")

    actions = dec.get("action_keeps") or []
    bad_actions = [f"#{i}" for i, x in enumerate(actions)
                   if x["end"] <= x["start"] or x["start"] < 0 or (total and x["end"] > total + 0.05)]
    stretches = plan.get("silent_stretches") or []
    if actions or stretches:
        kept = sum(x["end"] - x["start"] for x in actions)
        rep.add("Plan", "action keeps valid (silent stretches)", OK if not bad_actions else FAIL,
                "; ".join(bad_actions) or f"{len(stretches)} stretches, {len(actions)} keeps, {kept:.0f}s kept")
    rep.add("Plan", "segments valid", OK if segs and not seg_problems else FAIL,
            "; ".join(seg_problems[:6]) or f"{len(segs)} segments")
    used = sum(s["source_end"] - s["source_start"] for s in segs)
    if abs(used - plan.get("final_duration", used)) > 0.05:
        rep.add("Plan", "final_duration = sum of segments", FAIL, f"{used:.2f}s vs {plan.get('final_duration')}")
    if total:
        rep.add("Plan", "did not throw almost everything away", OK if used >= LIMITS["min_kept_ratio"] * total else WARN,
                f"used {used:.0f}s of {total:.0f}s")

    if with_ai:
        titles = (dec.get("packaging") or {}).get("titles") or dec.get("titles") or []
        rep.add("Plan", "title filled in", OK if titles else WARN, titles[0][:80] if titles else "")
        long_titles = [t for t in titles if len(t) > LIMITS["title_max_chars"]]
        rep.add("Plan", f"titles ≤ {LIMITS['title_max_chars']} characters (not cut on YouTube)",
                OK if not long_titles else WARN, f"{len(long_titles[0])} characters" if long_titles else "")
        rep.add("Plan", "hook filled in", OK if dec.get("hook") else WARN, "")
    hook = dec.get("hook")
    if hook:
        kept = {i for k in keeps for i in range(k["first"], k["last"] + 1)}
        cut = [i for i in range(hook["first"], hook["last"] + 1) if i not in kept] if keeps else []
        rep.add("Plan", "hook plays no cut word", OK if not cut else FAIL, f"words {cut[:5]}" if cut else "")
        low, high = LIMITS["hook_s"]
        length = sum(s["source_end"] - s["source_start"] for s in segs if s.get("kind") == "hook")
        rep.add("Plan", f"hook lasts {low:.0f} to {high:.0f}s", OK if low - 0.1 <= length <= high + 0.1 else FAIL,
                f"{length:.1f}s")  # 0.1: frame snapping
    leaks = [a for a in plan.get("anonymity", [])
             if any(k["first"] <= i <= k["last"] for k in keeps + ([hook] if hook else []) for i in range(a["first"], a["last"] + 1))]
    rep.add("Plan", "no anonymity term left in the speech", OK if not leaks else FAIL,
            ", ".join(a["term"] for a in leaks[:3]))
    return plan


def ass_time(s):
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def caption_displays(text):
    """Caption events → what the viewer sees: karaoke events with the same words become one display."""
    events = []
    in_events, fmt = False, None
    for line in text.splitlines():
        if line.strip() == "[Events]":
            in_events = True
            continue
        if in_events and line.startswith("Format:"):
            fmt = [f.strip().lower() for f in line[7:].split(",")]
        elif in_events and line.startswith("Dialogue:") and fmt:
            parts = line[9:].split(",", len(fmt) - 1)
            row = dict(zip(fmt, (p.strip() for p in parts)))
            if row.get("style", "").lower() not in ("caption", "default"):
                continue
            plain = re.sub(r"\{[^}]*\}", "", row["text"])
            events.append([ass_time(row["start"]), ass_time(row["end"]), plain])
    displays = []
    for e in events:
        if displays and displays[-1][2] == e[2] and abs(e[0] - displays[-1][1]) < 0.02:
            displays[-1][1] = e[1]
        else:
            displays.append(list(e))  # a copy: merging must not change the raw events
    return events, displays


def check_captions(rep, path, total, label):
    g = f"Captions {label}"
    if not path.exists():
        rep.add(g, f"{path.name} exists", FAIL)
        return
    text = path.read_text(encoding="utf-8-sig")
    for section in ("[Script Info]", "[V4+ Styles]", "[Events]"):
        rep.add(g, f"section {section}", OK if section in text else FAIL)
    events, shown = caption_displays(text)
    rep.add(g, "has captions", OK if shown else WARN, f"{len(shown)} captions ({len(events)} karaoke events)")
    if not shown:
        return
    bad = [i for i, (a, b, _) in enumerate(events) if b < a]
    rep.add(g, "valid timings", OK if not bad else FAIL, f"invalid: {bad[:5]}" if bad else "")
    overlaps = sum(1 for x, y in zip(events, events[1:]) if y[0] < x[1] - 0.02)
    rep.add(g, "no overlapping captions", OK if not overlaps else FAIL, f"{overlaps} overlaps" if overlaps else "")
    if total:
        beyond = sum(1 for a, b, _ in events if b > total + 0.3)
        rep.add(g, "inside the video duration", OK if not beyond else FAIL, f"{beyond} past the end" if beyond else "")
    long_lines = [t for _, _, t in shown if len(t) > LIMITS["caption_max_chars"]]
    rep.add(g, f"lines ≤ {LIMITS['caption_max_chars']} characters", OK if not long_lines else WARN,
            f"e.g.: {long_lines[0][:40]}" if long_lines else "")
    fast = sum(1 for a, b, _ in shown if b - a < LIMITS["caption_min_s"])
    rep.add(g, f"none blinks < {LIMITS['caption_min_s']}s", OK if not fast else WARN,
            f"{fast} too fast" if fast else "")


def check_folder(folder, expect_vertical=None):
    folder = Path(folder)
    rep = Report(folder.name)
    print(f"\nValidating {folder}")
    work = folder / "work"
    for name in ("plan.json", "review.md"):
        rep.add("Files", name, OK if (folder / name).exists() else FAIL)
    words = check_transcript(rep, work / "transcript.json")
    plan = check_plan(rep, folder / "plan.json", words)
    source_dur = plan.get("source_duration") if plan else None
    plan_dur = plan.get("final_duration") if plan else None

    long_v, vert_v = folder / "long_16x9.mp4", folder / "vertical_9x16.mp4"
    rep.add("Files", "long_16x9.mp4", OK if long_v.exists() else FAIL)
    if expect_vertical is None:
        expect_vertical = vert_v.exists()
    if expect_vertical:
        rep.add("Files", "vertical_9x16.mp4", OK if vert_v.exists() else FAIL)

    if long_v.exists():
        check_final_video(rep, long_v, "16:9", source_dur, False, plan_dur)
        check_captions(rep, work / "captions_16x9.ass", duration(long_v), "16:9")
    if expect_vertical and vert_v.exists():
        check_final_video(rep, vert_v, "9:16", source_dur, True, plan_dur)
        check_captions(rep, work / "captions_9x16.ass", duration(vert_v), "9:16")
    rep.save(folder)
    return rep


# ------------------------------------------------------------ run and suite

def run_agent(video, extras, capture=False):
    t0 = time.time()
    r = subprocess.run([sys.executable, str(ROOT / "agent.py"), str(video), *map(str, extras)], cwd=ROOT,
                       capture_output=capture, text=True, encoding="utf-8", errors="replace")
    if capture:
        return r.returncode, time.time() - t0, (r.stdout or "") + (r.stderr or "")
    return r.returncode, time.time() - t0


def suite(with_ai=False):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        sys.exit(FFMPEG_HELP)
    from fixtures import create_fixtures
    fx_dir = ROOT / "tests" / "fixtures"
    fx = create_fixtures(fx_dir)
    t = fx["transcript"]
    cases = [
        ("tech, no AI, 16:9 + 9:16", ["--format", "tech", "--no-ai", "--transcript", t], True),
        ("vlog, no AI (more air, center crop)", ["--format", "vlog", "--no-ai", "--transcript", t], True),
        ("gameplay, no AI, no vertical", ["--format", "gameplay", "--no-ai", "--no-vertical", "--transcript", t], False),
        ("test mode (--test 8)", ["--format", "tech", "--no-ai", "--test", "8", "--transcript", fx["transcript_short"]], True),
    ]
    if with_ai:
        cases.append(("tech, with AI", ["--format", "tech", "--transcript", t], True))
    overall = Report("end-to-end suite")
    for name, extras, vertical in cases:
        print(f"\n=== {name} ===")
        folder = "suite-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        out = ROOT / "videos" / "edited" / folder
        if out.exists():
            shutil.rmtree(out)
        code, secs = run_agent(fx["video"], [*extras, "--direct", "--name", folder])
        overall.add("Suite", f"{name}: agent finished", OK if code == 0 else FAIL, f"{secs:.1f}s")
        if code == 0:
            rep = check_folder(out, expect_vertical=vertical)
            n_fail = rep.count(FAIL)
            overall.add("Suite", f"{name}: output valid", OK if not n_fail else FAIL,
                        f"{n_fail} failures, {rep.count(WARN)} warnings")
    # gameplay without commentary: the action must survive, the quiet part must not
    print("\n=== gameplay, silent stretch with action ===")
    folder = "suite-gameplay-silent-action"
    out = ROOT / "videos" / "edited" / folder
    shutil.rmtree(out, ignore_errors=True)
    code, secs = run_agent(fx["gameplay_video"], ["--format", "gameplay", "--no-ai", "--no-vertical", "--direct",
                                                  "--transcript", fx["gameplay_transcript"], "--name", folder])
    overall.add("Suite", "gameplay silent action: agent finished", OK if code == 0 else FAIL, f"{secs:.1f}s")
    if code == 0:
        rep = check_folder(out, expect_vertical=False)
        overall.add("Suite", "gameplay silent action: output valid", OK if not rep.failed else FAIL,
                    f"{rep.count(FAIL)} failures, {rep.count(WARN)} warnings")
        keeps = json.loads((out / "plan.json").read_text(encoding="utf-8"))["decisions"]["action_keeps"]
        covered = all(any(k["start"] <= a + 0.5 and k["end"] >= b - 0.5 for k in keeps) for a, b in fx["gameplay_bursts"])
        kept = sum(k["end"] - k["start"] for k in keeps)
        overall.add("Suite", "gameplay silent action: both bursts kept", OK if covered else FAIL,
                    f"{len(keeps)} keeps: " + ", ".join(f"{k['start']:.1f}–{k['end']:.1f}s" for k in keeps))
        overall.add("Suite", "gameplay silent action: quiet part dropped", OK if kept <= 12 else FAIL,
                    f"kept {kept:.1f}s of a 33s stretch (bursts are 5.5s)")
    # compilation ("vivências"): a folder of mismatched clips → one video, in recording order, nothing lost
    print("\n=== compilation: folder of mismatched clips ===")
    folder = "suite-compilation"
    out = ROOT / "videos" / "edited" / folder
    shutil.rmtree(out, ignore_errors=True)
    code, secs = run_agent(fx["compilation_dir"], ["--format", "vlog", "--no-ai", "--direct",
                                                   "--transcript", fx["compilation_transcript"], "--name", folder])
    overall.add("Suite", "compilation: agent finished", OK if code == 0 else FAIL, f"{secs:.1f}s")
    if code == 0:
        rep = check_folder(out, expect_vertical=True)
        # the clip with no audio track stays silent without music (--no-ai picks none): that one is expected
        real = [i for i in rep.items if i[2] == FAIL and not i[1].startswith("no silence")]
        overall.add("Suite", "compilation: output valid", OK if not real else FAIL,
                    "; ".join(i[1] for i in real) or f"{rep.count(WARN)} warnings (silent clip without music allowed)")
        plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        lengths = [round(c["end"] - c["start"]) for c in plan.get("clips", [])]
        overall.add("Suite", "compilation: clips joined in recording order", OK if lengths == fx["compilation_lengths"] else FAIL,
                    f"lengths {lengths}, expected {fx['compilation_lengths']} (date order, not name order)")
        silent = plan["clips"][1] if len(plan.get("clips", [])) == 3 else None
        kept = sum(max(0.0, min(k["end"], silent["end"]) - max(k["start"], silent["start"]))
                   for k in plan["decisions"]["action_keeps"]) if silent else 0
        overall.add("Suite", "compilation: silent clip kept", OK if kept >= 2 else FAIL, f"{kept:.1f}s of the silent clip")
    # robustness: a missing input must fail with a clear error
    code, _, text = run_agent(fx_dir / "does_not_exist.mp4", ["--format", "tech", "--no-ai"], capture=True)
    clear = code != 0 and "Traceback" not in text
    overall.add("Suite", "clear error on missing file", OK if clear else FAIL,
                "" if clear else "failed, but with a Traceback instead of a message")
    # robustness: --resume without a plan must fail clearly too
    code, _, text = run_agent(fx["video"], ["--format", "tech", "--resume", "--name", "suite-no-plan",
                                            "--transcript", t], capture=True)
    clear = code != 0 and "Traceback" not in text
    overall.add("Suite", "clear error on --resume without plan", OK if clear else FAIL, "")
    shutil.rmtree(ROOT / "videos" / "edited" / "suite-no-plan", ignore_errors=True)
    # unit tests
    if importlib.util.find_spec("pytest"):
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", str(ROOT / "tests")], cwd=ROOT)
        overall.add("Suite", "unit tests (pytest)", OK if r.returncode == 0 else FAIL)
    else:
        overall.add("Suite", "unit tests (pytest)", WARN, "pip install pytest")
    overall.save(ROOT / "videos" / "edited")
    return overall


# ------------------------------------------------------------ human checklist

def score(folder):
    folder = Path(folder)
    print(f"\nHuman review of {folder.name}: 0 = bad, 1 = ok, 2 = good\n")
    marks = []
    for i, q in enumerate(CHECKLIST, 1):
        while True:
            a = input(f"{i:2d}. {q} ").strip()
            if a in ("0", "1", "2"):
                break
            print("    answer 0, 1 or 2")
        why = input("    what was wrong? (enter to skip) ").strip() if a != "2" else ""
        marks.append((q, int(a), why))
    total = sum(m for _, m, _ in marks)
    verdict = "publish" if total >= PUBLISH_MIN_SCORE else "do NOT publish"
    lines = [f"\n## Human review {time.strftime('%Y-%m-%d')} — {total}/20 ({verdict})", ""]
    lines += [f"- [{m}] {q}" + (f" — {w}" if w else "") for q, m, w in marks]
    lines += ["", "After 7 days published: retention at 30 s = ___ · average view duration = ___ ·",
              "biggest drop at ___ s, and what was on screen: ___", ""]
    notes = folder / "notes.md"
    with notes.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"\n{total}/20 → {verdict}. Saved to {notes}.")
    if total < PUBLISH_MIN_SCORE:
        print(f"Next: fix the plan, run `python agent.py <video> --format <f> --resume`, "
              f"then `python agent.py review {folder}` to turn the notes into rules.")
    return total >= PUBLISH_MIN_SCORE


def main():
    _load_env()
    _add_local_tools()
    p = argparse.ArgumentParser(description="editor-agent validation")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("env")
    a = sub.add_parser("folder")
    a.add_argument("folder")
    r = sub.add_parser("run")
    r.add_argument("video")
    r.add_argument("rest", nargs=argparse.REMAINDER, help="agent.py options (--format, --test, ...)")
    s = sub.add_parser("score")
    s.add_argument("folder")
    su = sub.add_parser("suite")
    su.add_argument("--ai", action="store_true", help="also run one case with the AI planner (uses your API credit or plan limit)")
    a = p.parse_args()

    if a.cmd == "env":
        rep = Report("environment")
        check_env(rep)
        rep.save(ROOT / "videos" / "edited")
    elif a.cmd in ("folder", "run") and not shutil.which("ffprobe"):
        sys.exit(FFMPEG_HELP)
    elif a.cmd == "folder":
        rep = check_folder(a.folder)
    elif a.cmd == "run":
        rest = list(a.rest)
        if "--format" not in rest:
            rest += ["--format", "tech"]
        if "--name" not in rest:
            rest += ["--name", "validate-" + re.sub(r"[^a-z0-9]+", "-", Path(a.video).stem.lower()).strip("-")]
        if "--resume" not in rest and "--direct" not in rest:
            rest.append("--direct")
        code, secs = run_agent(a.video, rest)
        if code:
            sys.exit(f"the agent failed (code {code})")
        print(f"agent took {secs:.1f}s")
        rep = check_folder(ROOT / "videos" / "edited" / rest[rest.index("--name") + 1],
                           expect_vertical=False if "--no-vertical" in rest else None)
    elif a.cmd == "score":
        sys.exit(0 if score(a.folder) else 1)
    else:
        rep = suite(with_ai=a.ai)
    sys.exit(1 if rep.failed else 0)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
