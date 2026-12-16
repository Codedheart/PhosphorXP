import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor.exptable import EXP_TO_NEXT  # noqa: E402
from phosphor.goals import GAIN, LEVEL, REACH, TIMER, Goal, parse_duration, parse_pct  # noqa: E402
from phosphor.stats import ExpTracker  # noqa: E402

R30, R31, R32 = EXP_TO_NEXT[30], EXP_TO_NEXT[31], EXP_TO_NEXT[32]


def at(pct, level=30, levels=0):
    """A tracker that has seen one reading: level, pct, and how many level-ups this session."""
    t = ExpTracker()
    t.set_level(level)
    r = EXP_TO_NEXT[level]
    t.feed(0.0, int(round(pct / 100 * r)), pct)
    t.levels = levels
    return t


def test_parse_pct():
    assert parse_pct("75", REACH) == 75 and parse_pct(" 75.5 % ", REACH) == 75.5
    assert parse_pct("0", REACH) == 0
    for bad in ("100", "120", "-5", "abc", "", "7 5"):
        assert parse_pct(bad, REACH) is None, bad
    assert parse_pct("+25%", GAIN) == 25 and parse_pct("150", GAIN) == 150
    assert parse_pct("0", GAIN) is None and parse_pct("1001", GAIN) is None


def test_parse_duration():
    for text, sec in (("1:30", 5400), ("1h30", 5400), ("1h 30m", 5400), ("90m", 5400), ("90", 5400),
                      ("2h", 7200), ("45", 2700), ("0:05", 300), ("24h", 86400)):
        assert parse_duration(text) == sec, text
    for bad in ("0", "1:75", "25h", "abc", "", "1h75m", "0:00"):
        assert parse_duration(bad) is None, bad


def test_reach_ahead_in_this_level():
    t = at(50.0)
    g = Goal(REACH, 75)
    rate = R30 * 0.25 / 2 * 3600 / 3600       # 25% of the level in 2 hours -> EXP/hour
    secs = g.seconds_left(t, rate, 0)
    assert secs == pytest.approx(2 * 3600, rel=0.01)
    assert g.target_text(0) == "" and g.label() == "TO 75%"


def test_reach_below_where_you_are_means_next_level():
    t = at(50.0)
    g = Goal(REACH, 30)
    g.ensure_anchor(t)
    assert (g.target_levels, g.target_pct, g.target_level) == (1, 30, 31)
    left = g.exp_left(t.levels, t.pct, t.exp, t.req_mid, t.level)
    assert left == pytest.approx(R30 * 0.5 + R31 * 0.30, abs=2)
    assert g.target_text(0) == "LV31 30%"


def test_gain_wraps_into_the_next_level():
    t = at(90.0)
    g = Goal(GAIN, 25)
    g.ensure_anchor(t)
    assert (g.target_levels, g.target_pct) == (1, 15)
    left = g.exp_left(t.levels, t.pct, t.exp, t.req_mid, t.level)
    assert left == pytest.approx(R30 * 0.10 + R31 * 0.15, abs=2)


def test_gain_over_several_levels_uses_each_levels_requirement():
    t = at(50.0)
    g = Goal(GAIN, 175)                          # 50% -> +175% = 25% of level 32
    g.ensure_anchor(t)
    assert (g.target_levels, g.target_pct, g.target_level) == (2, 25, 32)
    left = g.exp_left(t.levels, t.pct, t.exp, t.req_mid, t.level)
    assert left == pytest.approx(R30 * 0.5 + R31 + R32 * 0.25, abs=2)


def test_gain_to_exactly_100_is_the_level_up():
    t = at(85.0)
    g = Goal(GAIN, 15)
    g.ensure_anchor(t)
    assert (g.target_levels, g.target_pct) == (1, 0)


def test_progress_and_reached_after_levelling_up():
    t = at(90.0)
    g = Goal(GAIN, 25)
    g.ensure_anchor(t)
    t2 = at(10.0, level=31, levels=1)            # levelled up, now 10% into 31
    assert g.exp_left(t2.levels, t2.pct, t2.exp, t2.req_mid, t2.level) == pytest.approx(R31 * 0.05, abs=2)
    assert not g.reached(t2, 0)
    t3 = at(15.5, level=31, levels=1)
    assert g.reached(t3, 0) and g.seconds_left(t3, 1000, 0) == 0


def test_unknown_level_falls_back_to_current_requirement():
    t = ExpTracker()
    t.feed(0.0, 68_601, 71.68)                   # level found from the table: 30
    t.level = None                               # pretend we don't know it
    g = Goal(GAIN, 50)
    g.ensure_anchor(t)
    left = g.exp_left(t.levels, t.pct, t.exp, t.req_mid, None)
    assert left == pytest.approx(t.req_mid - t.exp + 0.2168 * t.req_mid, rel=0.01)
    assert g.target_text(0).startswith("+1 LV")


def test_no_rate_or_no_reading_yet():
    g = Goal(REACH, 75)
    assert g.seconds_left(ExpTracker(), 5000, 0) is None       # nothing read yet
    assert g.seconds_left(at(50.0), None, 0) is None           # no EXP/hour yet


def test_timer_counts_tracked_time_and_survives_restart():
    g = Goal(TIMER, 5400)
    g.start(100.0)
    assert g.seconds_left(None, None, 100.0) == 5400
    assert g.seconds_left(None, None, 1900.0) == 3600
    saved = g.to_dict(1900.0)
    g2 = Goal.from_dict(saved, tracked=0.0)                    # app restarted: tracked clock back at 0
    assert g2.seconds_left(None, None, 0.0) == 3600
    assert g2.seconds_left(None, None, 3600.0) == 0 and g2.reached(None, 3600.0)
    assert g.label() == "TIMER" and g.menu_text() == "Timer 1h30"


def test_reset_session_keeps_the_target():
    t = at(90.0)
    g = Goal(GAIN, 25)
    g.ensure_anchor(t)
    t2 = at(5.0, level=31, levels=1)
    g.shift_levels(t2.levels)                    # session reset: tracker.levels back to 0
    t2.levels = 0
    assert g.exp_left(0, 5.0, t2.exp, t2.req_mid, 31) == pytest.approx(R31 * 0.10, abs=2)


def test_restored_reach_goal_keeps_its_target_level():
    t = at(50.0)
    g = Goal(REACH, 30)
    g.ensure_anchor(t)
    d = g.to_dict(0)
    assert d == {"kind": REACH, "value": 30, "target_level": 31, "target_pct": 30}
    g2 = Goal.from_dict(d)
    t_later = at(20.0, level=31)                 # restarted after levelling up
    g2.ensure_anchor(t_later)
    assert g2.exp_left(t_later.levels, 20.0, t_later.exp, t_later.req_mid, 31) == pytest.approx(R31 * 0.10, abs=2)


def test_level_goal_is_the_default_eta():
    t = at(50.0)
    g = Goal()
    assert g.kind == LEVEL and g.label() == "NEXT LV"
    assert g.seconds_left(t, 1000, 0) == t.eta_seconds(1000)


def test_bad_saved_data():
    assert Goal.from_dict(None).kind == LEVEL
    assert Goal.from_dict({"kind": "warp"}).kind == LEVEL
    assert Goal.from_dict({"kind": TIMER, "value": 5}).kind == LEVEL
    assert Goal.from_dict({"kind": REACH, "value": "x"}).kind == LEVEL
