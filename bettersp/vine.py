"""One red vine run. No purchases or reward consumption."""

import re

import cv2

from bettersp.activities import Halt
from bettersp.vendor import cards, score, draw


def hand_frame(s):
    h, w = s.snap.height, s.snap.width
    height = round(w * 9 / 16)
    if not 0.99 <= h / height <= 1.13:
        raise Halt("红藤仅支持 16:9 至 16:10")
    return cv2.resize(s.snap.image[max(0, h - height) :], (1920, 1080))[:, :, ::-1]


def play_button(s):
    if not ("回合" in s.text and ("对方" in s.text or "火漆" in s.text) and "弃牌" in s.text):
        return None
    hits = [
        b
        for t, b in s.boxes
        if re.fullmatch(r"出牌\(?[1-9]\)?", t)
        and 0.56 < b.norm_center[0] < 0.71
        and 0.57 < b.norm_center[1] < 0.74
    ]
    return hits[0] if len(hits) == 1 else None


def read_flat(s):
    a = hand_frame(s)
    hand = cards.read_hand(a)
    counts = [
        int(t.split("/")[0])
        for t, b in s.boxes
        if re.fullmatch(r"\d{1,2}/\d{1,2}", t) and 0.44 < b.norm_center[0] < 0.56 and b.norm_center[1] > 0.87
    ]
    if (
        not 5 <= len(hand) <= 12
        or (counts and counts != [len(hand)])
        or any(c["selected"] or c["rank_conf"] < 0.8 or c["suit_conf"] < 0.6 for c in hand)
    ):
        return []
    return hand


def signature(hand):
    return [(c["card"], c["x"], c["y"]) for c in hand]


def choose(s, before):
    hand = [c["card"] for c in before]
    best = score.solve(" ".join(hand))[0]
    opponent = re.search(r"对方[:：]?\s*(\d{1,6})", s.text)
    discard = [
        (int(m[1]), b)
        for t, b in s.boxes
        if (m := re.fullmatch(r"弃牌\(?([1-5])\)?", t))
        and 0.27 < b.norm_center[0] < 0.44
        and 0.57 < b.norm_center[1] < 0.74
    ]
    button = play_button(s)
    if button and opponent and len(discard) == 1 and len(hand) <= 9:
        plays = int(re.search(r"\d", button.text)[0])
        mine = re.search(r"我方[:：]?\s*(\d{1,6})", s.text)
        needed = int(opponent[1]) - (int(mine[1]) if mine else 0)
        goal = needed / plays
        if best["分数"] < goal and (mine or plays == 4):
            drop = draw.draw(hand, {"disc": discard[0][0], "plays": plays}, goal, best["分数"])
            if drop:
                return drop, True
    return best["位置"], False


def play(r, s, before):
    indices, discard = choose(s, before)
    picked = set()
    for i in indices:
        c = before[i - 1]
        ratio = s.snap.width / 1920
        xy = round(c["x"] * ratio), round(s.snap.height - (1080 - c["y"]) * ratio)
        r.point(xy, "选择手牌", 0.28)
        picked.add(i)
        for _ in range(3):
            s = r.read()
            if play_button(s):
                a = hand_frame(s)
                if cards.checked_selection(a, cards.read_hand(a, len(before)), before) == picked:
                    break
            r.wait(0.25)
        else:
            raise Halt("选牌回读不一致，未出牌")
    if discard:
        buttons = [
            b
            for t, b in s.boxes
            if re.fullmatch(r"弃牌\(?[1-5]\)?", t)
            and 0.27 < b.norm_center[0] < 0.44
            and 0.57 < b.norm_center[1] < 0.74
        ]
        if len(buttons) != 1:
            raise Halt("未确认剩余弃牌次数")
        r.click(buttons[0], 1.5)
        r.metrics["discards"] += 1
    else:
        r.click(play_button(s), 2.8)
        r.metrics["hands"] += 1


def run(r):
    s = r.travel()
    r.metrics.update(hands=0, discards=0)
    prior, previous, last = [], [], ""
    idle = repeats = 0
    while True:
        action = ""
        if "竞秘失败" in s.text:
            raise Halt("竞秘失败，未重开", "FAILED")
        if "领取奖励" in s.text or s.find("结算"):
            raise Halt("已到结算，未消耗空闲行程", "AWAITING_REWARD")
        if s.find("红藤秘弈") and "已通关" in s.text and s.find("挑战"):
            action = "挑战"
        elif "关卡选择" in s.text and "竞秘奖励" in s.text and s.find("开始竞秘"):
            if "红藤尽头" in s.text:
                raise Halt("特殊关卡需人工选择")
            action = "开始竞秘"
        elif s.find("回合开始") and "对手得分" in s.text:
            action = "回合开始"
        elif s.find("下一回合") and "桌边服务" in s.text and "确认" not in s.text:
            action = "下一回合"
        elif "剩余出牌次数" in s.text and "胜利奖励" in s.text:
            action = "胜利奖励"
        elif play_button(s) or all(k in s.text for k in ("回合", "火漆", "弃牌", "对方")):
            # The pointer obscures the disabled button after a hand. Require its
            # actual text again after raising a card and before posting the play.
            hand = read_flat(s)
            if hand and signature(hand) == prior and prior != previous:
                play(r, s, hand)
                previous, prior, idle, last = prior, [], 0, ""
                s = r.read()
                continue
            prior = signature(hand)
        if action:
            repeats = repeats + 1 if last == action else 0
            if repeats:
                raise Halt("红藤界面未切换，停止重复操作")
            last, prior, idle = action, [], 0
            r.click(s.require(action), 3 if action == "开始竞秘" else 1.5)
        else:
            idle += 1
            if idle >= 25:
                raise Halt("未确认红藤界面或连续两帧手牌")
            r.wait(0.5)
        s = r.read()
