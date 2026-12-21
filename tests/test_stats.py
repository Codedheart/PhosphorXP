import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phosphor.exptable import EXP_TO_NEXT  # noqa: E402
from phosphor.stats import ActiveClock, ExpTracker, MarkWatch, fmt_mark, req_interval  # noqa: E402

R1 = 95_700          # level 30 (68,601 is 71.68%)
R2 = 108_480         # level 31
R59 = 1_147_132      # level 59


def reading(exp, req, trunc=False):
    pct = exp / req * 100
    return exp, (int(pct * 100) / 100 if trunc else round(pct, 2))


def test_interval_contains_truth():
    for exp in (1, 500, 68_601, 95_000):
        for trunc in (False, True):
            e, p = reading(exp, R1, trunc)
            lo, hi = req_interval(e, p)
            assert lo <= R1 <= hi or p == 0


def test_gain_and_rate():
    t = ExpTracker()
    for i, exp in enumerate(range(10_000, 40_001, 1_000)):
        t.feed(i * 10.0, *reading(exp, R1))
    assert t.gained == 30_000
    assert abs(t.rate(300.0) - 30_000 / 300 * 3600) < 1
    # 5-minute window equals session here; a 60 s window sees the last 6 gains
    assert abs(t.rate(300.0, 60) - 6_000 * 60) < 1
    eta = t.eta_seconds(t.rate(300.0))
    assert abs(eta - (R1 - 40_000) / (30_000 / 300)) < 30


def test_misread_rejected():
    t = ExpTracker()
    t.feed(0, *reading(60_000, R1))
    t.feed(10, *reading(61_000, R1))
    # digit misread: 81,000 with a percentage that belongs to 61,500
    assert t.feed(20, 81_000, reading(61_500, R1)[1]) == "pending"
    t.feed(30, *reading(62_000, R1))
    assert t.gained == 2_000
    assert t.rejected == 0


def test_level_up_needs_confirmation():
    t = ExpTracker()
    t.feed(0, *reading(90_000, R1))
    t.feed(10, *reading(95_000, R1))
    assert t.feed(20, *reading(2_000, R2)) == "pending"
    assert t.feed(30, *reading(3_000, R2)) == "level"
    # (R1 - 95,000) + 3,000 on top of the 5,000 before
    assert abs(t.gained - (5_000 + (R1 - 95_000) + 3_000)) < 10
    assert t.levels == 1
    assert t.feed(40, *reading(4_000, R2)) == "gain"


def test_level_up_through_zero():
    t = ExpTracker()
    t.feed(0, *reading(94_000, R1))
    t.feed(10, *reading(95_500, R1))
    assert t.feed(20, 0, 0.0) == "pending"
    t.feed(30, *reading(1_500, R2))
    assert t.levels == 1
    assert abs(t.gained - (1_500 + (R1 - 95_500) + 1_500)) < 10


def test_death_loss():
    t = ExpTracker()
    t.feed(0, *reading(50_000, R1))
    t.feed(10, *reading(45_000, R1))
    t.feed(20, *reading(45_000, R1))
    assert t.lost == 5_000 and t.gained == -5_000


def test_character_switch_rebases():
    t = ExpTracker()
    t.feed(0, *reading(50_000, R1))
    t.feed(10, *reading(51_000, R1))
    t.feed(20, *reading(400_000, R59))
    assert t.feed(30, *reading(400_500, R59)) == "rebased"
    assert t.gained == 1_000
    assert t.feed(40, *reading(401_500, R59)) == "gain"
    assert t.gained == 2_000


def test_rebase_after_pause():
    t = ExpTracker()
    t.feed(0, *reading(50_000, R1))
    t.feed(10, *reading(51_000, R1))
    t.rebase()
    t.feed(20, *reading(70_000, R1))
    t.feed(30, *reading(71_000, R1))
    assert t.gained == 2_000


def test_clock():
    c = ActiveClock(100.0)
    c.pause(160.0)
    assert c.elapsed(500.0) == 60.0
    c.start(600.0)
    assert c.elapsed(630.0) == 90.0


def test_level_up_to_tiny_percentage():
    """Just after levelling the % is tiny and the R-range overlaps the old level's."""
    t = ExpTracker()
    t.feed(0, *reading(93_000, R1))
    t.feed(10, *reading(95_600, R1))
    assert t.feed(20, *reading(50, R2)) == "pending"
    assert t.feed(30, *reading(120, R2)) == "level"
    assert t.levels == 1 and t.lost == 0
    assert abs(t.gained - (2_600 + (R1 - 95_600) + 120)) < 15
    assert t.feed(40, *reading(400, R2)) == "gain"
    assert t.rate(40) > 0


def test_death_near_zero_is_a_loss():
    t = ExpTracker()
    t.feed(0, *reading(5_000, R1))
    t.feed(10, *reading(6_000, R1))
    t.feed(20, 0, 0.0)
    t.feed(30, *reading(300, R1))
    assert t.levels == 0 and t.lost == 6_000


def test_level_up_through_zero_low_pct():
    t = ExpTracker()
    t.feed(0, *reading(95_000, R1))
    t.feed(10, 0, 0.0)
    t.feed(20, *reading(30, R2))     # 0.03%: range overlaps the old level
    assert t.levels == 1 and t.lost == 0


R60 = 1_209_994      # level 60
R61 = 1_276_301      # level 61


def test_level_identified_from_table():
    t = ExpTracker()
    t.feed(0, *reading(68_601, R1))
    assert t.level == 30 and t.req == (R1, R1)


def test_percentage_only_above_a_million():
    """The HUD hides the number at 1,000,000+ EXP; the % alone must keep tracking."""
    t = ExpTracker()
    t.feed(0, *reading(990_000, R60))
    assert t.level == 60
    t.feed(10, *reading(999_000, R60))
    for i, e in enumerate((1_030_000, 1_065_000, 1_100_000)):
        assert t.feed_pct(20 + i, round(e / R60 * 100, 2)) == "gain"
    assert abs(t.gained - 110_000) < 250          # 0.01% of R60 is ~121 EXP
    for i, e in enumerate((1_140_000, 1_175_000, 1_209_000)):
        t.feed_pct(30 + i, round(e / R60 * 100, 2))
    # level up while percentage-only, into a level that shows the number again
    assert t.feed(50, *reading(3_000, R61)) == "pending"
    assert t.feed(60, *reading(4_000, R61)) == "level"
    assert t.level == 61
    assert abs(t.gained - (1_209_994 - 990_000 + 4_000)) < 300


def test_percentage_only_needs_level_until_known():
    t = ExpTracker()
    assert t.feed_pct(0, 85.00) == "need_level"
    t.set_level(60)
    assert t.feed_pct(10, 85.00) == "baseline"
    assert t.feed_pct(20, 85.50) == "gain"
    assert abs(t.gained - 0.005 * R60) < 2


def test_level_survives_session_reset():
    t = ExpTracker()
    t.feed(0, *reading(68_601, R1))
    t.reset()
    assert t.level == 30 and not t.started


def test_next_mark_is_the_next_ten_percent():
    assert ExpTracker().next_mark is None                 # nothing read yet
    for pct, mark in ((0.0, 10), (9.99, 10), (10.0, 20), (55.0, 60), (59.99, 60), (60.0, 70), (91.0, 100),
                      (99.99, 100)):
        t = ExpTracker()
        t.feed(0, round(R1 * pct / 100), pct)
        assert t.next_mark == mark, pct


def test_time_to_the_next_mark():
    t = ExpTracker()
    t.feed(0, *reading(round(R1 * 0.55), R1))
    rate = R1 * 0.5                                       # half a level an hour: 5% takes 6 minutes
    assert abs(t.eta_seconds(rate, t.next_mark) - 360) < 5
    assert t.eta_seconds(None, t.next_mark) is None
    t.feed(10, *reading(round(R1 * 0.61), R1))            # past 60%: on to 70%
    t.feed(20, *reading(round(R1 * 0.61), R1))
    assert t.next_mark == 70 and abs(t.eta_seconds(rate, 70) - 648) < 5
    t = ExpTracker()
    t.feed(0, *reading(round(R1 * 0.91), R1))             # the last mark is the level-up: same as NEXT LV
    assert t.next_mark == 100 and t.eta_seconds(rate, 100) == t.eta_seconds(rate)


def test_mark_countdown_text():
    assert [fmt_mark(s) for s in (None, 0, 9.9, 369, 3969, 45_583, 400_000)] == \
        ["--:--", "0:00", "0:09", "6:09", "1:06:09", "12h39m", "111h"]


def test_each_mark_is_cheered_once():
    t, w = ExpTracker(), MarkWatch()

    def read(sec, pct, req=R1):
        got = None
        for i in range(3):                                # repeated, as losses and level-ups need confirming
            got = w.update(t, t.feed(sec + i, *reading(round(req * pct / 100), req))) or got
        return got

    assert read(0, 55) is None                            # where you started: nothing reached yet
    assert read(10, 59.5) is None
    assert read(20, 60.2) == 60
    assert read(30, 64) is None
    assert read(40, 57) is None                           # died back under 60%...
    assert read(50, 61) is None                           # ...and earned it again: no second cheer
    assert read(60, 70.1) == 70
    assert read(70, 98) == 90                             # past two marks at once: just the last
    assert read(80, 12, R2) is None and t.levels == 1     # level-up: that has its own celebration
    assert read(90, 21, R2) == 20                         # marks count again on the new level


def test_marks_passed_while_paused_are_not_cheered():
    t, w = ExpTracker(), MarkWatch()
    w.update(t, t.feed(0, *reading(round(R1 * 0.55), R1)))
    t.rebase()
    assert w.update(t, t.feed(10, *reading(round(R1 * 0.65), R1))) is None
    assert w.update(t, t.feed(20, *reading(round(R1 * 0.68), R1))) is None
    assert w.update(t, t.feed(30, *reading(round(R1 * 0.71), R1))) == 70


def percent_only(level=60, start=82.0, end=98.82, minutes=60):
    """An hour of steady training with only the percentage showing."""
    t = ExpTracker()
    t.set_level(level)
    for i in range(minutes * 60 + 1):
        t.feed_pct(i, round(start + (end - start) * i / (minutes * 60), 2))
    return t, minutes * 60


@pytest.mark.parametrize("wrong", [8.82, 98.02, 28.82, 88.82, 9.82, 0.0, 100.0, 1.18])
@pytest.mark.parametrize("seen", [1, 2, 5, 60])
def test_a_misread_percentage_never_inflates_the_rate(wrong, seen):
    t, now = percent_only()
    before, level = t.rate(now), t.level
    for i in range(seen):                                 # the same wrong digits, second after second
        t.feed_pct(now + 1 + i, wrong)
    for i in range(20):
        t.feed_pct(now + 1 + seen + i, 98.82)
    assert (t.level, t.levels) == (level, 0)
    assert t.pct == 98.82
    assert abs(t.rate(now) / before - 1) < 0.08           # it used to go from 200k to 1.47M


def test_lost_leading_digit_at_any_percentage():
    for pct in range(15, 100):
        t, now = percent_only(start=pct - 5, end=pct + 0.5)
        gained = t.gained
        for i in range(30):
            t.feed_pct(now + i, pct % 10 + 0.5)
        for i in range(20):
            t.feed_pct(now + 30 + i, pct + 0.5)
        assert t.levels == 0 and abs(t.gained - gained) < 2, pct


def test_level_up_with_only_the_percentage():
    t, now = percent_only(end=99.7)
    gained = t.gained
    assert [t.feed_pct(now + i, 0.4) for i in (1, 2, 3)] == ["pending", "pending", "level"]
    assert (t.level, t.levels, t.confirmed) == (61, 1, True)
    assert abs(t.gained - gained - (0.003 * R60 + 0.004 * R61)) < 5
    assert t.feed_pct(now + 4, 0.9) == "gain"             # percentages of level 61 from here on
    assert abs(t.gained - gained - (0.003 * R60 + 0.009 * R61)) < 5


def test_death_with_only_the_percentage():
    t, now = percent_only()
    gained = t.gained
    for i in range(3):
        t.feed_pct(now + 1 + i, 88.82)
    assert abs(gained - t.gained - 0.1 * R60) < 5 and t.levels == 0


def test_long_gap_between_readings_is_still_counted():
    t, now = percent_only(start=20, end=36)               # 16% an hour, then unreadable for an hour
    gained = t.gained
    for i in range(3):
        t.feed_pct(now + 3600 + i, 52.0)
    assert abs(t.gained - gained - 0.16 * R60) < 5


def test_one_zero_misread_is_not_a_level_up():
    t = ExpTracker()
    t.feed(0, *reading(700_000, R60))
    t.feed(10, *reading(701_000, R60))
    assert t.feed(20, 0, 0.0) == "pending"
    t.feed(30, *reading(702_000, R60))
    assert (t.gained, t.levels, t.level) == (2_000, 0, 60)


def test_level_is_only_confirmed_by_the_number_or_the_user():
    t = ExpTracker()
    t.set_level(60, confirmed=False)                      # remembered from last time
    t.feed_pct(0, 85.0)
    t.feed_pct(3600, 85.0)
    t.feed_pct(3601, 86.0)
    assert t.level == 60 and not t.confirmed
    t.set_level(62)                                       # "no, I'm 62": what's counted is restated
    assert t.confirmed and abs(t.gained - 0.01 * EXP_TO_NEXT[62]) < 2
    t.reset()
    assert (t.level, t.confirmed) == (62, True)
    t = ExpTracker()
    t.set_level(58, confirmed=False)                      # out of date, but the number is showing
    t.feed(0, *reading(700_000, R60))
    assert (t.level, t.confirmed) == (60, True)
    t.feed_pct(10, 57.9)
    assert abs(t.gained - (0.579 * R60 - 700_000)) < 5


def test_number_giving_way_to_percentage_adds_nothing():
    t = ExpTracker()
    t.feed(0, *reading(999_990, R60))
    for i in range(5):
        t.feed_pct(1 + i, reading(999_990, R60, trunc=True)[1])
    assert t.gained == 0 and t.lost == 0


def with_badge(level, pct, start=0, seconds=5, t=None):
    t = t or ExpTracker()
    res = []
    for i in range(seconds):
        t.see_level(level)
        res.append(t.feed_pct(start + i, pct))
    return t, res


def test_badge_sets_the_level_with_only_the_percentage():
    t, res = with_badge(62, 85.0)
    assert res[:2] == ["need_level", "baseline"]            # two readings that agree
    assert (t.level, t.confirmed) == (62, True)


def test_badge_corrects_a_remembered_level():
    t = ExpTracker()
    t.set_level(60, confirmed=False)
    t.see_level(None)
    t.feed_pct(0, 85.0)
    t.feed_pct(1, 86.0)
    assert abs(t.gained - 0.01 * R60) < 2
    with_badge(62, 86.0, 2, t=t)
    assert t.level == 62 and t.levels == 0 and abs(t.gained - 0.01 * EXP_TO_NEXT[62]) < 2


def test_badge_level_up():
    t, _ = with_badge(60, 99.5)
    with_badge(61, 12.0, 10, t=t)                           # a big one: 12.5% in a step, but the badge went up
    assert (t.level, t.levels) == (61, 1)
    assert abs(t.gained - (0.005 * R60 + 0.12 * R61)) < 5


def test_no_level_up_unless_the_badge_goes_up():
    t, _ = with_badge(60, 99.5)
    _, res = with_badge(60, 0.4, 10, 60, t)                 # would pass for one by percentage alone
    assert "level" not in res and t.levels == 0
    with_badge(60, 99.6, 80, 20, t)
    assert t.levels == 0 and t.gained <= 0.001 * R60 + 5


def test_badge_shows_another_character():
    t, _ = with_badge(60, 50.0)
    _, res = with_badge(45, 70.0, 10, t=t)
    assert "rebased" in res and (t.level, t.levels, t.gained) == (45, 0, 0)


def test_levelling_up_while_paused_counts_nothing():
    t, _ = with_badge(60, 90.0)
    t.see_level(61)
    t.see_level(61)                                         # the badge is still watched while paused
    t.rebase()
    t.see_level(61)
    assert t.feed_pct(10, 5.0) == "baseline"
    assert (t.level, t.levels, t.gained, t.confirmed) == (61, 0, 0, True)


@pytest.mark.parametrize("badge", [None, 60])
def test_zero_percent_beside_a_number_is_a_misread(badge):
    t = ExpTracker()
    for i in range(3):
        t.see_level(badge)
        t.feed(i, *reading(700_000, R60))
    for i in range(30):                                     # "700,000 [0.00%]": fits no level
        t.see_level(badge)
        t.feed(10 + i, 700_000, 0.0)
    for i in range(3):
        t.see_level(badge)
        t.feed(50 + i, *reading(701_000, R60))
    assert (t.gained, t.levels, t.level) == (1_000, 0, 60)
