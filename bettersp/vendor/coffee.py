# Derived from Gloaming02/silverpalace-auto @ 677bf7e4d415ffaef5ebe18c82acee1a525368ed
# See Gloaming02-LICENSE.txt. No external input, capture or network code.
from pathlib import Path
import cv2
import numpy as np

with np.load(Path(__file__).with_name("coffee.npz"), allow_pickle=False) as data:
    UI = dict(data)


def match(a, k):
    x, y = UI[k + "xy"]
    t = UI[k]
    H, W = t.shape[:2]
    return cv2.matchTemplate(a[y - 5 : y + H + 5, x - 10 : x + W + 10], t, 5).max()


def levels(a):
    out = []
    for i in range(7):
        y = round(270 + 106.67 * i)
        if a[y - 38 : y + 6, 280:337].mean() < 155:
            break
        out.append(
            int(sum((a[y - 12 : y + 12, x - 13 : x + 13, 1] < 100).sum() > 90 for x in (97, 132, 168)))
        )
    return out


def tile(j):
    return 1505 + 145 * (j % 3), 268 + 226 * (j // 3)


def scores(a, step):
    # 订单图标是当前选项的缩小版，按位置逐个对比，防止把相似颜色当成同一种材料。
    result = []
    for j in range(6 + step):
        x, y = tile(j)
        t = cv2.resize(a[y - 53 : y + 53, x - 51 : x + 51], (77, 80), interpolation=cv2.INTER_AREA)[
            5:-5, 5:-5
        ]
        # TM_CCOEFF_NORMED returns 1.0 for a constant template during loading.
        if t.std(axis=(0, 1)).max() < 3:
            result.append([0.0] * 4)
            continue
        r = cv2.matchTemplate(a[210:330, 146:567], t, 5)
        result.append([round(float(r[:, max(0, i * 101 + 2) : i * 101 + 40].max()), 3) for i in range(4)])
    return np.array(result).T


def order(a, step):
    s = scores(a, step)
    if not step:
        j = s[0, :3].argmax()
        if s[0, j] < 0.69:
            return None
        items = [int(j)]
        v = s[1:, 3:]
        k = np.unravel_index(v.argmax(), v.shape)
        if v[k] > 0.71:
            items.append(int(k[1] + 3))
        return items
    items = []
    for row in s[1:]:
        j = int(row.argmax())
        if row[j] > 0.71:
            items.append(j)
    return items


def selected(a, step):
    out = []
    for j in range(6 + step):
        x, y = tile(j)
        x += 44
        y -= 43
        if (a[y - 8 : y + 8, x - 8 : x + 8, 1] > 145).sum() > 30:
            out.append(j)
    return out


def heat_target(a):
    r = cv2.matchTemplate(a[275:805, 1320:1460], UI["mark"], 5)
    _, val, _, loc = cv2.minMaxLoc(r)
    return 289 + loc[1] if val >= 0.62 else None


def heated(a, goal):
    return (a[goal + 18 : goal + 27, 1268:1288, 2] > 140).mean() > 0.55


def foam(a, prev):
    bar = a[280:790, 1280:1291]
    bright = (bar[:, :, 2].mean(1) > 206) & (bar[:, :, 1].mean(1) > 155) & (bar[:, :, 0].mean(1) < 195)
    pos = np.where(bright)[0]
    m = cv2.matchTemplate(a[240:830, 1205:1270], UI["arrow"], 5)
    _, v, _, loc = cv2.minMaxLoc(m)
    if 20 < len(pos) < 100 and v > 0.51:
        y = loc[1] + 266
        goal = 280 + np.median(pos)
        speed = 0 if prev is None else np.clip(y - prev, -26, 26)
        return y, abs(y + speed * 0.8 - goal) < 18
    return prev, False
