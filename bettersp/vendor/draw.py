# Derived from Gloaming02/silverpalace-auto @ 677bf7e4d415ffaef5ebe18c82acee1a525368ed
# See Gloaming02-LICENSE.txt. No external input, capture or network code.
import random
from collections import Counter
from itertools import combinations
from functools import lru_cache

from .score import RANKS, evaluate


def val(c):
    return 11 if c[0] == "A" else min(10, RANKS.index(c[0]) + 2)


def unseen(cards, st):
    # 库拉蒂 has two copies of each rank in both remaining suits.
    suits = "MMFF" if st.get("moon_feather") else "MRSF"
    remaining = [
        r + s for r in RANKS for s in suits if not (st.get("no_face") and r in "JQK")
    ]  # 03: deck has no J/Q/K
    for c in list(cards) + st.get("seen", []):
        if c in remaining:
            remaining.remove(c)
    return remaining


def draw(cards, st, goal, score):
    remaining = unseen(cards, st)
    if len(remaining) < 5:
        return []
    counts = Counter(c[0] for c in cards)
    candidates = set()

    def keep(yes):
        drop = tuple(
            sorted((i for i, c in enumerate(cards) if not yes(i, c)), key=lambda i: val(cards[i]))[:5]
        )
        if drop:
            candidates.add(drop)

    keep(lambda i, c: counts[c[0]] >= 2)
    keep(lambda i, c: False)
    for suit in "MRSF":
        if sum(c[1] in suit for c in cards) >= 3:
            keep(lambda i, c: c[1] in suit)
    for r in range(9):
        runs = RANKS[r : r + 5]
        if len(set(c[0] for c in cards) & set(runs)) >= 4:
            keep(lambda i, c: c[0] in runs and c[0] not in [p[0] for p in cards[:i]])
    # Preserve a made scoring core while replacing only the kickers.
    # Especially important for 3 of a kind with another pair already in hand.
    if st["plays"] == 1 and st["disc"] == 1:
        for rank, count in counts.items():
            if count == 3:
                keep(lambda i, c: c[0] == rank)
    rng = random.Random("".join(cards) + str(st["disc"]))
    samples = [rng.sample(remaining, 5) for _ in range(16)]

    # Scope the cache to a decision: the score depends on the exact state
    # and left-to-right order. No approximation of the scores below the cap.
    @lru_cache(maxsize=32768)
    def value(combo):
        return evaluate(combo)["分数"]

    def capped(hand):
        maximum = 0
        for size in range(min(5, len(hand)), 0, -1):
            for combo in combinations(hand, size):
                maximum = max(maximum, value(combo))
                if maximum >= goal:
                    return goal
        return maximum

    top = (-1, -1)
    result = []
    for drop in sorted(candidates):
        left = [c for i, c in enumerate(cards) if i not in drop]
        vals = [capped(left + s[: len(drop)]) for s in samples]
        metric = (sum(v >= goal for v in vals), sum(min(goal, v) for v in vals) / len(vals))
        if metric > top:
            top = metric
            result = [i + 1 for i in drop]
    return result if st["plays"] == 1 or top[1] > score * 1.06 else []
