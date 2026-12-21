"""The level badge reader, on a real screenshot (MIT, see THIRD_PARTY.md) and drawn status bars."""
import queue
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hud  # noqa: E402
from phosphor import engine, winapi  # noqa: E402
from phosphor.level import read_level, search_rect  # noqa: E402

FX = Path(__file__).parent / "fixtures"
SCALES = (1.0, 1.40625, 1.5625, 1.875, 2.0, 2.8125)      # 720p/768p, 1080p, 1200p, 1440p, 2x, 4K


def test_real_screenshot():
    img = np.asarray(Image.open(FX / "level_badge-1920x1080.png").convert("RGB"))
    assert read_level(img, 1.39) == 32
    assert read_level(img, 1.42) == 32


@pytest.mark.parametrize("s", SCALES)
def test_every_level_reads_right_or_not_at_all(s):
    got = {lv: read_level(hud.badge(lv, s, (0.3, 0.6)), s) for lv in range(1, 101)}
    assert all(v in (lv, None) for lv, v in got.items())
    assert sum(v is None for v in got.values()) <= 3


def test_a_covered_badge_is_not_guessed():
    for s in (1.0, 1.40625, 2.0):
        for cover in ((74, 10, 40, 30), (40, 10, 34, 30), (60, 24, 30, 20), (70, 20, 6, 8), (10, 10, 45, 30)):
            assert read_level(hud.badge(62, s, cover=cover), s) in (62, None)
        assert read_level(hud.badge(62, s, cover=(74, 10, 40, 30)), s) is None      # not "6"
        assert read_level(hud.badge(62, s, cover=(40, 10, 34, 30)), s) is None      # not "2"
        assert read_level(hud.badge(62, s, label=False), s) is None


def test_search_stays_inside_the_game_window():
    game = (100, 50, 1024, 768)
    x, y, w, h = search_rect((560, 790, 120, 20), 10, 1.0, game)
    assert x >= 100 and y >= 50 and x + w <= 1124 and y + h <= 818
    assert search_rect((110, 790, 120, 20), 10, 1.0, game) is None                  # nothing to the left


@pytest.mark.parametrize("s", (1.0, 1.40625, 1.875, 2.0))
def test_engine_reads_level_and_percentage_together(monkeypatch, s):
    """Through the real capture loop, with a drawn screen: '[15.82%]' at level 62."""
    screen = np.zeros((int(60 * s), int(700 * s), 3), np.uint8) + np.array(hud.PANEL, np.uint8)
    b, e = hud.badge(62, s), hud.exp_text("[15.82%]", s)
    screen[:b.shape[0], :b.shape[1]] = b
    ex, ey = int(400 * s), int(6 * s)
    screen[ey:ey + e.shape[0], ex:ex + e.shape[1]] = e
    H, W = screen.shape[:2]

    def grab(_sct, rect):
        x, y, w, h = rect
        assert 0 <= x and 0 <= y and x + w <= W and y + h <= H
        return screen[y:y + h, x:x + w].copy()

    monkeypatch.setattr(engine, "grab", grab)
    monkeypatch.setattr(winapi, "client_rect", lambda hwnd: (0, 0, W, H))
    out = queue.Queue()
    region = {"anchor": "client", "x": ex, "y": ey, "w": e.shape[1], "h": e.shape[0]}
    eng = engine.Engine({"exp_region": region, "exp_interval": 0.05, "window_titles": []}, out)
    eng._hwnd = 1
    monkeypatch.setattr(engine, "new_mss", lambda: __import__("contextlib").nullcontext())
    eng.start()
    try:
        r = [out.get(timeout=10) for _ in range(3)][-1]
    finally:
        eng.stop()
        eng.join(5)
    assert r.ok and r.value.exp is None and r.value.pct == 15.82
    assert r.level == 62
