"""Training goals: what the 'NEXT LV' countdown counts down to.

    level  - the end of the current level (the default)
    reach  - a percentage, e.g. 75%. If you're already past it, it means that % of the NEXT level
    gain   - an amount from where you are when you set it, e.g. +15%. It can run past 100%:
             +25% from 90% finishes this level (10%) and then 15% of the next one
    timer  - a plain countdown of hours and minutes of tracked (unpaused) time

Percentages are per level, the way the HUD shows them, so a goal that runs into the next level
uses that level's own EXP requirement (from the EXP table when the level is known).

No Tk here, so it's easy to test.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .exptable import EXP_TO_NEXT

LEVEL, REACH, GAIN, TIMER = "level", "reach", "gain", "timer"
MAX_GAIN_PCT = 1000.0               # +1000% = ten levels; plenty
MAX_TIMER_SEC = 24 * 3600


# ------------------------------------------------------------------ parsing
def parse_pct(text: str, kind: str) -> float | None:
    """'75', '75%', ' 75.5 % ' -> 75.0. reach: 0 <= p < 100.  gain: 0 < p <= 1000."""
    m = re.fullmatch(r"\s*\+?\s*(\d+(?:\.\d+)?)\s*%?\s*", text or "")
    if not m:
        return None
    v = round(float(m.group(1)), 2)
    if kind == REACH and 0 <= v < 100:
        return v
    if kind == GAIN and 0 < v <= MAX_GAIN_PCT:
        return v
    return None


def parse_duration(text: str) -> int | None:
    """Hours and minutes, written any common way: '1:30', '1h30', '1h 30m', '90m', '2h', '45'
    (a bare number is minutes). Returns seconds, 1 minute .. 24 hours."""
    t = (text or "").strip().lower().replace(" ", "")
    if not t:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})", t)
    if m:
        h, mins = int(m.group(1)), int(m.group(2))
        if mins >= 60:
            return None
    else:
        m = re.fullmatch(r"(?:(\d{1,2})h)?(?:(\d{1,4})m?)?", t)
        if not m or not (m.group(1) or m.group(2)):
            return None
        h = int(m.group(1) or 0)
        mins = int(m.group(2) or 0)
        if m.group(1) and m.group(2) and mins >= 60:
            return None
    sec = (h * 60 + mins) * 60
    return sec if 60 <= sec <= MAX_TIMER_SEC else None


def fmt_hm(sec: int) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return f"{h}h{m:02d}" if h else f"{m}m"


# ------------------------------------------------------------------- goals
@dataclass
class Goal:
    kind: str = LEVEL
    value: float = 0.0               # reach / gain: percent. timer: seconds
    # Where an EXP goal ends, once anchored to a reading: how many level-ups from the anchor
    # (tracker.levels counter), and the percentage within that level.
    target_levels: int | None = None
    target_pct: float | None = None
    target_level: int | None = None  # the character level it ends in, when known
    # timer: tracked seconds when it started (and seconds left, for saving across restarts)
    started_at: float | None = None
    remaining_saved: float | None = None
    done: bool = False

    # ----------------------------------------------------------- anchoring
    @property
    def anchored(self) -> bool:
        return self.kind in (LEVEL, TIMER) or self.target_levels is not None

    def anchor(self, levels: int, pct: float, level: int | None) -> None:
        """Fix where the goal ends, from the current reading (levels = tracker.levels)."""
        if self.kind == REACH:
            ahead = 0 if self.value > pct else 1     # already past it: that % of the next level
            self.target_levels, self.target_pct = levels + ahead, self.value
        elif self.kind == GAIN:
            total = pct + self.value
            ahead = int(math.floor(total / 100.0 + 1e-9))
            self.target_levels, self.target_pct = levels + ahead, round(total - 100.0 * ahead, 4)
        else:
            return
        self.target_level = (level + self.target_levels - levels) if level is not None else None

    def ensure_anchor(self, tracker) -> None:
        """First reading after setting (or restoring) the goal: pin down where it ends."""
        if self.anchored or self.kind not in (REACH, GAIN):
            return
        if self.target_level is not None:            # restored from a previous run
            if tracker.level is not None:
                self.bind_level(tracker.levels, tracker.level)
            return                                   # wait until the level is known
        self.anchor(tracker.levels, tracker.pct, tracker.level)

    def shift_levels(self, n: int) -> None:
        """The session was reset (tracker.levels went back to 0): keep the same target."""
        if self.target_levels is not None:
            self.target_levels -= n

    # ------------------------------------------------------------ progress
    def exp_left(self, levels: int, pct: float, exp: float, req: float | None,
                 level: int | None) -> float | None:
        """EXP still needed for a reach/gain goal (0 when reached); None if it can't be known yet."""
        if not self.anchored or self.target_levels is None or not req:
            return None
        ahead = self.target_levels - levels
        if ahead < 0 or (ahead == 0 and pct >= self.target_pct - 1e-6):
            return 0.0
        if ahead == 0:
            return max(0.0, (self.target_pct - pct) / 100.0 * req)
        left = max(0.0, req - exp)                   # finish this level
        for k in range(1, ahead + 1):                # whole levels in between, then part of the last
            r = _req(level + k if level is not None else None, req)
            left += r if k < ahead else self.target_pct / 100.0 * r
        return left

    def timer_left(self, tracked: float) -> float | None:
        if self.kind != TIMER or self.started_at is None:
            return None
        return max(0.0, self.value - (tracked - self.started_at))

    def seconds_left(self, tracker, rate_per_hour: float | None, tracked: float) -> float | None:
        """Countdown for the overlay. tracker: stats.ExpTracker; tracked: active seconds."""
        if self.kind == TIMER:
            return self.timer_left(tracked)
        if self.kind == LEVEL:
            return tracker.eta_seconds(rate_per_hour)
        if not tracker.started:
            return None
        self.ensure_anchor(tracker)
        left = self.exp_left(tracker.levels, tracker.pct, tracker.exp, tracker.req_mid, tracker.level)
        if left is None:
            return None
        if left <= 0:
            return 0.0
        if not rate_per_hour or rate_per_hour <= 0:
            return None
        return left / rate_per_hour * 3600.0

    def reached(self, tracker, tracked: float) -> bool:
        if self.kind == TIMER:
            left = self.timer_left(tracked)
            return left is not None and left <= 0
        if self.kind in (REACH, GAIN) and tracker.started:
            self.ensure_anchor(tracker)
            left = self.exp_left(tracker.levels, tracker.pct, tracker.exp, tracker.req_mid, tracker.level)
            return left is not None and left <= 0
        return False

    # -------------------------------------------------------------- labels
    def label(self) -> str:
        """Short name for the countdown line (the time goes after it)."""
        if self.kind == REACH:
            return f"TO {self.value:g}%"
        if self.kind == GAIN:
            return f"+{self.value:g}%"
        if self.kind == TIMER:
            return "TIMER"
        return "NEXT LV"

    def target_text(self, levels_now: int) -> str:
        """Where a reach/gain goal ends, when that's not obvious: 'LV31 15%' or '+1 LV 15%'."""
        if self.target_levels is None or self.target_pct is None:
            return ""
        ahead = self.target_levels - levels_now
        if ahead <= 0:
            return f"@{self.target_pct:g}%" if self.kind == GAIN else ""
        where = f"LV{self.target_level}" if self.target_level else f"+{ahead} LV"
        return f"{where} {self.target_pct:g}%"

    def menu_text(self) -> str:
        if self.kind == REACH:
            return f"Reach {self.value:g}%"
        if self.kind == GAIN:
            return f"Gain {self.value:g}%"
        if self.kind == TIMER:
            return f"Timer {fmt_hm(self.value)}"
        return "Next level"

    # ---------------------------------------------------------- persistence
    def to_dict(self, tracked: float) -> dict:
        d = {"kind": self.kind, "value": self.value}
        if self.kind == TIMER:
            left = self.timer_left(tracked)
            d["remaining"] = left if left is not None else self.remaining_saved
        elif self.target_level is not None and self.target_pct is not None:
            d["target_level"], d["target_pct"] = self.target_level, self.target_pct
        return d

    @classmethod
    def from_dict(cls, d, tracked: float = 0.0) -> "Goal":
        """Restore a saved goal. EXP goals that know their target level keep it; others
        re-anchor to the first reading. Timers continue with the time they had left."""
        if not isinstance(d, dict) or d.get("kind") not in (LEVEL, REACH, GAIN, TIMER):
            return cls()
        try:
            g = cls(kind=d["kind"], value=float(d.get("value") or 0))
        except (TypeError, ValueError):
            return cls()
        if g.kind == TIMER:
            if not 60 <= g.value <= MAX_TIMER_SEC:
                return cls()
            rem = d.get("remaining")
            rem = float(rem) if isinstance(rem, (int, float)) and not isinstance(rem, bool) else g.value
            g.start(tracked - (g.value - max(0.0, min(g.value, rem))))
        elif isinstance(d.get("target_level"), int) and isinstance(d.get("target_pct"), (int, float)):
            g.target_level, g.target_pct = d["target_level"], float(d["target_pct"])
        g.done = bool(d.get("done", False))
        return g

    def start(self, tracked: float) -> None:
        """Timers: start counting from now (tracked seconds)."""
        self.started_at = tracked

    def bind_level(self, levels: int, level: int | None) -> None:
        """A restored goal that knows its target level: express it relative to this session."""
        if self.target_level is not None and level is not None and self.target_levels is None:
            self.target_levels = levels + (self.target_level - level)


def _req(level: int | None, fallback: float) -> float:
    if level is not None and level in EXP_TO_NEXT:
        return float(EXP_TO_NEXT[level])
    return fallback
