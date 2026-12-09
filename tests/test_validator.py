"""Tests for the validator's own parsing (so a validator bug never hides or invents an agent bug)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

import validate  # noqa: E402

ASS = """[Script Info]
PlayResX: 100

[V4+ Styles]
Format: Name, Fontname
Style: Caption,Arial

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:00.50,Caption,,0,0,0,,{\\c&H00D4FF&}OI{\\c&HFFFFFF&} TUDO
Dialogue: 0,0:00:00.50,0:00:01.00,Caption,,0,0,0,,OI {\\c&H00D4FF&}TUDO{\\c&HFFFFFF&}
Dialogue: 0,0:00:01.00,0:00:01.40,Caption,,0,0,0,,BEM
Dialogue: 0,0:00:00.20,0:00:02.00,ScreenText,,0,0,0,,TEXTO NA TELA
"""


def test_karaoke_events_merge_into_one_display_without_touching_raw_events():
    events, shown = validate.caption_displays(ASS)
    assert [e[2] for e in events] == ["OI TUDO", "OI TUDO", "BEM"]  # ScreenText is not a caption
    assert shown == [[0.0, 1.0, "OI TUDO"], [1.0, 1.4, "BEM"]]
    assert events[0][1] == 0.5  # the merge did not rewrite the raw event


def test_no_overlap_reported_for_back_to_back_karaoke():
    events, _ = validate.caption_displays(ASS)
    assert not any(y[0] < x[1] - 0.02 for x, y in zip(events, events[1:]))
