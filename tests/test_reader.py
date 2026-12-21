"""Reader regression tests on real HUD crops (fixtures: MIT, see THIRD_PARTY.md)."""
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from phosphor.reader import parse_exp, read_exp  # noqa: E402

FX = Path(__file__).parent / "fixtures"


def load(name):
    return np.asarray(Image.open(FX / name).convert("RGB"))


EXP_CASES = {
    "exp_win-1024x768.png": (68_601, 71.68),
    "exp_win-1280x720.png": (68_601, 71.68),
    "exp_win-1920x1080.png": (68_601, 71.68),
    "exp_win-1920x1200.png": (68_601, 71.68),
    "exp_full-1280x720.png": (68_601, 71.68),
    "exp_full-1920x1080.png": (68_601, 71.68),
    "filtered_exp-1920x1080.png": (14_503, 6.03),
}


def test_exp_fixtures():
    for name, want in EXP_CASES.items():
        r, _ = read_exp(load(name))
        assert r is not None, name
        assert (r.exp, r.pct) == want, (name, r)


def test_exp_hint_is_fast_and_stable():
    img = load("exp_win-1920x1080.png")
    r, hint = read_exp(img)
    t = time.perf_counter()
    for _ in range(20):
        r2, hint2 = read_exp(img, hint)
    per = (time.perf_counter() - t) / 20
    assert (r2.exp, r2.pct) == (r.exp, r.pct)
    assert hint2 == hint
    assert per < 0.05, per


def test_parse_exp_variants():
    assert parse_exp("68,601 [71.68%]") == (68_601, 71.68)
    assert parse_exp("1 4,503 [6.03%]") == (14_503, 6.03)
    assert parse_exp("221 ,609 75.32%]") == (221_609, 75.32)     # faint '['
    assert parse_exp("68.601 [71 .68%]") == (68_601, 71.68)      # comma read as period
    assert parse_exp("68,60 [71.68%]") is None                    # bad grouping
    assert parse_exp("[71.68%]") == (None, 71.68)                  # % only (1M+ EXP)
    assert parse_exp("1[. 78.82%") == (None, 78.82)                # bare %, label debris
    assert parse_exp("178.82%") is None


def test_blank_regions_read_nothing():
    assert read_exp(np.zeros((30, 120, 3), np.uint8))[0] is None
    noise = np.random.default_rng(1).integers(0, 255, (30, 150, 3), dtype=np.uint8)
    assert read_exp(noise)[0] is None


def test_percentage_only_readouts():
    """At 1,000,000+ EXP in a level the HUD shows only the percentage.
    Fixtures: the real HUD crops above with the number removed."""
    for name in ("pctonly_exp_win-1024x768.png", "pctonly_exp_win-1920x1080.png",
                 "pctonly_exp_full-1280x720.png", "pctonly_bare_exp_win-1024x768.png"):
        r, _ = read_exp(load(name))
        assert r is not None, name
        assert (r.exp, r.pct) == (None, 71.68), (name, r)


def test_the_gap_after_a_one_is_not_a_space():
    """'1' is narrow: '[15.82%]' used to read as 5.82% whenever the EXP number was hidden."""
    assert parse_exp("[1 5.82%]") == (None, 15.82)
    assert parse_exp("[1 1 .37%]") == (None, 11.37)
    assert parse_exp("1 0.64%") == (None, 10.64)
    assert parse_exp("221 ,601 5.32%]") == (221_601, 5.32)         # that 1 belongs to the number
    assert parse_exp("1. 19%.19 1 %.") is None
    r, _ = read_exp(load("exp_split_one-1920x1080.png"))           # a real one: 12,668 [10.32%]
    assert r.pct == 10.32


def test_every_percentage_without_the_number():
    import hud
    for s in (1.0, 1.40625, 1.875):
        hint = None
        for i in range(0, 10_000, 97):
            text = f"[{i / 100:.2f}%]"
            r, hint = read_exp(hud.exp_text(text, s), hint)
            assert r is not None and (r.exp, round(r.pct, 2)) == (None, i / 100), (s, text, r)
