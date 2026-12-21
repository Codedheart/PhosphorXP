"""Reads the character's level from the "LV." badge at the left end of the status bar.

The badge is white digits on orange tiles, one tile per digit. It's a fixed distance from the EXP text
and drawn at the same scale, so once the EXP reader has locked on we know where to look and how big it
is. It is never guessed: "LV" has to be beside it, the tiles have to be whole and uncovered, and every
digit has to fit one shape clearly better than all the others. Otherwise the answer is None.

The digit shapes and the badge's measurements come from the MIT-licensed "Maple Classic Exp Overlay"
project (github.com/beanguri/Maple-Classic-Exp-Overlay); see THIRD_PARTY.md. All sizes here are in the
game's own ("native") pixels; ``s`` is screen pixels per native pixel.
"""
from __future__ import annotations

import numpy as np

# where to look, from the left edge of the EXP region and the middle of its digits
LEFT, RIGHT, UP, DOWN = 500, 200, 16, 30
TILE_W, TILE_H, STEP = 11, 13, 12            # an orange tile, and how far the next one starts
LABEL_GAP, LABEL_TOL = 15.0, 3.0             # from "LV" to the first of two tiles (the badge is centred)
MIN_FIT, MIN_LEAD = 0.80, 0.05               # correlation a digit needs, and its lead over the runner-up
MAX_LEVEL = 200

_DIGITS = {                                  # rows 3-9, columns 2-8 of the tile
    "0": [".#####.", "##...##", "##...##", "##...##", "##...##", "##...##", ".#####."],
    "1": ["...##..", "..###..", "...##..", "...##..", "...##..", "...##..", "...##.."],
    "2": [".#####.", "##...##", ".....##", "..####.", ".##....", "##.....", "#######"],
    "3": [".#####.", "##...##", ".....##", "..####.", ".....##", "##...##", ".#####."],
    "4": ["...###.", "..####.", ".##.##.", "##..##.", "#######", "....##.", "....##."],
    "5": ["#######", "##.....", "##.....", ".#####.", ".....##", "##...##", ".#####."],
    "6": [".#####.", "##...##", "##.....", "######.", "##...##", "##...##", ".#####."],
    "7": ["#######", ".....##", "....##.", "...##..", "...##..", "..##...", "..##..."],
    "8": [".#####.", "##...##", "##...##", ".#####.", "##...##", "##...##", ".#####."],
    "9": [".#####.", "##...##", "##...##", ".######", ".....##", "##...##", ".#####."],
}
_ROWS, _COLS = slice(2, 11), slice(1, 10)    # the part of a tile that's compared: digit plus a 1-pixel margin


def _shapes() -> np.ndarray:
    out = np.zeros((10, TILE_H, TILE_W))
    for i, rows in enumerate(_DIGITS.values()):
        out[i, 3:10, 2:9] = [[c == "#" for c in r] for r in rows]
    out = out[:, _ROWS, _COLS].reshape(10, -1)
    out -= out.mean(axis=1, keepdims=True)
    return out / np.linalg.norm(out, axis=1, keepdims=True)


_SHAPES = _shapes()


def search_rect(region: tuple[int, int, int, int], digits_y: float, s: float,
                bounds: tuple[int, int, int, int] | None = None) -> tuple[int, int, int, int] | None:
    """Screen rectangle (x, y, w, h) to grab for read_level. region: the EXP region on screen; digits_y:
    the middle of the EXP digits, down from its top; bounds: the game window, to stay inside."""
    x, y = region[0], region[1] + digits_y
    l, t, r, b = x - LEFT * s, y - UP * s, x - RIGHT * s, y + DOWN * s
    if bounds is not None:
        bx, by, bw, bh = bounds
        l, t, r, b = max(l, bx), max(t, by), min(r, bx + bw), min(b, by + bh)
    l, t, r, b = int(l), int(t), int(r), int(b)
    return (l, t, r - l, b - t) if r - l >= 40 * s and b - t >= TILE_H * s else None


def _sample(img: np.ndarray, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
    """Bilinear samples of img at (ys, xs), given in pixel-edge coordinates."""
    h, w = img.shape[:2]
    ys, xs = np.clip(ys - 0.5, 0, h - 1.001), np.clip(xs - 0.5, 0, w - 1.001)
    y0, x0 = ys.astype(int), xs.astype(int)
    fy, fx = ys - y0, xs - x0
    if img.ndim == 3:
        fy, fx = fy[..., None], fx[..., None]
    return ((img[y0, x0] * (1 - fx) + img[y0, x0 + 1] * fx) * (1 - fy)
            + (img[y0 + 1, x0] * (1 - fx) + img[y0 + 1, x0 + 1] * fx) * fy)


def _boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """(x, y, w, h) of each connected patch, joining patches up to two pixels apart sideways."""
    grown = mask.copy()
    grown[:, 1:] |= mask[:, :-1]
    grown[:, 2:] |= mask[:, :-2]
    todo = {(int(y), int(x)) for y, x in zip(*np.nonzero(grown))}
    out = []
    while todo:
        stack = [todo.pop()]
        patch = []
        while stack:
            y, x = stack.pop()
            if mask[y, x]:
                patch.append((y, x))
            for n in ((y + dy, x + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                if n in todo:
                    todo.remove(n)
                    stack.append(n)
        if len(patch) >= 40:
            ys, xs = [p[0] for p in patch], [p[1] for p in patch]
            out.append((min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1))
    return out


def _digits(white: np.ndarray, x: float, y: float, n: int, s: float) -> str | None:
    """The n digits of a badge whose first tile starts near native (x, y)."""
    rows = np.arange(TILE_H)[_ROWS] + 0.5
    cols = (np.arange(n)[:, None] * STEP + np.arange(TILE_W)[_COLS] + 0.5).ravel()

    def fit(offsets, scale):
        dy, dx = offsets[:, 0], offsets[:, 1]
        ys = ((y * s) + (dy[:, None] + rows) * scale)[:, :, None]
        xs = ((x * s) + (dx[:, None] + cols) * scale)[:, None, :]
        ys, xs = np.broadcast_arrays(ys, xs)
        k = len(offsets)
        got = _sample(white, ys, xs).reshape(k, len(rows), n, -1).transpose(0, 2, 1, 3).reshape(k, n, -1)
        got = got - got.mean(axis=2, keepdims=True)
        got /= np.maximum(np.linalg.norm(got, axis=2, keepdims=True), 1e-6)
        return got @ _SHAPES.T                                   # (offset, digit position, 0-9)

    best = None
    g = np.arange(-1.5, 1.51, 0.25)
    offsets = np.array([(a, b) for a in g for b in g])
    for scale in (s * 0.975, s, s * 1.025):                      # the EXP reader's scale is a close guess
        c = fit(offsets, scale)
        i = int(c.max(axis=2).min(axis=1).argmax())
        if best is None or c[i].max(axis=1).min() > best.max(axis=1).min():
            best = c[i]
    text = ""
    for scores in best:
        order = np.argsort(scores)[::-1]
        if scores[order[0]] < MIN_FIT or scores[order[0]] - scores[order[1]] < MIN_LEAD:
            return None
        text += str(order[0])
    return text


def read_level(rgb: np.ndarray, s: float) -> int | None:
    """The level shown in a grab of search_rect(), or None if it can't be read for certain."""
    if s < 0.9 or rgb.ndim != 3:
        return None
    img = rgb.astype(np.float32)
    H, W = int(rgb.shape[0] / s), int(rgb.shape[1] / s)
    if H < TILE_H or W < 40:
        return None
    ys, xs = np.meshgrid((np.arange(H) + 0.5) * s, (np.arange(W) + 0.5) * s, indexing="ij")
    small = _sample(img, ys, xs)                                 # one sample per native pixel
    r, g, b = small[..., 0], small[..., 1], small[..., 2]
    orange = (r > 165) & (r - b > 60) & (r - g > 25) & (g > 75)
    light = small.min(axis=2) > 150
    found = []
    for bx, by, bw, bh in _boxes(orange):
        n = round((bw + 1) / STEP)
        if not 1 <= n <= 3 or abs(bw - (STEP * n - 1)) > 2 or abs(bh - TILE_H) > 2:
            continue
        # "LV" to the left, at the distance this many tiles puts it: a covered tile gives itself away
        gap = LABEL_GAP + 6 * (2 - n)
        x0, x1 = int(bx - gap - 26), bx - 3
        if x0 < 0 or bx + bw + 4 > W:
            continue
        letters = np.nonzero(light[by:by + 6, x0:x1].any(axis=0))[0]     # upper half: leaves out the full stop
        if len(letters) < 6 or abs((bx - (x0 + letters[-1] + 1)) - gap) > LABEL_TOL:
            continue
        # plain dark panel on both sides: nothing lying over the badge
        sides = np.concatenate([small[by:by + bh, bx - 4:bx - 2], small[by:by + bh, bx + bw + 2:bx + bw + 4]], axis=1)
        if sides.max() > 110:
            continue
        text = _digits(np.minimum(img[..., 1], img[..., 2]), bx, by, n, s)
        if text:
            found.append(text)
    if len(found) != 1 or found[0][0] == "0" or not 1 <= int(found[0]) <= MAX_LEVEL:
        return None
    return int(found[0])
