"""Draws bits of the game's status bar for the reader tests, at any UI scale."""
import numpy as np

from phosphor import level as L
from phosphor.fonts import EXP_FONT

PANEL = (50, 56, 62)


def scaled(native, s, phase=(0.0, 0.0)):
    """The way the game does it: smoothed (bilinear), or block for block at a whole scale."""
    h, w = int(native.shape[0] * s), int(native.shape[1] * s)
    ys, xs = np.meshgrid((np.arange(h) + 0.5 + phase[0]) / s, (np.arange(w) + 0.5 + phase[1]) / s, indexing="ij")
    if abs(s - round(s)) < 0.01:
        out = native[np.minimum(ys.astype(int), native.shape[0] - 1), np.minimum(xs.astype(int), native.shape[1] - 1)]
    else:
        out = L._sample(native.astype(np.float32), ys, xs)
    return np.clip(out, 0, 255).astype(np.uint8)


def badge(level, s=1.0, phase=(0.0, 0.0), cover=None, label=True):
    """The left end of the bar: "LV." and the orange tiles. cover: (x, y, w, h) native, painted over."""
    a = np.zeros((46, 160, 3)) + np.array(PANEL)
    a[4:42, 4:110] = (36, 33, 32)
    text = str(level)
    x = 62 - 6 * (len(text) - 2)
    if label:
        a[18:31, 18:21] = a[28:31, 18:27] = 250                              # L
        for i in range(13):                                                  # V
            a[18 + i, 28 + i // 3:31 + i // 3] = a[18 + i, 42 - i // 3:45 - i // 3] = 250
        a[28:31, 47:50] = 250
        x += 0
    for i, ch in enumerate(text):
        tx = x + 12 * i
        a[18:31, tx:tx + 11] = (255, 136, 17)
        for r, row in enumerate(L._DIGITS[ch]):
            for c, v in enumerate(row):
                if v == "#":
                    a[21 + r, tx + 2 + c] = 255
    a[14:19, 118:140] = 200                                                  # the job name beside it
    if cover:
        cx, cy, cw, ch_ = cover
        a[cy:cy + ch_, cx:cx + cw] = (210, 220, 230)
    return scaled(a, s, phase)


def exp_text(text, s=1.0, phase=(0.0, 0.0)):
    """'[15.82%]' or '68,601 [71.68%]' in the HUD font, after a bold label."""
    a = np.zeros((20, 60 + 7 * len(text), 3)) + np.array(PANEL)
    for k in (6, 14, 22):
        a[4:14, k:k + 3] = a[4:6, k:k + 6] = a[12:14, k:k + 6] = 250
    x = 32
    for ch in text:
        if ch == " ":
            x += 4
            continue
        glyph = EXP_FONT.glyphs[ch]
        for r, c in zip(*np.nonzero(glyph > 0.5)):
            a[4 + r, x + c] = (170, 220, 40) if ch in "[]" else (255, 255, 255)
        x += {".": 3, ",": 4, "[": 3, "]": 3, "%": 8}.get(ch, 6)            # "1" is narrow, its cell isn't
    return scaled(a[:, :x + 14], s, phase)
