"""Play one peak service or make progress on a locked prerequisite. Never refill."""

import time

import cv2

from bettersp.activities import Halt
from bettersp.vendor import coffee as vision


def frame(image, anchor=0):
    h, w = image.shape[:2]
    height = round(w * 9 / 16)
    if not 0.99 <= h / height <= 1.13:
        raise Halt("咖啡仅支持 16:9 至 16:10")
    y = max(0, round((h - height) * anchor))
    return cv2.resize(image[y : y + height], (1920, 1080))


def milk(r, a, heat):
    if heat:
        goal = vision.heat_target(a)
        if goal is None:
            raise Halt("未找到火候目标")

        def at_target(image):
            b = frame(image, 0.5)
            return vision.heated(b, goal) or vision.match(b, "refill") > 0.8

        r.sent(r.session.hold_key("SPACE", 2.8, until=at_target), 1.2)
    else:
        prev = None
        end = time.monotonic() + 4
        while time.monotonic() < end:
            prev, ready = vision.foam(a, prev)
            if ready:
                r.sent(r.session.hold_key("SPACE", 0.055), 0.8)
                return
            r.wait(0.01)
            raw = r.session.grab()
            if vision.match(frame(raw, 1), "foam") < 0.56:
                return
            a = frame(raw, 0.5)
        raise Halt("奶泡指针未进入目标区")


def prerequisite(r, s):
    """Only a new, unlocked classic level. Paid repeat rewards are never touched."""
    if "咖啡工坊" not in s.text or "日常营业" not in s.text:
        raise Halt("峰值营业尚未解锁，需通关经典模式", "LOCKED")
    r.click(s.require("日常营业", rect=(0, 0, 0.18, 0.16)), 1.4)
    s = r.read()
    levels = vision.levels(frame(s.snap.image))
    if not levels or levels[-1] or "营业目标" not in s.text:
        raise Halt("未确认可通关的经典关卡", "LOCKED")
    stage = len(levels)
    expected_y = (138 + 64 * (stage - 1)) * s.snap.width / 1152
    options = [
        b
        for t, b in s.boxes
        if 0.025 < b.norm_center[0] < 0.19
        and len(t) >= 3
        and abs(b.center[1] - expected_y) < 0.022 * s.snap.width
    ]
    if len(options) != 1:
        raise Halt("未定位到经典前置关卡")
    r.click(options[0], 0.8)
    s = r.read()
    if not (
        "暂无记录" in s.text
        and "首通" in s.text
        and "营业目标" in s.text
        and vision.levels(frame(s.snap.image)) == levels
        and s.find("咖啡工坊")
        and s.find("峰值营业")
    ):
        raise Halt("未确认首次营业条件")
    r.metrics["classic"] = stage
    r.click(s.require("开始制作", rect=(0.7, 0.78, 1, 1)), 3)
    return r.read()


def finish_classic(r, s):
    """Skip the optional leisure charge, keep first-clear rewards, return to menu."""
    if not (
        "营业完成" in s.text
        and "获得道具" in s.text
        and "空闲行程" in s.text
        and s.find("领取奖励", rect=(0.55, 0.8, 0.8, 1))
    ):
        raise Halt("未确认经典关卡结算", "AWAITING_REWARD")
    skip = s.require("跳过", rect=(0.26, 0.84, 0.46, 1))
    # The button can be legible before the entry animation accepts input.
    r.wait(0.75)
    r.click(skip, 1.8)
    receipt = r.read()
    if (
        "营业完成" in receipt.text
        and "空闲行程" in receipt.text
        and receipt.find("领取奖励", rect=(0.55, 0.8, 0.8, 1))
    ):
        r.click(receipt.require("跳过", rect=(0.26, 0.84, 0.46, 1)), 1.8)
        receipt = r.read()
    if not (
        "营业完成" in receipt.text
        and "首通" in receipt.text
        and "领取奖励" not in receipt.text
        and receipt.find("重新挑战", rect=(0.55, 0.84, 0.8, 1))
    ):
        raise Halt("未核实首通回执")
    r.point(skip.center, "退出本关", 2.5)
    menu = r.read()
    if not menu.find("咖啡工坊") or not menu.find("日常营业"):
        raise Halt("未返回咖啡工坊")
    r.metrics["classic_cleared"] = True


def run(r):
    s = r.travel()
    if "咖啡工坊" in s.text and "日常营业" in s.text and not s.find("峰值营业", rect=(0.5, 0.12, 1, 0.4)):
        for attempt in range(2):
            r.click(s.require("峰值营业", rect=(0, 0, 0.45, 0.16)))
            s = r.read()
            if "营业目标" not in s.text:
                break
        if "营业目标" in s.text:
            raise Halt("未切换到峰值营业")
    if "需要通关经典模式" in s.text:
        s = prerequisite(r, s)
    elif s.find("峰值营业", rect=(0.5, 0.12, 1, 0.4)):
        a = frame(s.snap.image)
        if (
            vision.match(a, "peak") < 0.85
            or vision.match(a, "two") < 0.9
            or vision.match(frame(s.snap.image, 1), "peakstart") < 0.85
        ):
            raise Halt("峰值营业开局特征或费用不匹配")
        r.click(s.require("开始制作", "开始营业", rect=(0.7, 0.78, 1, 1)), 2.5)
        s = r.read()
    r.metrics["cups"] = 0
    last, plan = None, None
    idle = retries = unchanged = 0
    while True:
        a = frame(s.snap.image)
        bottom = frame(s.snap.image, 1)
        if vision.match(a, "refill") > 0.8:
            raise Halt("行程补充弹窗", "BLOCKED")
        if "classic" in r.metrics and "营业完成" in s.text:
            if "领取奖励" in s.text:
                return finish_classic(r, s)
            if "经营评分" in s.text and "完成订单数量" not in s.text and idle < 6:
                idle += 1
                r.wait(0.45)
                s = r.read()
                continue
        if "营业完成" in s.text and "完成订单数量" in s.text and "经营评分" in s.text:
            r.metrics["peak_finished"] = True
            more = s.find("点击空白处继续", rect=(0.32, 0.85, 0.68, 1))
            if more:
                r.wait(0.85)
                r.click(more, 1.6)
                reward = r.read()
                if (
                    "营业完成" in reward.text
                    and "完成订单数量" in reward.text
                    and "领取奖励" not in reward.text
                    and reward.find("点击空白处继续", rect=(0.32, 0.85, 0.68, 1))
                ):
                    r.click(reward.require("点击空白处继续", rect=(0.32, 0.85, 0.68, 1)), 1.6)
                    reward = r.read()
                if "营业完成" in reward.text and "空闲行程" in reward.text:
                    for t, b in reward.boxes:
                        if t.startswith("消耗:") and t[3:].isdigit() and b.norm_center[1] > 0.8:
                            r.metrics["optional_cost"] = int(t[3:])
            raise Halt("营业完成，未消耗行程领奖", "AWAITING_REWARD")
        if (
            "营业失败" in s.text
            or vision.match(a, "failed") > 0.84
            or vision.match(frame(s.snap.image, 0.5), "failed") > 0.84
        ):
            raise Halt("营业失败，未重试", "FAILED")
        if (
            "营业完成" in s.text
            and ("经营评分" in s.text or "领取奖励" in s.text)
            or vision.match(a, "done") > 0.8
            and vision.match(a, "rating") > 0.8
            or vision.match(bottom, "claim3") > 0.75
            or vision.match(bottom, "claim") > 0.75
        ):
            raise Halt("营业结算，未消耗行程领奖", "AWAITING_REWARD")
        step = 0 if vision.match(a, "beans") > 0.78 else 1 if vision.match(a, "mix") > 0.78 else -1
        if step < 0:
            if vision.match(bottom, "heat") > 0.75:
                milk(r, frame(s.snap.image, 0.5), True)
            elif vision.match(bottom, "foam") > 0.69:
                milk(r, frame(s.snap.image, 0.5), False)
            else:
                idle += 1
                if idle >= 18:
                    raise Halt("未识别到峰值营业制作界面")
                r.wait(0.25)
            s = r.read()
            continue
        idle = 0
        if plan is None or plan[0] != step:
            items = vision.order(a, step)
            if items is None:
                retries += 1
                if retries >= 5:
                    raise Halt("订单图标置信度不足")
                r.wait(0.25)
                s = r.read()
                continue
            retries = 0
            plan = step, items
        got = vision.selected(a, step)
        state = (step, tuple(got))
        if not set(got).issubset(plan[1]):
            raise Halt("配料回读不符，未重复点击")
        missing = [i for i in plan[1] if i not in got]
        if state == last:
            # Peak cut-ins can eat the first click. Wait for a second stable
            # frame, then retry only a still-missing tile on the same order.
            unchanged += 1
            if unchanged <= 2:
                r.wait(0.3)
                s = r.read()
                continue
            if unchanged > 3 or not missing or vision.order(a, step) != plan[1]:
                raise Halt("配料或步骤未变化，停止重试")
        else:
            unchanged = 0
        scale = s.snap.width / 1920
        if missing:
            x, y = vision.tile(missing[0])
            point = round(x * scale), round(y * scale)
            r.point(point, "订单配料", 0.2)
        elif vision.match(bottom, "next") > 0.68 and bottom[976:1000, 1650:1720, 1].max() > 195:
            r.point(
                (round(1610 * scale), round(s.snap.height - 92 * scale)), "下一步", 0.85 if step else 0.46
            )
            plan = None
            r.metrics["cups"] += step
        else:
            raise Halt("下一步未就绪")
        last = state
        s = r.read()
