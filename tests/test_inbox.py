"""Inbox routing: where a file came from and where it goes (pure parts, no ffmpeg, no models)."""

from editor.inbox import decide, highlights, kind_of, source


def test_tiktok_download_is_recognized_by_its_tags():
    tags = {"aigc_info": '{"aigc_label_type":0}', "comment": "vid:v1c044g50000abc", "vid_md5": "382961"}
    assert source("alimentando1.mp4", tags) == "tiktok"
    assert kind_of("tiktok") == "reference"


def test_names_reveal_the_source_when_tags_do_not():
    assert source("snaptik_123.mp4", {}) == "tiktok"
    assert source("Some title [dQw4w9WgXcQ].mp4", {}) == "youtube"
    assert source("WhatsApp Video 2026-12-03 at 11.13.02.mp4", {}) == "whatsapp"
    assert source("VID_20261203_111302.mp4", {}) == "phone"


def test_editor_export_is_own_footage():
    assert source("Video Project.mp4", {"encoder": "https://clipchamp.com"}) == "editor"
    assert kind_of("editor") == "own"


def test_unknown_stays_unsure():
    assert source("video.mp4", {}) == "unknown"
    assert kind_of("unknown") == "unsure"


def test_own_footage_with_talking_goes_to_the_talking_pipeline():
    d = decide("own", {"gameplay": 0.8, "vivencias": 0.1}, wpm=140)
    assert d["pipeline"] == "talking" and d["format"] == "gameplay" and d["topic_sure"]


def test_own_footage_without_talking_goes_to_the_montage():
    d = decide("own", {"vivencias": 0.5, "praia": 0.45}, wpm=10)
    assert d["pipeline"] == "montage" and not d["topic_sure"]  # 0.05 margin: flagged


def test_references_get_a_topic_but_no_pipeline():
    d = decide("reference", {"ensinamentos": 0.9}, wpm=184)
    assert d["topic"] == "ensinamentos" and "pipeline" not in d


def test_a_topic_folder_wins_over_the_guess():
    d = decide("reference", {"gameplay": 0.9, "ensinamentos": 0.1}, wpm=150, forced_topic="ensinamentos")
    assert d["topic"] == "ensinamentos" and d["topic_sure"]


def test_voice_notes_are_own_narration():
    assert source("WhatsApp Audio 2026-12-09 at 10.00.00.opus", {}) == "voice-note"
    assert source("PTT-20261209-WA0001.opus", {}) == "voice-note"
    assert kind_of("voice-note") == "own"


def test_highlights_say_why_a_reference_matters():
    fp = {"visual": {"saturation": 0.05, "palette": ["#000000", "#ffffff"], "look": {"animation": 0.9}},
          "voice": {"wpm": 184, "pauses_per_min": 1.0, "first_word_s": 0.0},
          "edit": {"cuts": 10, "duration": 84, "cuts_on_beat": 0.4}}
    h = " | ".join(highlights(fp))
    assert "animated" in h and "monochrome" in h and "nonstop" in h and "first second" in h and "few hard cuts" in h
    assert highlights({"voice": {"wpm": 0}})[0].startswith("audio only")
