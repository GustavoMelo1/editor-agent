"""editor-agent — takes raw footage and returns it edited in the channel's style.

Usage:
    python agent.py videos/raw/video.mp4 --format tech              # plans and STOPS for your review
    python agent.py videos/raw/video.mp4 --format tech --resume     # renders with plan.json (edited or not)
    python agent.py videos/raw/video.mp4 --format tech --direct     # plans and renders without stopping
    python agent.py videos/raw/video.mp4 --format vlog --test 180 --no-ai   # quick Phase 0 test
    python agent.py videos/raw/viagem/ --format vlog                # a FOLDER of clips → one compilation ("vivências")
    python agent.py review videos/edited/<video>                    # your corrections become rules
    python agent.py montage videos/raw/viagem/ --style vivencias    # TikTok/Reels edit cut on the beat
    python agent.py learn vivencias                                 # reference edits → montage recipe
    python agent.py analyze --format tech                           # reference channels → techniques.md

Everything for one video lives in videos/edited/<video>/: plan.json, review.md, log.jsonl (every AI call, raw),
the videos and work/ (intermediates). The plan is made by small bots (editor/ai/bots/, prompts in prompts/).
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

from editor import anonymity
from editor.video import action, gather
from editor.fx.autofx import add_auto_sfx
from editor.fx.sfxgen import ensure_default_sfx
from editor.core import (CAPTION_STYLE, FORMATS, INTENSITY, OUTPUT, log, probe_video, read_json, slug,
                           timestamp, warn, write_json)
from editor.video.cuts import compute_segments, words_in_output
from editor.video.understand import decode_16k, detect_scenes, load_transcript, transcribe
from editor.fx.graphics import moments_in_output, write_animation_requests, write_ass
from editor.video.clean import ambient_audio, clean_audio, prepare_source
from editor.video.assemble import cut_and_join, mix
from editor.ai.bots import guardian
from editor.ai.planner import folders_with_sound, hook_problem, make_plan
from editor.ai.plan import Plan
from editor.video.publish import chapters, otio_timeline, render_long, render_vertical, thumbnail
from editor.ai.review import heard_indices, learn, write_review


def pacing_for(fmt: str) -> dict:
    intensity = read_json(INTENSITY)
    return {**intensity["common"], **intensity["formats"][fmt]}


def input_name(paths: list[Path]) -> str:
    """Output folder name: the file name, the folder name, or the first file + "-compilation"."""
    if len(paths) == 1:
        return slug(paths[0].name if paths[0].is_dir() else paths[0].stem)
    return slug(paths[0].stem) + "-compilation"


def edit(args: argparse.Namespace) -> None:
    paths = [Path(v).resolve() for v in args.video]
    for p in paths:
        if not p.exists():
            raise SystemExit(f"Input not found: {p}")
    name = args.name or input_name(paths) + (f"-test{int(args.test)}" if args.test else "")
    out = OUTPUT / name
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)

    # 1: one video, or several clips joined into one (compilation)
    clips: list[dict] = []
    if len(paths) == 1 and paths[0].is_file():
        video = paths[0]
    else:
        files = gather.list_clips(paths, args.order)
        if len(files) == 1:
            video = files[0]
        else:
            log(f"{len(files)} clips, in {'recording' if args.order == 'date' else 'file name'} order: "
                + ", ".join(f.name for f in files))
            video, clips = gather.build_source(files, work)

    pacing = pacing_for(args.format)
    ensure_default_sfx()
    style = read_json(CAPTION_STYLE)

    # 1-3: clean and understand
    source = prepare_source(video, work, args.test)
    info = probe_video(source)
    if not info["has_audio"]:
        raise SystemExit("The video has no audio — the agent edits from the speech.")
    voice = clean_audio(source, work, denoise=not args.no_denoise)
    existing = work / "transcript.json"
    if args.resume and existing.exists() and not args.transcript:
        data = read_json(existing)  # the plan's word indices point into THIS transcript: never redo it on resume
        log(f"Resuming with the transcript the plan was made on ({len(data['words'])} words).")
    elif args.transcript:
        data = load_transcript(Path(args.transcript), work)
    else:
        data = transcribe(voice, work, args.whisper, use_whisperx=args.whisperx)
    words, sentences = data["words"], data["sentences"]
    scenes = detect_scenes(source, data, work) if args.scenes else data.get("scenes", [])
    clip_starts = [c for c in gather.boundaries(clips) if c < info["duration"]]  # --test may cut clips off
    scenes = sorted(set(scenes) | set(clip_starts))  # a new clip is a new shot: the zoom resets there
    hits = anonymity.find(words)
    if hits:
        warn(f"{len(hits)} stretch(es) in the speech may identify you. They will be cut.")

    # 4: planner
    plan_p = out / "plan.json"
    if args.resume:
        if not plan_p.exists():
            raise SystemExit("There is no plan.json yet. Run without --resume first.")
        plan = Plan.model_validate(read_json(plan_p))
        log("Using the plan.json in the folder (with your edits, if any).")
    else:
        visible = [c for c in clips if c["start"] < info["duration"]]
        dec, hits, bots = make_plan(words, sentences, args.format, pacing, hits, no_ai=args.no_ai, clips=visible,
                                    log_path=out / "log.jsonl")
        used = bots.get("cutter", {}).get("model", "no-ai")
        silent_cfg = pacing.get("silent", {"mode": "cut", "min_s": 10})
        samples = decode_16k(work / "raw_voice.wav") if silent_cfg.get("mode") == "peaks" else None
        dec.action_keeps, stretches = action.propose(words, info["duration"], samples, scenes, silent_cfg,
                                                      clip_starts if clips else None)
        if stretches:
            kept = sum(r["kept_s"] for r in stretches)
            log(f"{len(stretches)} stretch(es) without speech ({silent_cfg.get('mode')}): "
                f"keeping {kept:.0f} s of {sum(r['end'] - r['start'] for r in stretches):.0f} s.")
        plan = Plan(video=name, format=args.format, created_at=datetime.now().isoformat(timespec="seconds"),
                    model=used, source_duration=info["duration"], decisions=dec, silent_stretches=stretches,
                    clips=[{"n": c["n"], "start": c["start"], "end": c["end"]} for c in clips], bots=bots)

    errors = plan.index_errors(len(words))
    if errors:
        raise SystemExit("The plan has bad word indices:\n  " + "\n  ".join(errors))

    if args.resume:  # the plan keeps the guardian's marks; the term list may have grown since
        hits = guardian.merge(hits, [h for h in plan.anonymity if h.get("source") == "ai"])
    plan.anonymity = hits
    plan.segments = compute_segments(words, plan.decisions, pacing, info["fps"], info["duration"], scenes)
    plan.final_duration = round(sum(s.duration for s in plan.segments), 3)
    write_json(plan_p, plan.model_dump())
    if not args.resume:
        shutil.copy(plan_p, out / "plan_original.json")  # keeps what the AI did, for `review`

    if clips and not plan.decisions.music and any(s.kind == "action" for s in plan.segments):
        moods = folders_with_sound("music")
        warn("Compilation without music: the clips with no speech will play with only their own sound "
             f"(or silence). Set decisions.music in plan.json (moods: {', '.join(moods) or 'none yet'}) and --resume.")

    moments = moments_in_output(plan.decisions.moments, words, plan.segments)
    moments = add_auto_sfx(moments, plan.segments, pacing, folders_with_sound("sfx"))
    review = write_review(plan, words, moments, pacing, out / "review.md")
    log(f"{timestamp(plan.source_duration)} → {timestamp(plan.final_duration)} "
        f"in {len(plan.segments)} pieces. Review: {review}")

    leaked = anonymity.leaks(hits, heard_indices(plan.decisions))
    if leaked and not args.ignore_anonymity:
        for h in leaked:
            warn(f"[{timestamp(h['start'])}] '{h['term']}' is still in the video.")
        raise SystemExit("Stopped before rendering because of anonymity. Cut it in plan.json and run --resume.")

    # a hook edited by hand (or written by an older version); marked words are the gate above
    problem = hook_problem(plan.decisions.hook, words, plan.decisions.keeps, [], pacing)
    if problem:
        raise SystemExit(f"The hook in plan.json cannot open the video: {problem}. "
                         "Fix decisions.hook (or set it to null) and run --resume.")

    if not (args.resume or args.direct):
        log("Plan ready. Read review.md, edit plan.json if you want, and run again with --resume.")
        return

    # 6: assemble
    ambient = ambient_audio(work) if any(s.kind == "action" for s in plan.segments) else None
    joined = cut_and_join(source, voice, plan.segments, info, work, ambient, pacing.get("punch_ramp_s", 0.3))
    base = mix(joined, moments, plan.decisions.music, pacing, plan.final_duration, work, name)

    # 5: graphics (captions, text, markers) — in both aspect ratios
    out_words = words_in_output(words, plan.segments)
    markers = not args.no_markers
    ass_h = write_ass(out_words, moments, style, info["width"], info["height"], False, markers, work / "captions_16x9.ass")
    requests = write_animation_requests(name, moments, out)
    if requests:
        log(f"Animation requests in {requests}.")

    # 7: output
    done = [render_long(base, ass_h, out)]
    if not args.no_vertical:
        ass_v = write_ass(out_words, moments, style, 1080, 1920, True, markers, work / "captions_9x16.ass")
        done.append(render_vertical(base, ass_v, out, pacing.get("vertical", "blur_fill")))
    for extra in (thumbnail(base, plan, out, style), otio_timeline(plan, source, info["fps"], moments, out),
                  chapters(moments, out)):
        if extra:
            done.append(extra)

    log("Done:\n  " + "\n  ".join(str(f) for f in done))
    log(f"After watching: write what you thought in notes.md and run `python agent.py review {out}`.")


def montage_cmd(argv: list[str]) -> None:
    from editor.montage import build

    p = argparse.ArgumentParser(prog="agent.py montage",
                                description="Short vertical edit cut on the music's beat (TikTok/Reels/Shorts).")
    p.add_argument("clips", nargs="+", help="a folder of clips (or several files)")
    p.add_argument("--style", help="follow references/recipes/montage_<style>.json (see `agent.py learn`)")
    p.add_argument("--mood", help="music folder to pick from (calm, epic, tense, upbeat)")
    p.add_argument("--music", help="this track instead of one from library/effects/music/")
    p.add_argument("--length", type=float, metavar="S", help="target length in seconds")
    p.add_argument("--order", choices=("date", "name"), default="date", help="clip order (default: recording date)")
    p.add_argument("--name", help="folder name under videos/edited/")
    p.add_argument("--resume", action="store_true", help="render using the montage.json in the folder")
    p.add_argument("--direct", action="store_true", help="do not stop for review")
    a = p.parse_args(argv)
    paths = [Path(v).resolve() for v in a.clips]
    name = a.name or input_name(paths) + "-montage"
    build.run_montage(gather.list_clips(paths, a.order), OUTPUT / name, name,
                      Path(a.music).resolve() if a.music else None, a.length, a.resume, a.direct, a.style, a.mood)


def learn_cmd(argv: list[str]) -> None:
    from editor.montage import references

    p = argparse.ArgumentParser(prog="agent.py learn",
                                description="Measure the reference edits in references/edits/<topic>/ → a montage recipe.")
    p.add_argument("topic", help="a folder in references/edits/, or 'all'")
    p.add_argument("--cookies", metavar="BROWSER", help="use this browser's login to download (chrome, edge, firefox)")
    p.add_argument("--keep", action="store_true", help="do not delete the videos after measuring")
    p.add_argument("--no-ai", action="store_true", help="measure only; the videos stay, to be watched later")
    a = p.parse_args(argv)
    names = references.topics() if a.topic == "all" else [a.topic]
    if not names or not (references.EDITS / names[0]).is_dir():
        raise SystemExit(f"Create references/edits/<topic>/ and drop edits (or a links.txt) in it. "
                         f"Topics now: {', '.join(references.topics()) or 'none'}")
    for topic in names:
        references.analyze_topic(topic, keep=a.keep, cookies=a.cookies, no_ai=a.no_ai)


COMMANDS = """commands:
  agent.py <video|folder> --format F   edit a video (or a folder of clips) in the channel's style
  agent.py inbox                       route every video dropped in videos/inbox/ (references vs your footage)
  agent.py montage <folder>            short edit cut on the music's beat (TikTok/Reels)
  agent.py learn <topic|all>           reference edits → montage recipe
  agent.py analyze --format F          reference channels → style/techniques.md
  agent.py review videos/edited/<v>    your corrections become rules
  agent.py library                     download/rebuild the sound, music and font library"""


def main(argv: list[str]) -> None:
    if argv and argv[0] == "montage":
        return montage_cmd(argv[1:])
    if argv and argv[0] == "learn":
        return learn_cmd(argv[1:])
    if argv and argv[0] == "analyze":
        from editor.ai import channels
        return channels.main(argv[1:])
    if argv and argv[0] == "inbox":
        from editor import inbox
        p = argparse.ArgumentParser(prog="agent.py inbox",
                                    description="Route every video in videos/inbox/: references are measured, your footage is filed.")
        p.add_argument("--dry-run", action="store_true", help="only report what would happen")
        p.add_argument("--no-ai", action="store_true", help="measure references without the watcher bot")
        a = p.parse_args(argv[1:])
        inbox.run_inbox(a.dry_run, a.no_ai)
        return
    if argv and argv[0] == "library":
        from editor.fx import library
        return library.main(argv[1:])
    if argv and argv[0] == "review":
        p = argparse.ArgumentParser(prog="agent.py review", description="Your corrections become rules in rules.md.")
        p.add_argument("folder", help="videos/edited/<video>")
        p.add_argument("--no-ai", action="store_true", help="only write differences.json")
        p.add_argument("--yes", action="store_true", help="accept every proposed rule without asking")
        a = p.parse_args(argv[1:])
        learn(Path(a.folder), no_ai=a.no_ai, accept_all=a.yes)
        return

    p = argparse.ArgumentParser(description="Edit a raw video in the channel's style.", epilog=COMMANDS,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("video", nargs="+", help="a video, several videos, or a folder of clips (compilation)")
    p.add_argument("--order", choices=("date", "name"), default="date",
                   help="clip order in a compilation: recording date (default) or file name")
    p.add_argument("--format", required=True, choices=FORMATS)
    p.add_argument("--name", help="folder name under videos/edited/ (default: the file name)")
    p.add_argument("--test", type=float, metavar="S", help="use only the first S seconds")
    p.add_argument("--no-ai", action="store_true", help="basic plan without calling the AI (zero cost)")
    p.add_argument("--whisper", default="small", help="model size: tiny, base, small, medium")
    p.add_argument("--whisperx", action="store_true", help="refine word timings with WhisperX")
    p.add_argument("--transcript", help="use this transcript JSON instead of running Whisper")
    p.add_argument("--scenes", action="store_true", help="detect scene cuts (window changes, gameplay)")
    p.add_argument("--no-denoise", action="store_true")
    p.add_argument("--resume", action="store_true", help="render using the plan.json in the folder")
    p.add_argument("--direct", action="store_true", help="do not stop for review")
    p.add_argument("--no-vertical", action="store_true")
    p.add_argument("--no-markers", action="store_true", help="remove the red B-roll/character markers")
    p.add_argument("--ignore-anonymity", action="store_true", help="render even with a sensitive term in the video")
    edit(p.parse_args(argv))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        raise SystemExit("Interrupted.")
    except RuntimeError as err:  # ffmpeg/AI failures: a clear message instead of a traceback
        raise SystemExit(f"ERROR: {err}")
