"""Synthetic test videos (no footage of yours needed).

speech_with_pauses.mp4: 16 s, 1280x720. "Speech" = a 220 Hz tone in 4 blocks, with 1.5–2.5 s
pauses between them (the agent has to cut those pauses).
transcript.json: fake words placed inside the tone blocks, on the RAW video's timeline,
to test cutting, captions and assembly without depending on Whisper.
"""
import json
import subprocess
from pathlib import Path

BLOCKS = [(0.3, 3.0), (5.5, 8.0), (10.5, 12.5), (14.0, 15.6)]  # seconds with sound
WORDS = "bah mano olha isso aqui que coisa linda o git é lavar louça confia em mim.".split()
PER_BLOCK = [5, 4, 4, 3]


def create_fixtures(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "speech_with_pauses.mp4"
    if not video.exists():
        vol = "+".join(f"between(t,{a},{b})" for a, b in BLOCKS)
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=16",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=16",
            "-filter_complex", f"[1:a]volume='if({vol},0.5,0)':eval=frame[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(video)], check=True)

    words, it = [], iter(WORDS)
    for (a, b), n in zip(BLOCKS, PER_BLOCK):
        step = (b - a) / n
        for k in range(n):
            start = a + k * step
            words.append({"text": next(it), "start": round(start + 0.02, 2), "end": round(start + step - 0.05, 2)})
    transcript = folder / "transcript.json"
    transcript.write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")
    # version for --test 8: only what fits in the first 8 s of the raw video
    short = folder / "transcript_short.json"
    short.write_text(json.dumps({"words": [w for w in words if w["end"] <= 8.0]}, ensure_ascii=False), encoding="utf-8")
    out = {"video": str(video), "transcript": str(transcript), "transcript_short": str(short)}
    out.update(create_gameplay_fixture(folder))
    out.update(create_compilation_fixture(folder))
    return out


# compilation/: three phone-like clips that do NOT match — the agent must normalize, order by recording date
# (not by name) and keep the silent clip. Recording order: clip_c (speech) → clip_a (vertical, NO audio track)
# → clip_b (old 4:3 phone, 25 fps, speech).
COMPILATION = [  # (file, size, fps, seconds, speech blocks or None = no audio, creation_time)
    ("clip_c.mp4", "1280x720", 30, 8, [(0.5, 3.0), (4.0, 6.5)], "2026-01-01T10:00:00Z"),
    ("clip_a.mp4", "720x1280", 30, 6, None, "2026-01-01T10:05:00Z"),
    ("clip_b.mp4", "640x480", 25, 7, [(1.0, 4.0)], "2026-01-01T10:10:00Z"),
]
COMPILATION_WORDS = "chegamos olha a vista que lugar lindo mano bah que dia".split()


def create_compilation_fixture(folder):
    clips_dir = folder / "compilation"
    clips_dir.mkdir(parents=True, exist_ok=True)
    words, it, offset = [], iter(COMPILATION_WORDS), 0.0
    for name, size, fps, secs, speech, created in COMPILATION:
        video = clips_dir / name
        if not video.exists():
            cmd = ["ffmpeg", "-y", "-loglevel", "error",
                   "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={secs}"]
            if speech:
                vol = "+".join(f"between(t,{a},{b})" for a, b in speech)
                cmd += ["-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={secs}",
                        "-filter_complex", f"[1:a]volume='if({vol},0.5,0)':eval=frame[a]", "-map", "0:v", "-map", "[a]",
                        "-c:a", "aac"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    "-metadata", f"creation_time={created}", str(video)]
            subprocess.run(cmd, check=True)
        for a, b in speech or []:
            n = 4 if b - a > 2.6 else 3
            step = (b - a) / n
            for k in range(n):
                s = offset + a + k * step
                words.append({"text": next(it), "start": round(s + 0.02, 2), "end": round(s + step - 0.05, 2)})
        offset += secs
    transcript = folder / "compilation_transcript.json"  # on the JOINED timeline (8 + 6 + 7 s)
    transcript.write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")
    return {"compilation_dir": str(clips_dir), "compilation_transcript": str(transcript),
            "compilation_lengths": [c[3] for c in COMPILATION]}


# gameplay_silent_action.mp4: 40 s. Speech at the start and the end; in between 33 s of quiet "game"
# noise with two loud bursts (the action). In gameplay mode the agent must keep the bursts, not the quiet part.
GAME_SPEECH = [(0.3, 3.0), (36.0, 39.0)]
GAME_BURSTS = [(12.0, 15.0), (24.0, 26.5)]
GAME_WORDS = "bah olha esse salto agora sim deu certo mano".split()


def create_gameplay_fixture(folder):
    video = folder / "gameplay_silent_action.mp4"
    if not video.exists():
        speech = "+".join(f"between(t,{a},{b})" for a, b in GAME_SPEECH)
        bursts = "+".join(f"between(t,{a},{b})" for a, b in GAME_BURSTS)
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=40",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=40",
            "-f", "lavfi", "-i", "anoisesrc=color=pink:sample_rate=48000:duration=40:seed=7",
            "-filter_complex",
            f"[1:a]volume='if({speech},0.5,0)':eval=frame[v];"
            f"[2:a]volume='if({speech},0,if({bursts},0.5,0.02))':eval=frame[g];"
            "[v][g]amix=inputs=2:normalize=0[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(video)], check=True)
    words, it = [], iter(GAME_WORDS)
    for (a, b), n in zip(GAME_SPEECH, (4, 5)):
        step = (b - a) / n
        for k in range(n):
            s = a + k * step
            words.append({"text": next(it), "start": round(s + 0.02, 2), "end": round(s + step - 0.05, 2)})
    transcript = folder / "gameplay_transcript.json"
    transcript.write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")
    return {"gameplay_video": str(video), "gameplay_transcript": str(transcript), "gameplay_bursts": GAME_BURSTS}


if __name__ == "__main__":
    print(create_fixtures(Path(__file__).parent / "fixtures"))
