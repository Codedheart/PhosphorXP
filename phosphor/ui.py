"""The always-on-top CRT overlay (Tkinter, stdlib only)."""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from pathlib import Path

import numpy as np
from PIL import Image, ImageTk

from . import shared, updater, winapi
from .config import APP_NAME, Config, append_history
from .version import VERSION
from .engine import Engine, Result, grab, new_mss
from .reader import read_exp
from .celebrate import LevelUpFX, MarkFX
from .stats import ActiveClock, ExpTracker, MarkWatch, fmt_dur, fmt_int, fmt_mark, fmt_short
from . import goals
from .goals import Goal

from . import themes
W_FULL = 300
UPDATE_CHECK_MS = 3600 * 1000           # while open: look for a newer release hourly (just a notice)
STARTUP_UPDATE_SEC = 60                 # at launch: give up updating after this long and carry on
SAMPLE_SEC = 60                        # how often level/% goes to the shared folder for Phosphor Loot
ASSETS = Path(__file__).parent / "assets"


class Overlay:
    def __init__(self) -> None:
        winapi.set_dpi_aware()
        self.cfg = Config()
        self.cfg["click_through"] = False   # never start locked out
        self.q: "queue.Queue[Result]" = queue.Queue()
        self.cmds: "queue.Queue[str]" = queue.Queue()
        self.engine = Engine(self.cfg, self.q)

        now = time.monotonic()
        self.clock = ActiveClock(now)
        self.clock.pause(now)                          # runs from the first EXP reading, see _handle
        self.exp = ExpTracker()
        self.marks = MarkWatch()
        self.mark_fx: MarkFX | None = None             # the small 10% cheer, while it plays
        self.exp.set_level(self.cfg.get("level"), confirmed=False)   # remembered: checked once we read EXP
        self.pct_only = False                          # the last reading had no EXP number
        self.no_level_reads = 0                        # readings in a row that needed a level and had none
        self.goal = Goal.from_dict(self.cfg.get("goal"), tracked=0.0)   # what NEXT LV counts down to
        self.paused = False
        self.auto_idle = False
        self._last_sample = 0.0
        self.last_gain_at = now
        self.status = ""
        self.status_until = 0.0
        self.last_exp_ok_at = 0.0
        self.last_exp_text = ""
        self.blink = False
        self.upd_q: "queue.Queue[tuple]" = queue.Queue()
        self.update_rel: updater.Release | None = None   # newer release found on GitHub
        self.update_busy: str | None = None              # status text while downloading
        self.dialog: Dialog | None = None
        self._closing = False
        self._press_at: tuple[int, int] | None = None

        self.root = tk.Tk()
        self.root.report_callback_exception = self._log_exc
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self._set_alpha()
        self.root.geometry(f"+{self._clamp_pos(int(self.cfg['x']), int(self.cfg['y']))}")
        self._fonts()

        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True)
        self.items: dict[str, list[int]] = {}
        self._layout()

        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        self.canvas.bind("<Double-Button-1>", lambda e: self.toggle_compact())
        self.canvas.bind("<Button-3>", self._menu)

        self.debug_win: tk.Toplevel | None = None
        self.fx: LevelUpFX | None = None
        self._menu_open = False
        self.hotkeys = winapi.Hotkeys(self.cfg["hotkeys"], self.cmds.put)
        self.root.after_idle(self._after_mapped)
        self.root.after(250, self._tick)
        self.root.after(500, self._blink)
        self.root.after(2000, self._keep_on_top)
        self._starting = True              # until the launch-time update check is done
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        self._report_last_update()

    def _after_mapped(self) -> None:
        # Tk creates the real top-level HWND on first map; style it only after that
        self.root.update_idletasks()
        self.root.wait_visibility()
        self._apply_win_styles()
        self.hotkeys.ready.wait(1.0)
        if self.hotkeys.failed and winapi.IS_WIN:
            self.flash("HOTKEY IN USE: " + ",".join(self.hotkeys.failed).upper(), 8)

    def _log_exc(self, exc, val, tb) -> None:
        import traceback
        from .config import data_dir
        try:
            with (data_dir() / "error.log").open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "".join(traceback.format_exception(exc, val, tb)))
        except OSError:
            pass
        self.flash("INTERNAL ERROR - SEE error.log", 8)

    def _clamp_pos(self, x: int, y: int) -> str:
        vs = winapi.virtual_screen()
        if vs:
            l, t, w, h = vs
            x = min(max(x, l), l + w - 120)
            y = min(max(y, t), t + h - 60)
        return f"{x}+{y}"

    # ---------------------------------------------------------------- setup
    def _fonts(self) -> None:
        ttf = ASSETS / "VT323-Regular.ttf"
        if ttf.exists():
            winapi.add_private_font(str(ttf))
        fams = set(tkfont.families(self.root))
        if "VT323" in fams:
            fam, small, mid, big = "VT323", 15, 17, 30
        else:
            fam = next((f for f in ("Lucida Console", "Consolas", "Courier New", "DejaVu Sans Mono")
                        if f in fams), "TkFixedFont")
            small, mid, big = 9, 10, 19
        self.f_small = tkfont.Font(family=fam, size=small)
        self.f_mid = tkfont.Font(family=fam, size=mid)
        self.f_big = tkfont.Font(family=fam, size=big, weight="bold" if fam != "VT323" else "normal")

    @property
    def th(self) -> dict:
        return themes.get(self.cfg["theme"])

    def _set_alpha(self) -> None:
        # stay < 1.0 so the window remains layered (needed for click-through)
        self.root.attributes("-alpha", min(0.99, max(0.3, float(self.cfg["opacity"]))))

    def _apply_win_styles(self) -> None:
        hwnd = self.root.winfo_id()
        winapi.set_overlay_styles(hwnd, bool(self.cfg["click_through"]))
        self._set_alpha()
        ok = winapi.exclude_from_capture(hwnd, bool(self.cfg["hide_from_capture"]))
        if self.cfg["hide_from_capture"] and winapi.IS_WIN and not ok:
            self.flash("CAN'T HIDE FROM CAPTURE - DON'T COVER HUD", 8)

    def _keep_on_top(self) -> None:
        # some games re-assert their own z-order; nudge ourselves back up
        if self._closing:
            return
        self.root.after(2000, self._keep_on_top)
        # never jump above our own open menu (that's what covered it)
        if self._menu_open:
            return
        if self.root.state() != "withdrawn":
            self.root.attributes("-topmost", True)
            self.root.lift()

    # --------------------------------------------------------------- layout
    def _text(self, key: str, x: int, y: int, font, anchor="nw", color="fg", glow=True) -> None:
        ids = []
        if glow:
            for dx, dy in ((-1, 0), (1, 0), (0, 1)):
                ids.append(self.canvas.create_text(x + dx, y + dy, text="", font=font, anchor=anchor,
                                                   fill=self.th["glow"]))
        ids.append(self.canvas.create_text(x, y, text="", font=font, anchor=anchor, fill=self.th[color]))
        self.items[key] = ids

    def _set(self, key: str, text: str, color: str | None = None) -> None:
        ids = self.items.get(key)
        if not ids:
            return
        for i in ids:
            if self.canvas.itemcget(i, "text") != text:
                self.canvas.itemconfigure(i, text=text)
        if color:
            self.canvas.itemconfigure(ids[-1], fill=self.th[color])

    def _layout(self) -> None:
        if getattr(self, "fx", None):
            self.fx.stop()
        if self.mark_fx:
            self.mark_fx.stop()
        c, th = self.canvas, self.th
        c.delete("all")
        self.items.clear()
        compact = bool(self.cfg["compact"])
        # width follows the font so Windows display scaling (125%, 150%...) still fits
        W = max(W_FULL, int(self.f_mid.measure("M") * 32))
        L, R = 12, W - 12
        lh = self.f_mid.metrics("linespace")
        sh = self.f_small.metrics("linespace")
        bh = self.f_big.metrics("linespace")
        H = (8 + 2 * lh + 10) if compact else (7 + sh + 2 + sh - 3 + max(bh, 2 * sh) + 4 + 2 * lh + sh + 10)
        self.W, self.H = W, H
        self.root.geometry(f"{W}x{H}")
        c.configure(width=W, height=H, bg=th["bg"])
        c.create_rectangle(1, 1, W - 2, H - 2, outline=th["dim"])
        c.create_rectangle(3, 3, W - 4, H - 4, outline=th["glow"])
        if compact:
            self._text("c1", L, 8, self.f_mid)
            self._text("c1r", R, 8, self.f_mid, anchor="ne", color="mid")
            self._text("c2", L, 8 + lh + 2, self.f_mid, color="mid")
            self._text("c2r", R, 8 + lh + 2, self.f_mid, anchor="ne", color="mid")
            self.mark_at = (R, 8 + lh + 2)           # no spare line here: the cheer borrows the timer's spot
        else:
            y = 7
            self._text("title", L, y, self.f_small, color="dim", glow=False)
            self._text("clock", R, y, self.f_small, anchor="ne", color="mid")
            y += sh + 2
            self._text("lbl_rate", L, y, self.f_small, color="dim", glow=False)
            # midway between its neighbours: there's barely a character to spare on scaled displays
            left, right = L + self.f_small.measure("EXP / HOUR"), R - self.f_small.measure("00.00% LV/H")
            self._text("r5", (left + right) // 2, y, self.f_small, anchor="n", color="mid")
            self._text("pct_rate", R, y, self.f_small, anchor="ne", color="mid")
            y += sh - 3
            self._text("rate", L, y, self.f_big)
            # right of the big number: the next 10% mark, with a line kept free above it for its cheer
            ry = y + max(0, (bh - 2 * sh) // 2) + 1
            self.mark_at = (R, ry)
            self._text("mark", R, ry + sh, self.f_small, anchor="ne")
            y += max(bh, 2 * sh)
            c.create_line(L, y, R, y, fill=th["glow"], tags=("rule",))
            y += 4
            for left, right in (("gain", "lv"), ("eta", "pos")):
                self._text(left, L, y, self.f_mid, color="mid")
                self._text(right, R, y, self.f_mid, anchor="ne", color="mid")
                y += lh
            self._text("status", L, H - 7, self.f_small, anchor="sw", color="dim", glow=False)
        # scanlines over everything
        for yy in range(0, H, 3):
            c.create_line(0, yy, W, yy, fill=th["scan"], stipple="" if winapi.IS_WIN else "gray50",
                          tags=("scan",))
        c.tag_raise("rule")      # the 1-pixel divider stays above the scanlines so it never vanishes
        self._render()

    # ------------------------------------------------------------- drawing
    def _render(self) -> None:
        now = time.monotonic()
        el = self.clock.elapsed(now)
        t = el
        rate = self.exp.rate(t)
        r5 = self.exp.rate(t, 300)
        # time to the next 10% mark, at the same pace as NEXT LV so the two always agree
        mark = self.exp.next_mark
        mark_in = fmt_mark(self.exp.eta_seconds(rate, mark)) if mark else ""
        eta = self.goal.seconds_left(self.exp, rate, el)   # session EXP/hr; to the goal (default: next level)
        self._check_goal(el)
        pct_h = self.exp.pct_of_level(rate)

        if self.paused:
            state = "‖ PAUSED"
        elif self.auto_idle:
            state = "◌ IDLE"
        else:
            state = ("● " if self.blink else "○ ") + fmt_dur(el)
        if self.paused or self.auto_idle:
            state += " " + fmt_dur(el)

        if self.cfg["compact"]:
            self._set("c1", f"XP/H {fmt_short(rate)}")
            self._set("c1r", f"5M {fmt_short(r5)}  {state.split()[0]}")
            self._set("c2", *self._goal_line(eta, compact=True))
            if self.update_busy:
                self._set("c2r", self.update_busy.replace("DOWNLOADING", "DL"), "warn")
            elif self.update_rel:
                self._set("c2r", f"UPD {self.update_rel.tag} >", "warn")
            elif self._no_level():
                self._set("c2r", "SET LEVEL", "warn")
            elif self.mark_fx:
                self._set("c2r", "")
            else:
                self._set("c2r", f"{mark}% {mark_in}" if mark else "", "mid")
            return

        cursor = "█" if self.blink else " "
        self._set("title", f"PHOSPHOR-XP {cursor}")
        self._set("clock", state)
        self._set("lbl_rate", "EXP / HOUR")
        self._set("pct_rate", f"{pct_h:.{2 if pct_h < 100 else 1 if pct_h < 1000 else 0}f}% LV/H" if pct_h is not None else "")
        self._set("rate", fmt_int(rate))
        self._set("r5", f"5M {fmt_short(r5)}")
        to = "" if (rate or 0) >= 1e7 else "IN "     # the big number needs the room
        self._set("mark", f"{mark}% {to}{mark_in}" if mark else "")
        g = self.exp.gained if self.exp.started else None
        gp = self.exp.pct_of_level(g)
        self._set("gain", f"GAIN {fmt_int(g)}" + (f" ({gp:.1f}%)" if gp is not None else ""))
        self._set("lv", f"LV +{self.exp.levels}" if self.exp.levels else "")
        self._set("eta", *self._goal_line(eta))
        lv = f"LV{self.exp.level}{' ' if self.exp.confirmed or not self.pct_only else '?'}" if self.exp.level else ""
        target = self.goal.target_text(self.exp.levels) if not self.goal.done else ""
        if target:                                   # goal ends in a later level: show where
            self._set("pos", target, "dim")
        else:
            self._set("pos", f"{lv}@{self.exp.pct:.2f}%" if self.exp.started else lv.strip(), "mid")

        if now < self.status_until:
            self._set("status", self._fit(self.status), "warn")
        elif self.update_busy:
            self._set("status", self._fit(self.update_busy), "warn")
        elif self.update_rel:
            self._set("status", self._fit(f"UPDATE {self.update_rel.tag} >"), "warn")
        elif not self.cfg["exp_region"]:
            self._set("status", self._fit("RIGHT-CLICK > SELECT EXP REGION"), "warn")
        elif self._no_level():
            self._set("status", self._fit("CAN'T SEE YOUR LEVEL - RIGHT-CLICK > SET LEVEL"), "warn")
        elif now - self.last_exp_ok_at > 10:
            self._set("status", self._fit("> NO EXP READ - RIGHT-CLICK > WHAT IT SEES"), "warn")
        else:
            self._set("status", self._fit(f"> {self.last_exp_text}" if self.last_exp_text else "> READY"), "dim")

    def _goal_line(self, secs, compact: bool = False) -> tuple[str, str]:
        """The countdown line: '<goal> hh:mm:ss', or a 'done' message."""
        g = self.goal
        if g.done:
            if g.kind == goals.TIMER:
                return ("TIME'S UP" if compact else "TIME'S UP!"), "late"
            return ("GOAL DONE" if compact else "GOAL REACHED!"), "warn"
        if compact:
            name = {"level": "LV IN", "reach": f"{g.value:g}% IN", "gain": f"+{g.value:g}% IN",
                    "timer": "TIMER"}[g.kind]
            return f"{name} {fmt_dur(secs)}", "mid"
        return f"{g.label()} {fmt_dur(secs)}", ("fg" if g.kind != goals.LEVEL else "mid")

    def _check_goal(self, tracked: float) -> None:
        """Celebrate once when a goal is reached."""
        g = self.goal
        if g.done or g.kind == goals.LEVEL or self.paused:
            return
        if g.reached(self.exp, tracked):
            g.done = True
            self._save_goal(tracked)
            if g.kind == goals.TIMER:
                self.flash(f"*** TIME'S UP *** ({goals.fmt_hm(g.value)} TRAINED)", 10)
                self.celebrate(title="TIME'S UP!", subtitle=goals.fmt_hm(g.value) + " TRAINED")
            else:
                self.flash(f"*** GOAL REACHED *** ({g.menu_text().upper()})", 10)
                self.celebrate(title="GOAL!", subtitle=g.menu_text().upper())

    def set_goal(self, kind: str, value: float = 0.0) -> None:
        tracked = self.clock.elapsed(time.monotonic())
        self.goal = Goal(kind, value)
        if kind == goals.TIMER:
            self.goal.start(tracked)
        elif self.exp.started:
            self.goal.ensure_anchor(self.exp)       # from where you are right now
        self._save_goal(tracked)
        self.flash("GOAL: " + self.goal.menu_text().upper() if kind != goals.LEVEL else "GOAL: NEXT LEVEL", 4)
        self._render()

    def _save_goal(self, tracked: float | None = None) -> None:
        if tracked is None:
            tracked = self.clock.elapsed(time.monotonic())
        self.cfg["goal"] = None if self.goal.kind == goals.LEVEL else dict(self.goal.to_dict(tracked), done=self.goal.done)
        self.cfg.save()

    def ask_goal(self, kind: str) -> None:
        g = self.goal if self.goal.kind == kind else None
        if kind == goals.REACH:
            self._prompt("TRAIN UNTIL", "e.g. 75%  (past it: next level)", f"{g.value:g}" if g else "",
                         lambda t: goals.parse_pct(t, goals.REACH), "0-99.99 %",
                         lambda v: self.set_goal(goals.REACH, v))
        elif kind == goals.GAIN:
            self._prompt("GAIN THIS MUCH", "e.g. 15%  (can pass 100%)", f"{g.value:g}" if g else "",
                         lambda t: goals.parse_pct(t, goals.GAIN), "0.01-1000 %",
                         lambda v: self.set_goal(goals.GAIN, v))
        elif kind == goals.TIMER:
            self._prompt("TRAIN FOR", "e.g. 1:30, 1h30, 45m", goals.fmt_hm(g.value) if g else "",
                         goals.parse_duration, "1 MIN - 24 H", lambda v: self.set_goal(goals.TIMER, v))

    def _prompt(self, title: str, hint: str, initial: str, parse, bad: str, on_ok) -> None:
        """Small themed input box beside the overlay (same style as Set level)."""
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"], highlightthickness=1, highlightbackground=th["dim"])
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        tk.Label(win, text=title, fg=th["mid"], bg=th["bg"], font=self.f_small).pack(padx=14, pady=(10, 4))
        var = tk.StringVar(value=initial)
        ent = tk.Entry(win, textvariable=var, width=7, justify="center", font=self.f_big,
                       fg=th["fg"], bg=th["bg"], insertbackground=th["fg"], relief="flat",
                       highlightthickness=1, highlightbackground=th["dim"], highlightcolor=th["fg"])
        ent.pack(padx=14)
        tk.Label(win, text=hint, fg=th["dim"], bg=th["bg"], font=self.f_small).pack(padx=14, pady=(4, 0))
        msg = tk.Label(win, text="ENTER = OK   ESC = CANCEL", fg=th["dim"], bg=th["bg"], font=self.f_small)
        msg.pack(padx=14, pady=(2, 10))

        def ok(_e=None):
            v = parse(var.get())
            if v is None:
                msg.configure(text=bad, fg=th["warn"])
                return
            win.destroy()
            on_ok(v)

        ent.bind("<Return>", ok)
        ent.bind("<KP_Enter>", ok)
        win.bind("<Escape>", lambda _e: win.destroy())
        win.update_idletasks()
        x, y = self._menu_pos(win, self.root.winfo_rootx(), self.root.winfo_rooty())
        win.geometry(f"+{x}+{y}")
        win.after(50, lambda: (winapi.foreground(win.winfo_id()), ent.focus_force(), ent.select_range(0, "end")))
        self._prompt_win = win

    def _fit(self, text: str) -> str:
        room = self.W - 24
        if self.f_small.measure(text) <= room:
            return text
        while text and self.f_small.measure(text + "…") > room:
            text = text[:-1]
        return text + "…"

    def flash(self, msg: str, seconds: float = 5.0) -> None:
        self.status = msg
        self.status_until = time.monotonic() + seconds

    def _blink(self) -> None:
        if self._closing:
            return
        self.root.after(530, self._blink)
        self.blink = not self.blink

    # ----------------------------------------------------------- main loop
    def _tick(self) -> None:
        if self._closing:
            return
        try:
            self._tick_body()
        except Exception:
            self._log_exc(*sys.exc_info())
        finally:
            if not self._closing:                 # quit() may have run inside the tick
                self.root.after(250, self._tick)

    def _tick_body(self) -> None:
        self._drain_updates()
        if self._closing:                         # an update is being installed
            return
        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                break
            {"pause": self.toggle_pause, "reset": self.reset, "clickthrough": self.toggle_click_through,
             "compact": self.toggle_compact}.get(cmd, lambda: None)()
        while True:
            try:
                r = self.q.get_nowait()
            except queue.Empty:
                break
            self._handle(r)
        self._check_idle()
        self._share_sample()
        self._render()

    def _share_sample(self) -> None:
        """Once a minute while EXP is moving, note level and % in the shared
        folder so Phosphor Loot's training history can show % of a level per
        hour for each map."""
        now = time.monotonic()
        if now - self._last_sample < SAMPLE_SEC or self.paused or self.auto_idle or not self.exp.started:
            return
        self._last_sample = now
        shared.append("xp_samples.jsonl", {"t": round(time.time(), 1), "lv": self.exp.level,
                                           "pct": round(self.exp.pct, 3)})

    def _handle(self, r: Result) -> None:
        if r.kind == "status":
            self.flash(str(r.value).upper(), 3)
            return
        if r.kind == "exp" and r.ok:
            self.last_exp_ok_at = r.t
            pct_only = self.pct_only = r.value.exp is None
            if pct_only:
                req = self.exp.known_req()
                est = f"~{fmt_short(r.value.pct / 100 * req)} " if req else ""
                self.last_exp_text = f"EXP {est}[{r.value.pct:.2f}%]"
            else:
                self.last_exp_text = f"EXP {r.value.exp:,} [{r.value.pct:.2f}%]"
            self.exp.see_level(r.level)
            if self.paused:
                return
            t = self.clock.elapsed(r.t)
            levels_before, was_started = self.exp.levels, self.exp.started
            if pct_only:
                res = self.exp.feed_pct(t, r.value.pct)
            else:
                res = self.exp.feed(t, r.value.exp, r.value.pct)
            self.no_level_reads = self.no_level_reads + 1 if res == "need_level" else 0
            if self.exp.started and not was_started:
                # The session starts here, not when the app was opened: waiting for the game isn't
                # training. (Counting it, then taking it back off as idle time, left the first reading
                # in the future and the rates blank until the clock caught up with it.)
                self.clock.start(r.t)
                self.last_gain_at = r.t
            if self.exp.level != self.cfg.get("level"):
                self.cfg["level"] = self.exp.level
                self.cfg.save()
            reached = self.marks.update(self.exp, res)
            if self.exp.levels > levels_before:
                self.celebrate()
            elif reached:
                self.cheer_mark(reached)
            if res in ("gain", "level", "jump"):
                self.last_gain_at = r.t
                if self.auto_idle:
                    self.auto_idle = False
                    self.clock.start(r.t)
            if res == "rebased":
                self.flash("EXP JUMP: NEW BASELINE", 6)

    def _check_idle(self) -> None:
        limit = float(self.cfg["idle_pause_sec"] or 0)
        if limit <= 0 or self.paused or self.auto_idle or not self.exp.started:
            return
        now = time.monotonic()
        idle = now - self.last_gain_at
        if idle > limit:
            self.clock.pause(now)
            self.clock.rewind(idle - limit)   # don't count time beyond the threshold
            self.auto_idle = True

    # -------------------------------------------------------------- actions
    def toggle_pause(self) -> None:
        now = time.monotonic()
        if self.paused:
            self.paused = False
            self.auto_idle = False
            self.exp.rebase()
            if self.exp.started:
                self.clock.start(now)
            self.last_gain_at = now
            self.flash("RESUMED", 2)
        else:
            self.paused = True
            self.clock.pause(now)

    def reset(self) -> None:
        self._save_history()
        now = time.monotonic()
        tracked = self.clock.elapsed(now)
        self.goal.shift_levels(self.exp.levels)      # same target, new session's level counter
        if self.goal.kind == goals.TIMER and self.goal.started_at is not None:
            left = self.goal.timer_left(tracked)     # the session clock restarts at 0: keep time left
            self.goal.start(-(self.goal.value - (left or 0.0)))
        self.exp.reset()
        self.clock.reset(now, running=False)         # until the next reading
        self.auto_idle = False
        self.last_gain_at = now
        self.flash("SESSION RESET", 2)

    def _save_history(self) -> None:
        now = time.monotonic()
        el = self.clock.elapsed(now)
        if el < 60 or not self.exp.started:
            return
        append_history({
            "ended": time.strftime("%Y-%m-%d %H:%M"),
            "duration_min": round(el / 60, 1),
            "exp_gained": int(self.exp.gained),
            "exp_per_hr": int(self.exp.rate(el) or 0),
            "levels": self.exp.levels,
        })

    def _no_level(self) -> bool:
        """Only the percentage is showing, and for a few seconds now nothing has said what level it's for."""
        return self.no_level_reads >= 5

    def ask_level(self) -> None:
        """Small themed prompt. Only needed when the HUD shows % only (1M+ EXP) and the level
        badge can't be read (covered, or an unusual UI size)."""
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"], highlightthickness=1, highlightbackground=th["dim"])
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        tk.Label(win, text="CHARACTER LEVEL", fg=th["mid"], bg=th["bg"], font=self.f_small).pack(
            padx=14, pady=(10, 4))
        var = tk.StringVar(value=str(self.exp.level or ""))
        ent = tk.Entry(win, textvariable=var, width=5, justify="center", font=self.f_big,
                       fg=th["fg"], bg=th["bg"], insertbackground=th["fg"], relief="flat",
                       highlightthickness=1, highlightbackground=th["dim"], highlightcolor=th["fg"])
        ent.pack(padx=14)
        msg = tk.Label(win, text="ENTER = OK   ESC = CANCEL", fg=th["dim"], bg=th["bg"], font=self.f_small)
        msg.pack(padx=14, pady=(4, 10))

        def ok(_e=None):
            try:
                lv = int(var.get())
            except ValueError:
                lv = 0
            if not 1 <= lv <= 99:
                msg.configure(text="LEVEL 1-99", fg=th["warn"])
                return
            self.exp.set_level(lv)
            self.cfg["level"] = lv
            self.cfg.save()
            win.destroy()
            self.flash(f"LEVEL SET TO {lv}", 4)

        ent.bind("<Return>", ok)
        win.bind("<Escape>", lambda _e: win.destroy())
        win.update_idletasks()
        x, y = self._menu_pos(win, self.root.winfo_rootx(), self.root.winfo_rooty())
        win.geometry(f"+{x}+{y}")
        win.after(50, lambda: (winapi.foreground(win.winfo_id()), ent.focus_force(), ent.select_range(0, "end")))

    def celebrate(self, title: str | None = None, subtitle: str | None = None) -> None:
        if title is None:
            self.flash(f"*** LEVEL UP *** (+{self.exp.levels} THIS SESSION)", 8)
        if self.fx:
            self.fx.stop()
        big = self.f_mid if self.cfg["compact"] else self.f_big
        extra = {"title": title} if title else {}
        self.fx = LevelUpFX(self.canvas, self.th, big, self.f_small, self.W, self.H,
                            max(1, self.exp.levels), bool(self.cfg["compact"]),
                            on_done=lambda: setattr(self, "fx", None), subtitle=subtitle, **extra)

    def cheer_mark(self, pct: int) -> None:
        """A small '60% REACHED!' by the 10% timer. It never covers other numbers."""
        compact = bool(self.cfg["compact"])
        if self.fx or (compact and (self.update_busy or self.update_rel)):
            return                               # a level-up is playing, or the update notice has the spot
        if self.mark_fx:
            self.mark_fx.stop()
        short = compact or (self.exp.rate(self.clock.elapsed(time.monotonic())) or 0) >= 1e7
        self.mark_fx = MarkFX(self.canvas, self.th, self.f_mid if compact else self.f_small, *self.mark_at,
                              f"{pct}% DONE!" if short else f"{pct}% REACHED!",
                              on_done=lambda: setattr(self, "mark_fx", None))
        self._render()

    def toggle_compact(self) -> None:
        self.cfg["compact"] = not self.cfg["compact"]
        self.cfg.save()
        self._layout()

    def toggle_click_through(self) -> None:
        if not self.cfg["click_through"] and "clickthrough" in self.hotkeys.failed:
            self.flash("NO UNLOCK HOTKEY - CLICK-THROUGH DISABLED", 6)
            return
        self.cfg["click_through"] = not self.cfg["click_through"]
        self.cfg.save()
        self._apply_win_styles()
        hk = self.cfg["hotkeys"].get("clickthrough", "").upper()
        self.flash(f"CLICK-THROUGH {'ON: ' + hk + ' TO UNLOCK' if self.cfg['click_through'] else 'OFF'}", 5)

    def set_cfg(self, key: str, value, relayout: bool = False) -> None:
        self.cfg[key] = value
        self.cfg.save()
        if key == "opacity":
            self._set_alpha()
        if key == "hide_from_capture":
            self._apply_win_styles()
        if relayout:
            self._layout()

    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self.dialog:
            self.dialog.close()
        self._save_history()
        self._save_goal()
        if self.root.winfo_viewable():
            self.cfg["x"], self.cfg["y"] = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.cfg.save()
        self.engine.stop()
        self.hotkeys.stop()
        self.root.destroy()

    # ------------------------------------------------------------ dragging
    def _drag_start(self, e) -> None:
        self._dx, self._dy = e.x, e.y
        self._press_at = (e.x_root, e.y_root)

    def _drag_move(self, e) -> None:
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, e) -> None:
        start, self._press_at = self._press_at, None
        if start and abs(e.x_root - start[0]) < 4 and abs(e.y_root - start[1]) < 4:
            if self._on_update_notice(e.x, e.y):     # a click, not a drag
                self.offer_update()
                return
        if self.root.winfo_viewable():
            self.cfg["x"], self.cfg["y"] = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.cfg.save()

    # ---------------------------------------------------------------- menu
    def _menu(self, e) -> None:
        th = self.th
        m = tk.Menu(self.root, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"],
                    activeforeground=th["fg"], font=self.f_small)
        hk = self.cfg["hotkeys"]
        m.add_command(label=("Resume" if self.paused else "Pause") + f"    [{hk['pause']}]",
                      command=self.toggle_pause)
        m.add_command(label=f"Reset session    [{hk['reset']}]", command=self.reset)
        m.add_separator()
        m.add_command(label="Select EXP region...", command=lambda: self.pick_region("exp"))
        m.add_command(label="What it sees...", command=self.show_debug)
        gm = tk.Menu(m, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"], font=self.f_small)
        gv = tk.StringVar(value=self.goal.kind)
        gm.add_radiobutton(label="Next level (default)", value=goals.LEVEL, variable=gv,
                           command=lambda: self.set_goal(goals.LEVEL))
        gm.add_radiobutton(label="Reach a percentage...", value=goals.REACH, variable=gv,
                           command=lambda: self.ask_goal(goals.REACH))
        gm.add_radiobutton(label="Gain a percentage...", value=goals.GAIN, variable=gv,
                           command=lambda: self.ask_goal(goals.GAIN))
        gm.add_radiobutton(label="Timer (hours / minutes)...", value=goals.TIMER, variable=gv,
                           command=lambda: self.ask_goal(goals.TIMER))
        if self.goal.kind != goals.LEVEL:
            gm.add_separator()
            gm.add_command(label=f"Restart: {self.goal.menu_text()}",
                           command=lambda: self.set_goal(self.goal.kind, self.goal.value))
        m.add_cascade(label=f"Goal: {self.goal.menu_text()}" + (" (done)" if self.goal.done else ""), menu=gm)
        m.add_command(label="Set level...", command=self.ask_level)
        m.add_command(label="Test level-up animation", command=self.celebrate)
        m.add_command(label="Test 10% mark animation",
                      command=lambda: self.cheer_mark(((self.exp.next_mark or 70) - 10) or 10))
        m.add_separator()
        v = tk.BooleanVar(value=self.cfg["compact"])
        m.add_checkbutton(label=f"Compact    [{hk['compact']}]", variable=v, command=self.toggle_compact)
        v2 = tk.BooleanVar(value=self.cfg["click_through"])
        m.add_checkbutton(label=f"Click-through    [{hk['clickthrough']}]", variable=v2,
                          command=self.toggle_click_through)
        v3 = tk.BooleanVar(value=self.cfg["hide_from_capture"])
        m.add_checkbutton(label="Hide overlay from screen capture", variable=v3,
                          command=lambda: self.set_cfg("hide_from_capture", not self.cfg["hide_from_capture"]))

        sub = tk.Menu(m, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"], font=self.f_small)
        ov = tk.DoubleVar(value=round(float(self.cfg["opacity"]), 2))
        for p in (0.5, 0.65, 0.8, 0.9, 0.99):
            sub.add_radiobutton(label=f"{int(round(p * 100))}%", value=p, variable=ov,
                                command=lambda p=p: self.set_cfg("opacity", p))
        m.add_cascade(label="Opacity", menu=sub)

        sub2 = tk.Menu(m, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"], font=self.f_small)
        iv = tk.IntVar(value=int(self.cfg["idle_pause_sec"] or 0))
        for s, lbl in ((0, "Off"), (10, "10 s"), (30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min")):
            sub2.add_radiobutton(label=lbl, value=s, variable=iv,
                                 command=lambda s=s: self.set_cfg("idle_pause_sec", s))
        m.add_cascade(label="Auto-pause when no EXP", menu=sub2)

        sub3, tv = self._palette_menu(m)
        m.add_cascade(label="Color palette", menu=sub3)
        m.add_separator()
        if self.update_rel:
            m.add_command(label=f"Install update {self.update_rel.tag}...", command=self.offer_update)
        m.add_command(label="Check for updates", command=lambda: self.check_updates(manual=True))
        av = tk.BooleanVar(value=bool(self.cfg.get("auto_update", True)))
        m.add_checkbutton(label="Check for updates automatically", variable=av,
                          command=lambda: self.set_cfg("auto_update", not self.cfg.get("auto_update", True)))
        m.add_command(label=f"{APP_NAME} {self._version_label()}", state="disabled")
        m.add_separator()
        m.add_command(label="Exit", command=self.quit)
        self._menu_vars = (v, v2, v3, ov, iv, tv, av, gv)  # keep references alive
        x, y = self._menu_pos(m, e.x_root, e.y_root)
        self._menu_open = True
        m.bind("<Unmap>", lambda _e: self._menu_closed())
        winapi.foreground(self.root.winfo_id())   # so a click elsewhere closes the menu
        try:
            m.tk_popup(x, y)                      # blocks on Windows until the menu closes
        finally:
            m.grab_release()
            if winapi.IS_WIN:
                self._menu_closed()

    def _menu_closed(self) -> None:
        # give Windows a moment to finish closing submenus before we re-assert topmost
        self.root.after(300, lambda: setattr(self, "_menu_open", False))

    def _menu_pos(self, m: tk.Menu, cx: int, cy: int) -> tuple[int, int]:
        """Open the menu beside the overlay rather than on top of it."""
        m.update_idletasks()
        mw, mh = m.winfo_reqwidth(), m.winfo_reqheight()
        ox, oy = self.root.winfo_rootx(), self.root.winfo_rooty()
        ow, oh = self.root.winfo_width(), self.root.winfo_height()
        wa = winapi.work_area(self.root.winfo_id()) or (
            0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        left, top, right, bottom = wa
        gap = 4
        if ox + ow + gap + mw <= right:          # room on the right
            x = ox + ow + gap
        elif ox - gap - mw >= left:              # room on the left
            x = ox - gap - mw
        else:                                    # no room either side: below/above instead
            x = min(max(cx, left), right - mw)
            y = oy + oh + gap if oy + oh + gap + mh <= bottom else max(top, oy - gap - mh)
            return int(x), int(y)
        y = min(max(cy - 10, top), bottom - mh)
        return int(x), int(max(top, y))

    def _palette_menu(self, parent):
        th = self.th
        sub3 = tk.Menu(parent, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"],
                       activeforeground=th["fg"], font=self.f_small)
        tv = tk.StringVar(value=self.cfg["theme"])
        self._swatches = []
        group = None
        for key, name, grp, col in themes.PALETTES:
            if grp != group:
                group = grp
                sub3.add_command(label=f"-- {grp.upper()} --", state="disabled", font=self.f_small)
            sw = self._swatch(col)
            self._swatches.append(sw)
            # each entry is drawn in its own palette, so the list previews itself
            sub3.add_radiobutton(label=f" {name}  ", image=sw, compound="left", value=key, variable=tv,
                                 font=self.f_mid, background=col["bg"], foreground=col["fg"],
                                 activebackground=col["glow"], activeforeground=col["fg"],
                                 selectcolor=col["fg"],
                                 command=lambda k=key: self.set_cfg("theme", k, relayout=True))
        return sub3, tv

    def _swatch(self, col: dict) -> ImageTk.PhotoImage:
        """Small chip: palette background with its text colours as bars."""
        h = max(12, self.f_mid.metrics("linespace") - 6)
        w = h * 3
        im = Image.new("RGB", (w, h), col["bg"])
        px = im.load()
        bars = (col["fg"], col["mid"], col["warn"])
        bw = (w - 4 * 3) // 3
        for i, c in enumerate(bars):
            rgb = tuple(int(c[j:j + 2], 16) for j in (1, 3, 5))
            x0 = 3 + i * (bw + 3)
            for x in range(x0, x0 + bw):
                for y in range(3, h - 3):
                    px[x, y] = rgb
        edge = tuple(int(col["dim"][j:j + 2], 16) for j in (1, 3, 5))
        for x in range(w):
            px[x, 0] = px[x, h - 1] = edge
        for y in range(h):
            px[0, y] = px[w - 1, y] = edge
        return ImageTk.PhotoImage(im, master=self.root)

    # ------------------------------------------------------- region picker
    def pick_region(self, kind: str) -> None:
        self.engine.hold.set()
        self.root.withdraw()
        self.root.update_idletasks()
        # let the menu fade and our window disappear before freezing the screen
        self.root.after(300, lambda: self._pick_region(kind))

    def _pick_region(self, kind: str) -> None:
        game = self.engine.locate_game()
        try:
            with new_mss() as sct:
                if game:
                    area = game
                else:
                    mon = sct.monitors[1]
                    area = (mon["left"], mon["top"], mon["width"], mon["height"])
                shot = grab(sct, area)
        except Exception as e:
            self._region_done(kind, None, None, None, False)
            self.flash(f"SCREENSHOT FAILED: {e}", 6)
            return
        RegionPicker(self.root, shot, area, kind, self.th, self.f_mid,
                     on_done=lambda rect: self._region_done(kind, rect, shot, area, game is not None))

    def _region_done(self, kind: str, rect, shot, area, in_game: bool) -> None:
        self.engine.hold.clear()
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self._apply_win_styles()
        if rect is None:
            return
        x, y, w, h = rect                    # relative to the screenshot/area
        if in_game:
            region = {"anchor": "client", "x": x, "y": y, "w": w, "h": h}
        else:
            region = {"anchor": "screen", "x": area[0] + x, "y": area[1] + y, "w": w, "h": h}
        self.cfg[f"{kind}_region"] = region
        self.cfg.save()
        self.engine.region_changed(kind)
        crop = shot[y:y + h, x:x + w]
        r, _ = read_exp(crop)
        self.exp.reset() if not self.exp.started else self.exp.rebase()
        if r:
            self.flash(f"EXP REGION OK: {r.exp:,} [{r.pct:.2f}%]", 6)
        else:
            self.flash("CAN'T READ EXP - BOX JUST THE NUMBERS", 10)
        if not in_game:
            self.flash("NO GAME WINDOW - SAVED AS SCREEN POS", 8)

    # -------------------------------------------------------------- updates
    @staticmethod
    def _version_label() -> str:
        return f"v{VERSION}" if updater.parse_version(VERSION) else "(from source)"

    def _on_update_notice(self, x: int, y: int) -> bool:
        if not (self.update_rel or self.update_busy):
            return False
        key = "c2r" if self.cfg["compact"] else "status"
        ids = self.items.get(key)
        box = self.canvas.bbox(ids[-1]) if ids else None
        return bool(box) and box[0] - 4 <= x <= box[2] + 4 and box[1] - 4 <= y <= box[3] + 4

    def _report_last_update(self) -> None:
        try:
            result = updater.take_result()
        except OSError:
            return
        if result == "ok":
            self.flash(f"UPDATED TO {self._version_label().upper()}", 6)
        elif result == "fail":
            self.flash("UPDATE FAILED - OLD VERSION KEPT", 8)

    # ---------------------------------------------------------------- updates
    # At launch, before anything starts, a newer release is downloaded and
    # installed straight away (the app restarts into it). After that it never
    # installs by itself: later checks only show a notice, so nothing you're
    # in the middle of is cut short by an update.
    def _startup_update(self) -> None:
        where = updater.app_dir()
        if not (self.cfg.get("auto_update", True) and updater.parse_version(VERSION) and where
                and updater.location_problem(where) is None):
            self._begin()
            return
        self.update_busy = "CHECKING FOR UPDATES..."
        self.root.after(STARTUP_UPDATE_SEC * 1000, self._startup_timeout)
        stage = updater.staging_dir()

        def work():
            try:
                rel = updater.latest_release()
                if not rel or not updater.is_newer(rel.version, updater.parse_version(VERSION)):
                    self.upd_q.put(("startup", None))
                    return
                if not rel.asset_url:
                    self.upd_q.put(("startup", rel))          # still building: offer it later
                    return
                stage.mkdir(parents=True, exist_ok=True)
                z = updater.download(rel, stage / updater.ASSET, progress=lambda f: self.upd_q.put(("progress", f)))
                self.upd_q.put(("startup_ready", updater.extract(z, stage / "new"), rel))
            except Exception:
                self.upd_q.put(("startup", None))
        threading.Thread(target=work, daemon=True, name="phosphor-startup-update").start()

    def _startup_timeout(self) -> None:
        if self._starting:
            self._begin()

    def _begin(self) -> None:
        """Launch-time update is settled: start working, and look for updates hourly."""
        if not self._starting or self._closing:
            return
        self._starting = False
        self.update_busy = None
        self.engine.start()
        self.root.after(UPDATE_CHECK_MS, self._auto_check)

    def _auto_check(self) -> None:
        if self._closing:
            return
        self.root.after(UPDATE_CHECK_MS, self._auto_check)
        # from source there's nothing to install; `git pull` updates instead
        if self.cfg.get("auto_update", True) and updater.parse_version(VERSION) and not self.update_busy:
            self.check_updates(manual=False)

    def check_updates(self, manual: bool) -> None:
        if manual:
            self.flash("CHECKING FOR UPDATES...", 10)

        def work():
            try:
                self.upd_q.put(("checked", updater.latest_release(), manual, None))
            except Exception as e:
                self.upd_q.put(("checked", None, manual, str(e) or "UPDATE CHECK FAILED"))
        threading.Thread(target=work, daemon=True, name="phosphor-update-check").start()

    def _drain_updates(self) -> None:
        while True:
            try:
                msg = self.upd_q.get_nowait()
            except queue.Empty:
                return
            kind = msg[0]
            if kind == "startup":
                if msg[1]:
                    self.update_rel = msg[1]
                self._begin()
            elif kind == "startup_ready":
                if self._starting:
                    self._install(msg[1], msg[2])
                    if self._closing:
                        return
                    self._begin()                      # install failed: carry on with this version
                else:
                    self.update_rel = msg[2]
            elif kind == "checked":
                _k, rel, manual, err = msg
                mine = updater.parse_version(VERSION)
                if err:
                    if manual:
                        self.flash(err.upper(), 5)
                elif rel and mine and updater.is_newer(rel.version, mine):
                    self.update_rel = rel
                    if manual:
                        self.status_until = 0
                        self.offer_update()
                elif manual:
                    if not mine:
                        self.flash(f"LATEST IS {rel.tag} - GIT PULL" if rel else "NO RELEASES YET", 6)
                    else:
                        self.flash(f"UP TO DATE ({self._version_label().upper()})", 4)
            elif kind == "progress":
                self.update_busy = f"DOWNLOADING {int(msg[1] * 100)}%"
            elif kind == "ready":
                self._install(msg[1], msg[2])
                if self._closing:
                    return
            elif kind == "failed":
                self.update_busy = None
                if self._starting:
                    self._begin()
                self.flash(f"UPDATE FAILED: {msg[1]}", 8)

    def _dialog(self, title: str, body: str, buttons) -> None:
        if self.dialog:
            self.dialog.close()
        self.dialog = Dialog(self, title, body, buttons)

    def offer_update(self) -> None:
        rel = self.update_rel
        if rel is None or self.update_busy:
            return
        open_page = lambda: webbrowser.open(rel.page_url)  # noqa: E731
        where = updater.app_dir()
        if where is None:
            self._dialog("UPDATE AVAILABLE",
                         f"{rel.tag} is out. You're running {APP_NAME} from source, so update it "
                         "with `git pull` in the repo folder (or download the zip).",
                         [("DOWNLOAD PAGE", open_page), ("OK", None)])
            return
        problem = updater.location_problem(where)
        if problem:
            self._dialog("CAN'T UPDATE HERE", problem, [("DOWNLOAD MANUALLY", open_page), ("OK", None)])
            return
        if not rel.asset_url:
            self._dialog("UPDATE AVAILABLE", f"{rel.tag} is out but has no {updater.ASSET} yet. "
                         "It may still be building - try again in a few minutes.",
                         [("DOWNLOAD PAGE", open_page), ("OK", None)])
            return
        self._dialog(f"UPDATE {rel.tag} AVAILABLE",
                     f"You have {self._version_label()}. {APP_NAME} will download the update, close, "
                     "swap in the new files and reopen.\n\nYour settings, regions and history are "
                     "saved separately and are kept.",
                     [("INSTALL", self._start_download), ("WHAT'S NEW", open_page), ("LATER", None)])

    def _start_download(self) -> None:
        rel = self.update_rel
        if rel is None or self.update_busy:
            return
        self.update_busy = "DOWNLOADING 0%"
        stage = updater.staging_dir()

        def work():
            try:
                stage.mkdir(parents=True, exist_ok=True)
                z = updater.download(rel, stage / updater.ASSET,
                                     progress=lambda f: self.upd_q.put(("progress", f)))
                self.upd_q.put(("progress", 1.0))
                new = updater.extract(z, stage / "new")
                self.upd_q.put(("ready", new, rel))
            except updater.UpdateError as e:
                self.upd_q.put(("failed", str(e)))
            except Exception as e:
                self.upd_q.put(("failed", type(e).__name__.upper()))
        threading.Thread(target=work, daemon=True, name="phosphor-update-download").start()

    def _install(self, new, rel) -> None:
        self.update_busy = "INSTALLING..."
        try:
            bat = updater.write_helper(updater.staging_dir(), updater.app_dir(), new, rel.tag, os.getpid())
            updater.launch_helper(bat)
        except Exception as e:
            self.update_busy = None
            msg = str(e) if isinstance(e, updater.UpdateError) else type(e).__name__.upper()
            self.flash(f"UPDATE FAILED: {msg}", 8)
            return
        self.quit()          # the helper waits for us to exit, then swaps files and restarts us

    # ---------------------------------------------------------- debug view
    def show_debug(self) -> None:
        if self.debug_win and self.debug_win.winfo_exists():
            self.debug_win.lift()
            return
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"])
        win.title("Phosphor XP - what it sees")
        win.attributes("-topmost", True)
        self.debug_win = win
        win.after(200, lambda: win.winfo_exists() and winapi.exclude_from_capture(win.winfo_id(), True))
        labels = {}
        for kind in ("exp",):
            tk.Label(win, text=kind.upper(), fg=th["dim"], bg=th["bg"], font=self.f_small).pack(anchor="w", padx=8)
            img = tk.Label(win, bg=th["bg"])
            img.pack(anchor="w", padx=8)
            txt = tk.Label(win, fg=th["fg"], bg=th["bg"], font=self.f_mid, justify="left")
            txt.pack(anchor="w", padx=8, pady=(0, 8))
            labels[kind] = (img, txt)
        info = tk.Label(win, fg=th["dim"], bg=th["bg"], font=self.f_small, justify="left")
        info.pack(anchor="w", padx=8, pady=(0, 8))

        def refresh():
            if not win.winfo_exists():
                return
            for kind, (img_l, txt_l) in labels.items():
                crop = self.engine.last_crop.get(kind)
                if crop is not None and crop.size:
                    im = Image.fromarray(crop)
                    k = max(1, min(4, 520 // max(1, im.width)))
                    im = im.resize((im.width * k, im.height * k), Image.NEAREST)
                    ph = ImageTk.PhotoImage(im)
                    img_l.configure(image=ph)
                    img_l.image = ph
                region = self.cfg[f"{kind}_region"]
                txt_l.configure(text=("read: " + self.engine.last_text.get(kind, "")) if region else "no region set")
            g = self.engine.game_rect
            info.configure(text=f"game window: {'%dx%d at %d,%d' % (g[2], g[3], g[0], g[1]) if g else 'not found'}\n"
                                f"level: {self.exp.level or '?'} (on screen: {self.engine.last_level or 'not read'})   needs ~{fmt_int(self.exp.known_req() or self.exp.req_mid)} EXP"
                                f"   rejected/rebased: {self.exp.rejected}")
            win.after(1000, refresh)

        refresh()

    def run(self) -> None:
        self.root.after(200, self._startup_update)
        self.root.mainloop()


class Dialog:
    """Small CRT-styled message box beside the overlay (no white system dialogs)."""

    def __init__(self, app: Overlay, title: str, body: str, buttons) -> None:
        self.app = app
        th = app.th
        self.win = w = tk.Toplevel(app.root, bg=th["dim"], padx=1, pady=1)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        inner = tk.Frame(w, bg=th["bg"], padx=12, pady=10, highlightthickness=1,
                         highlightbackground=th["glow"])
        inner.pack(fill="both", expand=True)
        width = max(280, app.f_mid.measure("M") * 34)
        tk.Label(inner, text=title, bg=th["bg"], fg=th["warn"], font=app.f_mid, anchor="w",
                 justify="left").pack(fill="x")
        tk.Label(inner, text=body, bg=th["bg"], fg=th["fg"], font=app.f_small, anchor="w",
                 justify="left", wraplength=width).pack(fill="x", pady=(6, 10))
        row = tk.Frame(inner, bg=th["bg"])
        row.pack(fill="x")
        self.buttons = []
        for label, action in buttons:
            b = tk.Label(row, text=f"[ {label} ]", bg=th["bg"], fg=th["mid"], font=app.f_small,
                         cursor="hand2")
            b.pack(side="left", padx=(0, 10))
            b.bind("<Enter>", lambda e, b=b: b.configure(fg=th["fg"], bg=th["glow"]))
            b.bind("<Leave>", lambda e, b=b: b.configure(fg=th["mid"], bg=th["bg"]))
            b.bind("<Button-1>", lambda e, a=action: self._click(a))
            self.buttons.append((label, b))
        w.bind("<Escape>", lambda e: self.close())
        w.update_idletasks()
        self._place()

    def _place(self) -> None:
        root, w = self.app.root, self.win
        dw, dh = w.winfo_reqwidth(), w.winfo_reqheight()
        ox, oy, ow = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width()
        wa = winapi.work_area(root.winfo_id()) or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        left, top, right, bottom = wa
        x = ox + ow + 6 if ox + ow + 6 + dw <= right else max(left, ox - 6 - dw)
        y = min(max(oy, top), bottom - dh)
        w.geometry(f"+{int(x)}+{int(y)}")

    def _click(self, action) -> None:
        self.close()
        if action:
            action()

    def close(self) -> None:
        if self.win.winfo_exists():
            self.win.destroy()
        if self.app.dialog is self:
            self.app.dialog = None


class RegionPicker:
    """Frozen screenshot of the game; drag a box around the text to read."""

    HELP = {
        "exp": "DRAG A BOX AROUND THE EXP NUMBERS, e.g. 68,601 [71.68%]  -  ESC TO CANCEL",
    }

    def __init__(self, root, shot: np.ndarray, area, kind: str, th: dict, font, on_done) -> None:
        self.on_done = on_done
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        x, y, w, h = area
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        dim = (shot.astype(np.float32) * 0.55).astype(np.uint8)
        self.photo = ImageTk.PhotoImage(Image.fromarray(dim))
        self.bright = shot
        self.c = tk.Canvas(self.win, width=w, height=h, highlightthickness=0, cursor="crosshair")
        self.c.pack()
        self.c.create_image(0, 0, image=self.photo, anchor="nw")
        self.c.create_rectangle(8, 8, min(w - 8, 8 + font.measure(self.HELP[kind]) + 16), 12 + font.metrics("linespace") + 6,
                                fill=th["bg"], outline=th["dim"])
        self.c.create_text(16, 12, text=self.HELP[kind], anchor="nw", fill=th["fg"], font=font)
        self.th = th
        self.rect = None
        self.crop_img = None
        self.start = None
        self.c.bind("<ButtonPress-1>", self._down)
        self.c.bind("<B1-Motion>", self._move)
        self.c.bind("<ButtonRelease-1>", self._up)
        self.win.bind("<Escape>", lambda e: self._finish(None))
        self.c.bind("<Button-3>", lambda e: self._finish(None))
        self.win.after(50, lambda: (winapi.foreground(self.win.winfo_id()), self.win.focus_force()))

    def _down(self, e) -> None:
        self.start = (e.x, e.y)

    def _clamp(self, e) -> tuple[int, int]:
        h, w = self.bright.shape[:2]
        return min(max(e.x, 0), w - 1), min(max(e.y, 0), h - 1)

    def _move(self, e) -> None:
        if not self.start:
            return
        e.x, e.y = self._clamp(e)
        x0, y0 = self.start
        if self.rect:
            self.c.delete(self.rect)
        if self.crop_img:
            self.c.delete(self.crop_img)
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        if r - l > 2 and b - t > 2:
            ph = ImageTk.PhotoImage(Image.fromarray(self.bright[t:b, l:r]))
            self._ph = ph
            self.crop_img = self.c.create_image(l, t, image=ph, anchor="nw")
        self.rect = self.c.create_rectangle(l, t, r, b, outline=self.th["fg"], width=1)

    def _up(self, e) -> None:
        if not self.start:
            return
        e.x, e.y = self._clamp(e)
        x0, y0 = self.start
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        if r - l < 8 or b - t < 5:
            self.start = None
            return
        self._finish((l, t, r - l, b - t))

    def _finish(self, rect) -> None:
        self.win.destroy()
        self.on_done(rect)
