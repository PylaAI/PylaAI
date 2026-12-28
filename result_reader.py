"""Showdown placement read from the end screen's title: "Rank: 7", or "... #1!" for a win.

A tiny text reader instead of one template per placement: the title is drawn in the game's title font, a pale or
orange fill inside a black outline on a blue, red or purple banner. The fills are the only thing there with a strong
red channel, so they come out as separate glyphs whatever the banner's colour, and the digits are told by their shape
(images/end_results/rank_glyphs.png, rendered from the font by tools/make_rank_glyphs.py). Only the end of the title is
read (letters, a colon, the number), so it does not depend on the game's language."""
import cv2
import numpy as np

GLYPHS = "0123456789#"
GLYPHS_PATH = "./images/end_results/rank_glyphs.png"
CELL_H, CELL_W = 48, 60
TITLE_REGION = (20, 10, 1000, 210)      # x, y, width, height at 1920x1080
FILL_MIN_RED = 200
GLYPH_HEIGHT = (52, 110)                # at 1080p; the real digits are 77-82 high
MIN_OVERLAP = 0.76                      # real digits against their rendered shape 0.85+, against any other below 0.7
MIN_LEAD = 0.08                         # ... and this far ahead of the second best digit
MAX_PLACE = 10

_glyphs = None


def fill_mask(image):
    """The letters' fill in an RGB image, 0 / 1."""
    return (image[:, :, 0] > FILL_MIN_RED).astype(np.uint8)


def glyph_cell(shape):
    """A glyph's mask scaled to CELL_H, its proportions kept, in the middle of a CELL_W wide cell."""
    height, width = shape.shape
    width = min(max(int(round(width * CELL_H / height)), 1), CELL_W)
    scaled = cv2.resize(shape.astype(np.uint8) * 255, (width, CELL_H), interpolation=cv2.INTER_AREA) > 127
    cell = np.zeros((CELL_H, CELL_W), bool)
    left = (CELL_W - width) // 2
    cell[:, left:left + width] = scaled
    return cell


def overlap(a, b):
    union = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / union if union else 0.0


def load_glyphs():
    """{character: its cell}; empty, with a message, when the file is missing: then no placement is read."""
    global _glyphs
    if _glyphs is None:
        sheet = cv2.imread(GLYPHS_PATH, cv2.IMREAD_GRAYSCALE)
        if sheet is None:
            print(f"{GLYPHS_PATH} is missing: Showdown placements cannot be read.")
        _glyphs = {} if sheet is None else \
            {c: sheet[:, i * CELL_W:(i + 1) * CELL_W] > 127 for i, c in enumerate(GLYPHS)}
    return _glyphs


def read_glyph(shape):
    """The digit or '#' a glyph's mask shows, or None."""
    cell = glyph_cell(shape)
    scores = sorted(((overlap(cell, known), char) for char, known in load_glyphs().items()), reverse=True)
    return scores[0][1] if scores[0][0] >= MIN_OVERLAP and scores[0][0] - scores[1][0] >= MIN_LEAD else None


def read_place(image):
    """The Showdown placement (1-10) on an RGB frame's end screen, or None when its title shows none."""
    if not load_glyphs():
        return None
    height, width = image.shape[:2]
    sx, sy = width / 1920, height / 1080
    x, y, w, h = TITLE_REGION
    mask = fill_mask(image[int(y * sy):int((y + h) * sy), int(x * sx):int((x + w) * sx)])
    share = float(mask.mean()) if mask.size else 0.0
    if not 0.02 < share < 0.6:
        return None
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count > 400:
        return None
    big, small = [], []
    for i in range(1, count):
        gx, gy, gw, gh, area = (int(v) for v in stats[i])
        if GLYPH_HEIGHT[0] * sy <= gh <= GLYPH_HEIGHT[1] * sy and gw <= 1.35 * gh:
            big.append((gx, gy, gw, gh, i))
        elif area >= 60 * sx * sy and gh <= 40 * sy and gw <= 40 * sx:
            small.append((gx, gy, gw, gh))
    big.sort()
    chars = [read_glyph(labels[gy:gy + gh, gx:gx + gw] == i) for gx, gy, gw, gh, i in big]
    for start, (gx, gy, gw, gh, _) in enumerate(big):
        if chars[start] is None:
            continue
        if chars[start] == "#":
            if start + 1 < len(big) and chars[start + 1] == "1" and _next_to(big[start], big[start + 1]):
                return 1
            continue
        if not _colon_before(big[start], small):
            continue
        digits = chars[start]
        if start + 1 < len(big) and chars[start + 1] not in (None, "#") and _next_to(big[start], big[start + 1]):
            digits += chars[start + 1]
        place = int(digits)
        return place if 1 <= place <= MAX_PLACE else None
    return None


def _next_to(a, b):
    """Is glyph b right after a, on the same line?"""
    return -0.35 * a[3] <= b[0] - (a[0] + a[2]) <= 0.35 * a[3] and abs(b[1] - a[1]) <= 0.35 * a[3]


def _colon_before(glyph, small):
    """Two dots, one above the other, right before the glyph and within its height?"""
    x, y, _, height = glyph[:4]
    dots = [(dx + dw / 2, dy + dh / 2) for dx, dy, dw, dh in small
            if x - 0.75 * height <= dx + dw / 2 <= x + 0.1 * height and y - 0.1 * height <= dy + dh / 2 <= y + 1.25 * height]
    return any(abs(ax - bx) <= 0.3 * height and 0.2 * height <= by - ay <= 0.75 * height for ax, ay in dots for bx, by in dots)
