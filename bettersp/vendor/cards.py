# Derived from Gloaming02/silverpalace-auto @ 677bf7e4d415ffaef5ebe18c82acee1a525368ed
# See Gloaming02-LICENSE.txt. No external input, capture or network code.
from pathlib import Path
import cv2
import numpy as np

with np.load(Path(__file__).with_name("glyphs.npz"), allow_pickle=False) as archive:
    TEMPLATES = {}
    for key in archive:
        TEMPLATES.setdefault(key[0], []).append(archive[key])
if set(TEMPLATES) != set("A23456789TJQK"):
    raise ValueError("红藤字形模板缺失")

CW = 110  # card width px
GLYPH, GLYPH_FRAME = (40, 36), (1080, 1920)  # rank glyph h, w (every template's size); frame h, w
RANKS = "A23456789TJQK"  # templates() stops unless every rank has a usable template


def cards(a, n_fix=None, band=None):
    """Return list of (left, top) for each hand card, left to right."""
    return _layout(_hand_band(a) if band is None else band, n_fix)


def _hand_band(a):
    # The card detector never reads pixels outside these rows.
    rgb = a[650:]  # body validation can extend below the search band
    return np.minimum(np.minimum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])


def _layout(g, n_fix=None):
    band = g[:350, 300:1700] > 215
    col = band.sum(0)
    xs = np.where(col > 60)[0]
    if len(xs) == 0:
        return []
    x0, x1 = xs.min() + 300, xs.max() + 300
    span = x1 - x0 + 1
    n = round(span / CW)
    pitch = CW
    if span - n * CW > 10:  # 9+ cards overlap: same width, last card full, others closer together
        n += 1
    if n_fix:
        n = n_fix
    if n > 1 and (span - n * CW < -10 or span - n * CW > 10):
        pitch = (span - CW) / (n - 1)  # n == 1 has no pitch
    out = []
    for i in range(n):
        l = int(round(x0 + i * pitch))
        out.append((int(l), card_top(g, l)))
    return out


def card_top(g, l):
    """Top edge = start of a mostly-bright stretch >=60px in the card's top margin columns."""
    cols = (g[:350, l + 52 : l + 83] > 215).mean(1) > 0.8  # rows where top band is white
    run = 0
    for y, v in enumerate(cols):
        run = run + 1 if v else 0
        if run >= 4:  # top margin row band found; verify card body below is mostly bright
            y0 = y - 3
            if (g[y0 : y0 + 150, l + 8 : l + 100] > 200).mean() > 0.5:
                return 650 + y0
            run = 0
    return 808


def glyph(a, l, t):
    c = a[t + 6 : t + 46, l + 6 : l + 42]
    if c.shape[:2] != GLYPH:
        return np.zeros(c.shape[:2], np.uint8)  # cut off (cvtColor asserts on empty): callers check the shape
    g = cv2.cvtColor(c, cv2.COLOR_RGB2GRAY)
    return (g < 110).astype(np.uint8) * 255


def suit(a, l, t):
    reg = a[t + 50 : t + 135, l + 12 : l + 98]
    hsv = cv2.cvtColor(reg, cv2.COLOR_RGB2HSV)
    m = (hsv[..., 1] > 90) & (hsv[..., 2] > 60)
    if m.sum() < 40:
        # Muted feather glyphs on CN 720p. Require agreement at two cutoffs.
        for threshold, minimum in ((55, 220), (70, 85)):
            h = hsv[..., 0][(hsv[..., 1] >= threshold) & (hsv[..., 2] > 60)]
            if len(h) < minimum or ((h >= 73) & (h <= 89)).mean() < 0.9:
                return "?", 0
        return "F", 0.9
    h = hsv[..., 0][m].astype(int)  # 0..179
    votes = dict(
        R=((h < 8) | (h > 165)).sum(),
        M=((h >= 12) & (h <= 32)).sum(),
        F=((h >= 40) & (h <= 90)).sum(),
        S=((h >= 95) & (h <= 130)).sum(),
    )
    k = max(votes, key=votes.get)
    return k, round(votes[k] / max(1, m.sum()), 2)


def rank(gl, tpls):
    """Returns (rank, confidence). Confidence is lifted to 0.85 when the winner is clearly ahead."""
    g = cv2.copyMakeBorder(gl, 4, 4, 4, 4, cv2.BORDER_CONSTANT)
    sc = {
        r: max(float(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED).max()) for t in lst)
        for r, lst in tpls.items()
    }
    if not sc:
        return "?", 0.0
    top = sorted(sc.items(), key=lambda kv: -kv[1])
    best, score = top[0]
    second = top[1][1] if len(top) > 1 else 0
    if score >= 0.65 and score - second >= 0.15:
        score = max(score, 0.85)
    return best, round(score, 2)


def _check_raised(a, band, layout, at):
    """Reject false tops on bright scenery only when the normal row is unambiguous."""
    if len(layout) < 5:
        return layout
    base = max(t for _, t in layout)
    if all(base - t <= 15 for _, t in layout):
        return layout
    row = sorted(t for _, t in layout)[len(layout) // 2]
    if base - row > 3 or sum(abs(t - row) <= 3 for _, t in layout) * 2 <= len(layout):
        return layout

    def white_top(l, t):
        y = t - 650
        return (band[y : y + 40, l + 8 : l + 83] > 200).mean()

    checked = []
    for l, t in layout:
        # A real raised card still has a white top and a readable corner.
        if (
            row - t > 15
            and at(l, t)[1] < 0.8
            and white_top(l, t) < 0.5
            and white_top(l, row) >= 0.7
            and at(l, row)[1] >= 0.8
            and suit(a, l, row)[1] >= 0.6
        ):
            t = row
        checked.append((l, t))
    return checked


def read_hand(a, expected=None):
    """[] for a frame that can't be read (wrong size, card cut off): the caller grabs a new one."""
    tpls = TEMPLATES
    res = []
    if a.shape[:2] != GLYPH_FRAME:
        return []
    band = _hand_band(a)
    cs = cards(a, band=band)
    ranks = {}

    def at(l, t):
        if (l, t) not in ranks:
            g = glyph(a, l, t)
            ranks[l, t] = rank(g, tpls) if g.shape == GLYPH else ("?", 0)
        return ranks[l, t]

    # Nine and ten cards occupy the same tray. Compare the rank glyphs
    # at both spacings before deciding which cards are raised.
    if len(cs) == 9:
        ten = _layout(band, 10)

        # Compare all interiors even during a deal, when only a few
        # corners may be visible. Shared positions use cached scores.
        def quality(layout):
            return sum(at(*pos)[1] for pos in layout) / len(layout)

        if quality(ten) > quality(cs):
            cs = ten
        # Extra hand slots (e.g. 特权) compress the same tray. Only change
        # spacing on a flat hand with every new corner independently legible.
        # During selection the confirmed count below takes precedence.
        if min(at(*p)[1] for p in cs) < 0.8:
            for count in (11, 12):
                candidate = _layout(band, count)
                if (
                    all(803 <= y <= 814 for _, y in candidate)
                    and all(at(*p)[1] >= 0.8 for p in candidate)
                    and all(suit(a, *p)[1] >= 0.6 for p in candidate)
                ):
                    cs = candidate
                    break
            else:
                # At the wrong spacing even a raised card may be missed.
                # Retain the last confirmed layout only if it shows movement.
                if expected in (11, 12):
                    candidate = _layout(band, expected)
                    if any(y < 790 for _, y in candidate):
                        cs = candidate
    cs = _check_raised(a, band, cs, at)
    base = max(t for l, t in cs) if cs else 0
    raised = any(base - t > 15 for l, t in cs)
    if raised and expected and expected != len(cs):
        cs = _check_raised(a, band, _layout(band, expected), at)
        base = max(t for l, t in cs)
    for l, t in cs:
        r, rs = at(l, t)
        if r == "?":
            return []
        s, ss = suit(a, l, t)
        res.append(
            dict(
                card=r + s, rank_conf=rs, suit_conf=ss, x=l + CW // 2, y=t + 90, selected=bool(base - t > 15)
            )
        )
    return res


def edge_selection(a, before):
    """Which confirmed cards are raised, from the strip just above each card's lower edge (old y + 56..64,
    x - 10..x + 20: the part of card i that its right neighbour never covers). A card in place shows white
    there; a raised card shows the table. Measured live on an 11-card hand: 0.72-1.00 white in place,
    0.00 raised. Anything in between (a card still moving) -> None, rescan."""
    out = set()
    for i, old in enumerate(before, 1):
        if old["selected"]:
            return None
        band = a[old["y"] + 56 : old["y"] + 64, old["x"] - 10 : old["x"] + 20]
        if band.shape[:2] != (8, 30):
            return None
        white = np.all(band > 200, axis=2).mean()
        if white < 0.1:
            out.add(i)
        elif white < 0.6:
            return None
    return out


def checked_selection(a, current, before, *, tpls=None):
    """Corner check (_checked_selection). Only when the hand reader lost the layout (raised cards of a big
    hand overlap: a different card count, or cards found away from their confirmed places) each card's lower
    edge decides instead (edge_selection). In a tight hand the lower edge must also agree with the reader's
    raised flags. Every other doubt of the corner check stays a None."""
    got = _checked_selection(a, current, before, tpls=tpls)
    if got is LOST:
        return edge_selection(a, before)
    # The CN 16:10 view shifts the whole detected row by 7px on an outer raise.
    # Require both independent signals and keep the same slot order and spacing.
    if (
        got is None
        and before
        and len(before) >= 2
        and all(abs(old["x"] - now["x"]) <= 12 for old, now in zip(before, current))
        and len(current) == len(before)
        and a.shape[:2] == GLYPH_FRAME
    ):
        # A raised card's corner can be covered by the
        # next raised card, so its rank cannot be read. Accept only when two independent signals agree:
        # the reader's raised flags and each card's lower edge.
        edge = edge_selection(a, before)
        if edge is not None and edge == {i for i, c in enumerate(current, 1) if c["selected"]}:
            return edge
    return got


LOST = object()  # _checked_selection: the reader lost the hand layout


def _checked_selection(a, current, before, *, tpls=None):
    """Verify vertical movement against the confirmed hand, never the desired move.

    Return None on an ambiguous frame. The caller must then rescan without clicking.
    """
    if not before or a.shape[:2] != GLYPH_FRAME:
        return None
    if len(current) != len(before):
        return LOST
    if any(abs(o["x"] - n["x"]) > 12 for o, n in zip(before, current)) and not any(
        o["selected"] for o in before
    ):
        return LOST
    if tpls is None:
        tpls = TEMPLATES
    selected = set()
    for i, (old, now) in enumerate(zip(before, current), 1):
        if old["selected"] or abs(old["x"] - now["x"]) > 12:
            return None
        normal = old["y"] - 90
        top = now["y"] - 90
        expected = old["card"]
        left = now["x"] - CW // 2

        def matches(y):
            # Raised cards expand slightly, shifting the left corner a few pixels.
            original_left = old["x"] - CW // 2
            xs = (left, original_left, left - 5, left + 5)
            if y < normal - 15:
                # The raised card grows around its original centre (110 -> 126).
                # The tray's right edge moves right while the rank moves left.
                xs += (original_left - 8,)
            for x in dict.fromkeys(xs):
                if x == left and y == top:
                    r, score = now["card"][0], now["rank_conf"]
                else:
                    g = glyph(a, x, y)
                    if g.shape != GLYPH:
                        continue
                    r, score = rank(g, tpls)
                if (score < 0.8 or r != expected[0]) and y < normal - 15:
                    # Raised cards are about 1.14x larger in the 1080p capture.
                    corner = a[y : y + 55, x : x + 52]
                    if corner.shape[:2] == (55, 52):
                        g = glyph(cv2.resize(corner, (46, 48)), 0, 0)
                        r, score = rank(g, tpls)
                if score >= 0.8 and r == expected[0]:
                    # Overlap can obscure the suit. A clear contradiction is unsafe.
                    if y == top:
                        s, confidence = now["card"][-1], now["suit_conf"]
                    else:
                        s, confidence = suit(a, left, y)
                    return confidence < 0.6 or s == expected[1]
            return False

        if abs(normal - top) <= 15:
            if not matches(top):
                # An unreadable corner on an unmoved card need not block
                # the whole hand. Confirm its exposed edge and suit instead.
                if (
                    abs(normal - top) > 3
                    or now["rank_conf"] >= 0.8
                    or now["suit_conf"] < 0.6
                    or now["card"][-1] != expected[1]
                ):
                    return None
                x = old["x"]
                band = a[normal - 48 : normal + 35, x - 10 : x + 18]
                if band.shape[:2] != (83, 28):
                    return None
                white = np.all(band > 200, axis=2)
                if white[:40].mean() > 0.25 or white[48:].mean() < 0.70:
                    return None
            continue
        if top > normal:
            return None
        up, down = matches(top), matches(normal)
        # A lit action button can sit above the raised card. Verify the
        # expected corner at the actual raised row, never the button itself.
        if not up and normal - top > 90:
            up = matches(normal - 67)
        if up == down:
            return None
        if up:
            selected.add(i)
