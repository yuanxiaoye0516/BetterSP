"""Hilbert Hotel weekly progress, saved team check-in and bounded combat."""

import re

import cv2

from bettersp.activities import Halt
from bettersp.combat import ensure_simplified_combat, simplified_combat_verified
from bettersp.vendor import hotel

NAME = "希尔伯特旅馆"


def points(s):
    """Only trust F2 or the large weekly panel, never the tiny lobby counter."""
    if s.find(NAME, rect=(0, 0, 0.25, 0.1)) and "每周积分" in s.text:
        match = re.search(r"每周积分\s*(\d{1,4})\s*/\s*3000", s.text)
    elif s.find("每周报酬") and s.find("功绩进度"):
        footer = "".join(
            t
            for t, b in sorted(s.boxes, key=lambda pair: pair[1].center[0])
            if 0.80 < b.norm_center[0] < 0.97 and 0.69 < b.norm_center[1] < 0.75
        )
        match = re.fullmatch(r"(\d{1,4})/3000", footer)
    else:
        return None
    if match and int(match[1]) <= 3000:
        return int(match[1])


def checked(s, i):
    """Green tick at the centre of the top icon, fixed pitch relative to width."""
    scale = s.snap.width / 1152
    x = round((353 + i * 89.6) * scale)
    y = round(s.snap.height / 2 - 24 * scale)
    d = round(19 * scale)
    roi = s.snap.image[y - d : y + d, x - d : x + d]
    if not roi.size:
        return False
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, (30, 95, 155), (55, 255, 255)).mean() > 6


def weekly(r, panel):
    count = points(panel)
    if count is None or count != r.metrics.get("weekly_points", count):
        raise Halt("每周报酬读数不一致")
    r.metrics["weekly_points"] = count
    for i in range(count // 500):
        if checked(panel, i):
            continue
        confirm = r.read()
        if points(confirm) != count or checked(confirm, i):
            raise Halt("周报酬页面变化")
        if not all(str(n) in confirm.text for n in (500, 1000, 1500, 3000)):
            raise Halt("周报酬档位不全")
        width = confirm.snap.width
        scale = width / 1152
        xy = round((353 + 89.6 * i) * scale), round(confirm.snap.height / 2 - 24 * scale)
        r.point(xy, "每周报酬已达档位", 1)
        panel = r.read()
        if "获得" in panel.text and panel.find("点击空白处关闭", "点击空白处继续"):
            r.click(panel.require("点击空白处关闭", "点击空白处继续"))
            panel = r.read()
        if points(panel) != count or not checked(panel, i):
            raise Halt("周报酬未确认绿色勾选，未重复领取")
    r.metrics["weekly_tiers"] = count // 500
    # The corner glyph alternates between X, * and a dropped mark.
    if not panel.find("规则说明", rect=(0.8, 0, 0.94, 0.1)):
        raise Halt("无法确认周报酬关闭区域")
    r.point((round(panel.snap.width * 0.961), round(panel.snap.width * 0.032)), "关闭周报酬", 1.3)
    if count >= 3000:
        raise Halt("本周积分已满，六档均已确认", "SKIPPED_WEEKLY_CAP")


def room_number(s):
    if "层级" not in s.text or not s.find("进度", rect=(0, 0, 0.25, 0.25)):
        return None
    for t, b in s.boxes:
        if b.norm_center[0] < 0.25 and b.norm_center[1] < 0.28:
            m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", t)
            if m and 1 <= int(m[1]) <= int(m[2]) <= 30:
                return int(m[1])
    return None


def pick_buff(r, s):
    """Only the two free three-card screens observed on the CN client."""
    heading = s.find("催化剂选择", "礼宾卡选择", rect=(0, 0, 0.24, 0.11))
    if not heading or not s.find("查看催化剂", "查看礼宾卡") or "消耗" in s.text:
        return False
    if s.find("f确认", rect=(0.8, 0.83, 1, 1)):
        raise Halt("已有增益选择，未替换")
    options = []
    for center in (0.26, 0.50, 0.74):
        lines = [
            (t, b)
            for t, b in s.boxes
            if abs(b.norm_center[0] - center) < 0.093 and 0.43 < b.norm_center[1] < 0.56 and len(t) > 5
        ]
        if not lines:
            return False
        words = "".join(t for t, _ in lines)
        weight = sum(
            n
            for word, n in (("暴击", 9), ("普攻", 8), ("攻击力", 6), ("伤害", 3), ("治疗", 1), ("防御", 2))
            if word in words
        )
        options.append((weight, lines[0][1]))
    _, choice = max(options, key=lambda item: item[0])
    r.point(choice.center, "旅馆免费增益", 0.65)
    verify = r.read()
    if (
        not verify.find(hotel.compact(heading.text), rect=(0, 0, 0.24, 0.11))
        or "消耗" in verify.text
        or "购买" in verify.text
    ):
        raise Halt("增益页面变化，未确认")
    button = verify.require("f确认", "确认", rect=(0.8, 0.83, 1, 1))
    x, y = button.center
    d = max(5, round(verify.snap.width * 0.009))
    strip = verify.snap.image[y - d : y + d, x - 6 * d : x - 3 * d]
    if not strip.size or (strip[:, :, 1] > 175).mean() < 0.55:
        raise Halt("增益确认按钮未点亮")
    r.point(button.center, "确认旅馆增益", 2.6)
    r.metrics["buffs"] = r.metrics.get("buffs", 0) + 1
    return True


def rooms(r, s, verified):
    last = moves = attacks = waits = 0
    started = False
    transitions = 0
    while True:
        if "住宿激励" in s.text or any(s.find(label) for label in ("领取奖励", "单倍领取", "双倍领取")):
            raise Halt("住宿激励需核对免费次数，未领取", "AWAITING_REWARD")
        if s.find("客房寻珍") and "积分" in s.text:
            return
        if s.find("挑战失败"):
            raise Halt("旅馆挑战失败", "FAILED")
        number = room_number(s)
        # On CN the room counter vanishes from the combat HUD. A prior
        # verified room, the F interaction and active combat are all required.
        if (
            not number
            and last
            and started
            and verified
            and s.page == "IN_COMBAT"
            and "简化模式" in s.text
            and ("击败" in s.text or "存活" in s.text)
        ):
            if attacks >= 60:
                raise Halt("旅馆战斗超时")
            if attacks == 0:
                r.sent(r.session.lock_target(), 0.18)
            r.sent(r.session.hold_mouse_left(duration_s=1.5), 0.1)
            attacks += 1
            waits = 0
        elif not number:
            if verified and last and pick_buff(r, s):
                waits = 0
                s = r.read()
                continue
            waits += 1
            if waits >= 13:
                raise Halt("未恢复旅馆房间界面")
            r.wait(0.6)
        else:
            waits = 0
            if number != last:
                r.metrics["room"] = last = number
                transitions = moves = attacks = 0
                started = False
            objective = hotel.objective("".join(t for t, b in s.boxes if b.norm_center[0] < 0.32))
            button = s.find("开启战斗", "开始战斗", rect=(0.5, 0.45, 0.75, 0.6))
            if not verified:
                raise Halt("已到达旅馆房间，本次未验证简化战斗")
            if button and "interact with the target" in objective and not started:
                r.key("F", 1.8)
                started = True
                moves = 0
            elif started and "interact with the target" in objective and transitions < 6:
                transitions += 1
                r.wait(0.55)
            elif (
                "interact with the target" in objective
                and not started
                and moves < 6
                and s.find("战斗", "首领战斗", "精英战斗", rect=(0.32, 0.13, 0.62, 0.47))
            ):
                r.sent(r.session.hold_key("W", 0.32), 0.45)
                moves += 1
            elif ("defeat" in objective or "survive" in objective) and attacks < 45:
                if not attacks:
                    r.sent(r.session.lock_target(), 0.18)
                r.sent(r.session.hold_mouse_left(duration_s=1.5), 0.1)
                attacks += 1
            elif ("next room" in objective or "扇门" in objective) and moves < 16:
                doors = [
                    b
                    for t, b in s.boxes
                    if hotel.door(t) in ("battle", "boss")
                    and 0.06 < b.norm_center[0] < 0.94
                    and 0.13 < b.norm_center[1] < 0.6
                ]
                if not doors:
                    # Combat can leave the camera facing the bar. Scan in place.
                    r.sent(r.session.turn_camera(260, 0), 0.45)
                    moves += 1
                    s = r.read()
                    continue
                dx = min(doors, key=lambda b: abs(b.norm_center[0] - 0.5)).norm_center[0] - 0.5
                if abs(dx) > 0.075:
                    r.sent(r.session.turn_camera(round(dx * 700), 0), 0.3)
                else:
                    r.sent(r.session.hold_key("W", 0.65), 0.25)
                moves += 1
            else:
                raise Halt("房间目标、战斗或路线需要接管")
        s = r.read()


def run(r, ledger, auto_combat):
    s = r.read()
    verified = auto_combat and simplified_combat_verified(r.session)
    if s.page in ("MAIN_WORLD", "GAME_MENU") and not room_number(s):
        if "层级" in s.text or "开启战斗" in s.text:
            raise Halt("房间进度不明，未切换菜单")
        if auto_combat:
            result = ensure_simplified_combat(r.session, ledger, skip_if_verified=True)
            if result["status"] != "OK":
                raise Halt("简化战斗验证失败")
            verified = True
        elif s.page == "GAME_MENU":
            r.key("ESC")
        r.key("F2", 1.8)
        s = r.read()
    if s.find(NAME, rect=(0.36, 0.15, 0.64, 0.33)) and "城中漫游" in s.text:
        if points(s) is None:
            r.click(s.require(NAME, rect=(0.36, 0.15, 0.64, 0.33)))
            s = r.read()
        count = points(s)
        if count is None:
            raise Halt("无法确认旅馆本周积分")
        r.metrics["weekly_points"] = count
        r.click(s.require(NAME, rect=(0.13, 0.44, 0.45, 0.7)), 4)
        for _ in range(20):
            s = r.read()
            if s.page == "MAIN_WORLD" and s.find(NAME, rect=(0.53, 0.48, 0.75, 0.58)):
                confirm = r.read()
                if confirm.page != "MAIN_WORLD" or not confirm.find(NAME, rect=(0.53, 0.48, 0.75, 0.58)):
                    raise Halt("未确认旅馆入口")
                r.key("F", 3)
                break
            r.wait(0.7)
        else:
            raise Halt("旅馆传送后未确认入口")
        s = r.read()
        for _ in range(12):
            if s.find("每周报酬"):
                break
            r.wait(0.6)
            s = r.read()
    if s.find("会员特权") and s.find("每周报酬") and NAME in s.text:
        r.click(s.require("每周报酬"))
        s = r.read()
    if s.find("功绩进度") and s.find("每周报酬"):
        weekly(r, s)
        if not verified:
            raise Halt("已检查每周报酬，本次未开启战斗", "OK")
        s = r.read()
        r.click(s.require("辉煌岁月层级", rect=(0.45, 0.74, 0.8, 1)))
        s = r.read()
        if "通关周功绩" not in s.text or "配置阵容" not in s.text or "辉煌岁月层级" not in s.text:
            raise Halt("未确认旅馆阵容和层级")
        r.click(s.require("登记入住", "续订客房", rect=(0.7, 0.83, 1, 1)), 4)
        s = r.read()
    rooms(r, s, verified)
