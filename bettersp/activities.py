"""Bounded, offline activities. Every click goes through the existing SafetyGuard."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from bettersp.play_lock import exclusive_play
from bettersp.actuator import SenseSnapshot, SilverPalaceSession
from bettersp.perception import redact_uid_text
from bettersp.stop_signal import EmergencyStopError
from bettersp.vendor import hotel

ACTIVITIES = {"hotel": "希尔伯特旅馆", "coffee": "咖啡工坊", "vine": "红藤秘弈"}
RISK = re.compile("补充|充值|确认购买|立即购买|购买次数|晶钻|支付|兑换次数|消耗.{0,5}精力|解锁条件|确认消耗")


class Halt(Exception):
    def __init__(self, reason, status="NEEDS_SLOW_BRAIN_TAKEOVER"):
        self.reason, self.status = reason, status


@dataclass
class Screen:
    snap: SenseSnapshot

    def __post_init__(self):
        self.boxes = [
            (hotel.compact(redact_uid_text(b.text)).replace("秘奕", "秘弈"), b)
            for b in self.snap.ocr_boxes
            if b.score >= 0.55
        ]
        self.text = " ".join(t for t, _ in self.boxes)
        self.page = self.snap.page_state.page_id

    def find(self, *labels, rect=(0, 0, 1, 1)):
        x0, y0, x1, y1 = rect
        hits = [
            b
            for t, b in self.boxes
            if t in labels and x0 <= b.norm_center[0] <= x1 and y0 <= b.norm_center[1] <= y1
        ]
        return hits[0] if len(hits) == 1 else None

    def require(self, *labels, **kwargs):
        b = self.find(*labels, **kwargs)
        if b is None:
            raise Halt("无法唯一定位" + labels[0])
        return b


class Runner:
    def __init__(self, session: SilverPalaceSession, task: str):
        self.session, self.task = session, task
        self.name = ACTIVITIES[task]
        self.actions = 0
        self.metrics = {}
        self.deadline = time.monotonic() + {"coffee": 390, "vine": 900, "hotel": 900}[task]

    def wait(self, delay):
        self.session._wait_held(delay if self.session.settle_seconds else 0)

    def read(self):
        self.session.stop_controller.check()
        if self.actions >= 280 or time.monotonic() > self.deadline:
            raise Halt("活动已达本次运行上限")
        s = Screen(self.session.sense(annotate=False))
        if RISK.search(s.text):
            raise Halt("发现消耗或补充提示，未继续操作", "BLOCKED")
        return s

    def sent(self, outcome, delay):
        if not outcome.ok:
            raise Halt("输入被拦截或发送失败", "BLOCKED")
        self.actions += 1
        self.wait(delay)

    def key(self, key, delay=1.3):
        self.sent(self.session.press_key(key, verify_delta=False, allow_escalate=False), delay)

    def point(self, xy, label, delay=0.45):
        self.sent(
            self.session.verified_click(*xy, label=label, verify_delta=False, allow_escalate=False), delay
        )

    def click(self, box, delay=1.5):
        self.point(box.center, redact_uid_text(box.text), delay)

    def travel(self):
        moved = False
        walked = 0
        interacted = False
        for _ in range(24):
            s = self.read()
            if s.page == "MAIN_WORLD":
                if interacted:
                    self.wait(0.6)
                    continue
                marker = s.find(self.name, rect=(0.28, 0.09, 0.70, 0.48))

                def prompt(frame):
                    return frame.find(self.name, rect=(0.53, 0.485, 0.73, 0.57)) or (
                        frame.find("f", rect=(0.46, 0.48, 0.53, 0.56))
                        and frame.find(
                            self.name,
                            "非工坊" if self.task == "coffee" else self.name,
                            rect=(0.28, 0.09, 0.70, 0.48),
                        )
                    )

                if prompt(s):
                    check = self.read()
                    if check.page != "MAIN_WORLD" or not prompt(check):
                        raise Halt("交互提示未连续出现")
                    self.key("F", 2.5)
                    interacted = True
                elif marker and walked < 4:
                    self.sent(self.session.hold_key("W", duration_s=0.22), 0.6)
                    walked += 1
                    moved = True
                elif moved:
                    raise Halt("已到达活动地点，未核实入口")
                else:
                    self.key("ESC", 1.8)
            elif s.page == "GAME_MENU" and not moved:
                self.click(s.require("城中动向"), 3)
            elif s.find("相关活动地点") and self.name in s.text and not moved:
                self.click(s.require("快速移动", rect=(0.7, 0.82, 1, 1)), 4)
                moved = True
            elif s.find("城中动向") and not moved:
                if s.find("万能事务", rect=(0.35, 0.2, 0.65, 0.5)):
                    self.click(s.require("万能事务"), 2)
                elif s.find("万能事务", rect=(0, 0, 0.25, 0.15)):
                    self.click(s.require(self.name, rect=(0, 0.45, 1, 0.86)), 2)
                else:
                    raise Halt("城中动向入口不明确")
            elif moved and not interacted and not s.find(self.name, rect=(0, 0, 0.28, 0.12)):
                self.wait(0.7)
            else:
                return s
        raise Halt("等待活动入口超时")


@exclusive_play
def run_activity(session, ledger, task, *, auto_combat=True, config=None):
    """Run one explicit activity, leaving the verified daily sequence untouched."""
    from bettersp import coffee, hilbert, vine
    from bettersp.launcher import ensure_game_entered
    from bettersp.win32_admin import find_silver_palace_windows

    session.stop_controller.reset()
    ledger.load()
    r = Runner(session, task)
    result = {"task": task, "metrics": r.metrics}
    try:
        if ledger.summary().get("pending_claim"):
            result.update(status="BLOCKED", reason="有待核对的领奖记录")
            return result
        if session._controller is None and not find_silver_palace_windows():
            if not config or not config.auto_launch:
                result.update(status="GAME_NOT_RUNNING", reason="游戏未运行，未开启自动启动")
                return result
            launch = ensure_game_entered(
                session, ledger, launcher_path=config.launcher_path, auto_launch=True, claim_monthly=False
            )
            if launch["status"] != "OK":
                result.update(launch)
                return result
            r = Runner(session, task)
            result["metrics"] = r.metrics
        session.ensure_connected()
        if session.uipi_blocked:
            raise Halt("当前权限无法控制游戏", "BLOCKED")
        session.ensure_seize_for_combat()
        if task == "hotel":
            hilbert.run(r, ledger, auto_combat)
        elif task == "coffee":
            coffee.run(r)
        else:
            vine.run(r)
        result.update(status="OK")
    except Halt as exc:
        result.update(status=exc.status, reason=exc.reason)
        if (
            exc.status in ("NEEDS_SLOW_BRAIN_TAKEOVER", "AWAITING_REWARD", "LOCKED", "BLOCKED")
            and not session.uipi_blocked
        ):
            snap = session.sense(annotate=True)
            result["takeover_payload"] = {
                "page": snap.page_state.page_id,
                "som_image_path": str(snap.som_path or ""),
            }
    except EmergencyStopError:
        result.update(status="STOPPED_BY_USER", reason="已急停")
    finally:
        session.release_all_inputs()
        session._audit(
            "task",
            task=task,
            status=result.get("status", "INTERRUPTED"),
            reason=result.get("reason", ""),
            actions=r.actions,
            metrics=r.metrics,
        )
    return result
