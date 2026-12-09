"""Stage 3 — Understand: word-by-word transcript (+ scene cuts, on request).

Writes `transcript.json`:
    {"model": "small", "source": "...", "words": [{"i": 0, "text": "Bah", "start": 0.42, "end": 0.61}, ...],
     "sentences": [{"first": 0, "last": 14, "start": 0.42, "end": 4.9}], "scenes": [12.3, 40.1]}
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from editor.core import VOCABULARY, log, read_json, require, warn, write_json

SENTENCE_END = (".", "?", "!", "…")


def transcribe(audio: Path, work: Path, whisper_model: str = "small", use_whisperx: bool = False,
               language: str = "pt") -> dict:
    target = work / "transcript.json"
    if target.exists():
        data = read_json(target)
        fresh = target.stat().st_mtime >= audio.stat().st_mtime  # new audio (new clips, new video) → transcribe again
        if (fresh and data.get("model") == whisper_model and data.get("source") == str(audio)
                and data.get("vocabulary", "") == vocabulary()[1]):
            log(f"Transcript already exists ({len(data['words'])} words), reusing it.")
            return data

    try:
        from faster_whisper import WhisperModel
    except ImportError as err:
        raise SystemExit("faster-whisper is missing (pip install -r requirements.txt).") from err

    samples = decode_16k(audio)
    device, compute = _device()
    hint = "" if whisper_model in ("tiny", "base") else " (slow PC: use --whisper base)"
    log(f"Transcribing {len(samples) / 16000:.0f} s with Whisper '{whisper_model}' on {device}{hint}.")
    try:
        segments = _run_whisper(WhisperModel, whisper_model, device, compute, samples, language)
    except Exception as err:  # CUDA present but cuBLAS/cuDNN missing is the usual case
        if device == "cpu":
            raise
        warn(f"Whisper failed on the GPU ({str(err).splitlines()[0][:120]}); retrying on the CPU.")
        device, compute = "cpu", "int8"
        segments = _run_whisper(WhisperModel, whisper_model, device, compute, samples, language)

    words, sentences = [], []
    for seg in segments:
        first = len(words)
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append({"i": len(words), "text": text, "start": round(w.start, 3), "end": round(w.end, 3)})
        if len(words) > first:
            sentences.append({"first": first, "last": len(words) - 1,
                              "start": words[first]["start"], "end": words[-1]["end"]})

    if use_whisperx:
        _align_whisperx(audio, words, sentences, language, device)

    data = {"model": whisper_model, "source": str(audio), "words": words, "sentences": sentences, "scenes": [],
            "vocabulary": vocabulary()[1]}
    write_json(target, data)
    log(f"{len(words)} words transcribed.")
    return data


def load_transcript(path: Path, work: Path) -> dict:
    """Use an existing transcript instead of Whisper (tests, or a transcript you fixed by hand).

    Accepts the full format above or a bare list of {"text", "start", "end"}.
    """
    data = read_json(path)
    raw = data["words"] if isinstance(data, dict) else data
    words = [{"i": i, "text": str(w["text"]).strip(), "start": float(w["start"]), "end": float(w["end"])}
             for i, w in enumerate(raw)]
    sentences = data.get("sentences") if isinstance(data, dict) else None
    if not sentences:
        sentences = build_sentences(words)
    out = {"model": "external", "source": str(path), "words": words, "sentences": sentences,
           "scenes": data.get("scenes", []) if isinstance(data, dict) else []}
    write_json(work / "transcript.json", out)
    log(f"Using the transcript in {path} ({len(words)} words).")
    return out


def build_sentences(words: list[dict], max_gap: float = 0.7) -> list[dict]:
    """Group words into sentences on punctuation or long gaps."""
    sentences, first = [], 0
    for k, w in enumerate(words):
        ends = w["text"].endswith(SENTENCE_END)
        gap = words[k + 1]["start"] - w["end"] if k + 1 < len(words) else 0
        if ends or gap > max_gap or k == len(words) - 1:
            sentences.append({"first": first, "last": k, "start": words[first]["start"], "end": w["end"]})
            first = k + 1
    return sentences


def detect_scenes(video: Path, data: dict, work: Path) -> list[float]:
    """Scene cuts in the raw video (useful in screen recordings/gameplay to find window changes)."""
    try:
        from scenedetect import ContentDetector, detect
    except ImportError:
        warn("PySceneDetect not installed; skipping scenes.")
        return []
    log("Detecting scene cuts (can be slow on a slow PC).")
    scenes = [round(start.get_seconds(), 3) for start, _ in detect(str(video), ContentDetector())][1:]
    data["scenes"] = scenes
    write_json(work / "transcript.json", data)
    return scenes


def decode_16k(audio: Path):
    """Decode with ffmpeg into 16 kHz mono float32 — Whisper's input — without depending on PyAV."""
    import numpy as np

    proc = subprocess.run([require("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", str(audio),
                           "-f", "f32le", "-ac", "1", "-ar", "16000", "-"], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg could not decode {audio}: {proc.stderr.decode(errors='replace')[-500:]}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


MAX_VOCABULARY = 60  # Whisper's prompt holds ~224 tokens; more words push the context out


def vocabulary(path: Path = VOCABULARY) -> tuple[str | None, str]:
    """style/vocabulary.json → (initial_prompt for Whisper, the same words joined as hotwords).

    Slang and technical terms the creator says ("bah", "BigQuery", game names) so Whisper spells them right.
    Never personal terms here: this file is versioned (those go in anonymity.json)."""
    if not path.exists():
        return None, ""
    words = [w.strip() for w in read_json(path).get("words", []) if str(w).strip()][:MAX_VOCABULARY]
    if not words:
        return None, ""
    joined = ", ".join(words)
    return f"Vídeo informal em português do Brasil. Termos: {joined}.", joined


def _run_whisper(WhisperModel, name, device, compute, samples, language) -> list:
    whisper = WhisperModel(name, device=device, compute_type=compute)
    prompt, hotwords = vocabulary()
    segments, _ = whisper.transcribe(
        samples, language=language, word_timestamps=True, vad_filter=True,
        condition_on_previous_text=False,  # avoids repeated sentences over music/silence
        initial_prompt=prompt, hotwords=hotwords or None,
    )
    return list(segments)  # the generator runs here, so GPU errors surface inside the try


def _device() -> tuple[str, str]:
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


def _align_whisperx(audio: Path, words: list[dict], sentences: list[dict], language: str, device: str) -> None:
    """Refine each word's timing with WhisperX (karaoke captions get tighter)."""
    try:
        import whisperx
    except ImportError:
        warn("WhisperX not installed; keeping faster-whisper's timings.")
        return
    log("Refining word timings with WhisperX.")
    sound = whisperx.load_audio(str(audio))
    align_model, meta = whisperx.load_align_model(language_code=language, device=device)
    inputs = [{"start": s["start"], "end": s["end"],
               "text": " ".join(w["text"] for w in words[s["first"]:s["last"] + 1])} for s in sentences]
    result = whisperx.align(inputs, align_model, meta, sound, device, return_char_alignments=False)

    # Only replace timings when the sentence's word count matches (otherwise keep the original).
    for sentence, seg in zip(sentences, result.get("segments", [])):
        new = seg.get("words", [])
        original = words[sentence["first"]:sentence["last"] + 1]
        if len(new) != len(original):
            continue
        for w, n in zip(original, new):
            if "start" in n and "end" in n:
                w["start"], w["end"] = round(n["start"], 3), round(n["end"], 3)
