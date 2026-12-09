"""Stage 2 — Clean: remove noise from the voice and bring loudness to a standard level.

Silence cutting does NOT live here: it comes from the transcript (editor/video/cuts.py), because
cutting by volume produces hundreds of choppy pieces; cutting between words produces few clean ones.
To compare, run auto-editor separately on the same video.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from editor.core import log, run, warn

VOICE_TARGET_LUFS = -16  # the final mix goes to -14 (YouTube's reference level)


def prepare_source(video: Path, work: Path, test_seconds: float | None) -> Path:
    """With --test N, work on the first N seconds only (re-encoded so the cut is exact)."""
    if not test_seconds:
        return video
    target = work / f"source_{int(test_seconds)}s.mp4"
    if not target.exists() or target.stat().st_mtime < video.stat().st_mtime:  # input changed → cut again
        log(f"Test mode: using only the first {int(test_seconds)} s.")
        run(["ffmpeg", "-i", str(video), "-t", str(test_seconds), "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "18", "-c:a", "aac", "-b:a", "192k", str(target)])
    return target


def clean_audio(source: Path, work: Path, denoise: bool = True) -> Path:
    """Write clean_voice.wav on the same timeline as the video."""
    clean = work / "clean_voice.wav"
    if clean.exists() and clean.stat().st_mtime > source.stat().st_mtime:
        log("Clean audio already exists, reusing it.")
        return clean

    raw = work / "raw_voice.wav"
    run(["ffmpeg", "-i", str(source), "-vn", "-ac", "1", "-ar", "48000", str(raw)])

    denoised = _denoise(raw, work) if denoise else raw

    log(f"Normalizing the voice to {VOICE_TARGET_LUFS} LUFS.")
    run(["ffmpeg", "-i", str(denoised), "-af", f"highpass=f=70,loudnorm=I={VOICE_TARGET_LUFS}:TP=-1.5:LRA=11",
         "-ar", "48000", str(clean)])
    return clean


def ambient_audio(work: Path) -> Path:
    """The raw track at the same loudness, WITHOUT denoise: game sound and ambience for action segments
    (denoise would erase exactly the sound that makes a silent stretch worth keeping)."""
    raw, target = work / "raw_voice.wav", work / "ambient_audio.wav"
    if not target.exists() or target.stat().st_mtime < raw.stat().st_mtime:
        run(["ffmpeg", "-i", str(raw), "-af", f"loudnorm=I={VOICE_TARGET_LUFS}:TP=-1.5:LRA=11",
             "-ar", "48000", str(target)])
    return target


def _denoise(raw: Path, work: Path) -> Path:
    target = work / "denoised_voice.wav"
    if shutil.which("deepFilter"):
        log("Removing noise with DeepFilterNet.")
        folder = work / "deepfilter"
        folder.mkdir(exist_ok=True)
        run(["deepFilter", str(raw), "-o", str(folder)])
        produced = next(folder.glob("*.wav"), None)
        if produced:
            produced.replace(target)
            return target
        warn("DeepFilterNet produced no file; falling back to ffmpeg's filter.")
    else:
        log("DeepFilterNet not installed; using ffmpeg's afftdn (simpler).")
    run(["ffmpeg", "-i", str(raw), "-af", "afftdn=nf=-25", str(target)])
    return target
