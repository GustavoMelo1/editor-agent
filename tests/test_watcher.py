"""The watcher: what it measures (on synthetic pictures) and what it does with the AI's reply (a fake `ask`)."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

cv2 = pytest.importorskip("cv2")
import numpy as np  # noqa: E402

from editor import inbox  # noqa: E402
from editor.ai.bots import base, common, watcher  # noqa: E402
from editor.core import Reply  # noqa: E402
from editor.montage import look, references  # noqa: E402

W, H, RATE = 640, 360, 30


def scene(seed):
    """A picture with plenty of detail to track (not too bright, so white text stands out)."""
    rng = np.random.default_rng(seed)
    blocks = rng.integers(20, 130, (18, 32, 3), np.uint8)
    return cv2.resize(blocks, (W, H), interpolation=cv2.INTER_NEAREST)


def zoomed(img, z):
    m = cv2.getRotationMatrix2D((W / 2, H / 2), 0, z)
    return cv2.warpAffine(img, m, (W, H), borderMode=cv2.BORDER_REFLECT)


def small_gray(imgs):
    return np.stack([cv2.cvtColor(cv2.resize(i, (320, 180), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
                     for i in imgs])


def write(img, text, at, size):
    cv2.putText(img, text, at, cv2.FONT_HERSHEY_SIMPLEX, size, (255, 255, 255), max(2, int(size * 2)), cv2.LINE_AA)
    return img


# ---------- movement ----------

@pytest.mark.parametrize("zooms, expected", [
    (np.linspace(1.0, 1.3, 30), "zoom_in"),
    (np.linspace(1.3, 1.0, 30), "zoom_out"),
    ([1.0] * 12 + [1.07, 1.14, 1.2] + [1.2] * 12, "punch"),
    ([1.0] * 30, "static"),
])
def test_movement_of_a_take(zooms, expected):
    img = scene(1)
    assert look.movement(small_gray([zoomed(img, z) for z in zooms])) == expected


def test_pan():
    img = scene(2)
    assert look.movement(small_gray([np.roll(img, -6 * k, axis=1) for k in range(20)])) == "pan"


def test_unrelated_pictures_are_unsure_never_a_zoom():
    assert look.movement(small_gray([scene(k) for k in range(12)])) == "unsure"


def test_shaking_phone_is_not_a_zoom():
    img, rng = scene(3), np.random.default_rng(0)
    shaky = [zoomed(np.roll(img, rng.integers(-12, 12, 2), axis=(0, 1)), 1 + rng.uniform(0, 0.04)) for _ in range(30)]
    assert look.movement(small_gray(shaky)) in ("unsure", "static")


def test_jump_zoom_across_a_cut():
    a, b, other = small_gray([scene(1), zoomed(scene(1), 1.12), scene(9)])
    assert look.is_jump_zoom(a, b) and not look.is_jump_zoom(a, a) and not look.is_jump_zoom(a, other)


def test_transitions():
    flat = np.full(60, 100.0)
    fade, flash = flat.copy(), flat.copy()
    fade[28:33] = [60, 20, 5, 20, 60]
    flash[30] = 250
    to_black = np.r_[np.full(30, 200.0), np.full(30, 5.0)]  # a dark picture after a bright one is just a cut
    assert [look.transition(x, 3.0) for x in (flat, fade, flash)] == ["cut", "fade", "flash"]
    assert look.transition(to_black, 3.0) == look.transition(to_black[::-1], 3.0) == "cut"


# ---------- text ----------

def box(text, y=0.5, x=0.5):
    return {"text": text, "x": x, "y": y, "h": 0.05}


def test_watermark_is_not_text_even_when_it_jumps_between_corners():
    frames = [[box("TikTok", 0.05, 0.1), box("@ alguem", 0.1, 0.1)], [box("TikTok", 0.9, 0.9), box("@alguem", 0.95, 0.9)],
              [box("TikTok", 0.05, 0.1), box("OLHA ISSO", 0.8)], [box("Tik Tok", 0.9, 0.9)]]
    marks = look.watermarks(frames)
    out = [look.text_of(f, marks) for f in frames]
    assert [o["present"] for o in out] == [False, False, True, False]
    assert out[2]["zone"] == "bottom" and out[2]["words"] == 2
    assert "OLHA" not in json.dumps(out)  # what it says is never kept


def test_black_bars_are_cropped():
    frames = np.zeros((5, 320, 180, 3), np.uint8)
    frames[:, 100:220] = 90
    top, bottom, left, right = look.black_bars(frames)
    assert abs(top - 100 / 320) < 0.01 and abs(bottom - 220 / 320) < 0.01 and (left, right) == (0.0, 1.0)


# ---------- rows ----------

def test_long_takes_become_several_rows_and_the_limit_keeps_the_start():
    takes = [{"start": 0, "end": 12, "movement": "static"}, {"start": 12, "end": 14, "movement": "static"},
             {"start": 14, "end": 16, "movement": "static", "end_card": True}]
    rows = look.rows_of({"takes": takes})
    assert [(r["n"], r["take"]) for r in rows] == [(0, 0), (1, 0), (2, 0), (3, 1)]
    many = look.rows_of({"takes": [{"start": k / 2, "end": k / 2 + 0.5} for k in range(200)]})
    assert len(many) == 60 and [r["start"] for r in many[:10]] == [k / 2 for k in range(10)]
    assert many[-1]["start"] == 99.5


# ---------- a whole synthetic video ----------

@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """9 s: take 1 still with a big text on top; take 2 slow zoom in; take 3 still and empty. A watermark all along."""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    pytest.importorskip("rapidocr")
    path = tmp_path_factory.mktemp("watch") / "synthetic.mp4"
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                             "-s", f"{W}x{H}", "-r", str(RATE), "-i", "-", "-f", "lavfi", "-i",
                             "sine=frequency=220:duration=9", "-c:v", "libx264", "-preset", "veryfast",
                             "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], stdin=subprocess.PIPE)
    for k in range(9 * RATE):
        t = k / RATE
        img = scene(1 + int(t // 3))
        if 3 <= t < 6:
            img = zoomed(img, 1 + 0.3 * (t - 3) / 3)
        if t < 3:
            write(img, "TEXTO GRANDE", (110, 70), 1.8)
        write(img, "TikTok", (530, 345), 0.8)
        proc.stdin.write(img.tobytes())
    proc.stdin.close()
    assert proc.wait() == 0
    return path


@pytest.fixture(scope="module")
def seen(video):
    return look.look_at(video, 9.0, [3.0, 6.0])


def test_finds_the_zoom_and_the_text_and_invents_nothing(seen):
    still, zoom, empty = seen["takes"]
    assert zoom["movement"] == "zoom_in"
    assert still["text"]["present"] and still["text"]["zone"] == "top"
    assert not zoom["text"]["present"] and not empty["text"]["present"]  # the watermark does not count
    assert still["movement"] == empty["movement"] == "static"
    total = look.summary(seen)
    assert total["zooms_per_min"] == round(1 / 9 * 60, 1) and total["takes_with_text"] == 0.33


def test_the_saved_measurement_never_has_the_text(seen):
    assert "GRANDE" not in json.dumps(seen).upper()


def test_strips_show_every_row(video, seen, tmp_path):
    sheets = look.strips(video, look.rows_of(seen), seen["crop"], tmp_path)
    assert len(sheets) == 1
    assert cv2.imread(str(sheets[0])).shape[:2] == (3 * (180 + 24), 4 * (320 + 4))


# ---------- the AI's part ----------

REPLY = {
    "rows": [{"n": 0, "scene": "animation", "text": ["title"], "text_entry": "pop", "effect": "text"},
             {"n": 77, "scene": "face"}],
    "map": [{"start": 0, "end": 3, "role": "hook", "speech": "faz uma pergunta", "screen": "título grande", "sound": "baixo"},
            {"start": 3, "end": 9, "role": "explain", "speech": "responde", "screen": "zoom lento", "sound": ""}],
    "works": [{"at": 0, "technique": "título antes da fala", "why": "cria curiosidade"}],
    "ideas": [{"technique": "pergunta escrita", "ours": ["print com uma pergunta", "pergunta na voz, tela parada"]}],
}


@pytest.fixture
def desk(monkeypatch, tmp_path, video):
    """Everything in a temp folder, with a counter of the AI calls."""
    calls = []
    queue = [json.dumps(REPLY)]

    def ask(system, user, effort="high", max_tokens=32000, images=None, model_choice=None):
        assert images and all(Path(i).exists() for i in images)
        calls.append({"user": user, "images": list(images)})
        return Reply(text=queue.pop(0) if queue else json.dumps(REPLY), model="fake")
    monkeypatch.setattr(base, "ask", ask)
    monkeypatch.setattr(watcher, "VISUAL", tmp_path / "visual")
    monkeypatch.setattr(watcher, "INSPIRATION", tmp_path / "inspiration.md")
    monkeypatch.setattr(look, "speech", lambda samples: [])
    copy = tmp_path / "ref01.mp4"
    shutil.copy(video, copy)
    return type("Desk", (), dict(calls=calls, queue=queue, video=copy, folder=tmp_path))


def test_watch_saves_the_reading_and_drafts_an_entry(desk):
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0]) is True
    saved = json.loads((desk.folder / "visual" / "praia" / "ref01.json").read_text(encoding="utf-8"))
    assert saved["ai"]["map"][0]["role"] == "hook" and saved["version"] == base.load_prompt("watcher").version
    assert [r["n"] for r in saved["ai"]["rows"]] == [0]  # row 77 does not exist
    draft = (desk.folder / "inspiration.md").read_text(encoding="utf-8")
    assert "ref01 — praia" in draft and "prender" in draft and "- [ ] print com uma pergunta" in draft
    kept = sorted(p.name for p in (desk.folder / "visual" / "praia" / "ref01").iterdir())  # to look at later
    assert kept == ["frame_0001.5s.jpg", "frame_0004.5s.jpg", "frame_0007.5s.jpg", "sheet_01.jpg"]
    assert '"movement": "zoom_in"' in desk.calls[0]["user"]


def test_the_same_video_is_never_paid_twice(desk):
    for _ in range(2):
        assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0])
    assert len(desk.calls) == 1
    assert (desk.folder / "inspiration.md").read_text(encoding="utf-8").count("### ") == 1


def test_missing_pictures_come_back_without_paying_again(desk):
    watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0])
    shutil.rmtree(desk.folder / "visual" / "praia" / "ref01")
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0]) and len(desk.calls) == 1
    assert list((desk.folder / "visual" / "praia" / "ref01").glob("frame_*.jpg"))


def test_no_ai_measures_and_keeps_the_video_for_later(desk):
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0], no_ai=True) is False
    assert desk.calls == [] and (desk.folder / "visual" / "praia" / "ref01.json").exists()
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0]) is True and len(desk.calls) == 1


def test_broken_reply_is_retried_then_the_video_stays(desk):
    desk.queue[:] = ["nada", '{"rows": "x"}']
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0]) is False
    assert len(desk.calls) == 2 and not (desk.folder / "inspiration.md").exists()


def test_no_claude_at_all_does_not_stop_learn(desk, monkeypatch):
    def no_claude(*a, **k):
        raise SystemExit("No way to reach Claude")
    monkeypatch.setattr(base, "ask", no_claude)
    assert watcher.watch(desk.video, "praia", "ref01", [3.0, 6.0]) is False


def test_lines_and_names_of_the_reference_are_removed():
    reply = watcher.WatcherReply.model_validate(
        REPLY | {"works": [{"at": 0, "technique": "legenda de @fulano.x", "why": "diz que o dinheiro nunca dorme em casa"}]})
    out = watcher.clean(reply, [{"n": 0}], [{"text": "Porque o dinheiro nunca dorme em casa, entendeu?"}])
    assert out.works[0].why.startswith("(removido") and out.works[0].technique == "legenda de (perfil)"


def test_a_tiktok_file_name_never_reaches_the_versioned_notes(desk):
    watcher.watch(desk.video, "praia", "snaptik_fulano_123", [3.0, 6.0])
    assert "fulano" not in (desk.folder / "inspiration.md").read_text(encoding="utf-8")
    assert not [p for p in (desk.folder / "visual").rglob("*") if p.is_dir() and "fulano" in p.name]


def test_no_bot_reads_the_references():
    style = common.identity_and_rules() + common.techniques()
    assert "olheiro" not in style and "inspiration" not in style.lower()


# ---------- the video is only deleted after it was watched ----------

@pytest.mark.parametrize("watched", [True, False])
def test_learn_keeps_the_video_until_it_is_watched(monkeypatch, tmp_path, watched):
    folder = tmp_path / "edits" / "praia"
    folder.mkdir(parents=True)
    clip = folder / "a.mp4"
    clip.write_bytes(b"x")
    out = tmp_path / "m" / "praia"
    out.mkdir(parents=True)
    (out / "a.json").write_text('{"_cuts": [1.0]}', encoding="utf-8")  # rhythm already measured: still watched
    monkeypatch.setattr(references, "EDITS", tmp_path / "edits")
    monkeypatch.setattr(references, "EDIT_MEASUREMENTS", tmp_path / "m")
    got = []
    monkeypatch.setattr(watcher, "watch", lambda *a: got.append(a) or watched)
    references.analyze_topic("praia")
    assert got[0][1:4] == ("praia", "a", [1.0]) and clip.exists() is not watched


@pytest.mark.parametrize("watched", [True, False])
def test_inbox_keeps_the_video_until_it_is_watched(monkeypatch, tmp_path, watched):
    from editor.montage import build
    (tmp_path / "style").mkdir()
    clip = tmp_path / "x.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(inbox, "ROOT", tmp_path)
    monkeypatch.setattr(inbox, "MEASUREMENTS", tmp_path / "m")
    monkeypatch.setattr(references, "EDITS", tmp_path / "edits")
    monkeypatch.setattr(references, "measure_edit", lambda p: {
        "duration": 9, "cuts": 1, "shot_median_s": 4, "shot_by_quarter_s": [4], "cuts_on_beat": 0,
        "flashes_per_10s": 0, "drop_at": None, "_cuts": [3.0]})
    monkeypatch.setattr(references, "write_recipe", lambda topic: None)
    monkeypatch.setattr(build, "beats", lambda p: {"bpm": 100})
    monkeypatch.setattr(inbox, "_lufs", lambda p: -14)
    monkeypatch.setattr(inbox, "_contact_sheet", lambda *a: None)
    got = []
    monkeypatch.setattr(watcher, "watch", lambda *a: got.append(a) or watched)
    inbox.handle_reference(clip, "praia", {}, True)
    assert got[0][1:4] == ("praia", "ref01", [3.0])
    assert (tmp_path / "edits" / "praia" / "ref01.mp4").exists() is not watched
