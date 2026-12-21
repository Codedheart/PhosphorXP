"""EXP bookkeeping.

The HUD shows EXP *within the current level* plus a percentage. From each
reading we can bound the EXP the level requires:

    R in [exp / (pct + 0.01)%, exp / (pct - 0.005)%]

(covers both rounding and truncation of the displayed percentage).

Readings from the same level must agree on R, which gives a free misread
filter; matching R against the EXP table also tells us the character's level.
Once the level is known, R is exact, and percentage-only readings (the HUD drops
the number once you have 1,000,000+ EXP in a level) convert back to EXP.
The EXP gained over a level-up is (R - last_exp) + new_exp.

Times passed in are *active* seconds (a clock that stops while paused), so
rates never include paused time.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

from .exptable import EXP_TO_NEXT, levels_matching

INF = float("inf")

# Dying costs at most ~10% of a level, so a bigger drop in the displayed
# percentage can only be a level-up. (Right after a level-up the percentage is
# tiny, which makes the required-EXP range too wide to tell levels apart.)
LEVEL_DROP_PCT = 15.0

# A percentage on its own has nothing to check it against, and a lost or misread digit
# (98.82% -> 8.82%) used to look like a level-up: a whole level of EXP out of nowhere. So a
# percentage-only change is counted only if it's small enough to be real training. One wrong
# digit is always off by 10 points or more (9x.xx% -> x.xx% looks like +10), hence the limit.
PCT_STEP = 8.0                  # most of a level one step can gain, plus what the pace explains
PCT_CONFIRM = 3                 # readings in a row for a jump, loss or level-up by percentage
ODD_CONFIRM = 10                # ... before a change that makes no sense becomes the new baseline


def req_interval(exp: int, pct: float) -> tuple[float, float]:
    """Bounds on the EXP required for this level, given a displayed reading."""
    if exp <= 0:
        return 0.0, INF
    lo = exp / ((pct + 0.01) / 100.0)
    hi = exp / ((pct - 0.005) / 100.0) if pct > 0.005 else INF
    return lo, hi


def _overlap(a: tuple[float, float], b: tuple[float, float], slack: float = 0.002) -> bool:
    return a[0] <= b[1] * (1 + slack) and b[0] <= a[1] * (1 + slack)


def _meet(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo <= hi else (min(lo, hi), max(lo, hi))


@dataclass
class _Pending:
    kind: str                       # "level" | "loss" | "jump" | "rebase"
    exp: int
    pct: float
    interval: tuple[float, float]
    seen: int = 1


@dataclass
class ExpTracker:
    confirm: int = 2                # readings needed to accept anything unusual
    big_jump: float = 0.04          # a single gain above this fraction of R needs confirming

    started: bool = False
    req: tuple[float, float] = (0.0, INF)
    exp: int = 0
    pct: float = 0.0
    gained: float = 0.0
    levels: int = 0
    lost: float = 0.0
    times: list[float] = field(default_factory=list)
    totals: list[float] = field(default_factory=list)
    pending: _Pending | None = None
    rejected: int = 0
    level: int | None = None        # character level, when known
    confirmed: bool = False         # level checked this run (badge, EXP number or user), not just remembered
    badge: int | None = None        # the level on the status bar right now (None: can't be read)
    _badge_last: int | None = None  # the last single reading of it: two in a row make it count
    _guess: bool = False            # level is only what we remember from last time
    _seen_at: float = 0.0           # active time of the last reading that made sense
    _dip: float = 0.0               # percentage before the last loss, so misreading one can be undone
    _before_level: tuple | None = None   # state before a level-up seen only as a percentage, ditto
    _rebase_next: bool = False

    # ------------------------------------------------------------- input
    def reset(self) -> None:
        keep = self.level, self.confirmed, self.badge, self._badge_last, self._guess    # same character
        self.__init__(confirm=self.confirm, big_jump=self.big_jump)  # type: ignore[misc]
        self.level, self.confirmed, self.badge, self._badge_last, self._guess = keep

    # -------------------------------------------------------------- level
    def see_level(self, level: int | None) -> None:
        """What the status bar's level badge says at this reading. Call it before feed()/feed_pct()."""
        if level != self._badge_last or level is None:
            self._badge_last, self.badge = level, None
            return
        self.badge = level
        if level not in EXP_TO_NEXT:
            return
        if level == self.level:
            self.confirmed, self._guess = True, False
        elif self.level is None or not self.confirmed:
            lo, hi = self.req
            if self.level is None and self.started and hi != INF and not levels_matching(lo, hi):
                return                          # the EXP number fits no level we know: go by the number
            self.set_level(level)
        # else: a level-up or another character, dealt with by the next feed
    def set_level(self, level: int | None, confirmed: bool = True) -> None:
        """Tell the tracker the character's level: from the user, or (confirmed=False) remembered
        from last time, which may be out of date."""
        if level is None or level not in EXP_TO_NEXT:
            self.level, self.confirmed = None, False
            return
        r = float(EXP_TO_NEXT[level])
        old = self.req_mid
        if self.started and old and self._guess and not self.levels and level != self.level:
            # gains so far were percentages of the wrong level: restate them
            k = r / old
            self.gained, self.lost = self.gained * k, self.lost * k
            self.totals = [v * k for v in self.totals]
        self.level, self.confirmed, self._guess = level, confirmed, not confirmed
        self.pending = None
        self.req = (r, r)
        if self.started:
            self.exp = int(round(self.pct / 100.0 * r))   # re-anchor, nothing counted

    def _identify(self) -> None:
        """Pin the level (and so the exact requirement) from the EXP table."""
        lo, hi = self.req
        if self.level is not None:
            r = EXP_TO_NEXT.get(self.level)
            if r is not None and lo * 0.998 <= r <= hi * 1.002:
                if hi != INF and levels_matching(lo, hi) == [self.level]:
                    self.confirmed, self._guess = True, False
                self.req = (float(r), float(r))
                return
            self.level, self.confirmed = None, False
        if hi == INF:
            return
        cands = levels_matching(lo, hi)
        if len(cands) == 1:
            self.level, self.confirmed, self._guess = cands[0], True, False
            r = float(EXP_TO_NEXT[self.level])
            self.req = (r, r)

    def known_req(self) -> float | None:
        if self.level is not None and self.level in EXP_TO_NEXT:
            return float(EXP_TO_NEXT[self.level])
        lo, hi = self.req
        if hi != INF and lo > 0 and hi / lo < 1.003:
            return (lo + hi) / 2.0
        return None

    def feed_pct(self, t: float, pct: float) -> str:
        """A percentage-only reading (no EXP number on the HUD): the level says what it's worth."""
        changed = self.badge is not None and self.level is not None and self.badge != self.level
        if changed and (self._rebase_next or not self.started):
            self.set_level(self.badge)
            changed = False
        r = self.known_req()
        if r is None:
            return "need_level"
        exp, req, drop = int(round(pct / 100.0 * r)), (r, r), self.pct - pct
        if not self.started or self._rebase_next:
            if self.started and drop >= LEVEL_DROP_PCT and self.badge is None:
                self.confirmed = False                  # levelled up while paused?
            self._set(exp, pct, req)
            if not self.started:
                self.started = True
                self._record(t)
            self._rebase_next, self.pending, self._seen_at = False, None, t
            return "baseline"

        if changed:
            return self._new_level(t, pct, r)
        if pct <= 0.0 < self.pct:                       # a level-up or a misread: the next kill will tell
            return "pending"

        # what training could have gained since the last good reading (they can be minutes apart)
        pace = self.pct_of_level(self.rate(t)) or 0.0
        limit = PCT_STEP + 2.0 * max(0.0, pace) * max(0.0, t - self._seen_at) / 3600.0
        if exp > self.exp:
            if -drop <= self.big_jump * 100.0:
                self.gained += exp - self.exp
                self._set(exp, pct, req)
                self._record(t)
                self.pending, self._seen_at = None, t
                if pct >= self._dip:
                    self._dip = 0.0
                return "gain"
            kind = "jump" if -drop <= limit or pct <= self._dip + PCT_STEP else "odd"
            if kind == "odd" and self._before_level and 0 <= pct - self._before_level[0] + 0.011 <= PCT_STEP:
                kind = "undo"                           # back where we were: there was no level-up
        elif self.exp - exp <= r * 0.00011:             # same, or just the rounding of the percentage
            self.pending, self._seen_at = None, t
            return "same"
        elif drop < LEVEL_DROP_PCT:
            kind = "loss"
        else:
            kind = "level" if (100.0 - self.pct) + pct <= limit and self.badge is None else "odd"

        p, key = self.pending, "pct-" + kind
        if p and p.kind == key and abs(pct - p.pct) <= self.big_jump * 100.0:
            p.seen, p.exp, p.pct = p.seen + 1, exp, pct
        else:
            self.pending = p = _Pending(key, exp, pct, req)
        if p.seen < (ODD_CONFIRM if kind == "odd" else PCT_CONFIRM):
            return "pending"
        self.pending, self._seen_at = None, t
        if kind == "odd":                               # carry on from here, counting nothing
            self._set(exp, pct, req)
            self.confirmed = self.confirmed and (drop < LEVEL_DROP_PCT or self.badge is not None)
            self.rejected += 1
            self._dip = 0.0
            return "rebased"
        if kind == "undo":
            _pct, self.exp, self.req, self.level, self.confirmed, self.gained, self.levels = self._before_level
            self._before_level, r = None, self.req[1]
            exp = max(self.exp, int(round(pct / 100.0 * r)))
            self.gained += exp - self.exp
            self._set(exp, pct, self.req)
            self._record(t)
            return "gain"
        if kind == "level":
            self._before_level = (self.pct, self.exp, req, self.level, self.confirmed, self.gained, self.levels)
            self.gained += r - self.exp
            self.levels += 1
            self._bump_level()
            self._dip = 0.0
            r2 = float(EXP_TO_NEXT[self.level]) if self.level is not None else 0.0
            exp = int(round(pct / 100.0 * r2))
            self.gained += exp
            self._set(exp, pct, (r2, r2) if r2 else (0.0, INF))
        else:
            if kind == "loss":
                self._dip = self.pct
                self.lost += self.exp - exp
            self.gained += exp - self.exp
            self._set(exp, pct, req)
        self._record(t)
        return kind

    def _new_level(self, t: float, pct: float, r: float) -> str:
        """The level badge has changed: a level-up (or a few), or another character."""
        p, steps = self.pending, self.badge - self.level
        if p and p.kind == f"badge-{self.badge}":
            p.seen += 1
        else:
            self.pending = p = _Pending(f"badge-{self.badge}", self.exp, pct, self.req)
        if p.seen < self.confirm:
            return "pending"
        if not 1 <= steps <= 3:
            self.set_level(self.badge)
            if self.level is not None:
                r = float(EXP_TO_NEXT[self.level])
                self._set(int(round(pct / 100.0 * r)), pct, (r, r))
            self._seen_at, self._dip, self._before_level = t, 0.0, None
            self.rejected += 1
            return "rebased"
        self.gained += r - self.exp + sum(EXP_TO_NEXT[self.level + n] for n in range(1, steps))
        self.levels += steps
        self.level = self.badge if self.badge in EXP_TO_NEXT else None
        r2 = float(EXP_TO_NEXT[self.level]) if self.level is not None else 0.0
        exp = int(round(pct / 100.0 * r2))
        self.gained += exp
        self._set(exp, pct, (r2, r2) if r2 else (0.0, INF))
        self.pending, self._seen_at, self._dip, self._before_level = None, t, 0.0, None
        self._record(t)
        return "level"

    def rebase(self) -> None:
        """Take the next reading as the new baseline without counting the change (after a pause)."""
        self._rebase_next = True
        self.pending = None

    @property
    def req_mid(self) -> float | None:
        lo, hi = self.req
        if hi == INF:
            return None
        return (lo + hi) / 2.0

    def feed(self, t: float, exp: int, pct: float) -> str:
        res = self._feed(t, exp, pct)
        if res != "pending":
            self._seen_at, self._dip, self._before_level = t, 0.0, None
            self._identify()
        return res

    def _feed(self, t: float, exp: int, pct: float) -> str:
        iv = req_interval(exp, pct)
        if not self.started or self._rebase_next:
            same_level = self.started and _overlap(iv, self.req)
            self.req = _meet(self.req, iv) if same_level else iv
            self.exp, self.pct = exp, pct
            if not self.started:
                self.started = True
                self._record(t)
            self._rebase_next = False
            return "baseline"

        # a real number beside "0.00%": the percentage was misread
        r = self.known_req()
        if iv[1] == INF and r is not None and exp > r * 0.002:
            return "pending"

        # "0 [0.00%]" says nothing about R: wait for an informative reading to
        # tell a level-up apart from dying at low EXP.
        if iv[1] == INF and exp < self.exp:
            self.pending = _Pending("zero", exp, pct, iv)
            return "pending"
        if self.pending and self.pending.kind == "zero" and iv[1] != INF:
            self.pending = None
            if _overlap(iv, self.req) and (pct >= self.pct or 0 <= self.pct - pct < LEVEL_DROP_PCT <= self.pct):
                pass                            # back where we were: the zero was a misread
            elif self.pct < LEVEL_DROP_PCT and _overlap(iv, self.req):   # died near 0
                self.lost += self.exp
                self.gained -= self.exp
                self._set(0, 0.0, self.req)
            else:                               # levelled up through 0
                r = self.req_mid if self.req_mid is not None else self.req[0]
                self.gained += max(0.0, r - self.exp)
                self.levels += 1
                self._bump_level()
                self._set(0, 0.0, iv)
            self._record(t)

        if exp < self.exp and self.pct - pct >= LEVEL_DROP_PCT and self._fits_next_level(iv):
            return self._pend(t, "level", exp, pct, iv)

        same = _overlap(iv, self.req)
        if same and exp == self.exp:
            self.pending = None
            self.req = _meet(self.req, iv)
            return "same"

        if same and exp > self.exp:
            mid = self.req_mid
            if mid and (exp - self.exp) > self.big_jump * mid:
                return self._pend(t, "jump", exp, pct, iv)
            self.pending = None
            self.gained += exp - self.exp
            self._set(exp, pct, _meet(self.req, iv))
            self._record(t)
            return "gain"

        if same and exp < self.exp:
            return self._pend(t, "loss", exp, pct, iv)

        # The reading belongs to a different level.
        if pct < self.pct and exp < self.exp and iv[0] >= self.req[0] * 0.98 and self._fits_next_level(iv):
            return self._pend(t, "level", exp, pct, iv)
        return self._pend(t, "rebase", exp, pct, iv)

    # ----------------------------------------------------------- helpers
    def _fits_next_level(self, iv: tuple[float, float]) -> bool:
        """Could this reading be from the next level, or the next few (a big quest reward at a low
        level)? Yes, if we don't know the level."""
        if self.level is None or self.level + 1 not in EXP_TO_NEXT:
            return True
        return any(_overlap(iv, (r, r)) for r in (EXP_TO_NEXT.get(self.level + n) for n in (1, 2, 3)) if r)

    def _bump_level(self) -> None:
        if self.level is not None:
            self.level = self.level + 1 if self.level + 1 in EXP_TO_NEXT else None

    def _set(self, exp: int, pct: float, req: tuple[float, float]) -> None:
        self.exp, self.pct, self.req = exp, pct, req

    def _record(self, t: float) -> None:
        if self.times and t < self.times[-1]:
            t = self.times[-1]
        self.times.append(t)
        self.totals.append(self.gained)

    def _pend(self, t: float, kind: str, exp: int, pct: float, iv: tuple[float, float]) -> str:
        p = self.pending
        if p and p.kind == kind and _overlap(iv, p.interval) and exp >= p.exp:
            p.seen += 1
            p.exp, p.pct, p.interval = exp, pct, _meet(p.interval, iv)
        else:
            self.pending = p = _Pending(kind, exp, pct, iv)
        need = self.confirm
        if kind == "rebase":
            fits = levels_matching(*p.interval) if p.interval[1] != INF else []
            if not fits or (self.badge is not None and self.badge not in fits):
                need = ODD_CONFIRM              # that's no level, or not the one on screen: a misread
        if kind in ("level", "rebase") and self.badge is not None and self.badge == self.level:
            need = ODD_CONFIRM                  # the level badge hasn't changed
        if p.seen < need:
            return "pending"
        self.pending = None
        if kind == "jump":
            self.gained += exp - self.exp
            self._set(exp, pct, _meet(self.req, iv))
        elif kind == "loss":
            self.lost += self.exp - exp
            self.gained -= self.exp - exp
            self._set(exp, pct, _meet(self.req, iv))
        elif kind == "level":
            r = self.req_mid if self.req_mid is not None else self.req[0]
            self.gained += max(0.0, r - self.exp) + exp
            self.levels += 1
            self._bump_level()
            self._set(exp, pct, p.interval)
        else:  # rebase: different character / unexplained jump; don't count it
            self.level, self.confirmed = None, False
            self._set(exp, pct, p.interval)
            self.rejected += 1
            return "rebased"
        self._record(t)
        return kind

    # ------------------------------------------------------------ output
    def gained_at(self, t: float) -> float:
        i = bisect.bisect_right(self.times, t) - 1
        return self.totals[i] if i >= 0 else 0.0

    def rate(self, now: float, window: float | None = None) -> float | None:
        """EXP per hour over the trailing ``window`` seconds (whole session if None)."""
        if not self.started or now <= 0:
            return None
        start = self.times[0] if self.times else 0.0
        span = now - start
        if window is not None and span > window:
            g = self.gained - self.gained_at(now - window)
            span = window
        else:
            g = self.gained
        if span < 10:
            return None
        return g / span * 3600.0

    def eta_seconds(self, rate_per_hour: float | None, to_pct: float = 100.0) -> float | None:
        """Time until ``to_pct`` of this level (the end of it by default) at this pace."""
        mid = self.req_mid
        if mid is None or not rate_per_hour or rate_per_hour <= 0:
            return None
        return max(0.0, mid * (to_pct / 100.0) - self.exp) / rate_per_hour * 3600.0

    @property
    def next_mark(self) -> int | None:
        """The next 10% mark of this level: 55% -> 60, 60% -> 70, 91% -> 100 (the level-up)."""
        if not self.started:
            return None
        return min(100, int(self.pct // 10) * 10 + 10)

    def pct_of_level(self, amount: float | None) -> float | None:
        mid = self.req_mid
        if amount is None or not mid:
            return None
        return amount / mid * 100.0


class MarkWatch:
    """Notices when a 10% mark is passed: once per mark and level, so dying back under 60% and
    earning it again doesn't cheer twice. Reaching 100% is a level-up, which has its own celebration."""

    def __init__(self) -> None:
        self.levels: int | None = None
        self.best = 0

    def update(self, tracker: ExpTracker, result: str) -> int | None:
        """Call after each reading with what feed() returned. The mark just reached, or None."""
        if not tracker.started:
            return None
        passed = int(tracker.pct // 10) * 10
        if result in ("baseline", "rebased") or tracker.levels != self.levels:
            self.levels, self.best = tracker.levels, passed      # starting point: nothing to cheer
            return None
        if passed > self.best:
            self.best = passed
            return passed
        return None


class ActiveClock:
    """Seconds of tracked (unpaused) time."""

    def __init__(self, now: float) -> None:
        self._acc = 0.0
        self._since: float | None = None
        self.start(now)

    def start(self, now: float) -> None:
        if self._since is None:
            self._since = now

    def pause(self, now: float) -> None:
        if self._since is not None:
            self._acc += now - self._since
            self._since = None

    def rewind(self, seconds: float) -> None:
        self._acc -= seconds

    @property
    def running(self) -> bool:
        return self._since is not None

    def elapsed(self, now: float) -> float:
        return self._acc + ((now - self._since) if self._since is not None else 0.0)

    def reset(self, now: float, running: bool = True) -> None:
        self._acc, self._since = 0.0, (now if running else None)


def fmt_int(v: float | None) -> str:
    if v is None or math.isnan(v):
        return "--"
    return f"{int(round(v)):,}"


def fmt_short(v: float | None) -> str:
    if v is None:
        return "--"
    a = abs(v)
    sign = "-" if v < 0 else ""
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{sign}{a / div:.2f}{suf}" if a / div < 100 else f"{sign}{a / div:.1f}{suf}"
    return f"{sign}{a:.0f}"


def fmt_mark(sec: float | None) -> str:
    """A short countdown: '6:09', '1:06:09', '12h39m'."""
    if sec is None or sec == INF:
        return "--:--"
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    if h >= 100:
        return f"{h}h"
    if h >= 10:
        return f"{h}h{m:02d}m"
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_dur(sec: float | None) -> str:
    if sec is None or sec == INF:
        return "--:--:--"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h >= 100:
        return f"{h}h"
    return f"{h:02d}:{m:02d}:{s:02d}"
