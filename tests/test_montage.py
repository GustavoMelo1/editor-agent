"""Montage planning helpers: cuts always on whole beats, recipe curve respected."""

from editor.montage.build import _beats_for, _slots


def test_shot_length_snaps_to_whole_beats():
    period = 0.5  # 120 bpm
    assert _beats_for(1.0, period) == 2
    assert _beats_for(1.9, period) == 4
    assert _beats_for(0.1, period) == 1  # never shorter than 0.35 s → 1 beat (0.5 s)


def test_slots_fill_the_target_and_follow_the_recipe_curve():
    period = 0.5
    recipe = {"shot_by_quarter_s": [2.0, 2.0, 0.5, 0.5], "shot_median_s": 1.0}
    slots = _slots(20.0, period, recipe)
    total = sum(slots) * period
    assert 19.8 <= total <= 22.0
    assert slots[0] == 4 and slots[-1] == 1  # slow start, fast ending


def test_slots_without_recipe_are_uniform():
    slots = _slots(30.0, 0.79, None)
    assert len(set(slots)) == 1
