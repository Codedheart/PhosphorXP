"""The overlay's session clock: when it starts, and taking idle time off it. Uses the real methods
without opening a window."""
import queue
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest.importorskip("tkinter")

from phosphor import goals, ui  # noqa: E402
from phosphor.engine import Result  # noqa: E402
from phosphor.reader import ExpReading  # noqa: E402
from phosphor.stats import ActiveClock, ExpTracker, MarkWatch  # noqa: E402


class Session:
    """An overlay with everything but the window, opened at time 0."""

    def __init__(self, monkeypatch, idle=10, level=71, goal=None):
        self.now = 1000.0                                  # time.monotonic() at launch
        monkeypatch.setattr(ui.time, "monotonic", lambda: self.now)
        o = self.o = ui.Overlay.__new__(ui.Overlay)
        o.cfg = type("Cfg", (dict,), {"save": lambda s: None})(idle_pause_sec=idle, level=level, goal=None)
        o.q, o.clock, o.exp, o.marks = queue.Queue(), ActiveClock(self.now), ExpTracker(), MarkWatch()
        o.clock.pause(self.now)
        o.exp.set_level(level, confirmed=False)
        o.goal = goal or goals.Goal()
        o.paused = o.auto_idle = o.pct_only = False
        o.no_level_reads, o.last_gain_at, o.last_exp_ok_at, o.last_exp_text = 0, self.now, 0.0, ""
        for quiet in ("flash", "celebrate", "cheer_mark", "_save_history"):
            setattr(o, quiet, lambda *a, **k: None)

    def wait(self, seconds):
        """Nothing to read (game closed, loading, another window over it)."""
        for _ in range(int(seconds)):
            self.now += 1
            self.o._check_idle()

    def read(self, pct, level=71):
        self.now += 1
        self.o._handle(Result("exp", self.now, ExpReading(None, round(pct, 2), "", 0.0), True, level))
        self.o._check_idle()

    def train(self, seconds, pct, per_sec=0.01):
        for i in range(seconds):
            pct += per_sec
            self.read(pct)
        return pct

    @property
    def rate(self):
        return self.o.exp.rate(self.o.clock.elapsed(self.now))


@pytest.mark.parametrize("idle", (0, 10))
@pytest.mark.parametrize("waited", (0, 5, 60, 1800))
def test_opening_the_app_long_before_the_game(monkeypatch, idle, waited):
    """It used to show a live EXP reading but no rate, for as long as it had waited for the game."""
    s = Session(monkeypatch, idle)
    s.wait(waited)
    s.read(51.30)
    s.train(30, 51.30)
    assert s.rate == pytest.approx(0.01 / 100 * 2175973 * 3600, rel=0.1)     # the waiting isn't counted
    assert s.o.clock.elapsed(s.now) == pytest.approx(30, abs=1)


def test_standing_in_town_first(monkeypatch):
    s = Session(monkeypatch)
    s.wait(300)
    for _ in range(600):
        s.read(51.30)                                      # readable, but nothing gained
    assert s.o.auto_idle
    s.train(60, 51.30)
    assert s.rate == pytest.approx(0.01 / 100 * 2175973 * 3600, rel=0.25) and not s.o.auto_idle


def test_a_break_in_the_middle(monkeypatch):
    s = Session(monkeypatch)
    s.read(51.30)
    pct = s.train(120, 51.30)
    before = s.rate
    for _ in range(900):
        s.read(pct)
    s.train(120, pct)
    assert s.rate == pytest.approx(before, rel=0.1)


def test_reset_while_the_game_is_closed(monkeypatch):
    s = Session(monkeypatch)
    s.read(51.30)
    pct = s.train(60, 51.30)
    s.o.reset()
    s.wait(1200)
    s.read(pct)
    s.train(30, pct)
    assert s.rate == pytest.approx(0.01 / 100 * 2175973 * 3600, rel=0.1)


def test_a_timer_goal_only_counts_training(monkeypatch):
    g = goals.Goal(goals.TIMER, 3600.0)
    g.start(0.0)
    s = Session(monkeypatch, idle=0, goal=g)
    s.wait(4000)                                           # longer than the goal itself
    assert not g.reached(s.o.exp, s.o.clock.elapsed(s.now))
    s.read(51.30)
    s.train(100, 51.30)
    assert g.timer_left(s.o.clock.elapsed(s.now)) == pytest.approx(3500, abs=2)


def test_pausing_before_the_game_is_open(monkeypatch):
    s = Session(monkeypatch)
    s.o.toggle_pause()
    s.wait(300)
    s.read(51.30)
    s.o.toggle_pause()
    s.wait(300)
    s.read(51.30)
    s.train(30, 51.30)
    assert s.rate == pytest.approx(0.01 / 100 * 2175973 * 3600, rel=0.1)


def test_pausing_during_a_session(monkeypatch):
    s = Session(monkeypatch)
    s.read(51.30)
    pct = s.train(60, 51.30)
    before = s.rate
    s.o.toggle_pause()
    pct = s.train(200, pct, 0.02)                          # not counted
    s.o.toggle_pause()
    s.train(60, pct)
    assert s.rate == pytest.approx(before, rel=0.1)


def test_reset_while_paused_then_resume(monkeypatch):
    s = Session(monkeypatch)
    s.read(51.30)
    pct = s.train(60, 51.30)
    s.o.toggle_pause()
    s.o.reset()
    s.wait(100)
    s.o.toggle_pause()
    s.read(pct)
    s.train(30, pct)
    assert s.rate == pytest.approx(0.01 / 100 * 2175973 * 3600, rel=0.1)
