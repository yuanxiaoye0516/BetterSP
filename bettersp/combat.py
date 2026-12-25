"""Simplified combat mode verifier and OCR-driven dungeon combat/claim loop for Silver Palace."""

from __future__ import annotations

import re
import time
from typing import Any, Sequence

from bettersp.actuator import SilverPalaceSession
from bettersp.perception import (
    OcrBox,
    checked_reward_row,
    extract_stamina_balance,
    locate_menu_icon,
    locate_reward_beacon,
    locate_reward_marker,
)
from bettersp.planner import TIER_LABELS
from bettersp.safety import DailyLedger
from bettersp.unstuck import escape_to_world

_VERIFIED_SIMPLIFIED_HWNDS: set[int] = set()


def simplified_combat_verified(session: SilverPalaceSession) -> bool:
    return session.hwnd is not None and session.hwnd in _VERIFIED_SIMPLIFIED_HWNDS


def reset_simplified_combat_cache() -> None:
    """Clear per-HWND simplified combat verification cache."""
    _VERIFIED_SIMPLIFIED_HWNDS.clear()


def detect_central_combat_qte(boxes: Sequence[OcrBox]) -> str:
    """Detect transient central QTE prompts while ignoring permanent right-side HUD legends.

    Returns 'dodge', 'parry', or ''.
    """
    for b in boxes:
        nx, ny = b.norm_center
        if not (0.36 <= nx <= 0.64 and 0.48 <= ny <= 0.84):
            continue
        if "闪避" in b.text:
            return "dodge"
        if "化解" in b.text:
            return "parry"
    return ""


def _takeover(
    task: str,
    reason: str,
    session: SilverPalaceSession,
    ledger: DailyLedger | None = None,
    **extra: Any,
) -> dict[str, Any]:
    snap = session.sense(annotate=True)
    if ledger is not None:
        ledger.record_event("needs_slow_brain", f"{task}: {reason}", snapshot_path=str(snap.som_path or ""))
    if hasattr(session, "_audit"):
        session._audit("task", task=task, status="NEEDS_SLOW_BRAIN_TAKEOVER", reason=reason)
    return {
        "task": task,
        "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
        "reason": reason,
        "takeover_payload": snap.to_payload(),
        **extra,
    }


def ensure_simplified_combat(
    session: SilverPalaceSession,
    ledger: DailyLedger | None = None,
    *,
    force: bool = False,
    skip_if_verified: bool = False,
) -> dict[str, Any]:
    """Navigate MAIN_WORLD -> GAME_MENU -> SETTINGS, select 简化模式 + assists, and return to MAIN_WORLD."""
    if skip_if_verified and not force and session.hwnd is not None and session.hwnd in _VERIFIED_SIMPLIFIED_HWNDS:
        return {
            "task": "ensure_simplified_combat",
            "status": "OK",
            "cached": True,
            "steps": [],
        }

    steps: list[dict[str, Any]] = []
    snap = session.sense(annotate=False)

    if snap.page_state.page_id != "SETTINGS":
        if snap.page_state.page_id not in ("MAIN_WORLD", "GAME_MENU"):
            rec = escape_to_world(session, max_steps=4)
            if not rec.recovered:
                return {"task": "ensure_simplified_combat", **rec.to_dict(), "steps": steps}
            snap = session.sense(annotate=False)

        if snap.page_state.page_id != "GAME_MENU":
            key_res = session.press_key("ESC")
            steps.append({"action": "open_menu", **key_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(max(0.75, session.settle_seconds))

        menu_snap = session.sense(annotate=False)
        icon_pt = locate_menu_icon(
            menu_snap.ocr_boxes,
            menu_snap.width,
            menu_snap.height,
            menu_snap.page_state.page_id,
            "settings",
        )
        if icon_pt is not None:
            settings_res = session.verified_click(icon_pt[0], icon_pt[1], label="设置")
        else:
            settings_res = session.click_text("设置")
        steps.append({"action": "open_settings", **settings_res.to_dict()})
        if not settings_res.ok:
            return _takeover(
                "ensure_simplified_combat",
                "could not locate '设置' entry from menu",
                session,
                ledger,
                steps=steps,
            )
        if session.settle_seconds > 0:
            time.sleep(session.settle_seconds)

    snap = session.sense(annotate=False)
    texts = " ".join(b.text for b in snap.ocr_boxes)

    # Jump to Combat Settings (crossed-swords icon just left of top-bar [E]) or cycle E up to 8 times
    if not any(kw in texts for kw in ("简化模式", "经典模式", "操作模式")):
        e_box = next(
            (
                b
                for b in snap.ocr_boxes
                if b.text.strip().upper() == "E" and b.norm_center[1] < 0.09 and b.norm_center[0] > 0.55
            ),
            None,
        )
        if e_box is not None:
            cx = max(10, e_box.center[0] - int(round(snap.width * 0.028)))
            cy = e_box.center[1]
            jump_res = session.verified_click(cx, cy, label="战斗设置页签")
            steps.append({"action": "jump_combat_settings_tab", **jump_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(session.settle_seconds)
            snap = session.sense(annotate=False)
            texts = " ".join(b.text for b in snap.ocr_boxes)

    if not any(kw in texts for kw in ("简化模式", "经典模式", "操作模式")):
        for tab_try in range(8):
            e_res = session.press_key("E", verify_delta=True)
            steps.append({"action": f"switch_settings_tab_{tab_try + 1}", **e_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(min(0.35, session.settle_seconds))
            snap = session.sense(annotate=False)
            texts = " ".join(b.text for b in snap.ocr_boxes)
            if any(kw in texts for kw in ("简化模式", "经典模式", "操作模式")):
                break

    simple_matches = [b for b in snap.ocr_boxes if "简化模式" in b.text]
    simple_box = max(simple_matches, key=lambda b: b.center[0]) if simple_matches else None

    # Dropdown handling: expand rightmost 经典模式 dropdown first when 简化模式 is hidden
    if simple_box is None:
        classic_matches = [b for b in snap.ocr_boxes if "经典模式" in b.text]
        classic_box = max(classic_matches, key=lambda b: b.center[0]) if classic_matches else None
        if classic_box is not None:
            exp_res = session.verified_click(classic_box.center[0], classic_box.center[1], label="展开经典模式")
            steps.append({"action": "expand_operation_dropdown", **exp_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(session.settle_seconds)
            snap = session.sense(annotate=False)
            simple_matches = [b for b in snap.ocr_boxes if "简化模式" in b.text]
            simple_box = max(simple_matches, key=lambda b: b.center[0]) if simple_matches else None

    if simple_box is None:
        tab_box = next(
            (b for kw in ("操作模式", "战斗") for b in snap.ocr_boxes if kw in b.text),
            None,
        )
        if tab_box is not None:
            tab_res = session.verified_click(tab_box.center[0], tab_box.center[1], label=tab_box.text)
            steps.append({"action": f"select_tab:{tab_box.text}", **tab_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(session.settle_seconds)
            snap = session.sense(annotate=False)
            simple_matches = [b for b in snap.ocr_boxes if "简化模式" in b.text]
            simple_box = max(simple_matches, key=lambda b: b.center[0]) if simple_matches else None

    if simple_box is None:
        return _takeover(
            "ensure_simplified_combat",
            "could not find '简化模式' option inside SETTINGS",
            session,
            ledger,
            steps=steps,
        )

    # If 简化模式 is already selected on the right dropdown (and 经典模式 is absent), skip clicking it
    has_classic = any(b.text.strip() == "经典模式" and b.norm_center[0] >= 0.65 for b in snap.ocr_boxes)
    if simple_box.norm_center[0] >= 0.65 and not has_classic:
        steps.append({"action": "ensure_simplified_mode", "ok": True, "reason": "already_active_right_dropdown"})
    else:
        # verify_delta=False so an already-active toggle does not report a false failure
        toggle_res = session.verified_click(
            simple_box.center[0],
            simple_box.center[1],
            label="简化模式",
            verify_delta=False,
        )
        steps.append({"action": "ensure_simplified_mode", **toggle_res.to_dict()})

    # Best-effort assist enable if any explicit '关闭' dropdown sits on the combat settings page
    snap_after = session.sense(annotate=False)
    off_box = next((b for b in snap_after.ocr_boxes if b.text.strip() == "关闭"), None)
    if off_box is not None:
        off_res = session.verified_click(off_box.center[0], off_box.center[1], label="展开关闭项")
        steps.append({"action": "expand_disabled_assist", **off_res.to_dict()})
        if off_res.ok:
            if session.settle_seconds > 0:
                time.sleep(session.settle_seconds)
            snap_opt = session.sense(annotate=False)
            on_box = next((b for b in snap_opt.ocr_boxes if b.text.strip() == "开启"), None)
            if on_box is not None:
                on_res = session.verified_click(on_box.center[0], on_box.center[1], label="开启辅助")
                steps.append({"action": "enable_assist", **on_res.to_dict()})

    back = escape_to_world(session, max_steps=4)
    status = "OK" if back.recovered else back.status
    if back.recovered and session.hwnd is not None and not force:
        _VERIFIED_SIMPLIFIED_HWNDS.add(session.hwnd)
    if ledger is not None and back.recovered:
        ledger.record_event("simplified_combat_verified", "verified 简化模式 in SETTINGS")
    if hasattr(session, "_audit"):
        session._audit("task", task="ensure_simplified_combat", status=status)
    return {
        "task": "ensure_simplified_combat",
        "status": status,
        "steps": steps,
        "recovery": back.to_dict(),
    }


def _click_first_label(
    session: SilverPalaceSession,
    labels: tuple[str, ...],
    boxes: list[Any],
    *,
    verify_delta: bool = True,
    min_ny: float = 0.0,
    max_ny: float = 1.0,
    min_nx: float = 0.0,
    max_nx: float = 1.0,
) -> bool:
    for lbl in labels:
        matches = [
            b
            for b in boxes
            if lbl in b.text
            and min_ny <= b.norm_center[1] <= max_ny
            and min_nx <= b.norm_center[0] <= max_nx
        ]
        if matches:
            box = max(matches, key=lambda b: (b.center[1], b.center[0])) if min_ny >= 0.5 else matches[0]
            res = session.verified_click(
                box.center[0],
                box.center[1],
                label=lbl,
                verify_delta=verify_delta,
            )
            return res.ok
    return False


def _claim_option(boxes: Sequence[OcrBox], mult: int, amount: int) -> OcrBox | None:
    """Require a uniquely priced option. Never rely on the previous radio selection."""
    suffix = "获?取2倍奖励" if mult == 2 else "获取(?:1倍)?奖励"
    pattern = re.compile(rf"消耗[:：]?(?:精力)?[xX×]?{amount}(?:点)?{suffix}")
    matches = [b for b in boxes if pattern.fullmatch("".join(b.text.split()))]
    return matches[0] if len(matches) == 1 else None


def reward_marker_step(
    marker: tuple[int, int], width: int, height: int, orb: tuple[int, int] | None = None,
) -> str:
    """An in-view marker is above the orb. Edge arrows can instead point behind us."""
    x, y = marker
    centered = abs(x - width / 2) < width * .16
    aligned = orb is not None and abs(orb[0] - x) < .12 * width and 0 < orb[1] - y < .31 * height
    if centered and (aligned or .26 <= y / height < .48):
        return "W"
    if y >= height * .5 or abs(x - width / 2) < width * .19:
        return "S"
    return "A" if x < width / 2 else "D"


def _has_receipt(texts: str) -> bool:
    if any(k in texts for k in ("领取奖励", "获取奖励", "获取2倍", "补充精力", "购买体力")):
        return False
    return any(k in texts for k in ("历练结算", "再来一次", "继续挑战", "已获得", "获得物品"))


def run_dungeon_combat_and_claim(
    session: SilverPalaceSession,
    ledger: DailyLedger,
    *,
    dungeon: str = "实战锻炼",
    effective_budget: int = 210,
    unit_cost: int = 30,
    prefer_double: bool = True,
    progress_key: str = "",
    expected_tier: int = 0,
    max_rounds: int = 12,
    max_ticks_per_round: int = 320,
    tick_sleep_s: float = 0.25,
) -> dict[str, Any]:
    """Drive simplified dungeon combat, beacon navigation, two-stage claim, and multi-round repeat."""
    remaining = int(effective_budget)
    rounds_claimed = 0
    total_stamina_spent = 0
    steps: list[dict[str, Any]] = []

    try:
        for round_idx in range(1, max_rounds + 1):
            if remaining < unit_cost:
                break

            tier_attempted = False
            locked_in_round = False
            saw_combat_in_round = False
            combat_ticks = 0
            post_combat_peace_ticks = 0
            last_qte_ts = 0.0
            beacon_steps = 0
            camera_scans = 0
            teleport_steps = 0

            for tick in range(max_ticks_per_round):
                session.stop_controller.check()
                snap = session.sense(annotate=False)
                texts = " ".join(b.text for b in snap.ocr_boxes)

                # Safety guard: stop blind navigation when dungeon only unlocked a nearby mind pin
                if "思维图钉" in texts:
                    return _takeover(
                        "dungeon_combat_claim",
                        f"'{dungeon}' 仅解锁附近思维图钉，未解锁副本直达快速移动；已安全停止盲走",
                        session,
                        ledger,
                        dungeon=dungeon,
                        stamina_spent=total_stamina_spent,
                        rounds_claimed=rounds_claimed,
                        remaining_budget=remaining,
                        steps=steps,
                    )

                if snap.page_state.page_id == "DIALOGUE_STORY":
                    return {"task": "dungeon_combat_claim", "status": "NEEDS_MANUAL_STORY",
                            "stamina_spent": total_stamina_spent, "steps": steps}
                # Weekly boss quota check
                quota = re.search(r"本周可收取奖励次数[:：]?([0-3])/3", "".join(texts.split()))
                if unit_cost == 60 and quota:
                    ledger.cap_weekly(int(quota[1]))
                    remaining = min(remaining, int(quota[1]) * unit_cost)
                if unit_cost == 60 and "本周可收取奖励次数" in texts and (
                    remaining < unit_cost or "已满" in texts or "0/3" in "".join(texts.split())
                ):
                    ledger.cap_weekly(0)
                    escape_to_world(session, max_steps=4)
                    return {
                        "task": "dungeon_combat_claim",
                        "status": "SKIPPED_WEEKLY_CAP",
                        "reason": "本周周本奖励次数已满 (0/3)",
                        "dungeon": dungeon,
                        "rounds_claimed": rounds_claimed,
                        "stamina_spent": total_stamina_spent,
                        "remaining_budget": remaining,
                        "steps": steps,
                    }

                # Distinguish world 'F 领取奖励', Stage 1 claim-choice modal, and Stage 2 receipt
                token_set = {b.text.strip().upper() for b in snap.ocr_boxes}
                pre_entry_or_combat = any(
                    x in texts for x in ("快速移动", "进入历练", "开启历练", "思维图钉", "击败所有敌人")
                )
                is_world_claim_prompt = (
                    "领取奖励" in texts
                    and snap.page_state.page_id == "MAIN_WORLD"
                    and ("F" in token_set or len(snap.ocr_boxes) <= 12)
                    and not any(k in texts for k in ("获取2倍奖励", "获取奖励", "取消"))
                )
                has_claim_controls = any(
                    k in texts for k in ("获取2倍奖励", "获取奖励", "双倍领取", "单倍领取", "双倍", "2倍")
                ) or (
                    "领取奖励" in texts
                    and not is_world_claim_prompt
                    and snap.page_state.page_id != "MAIN_WORLD"
                )
                is_settlement_receipt = (not pre_entry_or_combat) and (
                    any(k in texts for k in ("再来一次", "继续挑战"))
                    or ("挑战成功" in texts and not has_claim_controls)
                )
                is_claim_choice_modal = (
                    (not pre_entry_or_combat) and (not is_settlement_receipt) and has_claim_controls
                )

                if is_claim_choice_modal:
                    # Cap remaining budget against live stamina shown on the claim modal
                    st_info = extract_stamina_balance(snap.ocr_boxes)
                    if st_info is not None:
                        remaining = min(remaining, (st_info[0] // unit_cost) * unit_cost)
                    if remaining < unit_cost:
                        if not _click_first_label(session, ("取消",), snap.ocr_boxes, verify_delta=False):
                            session.press_key("ESC", verify_delta=False)
                        back = escape_to_world(session, max_steps=5)
                        status = "OK" if back.recovered else back.status
                        return {
                            "task": "dungeon_combat_claim",
                            "status": status,
                            "reason": "insufficient live stamina on claim modal",
                            "dungeon": dungeon,
                            "rounds_claimed": rounds_claimed,
                            "stamina_spent": total_stamina_spent,
                            "remaining_budget": remaining,
                            "steps": steps,
                            "recovery": back.to_dict(),
                        }

                    def stop_claim(reason: str) -> dict[str, Any]:
                        return {"task": "dungeon_combat_claim", "status": "BLOCKED", "reason": reason,
                                "dungeon": dungeon, "stamina_spent": total_stamina_spent,
                                "rounds_claimed": rounds_claimed, "remaining_budget": remaining, "steps": steps}

                    mult = 2 if prefer_double and unit_cost == 30 and remaining >= 60 else 1
                    spent = mult * unit_cost
                    option = _claim_option(snap.ocr_boxes, mult, spent)
                    if option is None or st_info is None or ledger.summary().get("pending_claim"):
                        return stop_claim("领奖金额、余额或倍率不明确，或已有待核对记录")
                    if unit_cost == 30:
                        label = "获取2倍奖励" if mult == 2 else "获取奖励"
                        # Keep the cursor off the digits and radio during the second OCR pass.
                        target_x = snap.width // 2 + round(76 * snap.height / 720)
                        if not (.3 < option.norm_center[0] < .6 and .33 < option.norm_center[1] < .65):
                            return stop_claim("倍率选项超出已知面板区域")
                        selected = session.verified_click(target_x, option.center[1], label=label,
                                                          verify_delta=False, allow_escalate=False)
                        if not selected.ok:
                            return stop_claim("倍率选择失败，停止领奖")
                        if session.settle_seconds > 0:
                            time.sleep(0.35)
                        snap = session.sense(annotate=False)
                        option = _claim_option(snap.ocr_boxes, mult, spent)
                        rows = [b for b in snap.ocr_boxes if "取" in b.text and "奖励" in b.text]
                        if option is None or checked_reward_row(snap.image, rows) != option:
                            return stop_claim("未确认所选倍率圆点，停止领奖")
                    live = extract_stamina_balance(snap.ocr_boxes)
                    if not live or live[0] < spent or any(
                        k in b.text for b in snap.ocr_boxes for k in ("晶钻", "补充精力", "购买", "恢复精力")
                    ):
                        return stop_claim("确认前余额或消费类型不明，停止领奖")
                    buttons = [b for b in snap.ocr_boxes if b.text.strip() == "领取奖励"
                               and b.norm_center[1] >= 0.52 and b.norm_center[0] >= 0.42]
                    if len(buttons) != 1:
                        return stop_claim("未找到唯一的领奖确认按钮")
                    ledger.begin_claim(spent, dungeon, progress_key)
                    posted = session.verified_click(*buttons[0].center, label="领取奖励",
                                                    verify_delta=False, allow_escalate=False)
                    if not posted.ok:
                        if posted.blocked:
                            ledger.resolve_claim(False)
                        return stop_claim("领奖点击被拦截或未确认送达，请核对账单")
                    for _ in range(8):
                        if session.settle_seconds > 0:
                            time.sleep(0.5)
                        snap = session.sense(annotate=False)
                        texts = " ".join(b.text for b in snap.ocr_boxes)
                        if _has_receipt(texts):
                            break
                    else:
                        return stop_claim("未见明确结算回执，已停止重复点击。请核对待定领奖")

                    ledger.resolve_claim(True)
                    remaining -= spent
                    total_stamina_spent += spent
                    rounds_claimed += 1
                    steps.append(
                        {
                            "round": round_idx,
                            "claimed_multiplier": mult,
                            "spent": spent,
                            "remaining_budget": remaining,
                        }
                    )

                    if remaining >= unit_cost:
                        if _click_first_label(
                            session,
                            ("再来一次", "继续挑战"),
                            snap.ocr_boxes,
                            verify_delta=True,
                            min_ny=0.72,
                        ) or _click_first_label(
                            session,
                            ("再来一次", "继续挑战"),
                            snap.ocr_boxes,
                            verify_delta=True,
                        ):
                            if session.settle_seconds > 0:
                                time.sleep(1.2)
                            break
                        if unit_cost == 60 and _click_first_label(
                            session,
                            ("确认", "继续", "点击空白"),
                            snap.ocr_boxes,
                            verify_delta=False,
                        ):
                            if session.settle_seconds > 0:
                                time.sleep(1.0)
                            break

                    if not _click_first_label(
                        session, ("退出",), snap.ocr_boxes, verify_delta=False, min_ny=0.72
                    ):
                        _click_first_label(session, ("退出", "点击空白", "确认"), snap.ocr_boxes, verify_delta=False)
                    back = escape_to_world(session, max_steps=5)
                    status = "OK" if back.recovered else back.status
                    ledger.mark_task_completed(
                        "clear_stamina",
                        f"{dungeon}: {rounds_claimed} claims, {total_stamina_spent} stamina",
                    )
                    if hasattr(session, "_audit"):
                        session._audit(
                            "task",
                            task="dungeon_combat_claim",
                            status=status,
                            dungeon=dungeon,
                            rounds_claimed=rounds_claimed,
                            stamina_spent=total_stamina_spent,
                        )
                    return {
                        "task": "dungeon_combat_claim",
                        "status": status,
                        "dungeon": dungeon,
                        "rounds_claimed": rounds_claimed,
                        "stamina_spent": total_stamina_spent,
                        "remaining_budget": remaining,
                        "steps": steps,
                        "recovery": back.to_dict(),
                    }

                if is_settlement_receipt:
                    # Resumed directly on Stage 2 receipt — do NOT double-bill stamina
                    if remaining >= unit_cost and (
                        _click_first_label(
                            session,
                            ("再来一次", "继续挑战"),
                            snap.ocr_boxes,
                            verify_delta=True,
                            min_ny=0.72,
                        )
                        or _click_first_label(
                            session,
                            ("再来一次", "继续挑战"),
                            snap.ocr_boxes,
                            verify_delta=True,
                        )
                    ):
                        if session.settle_seconds > 0:
                            time.sleep(1.2)
                        break
                    _click_first_label(session, ("退出", "点击空白", "确认"), snap.ocr_boxes, verify_delta=False)
                    back = escape_to_world(session, max_steps=5)
                    status = "OK" if back.recovered else back.status
                    ledger.mark_task_completed(
                        "clear_stamina",
                        f"{dungeon}: {rounds_claimed} claims, {total_stamina_spent} stamina",
                    )
                    return {
                        "task": "dungeon_combat_claim",
                        "status": status,
                        "dungeon": dungeon,
                        "rounds_claimed": rounds_claimed,
                        "stamina_spent": total_stamina_spent,
                        "remaining_budget": remaining,
                        "steps": steps,
                        "recovery": back.to_dict(),
                    }

                # Arena / gate / detail entry prompts
                in_combat_tick = False
                if any(k in texts for k in ("进入历练", "开始战斗", "挑战")):
                    if expected_tier:
                        rank = TIER_LABELS[expected_tier]
                        if not any(dungeon in b.text and rank in b.text for b in snap.ocr_boxes):
                            if not tier_attempted and dungeon in texts and _click_first_label(
                                session, (rank,), snap.ocr_boxes, verify_delta=False
                            ):
                                tier_attempted = True
                                if session.settle_seconds:
                                    time.sleep(0.6)
                                continue
                            return {"task": "dungeon_combat_claim", "status": "BLOCKED",
                                    "reason": f"未确认「{dungeon}」{rank}，已停止进本",
                                    "stamina_spent": total_stamina_spent, "steps": steps}
                    _click_first_label(
                        session,
                        ("进入历练", "开始战斗", "挑战"),
                        snap.ocr_boxes,
                        verify_delta=True,
                    )
                    if tick_sleep_s > 0 and session.settle_seconds > 0:
                        time.sleep(1.2)
                elif "开启历练" in texts:
                    session.press_key("F", verify_delta=True)
                elif any(k in texts for k in ("收取奖励", "开启奖励")) or is_world_claim_prompt:
                    session.press_key("F", verify_delta=False, allow_escalate=False)
                    if session.settle_seconds:
                        time.sleep(.8)
                elif snap.page_state.page_id == "IN_COMBAT" or any(
                    k in texts for k in ("击败所有敌人", "化解", "闪避", "锁定", "处决")
                ):
                    in_combat_tick = True
                    combat_ticks += 1
                    beacon_steps = camera_scans = 0
                    post_combat_peace_ticks = 0
                    if not saw_combat_in_round and hasattr(session, "ensure_seize_for_combat"):
                        session.ensure_seize_for_combat()
                    saw_combat_in_round = True
                    if not locked_in_round:
                        session.lock_target()
                        locked_in_round = True
                    now = time.monotonic()
                    qte = detect_central_combat_qte(snap.ocr_boxes)
                    if qte == "dodge" and now - last_qte_ts >= 0.45:
                        session.press_key("SHIFT", verify_delta=False)
                        last_qte_ts = now
                    elif qte == "parry" and now - last_qte_ts >= 0.45:
                        session.verified_click(
                            snap.width // 2,
                            snap.height // 2,
                            button=1,
                            verify_delta=False,
                            label="parry_rmb",
                        )
                        last_qte_ts = now
                    attack_hold_s = 1.0 if (tick_sleep_s > 0 and session.settle_seconds > 0) else 0.05
                    session.hold_mouse_left(duration_s=attack_hold_s)
                    if combat_ticks > 1 and combat_ticks % 3 == 0:
                        session.press_key("E", verify_delta=False)
                        session.press_key("Q", verify_delta=False)
                elif saw_combat_in_round:
                    # Skill cinematics also hide the combat HUD. Only navigate with world controls.
                    post_combat_peace_ticks += 1
                    if snap.page_state.page_id == "MAIN_WORLD" and post_combat_peace_ticks >= 3:
                        if beacon_steps + camera_scans >= 26 or post_combat_peace_ticks >= 39:
                            return _takeover(
                                "dungeon_combat_claim", "战后未找到可交互的奖励，已停止移动",
                                session, ledger, dungeon=dungeon, stamina_spent=total_stamina_spent,
                                rounds_claimed=rounds_claimed, remaining_budget=remaining, steps=steps,
                            )
                        marker = locate_reward_marker(snap.image)
                        if marker is not None:
                            # An off-screen marker can be behind the player. Back up to reveal
                            # the orb when the marker reaches the top of the frame.
                            key = reward_marker_step(marker, snap.width, snap.height,
                                                     locate_reward_beacon(snap.image))
                            duration = .6 if key == "W" and marker[1] > .26 * snap.height else .27
                            session.hold_key(key, duration_s=duration)
                            beacon_steps += 1
                        elif (orb := locate_reward_beacon(snap.image)) is not None:
                            offset_x = orb[0] - (snap.width // 2)
                            if abs(offset_x) > snap.width * .09 and hasattr(session, "turn_camera"):
                                session.turn_camera(int(max(-220, min(220, round(offset_x * .5)))))
                                camera_scans += 1
                            else:
                                session.hold_key("W", duration_s=.21)
                                beacon_steps += 1
                        elif camera_scans < 8 and hasattr(session, "turn_camera") and snap.image.max():
                            session.turn_camera(180)
                            camera_scans += 1
                elif not saw_combat_in_round and snap.page_state.page_id == "MAIN_WORLD" and teleport_steps < 8:
                    # Walk briefly toward the dungeon clock/hourglass gate right after teleport
                    if hasattr(session, "ensure_seize_for_combat"):
                        session.ensure_seize_for_combat()
                    session.hold_key("W", duration_s=0.30)
                    teleport_steps += 1

                if tick_sleep_s > 0:
                    time.sleep(min(0.08, tick_sleep_s) if in_combat_tick else tick_sleep_s)
            else:
                return _takeover(
                    "dungeon_combat_claim",
                    f"combat/settlement timeout in '{dungeon}' at round {round_idx}",
                    session,
                    ledger,
                    dungeon=dungeon,
                    stamina_spent=total_stamina_spent,
                    rounds_claimed=rounds_claimed,
                    remaining_budget=remaining,
                    steps=steps,
                )

        back = escape_to_world(session, max_steps=5)
        status = "OK" if back.recovered else back.status
        ledger.mark_task_completed(
            "clear_stamina",
            f"{dungeon}: {rounds_claimed} claims, {total_stamina_spent} stamina",
        )
        if hasattr(session, "_audit"):
            session._audit(
                "task",
                task="dungeon_combat_claim",
                status=status,
                dungeon=dungeon,
                rounds_claimed=rounds_claimed,
                stamina_spent=total_stamina_spent,
            )
        return {
            "task": "dungeon_combat_claim",
            "status": status,
            "dungeon": dungeon,
            "rounds_claimed": rounds_claimed,
            "stamina_spent": total_stamina_spent,
            "remaining_budget": remaining,
            "steps": steps,
            "recovery": back.to_dict(),
        }
    finally:
        session.release_all_inputs()
