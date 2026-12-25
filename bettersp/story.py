"""Explicit, local-only skip for the current scene. Never choose a dialogue branch."""

from __future__ import annotations

import time
from typing import Any

from bettersp.actuator import SenseSnapshot, SilverPalaceSession
from bettersp.perception import OcrBox
from bettersp.safety import SafetyGuard
from bettersp.stop_signal import EmergencyStopError


def story_button(snap: SenseSnapshot) -> tuple[str, OcrBox] | None:
    if snap.page_state.page_id != "DIALOGUE_STORY":
        return None
    boxes = snap.ocr_boxes
    text = "".join("".join(b.text.split()) for b in boxes)
    if not SafetyGuard().check_text_target(text).allowed or any(
        word in text for word in ("支付", "购买", "消耗", "解锁", "兑换", "花费", "选择", "分支", "提交", "推理")
    ):
        return None
    if "剧情梗概" in text:
        title = [b for b in boxes if b.text.strip().startswith("剧情梗概")]
        watch = [b for b in boxes if b.text.strip() == "继续观看"]
        skip = [b for b in boxes if b.text.strip() == "跳过剧情"]
        if len(title) == len(watch) == len(skip) == 1:
            x, y = skip[0].norm_center
            wx, wy = watch[0].norm_center
            if 0.51 < x < 0.82 and 0.66 < y < 0.90 and wx < x and abs(wy - y) < 0.025 and title[0].norm_center[1] < y - 0.1:
                return "summary", skip[0]
        return None
    # An isolated 跳过 can belong to a tutorial or event page.
    top = [b for b in boxes if b.norm_center[1] < 0.18]
    skip = [b for b in top if b.text.strip() in ("跳过", "跳过剧情", "跳过动画", "跳过对话")]
    if len(skip) != 1 or not any(b.text.strip() in ("自动", "自动播放", "回顾", "对话记录") for b in top):
        return None
    if any(b.norm_center[0] > 0.55 and 0.25 < b.norm_center[1] < 0.73 for b in boxes):
        return None
    return "scene", skip[0]


def skip_current_story(session: SilverPalaceSession) -> dict[str, Any]:
    """At most one skip request and its summary. Require two consistent samples per button."""
    session.stop_controller.reset()
    clicked: list[str] = []
    prior = None
    result = {"task": "skip_story", "actions": clicked, "status": "NEEDS_MANUAL_STORY"}

    try:
        for _ in range(12):
            session.stop_controller.check()
            snap = session.sense(annotate=False)
            target = story_button(snap)
            if clicked and snap.page_state.page_id in ("MAIN_WORLD", "IN_COMBAT"):
                return {**result, "status": "OK"}
            if target is None:
                if not clicked or snap.page_state.page_id != "UNKNOWN_MODAL":
                    break
                prior = None
            else:
                stage, button = target
                if "summary" in clicked or stage in clicked:
                    prior = None
                elif prior and stage == prior[0] and all(
                    abs(a - b) < 0.01 for a, b in zip(button.norm_center, prior[1].norm_center)
                ):
                    outcome = session.verified_click(*button.center, label=button.text,
                                                     verify_delta=False, allow_escalate=False)
                    if not outcome.ok:
                        return {**result, "status": "BLOCKED"}
                    clicked.append(stage)
                    prior = None
                else:
                    prior = target
            if session.settle_seconds:
                time.sleep(0.3)
        return result
    except EmergencyStopError as exc:
        return {**result, "status": str(exc)}
    finally:
        session.release_all_inputs()
