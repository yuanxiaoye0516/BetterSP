"""Fast-Brain daily task orchestration for Silver Palace with self-healing escalation."""

from __future__ import annotations

import re
import time
from typing import Any

from bettersp.play_lock import exclusive_play
from bettersp.actuator import SilverPalaceSession
from bettersp.combat import ensure_simplified_combat, run_dungeon_combat_and_claim
from bettersp.launcher import ensure_game_entered
from bettersp.perception import (
    extract_stamina_balance,
    find_dungeon_card_go_button,
    find_roam_milestone_red_dots,
    has_red_dot,
    locate_menu_icon,
    mail_claim_disabled,
    read_roam_progress,
)
from bettersp.planner import (
    TIER_LABELS,
    WEEKLY_GROUP,
    WEEKLY_SHARED_CAP,
    remaining_goals,
    UserConfig,
    plan_stamina_runs,
    resolve_dungeon_group,
)
from bettersp.report import write_morning_report
from bettersp.safety import DailyLedger
from bettersp.slow_brain import SlowBrainAgent, load_slow_brain_config
from bettersp.stop_signal import EmergencyStopError
from bettersp.unstuck import escape_to_world

ESTATE_COST_RE = re.compile(r"购买|支付|花费|加速|扣除|补充|付费|提前结束|刷新")
_ESTATE_COLLECT_LABELS: tuple[str, ...] = (
    "一键收取", "全部领取", "一键领取", "领取协助奖励", "完成协助",
    "收取奖励", "领取奖励", "收取", "领取",
)
_ESTATE_REPEAT_LABELS: tuple[str, ...] = (
    "一键派遣", "再次派遣", "重新派遣", "一键再次派遣", "一键重新派遣",
    "一键协助", "再次协助", "重新协助", "一键再次协助", "一键派出",
    "再次派出", "继续协助",
)


def _dismiss_obtained_popup(session: SilverPalaceSession) -> None:
    """Close transient 已获得 / level-up reward overlays safely."""
    s = session.sense(annotate=False)
    txt = " ".join(b.text for b in s.ocr_boxes)
    if "点击空白" in txt or any(b.text.strip() in ("已获得", "获得奖励", "等级提升") for b in s.ocr_boxes):
        blank = next((b for b in s.ocr_boxes if "点击空白" in b.text), None)
        if blank is not None:
            session.verified_click(blank.center[0], blank.center[1], label="点击空白", verify_delta=False)
        else:
            session.verified_click(
                int(round(s.width * 0.50)),
                int(round(s.height * 0.918)),
                label="关闭获得弹窗",
                verify_delta=False,
            )
        if session.settle_seconds > 0:
            time.sleep(0.4)


def _takeover_result(task: str, reason: str, session: SilverPalaceSession, ledger: DailyLedger) -> dict[str, Any]:
    snap = session.sense(annotate=True)
    payload = snap.to_payload()
    ledger.record_event("needs_slow_brain", f"{task}: {reason}", snapshot_path=str(snap.som_path or ""))
    return {
        "task": task,
        "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
        "reason": reason,
        "takeover_payload": payload,
        "ledger": ledger.summary(),
    }


def claim_monthly_and_mail(session: SilverPalaceSession, ledger: DailyLedger) -> dict[str, Any]:
    """Handle monthly card popup and claim all in-game mail safely."""
    steps: list[dict[str, Any]] = []
    snap = session.sense(annotate=False)

    if snap.page_state.page_id == "MONTHLY_CARD_POPUP":
        for word in ("点击领取", "点击空白"):
            res = session.click_text(word)
            steps.append({"action": f"monthly:{word}", **res.to_dict()})
            if res.ok:
                time.sleep(0.8)
                if word == "点击领取" and any("月卡" in b.text or "剩余天数" in b.text
                                            for b in snap.ocr_boxes):
                    ledger.mark_task_completed("monthly_card", "claimed popup")

    rec = escape_to_world(session, max_steps=4)
    if not rec.recovered:
        return {"task": "claim_monthly_and_mail", **rec.to_dict(), "steps": steps}

    key_res = session.press_key("ESC")
    steps.append({"action": "open_menu", **key_res.to_dict()})
    if session.settle_seconds > 0:
        time.sleep(max(0.8, session.settle_seconds))
    menu_snap = session.sense(annotate=False)
    mail_pt = locate_menu_icon(
        menu_snap.ocr_boxes,
        menu_snap.width,
        menu_snap.height,
        menu_snap.page_state.page_id,
        "mail",
    )
    if mail_pt is not None:
        mail_res = session.verified_click(mail_pt[0], mail_pt[1], label="邮件")
    else:
        mail_res = session.click_text("邮件")
    steps.append({"action": "open_mail", **mail_res.to_dict()})
    verified = False
    if mail_res.ok:
        if session.settle_seconds:
            time.sleep(.8)
        mailbox = session.sense(annotate=False)
        if mail_claim_disabled(mailbox.image, mailbox.ocr_boxes):
            steps.append({"action": "no_claimable_mail"})
            verified = True
        else:
            claim = next((b for b in mailbox.ocr_boxes if b.text.strip() == "领取全部"
                          and b.norm_center[0] < .35 and b.norm_center[1] > .86), None)
            if claim and any("邮件" in b.text or "删除已读" in b.text for b in mailbox.ocr_boxes):
                res = session.verified_click(*claim.center, label="领取全部", allow_escalate=False)
                steps.append({"stage": "claim_all_mail", **res.to_dict()})
                if session.settle_seconds:
                    time.sleep(.7)
                _dismiss_obtained_popup(session)
                after = session.sense(annotate=False)
                verified = mail_claim_disabled(after.image, after.ocr_boxes)
                if verified:
                    ledger.mark_task_completed("mail", "claimed all")
    if not verified:
        return _takeover_result("claim_monthly_and_mail", "未确认邮件全部领取按钮已置灰", session, ledger)

    back = escape_to_world(session, max_steps=4)
    return {
        "task": "claim_monthly_and_mail",
        "status": "OK" if back.recovered else back.status,
        "steps": steps,
        "recovery": back.to_dict(),
    }


def claim_estate_and_dispatch(session: SilverPalaceSession, ledger: DailyLedger) -> dict[str, Any]:
    """Claim city estate passive income and open Assist Overview for collect/one-click dispatch."""
    steps: list[dict[str, Any]] = []
    snap = session.sense(annotate=False)

    task = "claim_estate_and_dispatch"
    if snap.page_state.page_id not in ("ESTATE", "GAME_MENU"):
        if snap.page_state.page_id != "MAIN_WORLD":
            back = escape_to_world(session, max_steps=4)
            if not back.recovered:
                return {"task": task, **back.to_dict()}
        session.press_key("ESC")
        if session.settle_seconds > 0:
            time.sleep(max(0.8, session.settle_seconds))
        snap = session.sense(annotate=False)

    for attempt in range(2):
        if snap.page_state.page_id != "GAME_MENU":
            break
        tiles = [b for b in snap.ocr_boxes if b.text.strip() in ("城市地产", "地产")]
        if len(tiles) != 1:
            break
        x, y = tiles[0].center
        # On the second attempt target the icon above the caption. Stay inside
        # this tile, well below the preceding row (破幕).
        if attempt:
            y -= round(snap.height * 0.033)
            if hasattr(session, "promote_menu_input"):
                session.promote_menu_input()
        opened = session.verified_click(x, y, label="地产", verify_delta=False, allow_escalate=False)
        steps.append({"stage": "open_estate", **opened.to_dict()})
        if opened.blocked:
            return {"task": task, "status": "BLOCKED", "reason": opened.reason, "steps": steps}
        # Full screen estate intro may last >5 seconds. A fade is not a failed click.
        for check in range(15):
            if session.settle_seconds > 0:
                time.sleep(0.45)
            snap = session.sense(annotate=False)
            if snap.page_state.page_id == "GAME_MENU" and check >= 4:
                break
            if snap.page_state.page_id not in ("GAME_MENU", "UNKNOWN_MODAL"):
                break
    if snap.page_state.page_id != "ESTATE":
        return _takeover_result(task, "未确认城市地产页面，已停止点击", session, ledger)

    # Resuming an assist screen must never click the income widget.
    in_assist = any(k in b.text for b in snap.ocr_boxes
                    for k in ("协助总览", "协助报告", "一键派遣", "再次派遣", "召回"))
    if any(k in b.text for b in snap.ocr_boxes for k in ("建筑详情", "管家服务", "区域切换")):
        return _takeover_result(task, "请返回城市地产地图", session, ledger)
    if not in_assist:
        if not any(k in b.text for b in snap.ocr_boxes for k in ("城市地产", "房产证券", "当前可领取")):
            return _takeover_result(task, "缺少地产收益页面标识", session, ledger)
        # Step 1: Passive Estate Income (top-left graphical widget on 城市地产)
        income_box = next(
            (
                b
                for kw in ("当前可领取", "房产证券")
                for b in snap.ocr_boxes
                if kw in b.text and b.norm_center[1] < 0.21 and not ESTATE_COST_RE.search(b.text)
            ),
            None,
        )
        if any("后可领" in b.text for b in snap.ocr_boxes):
            steps.append({"action": "income_cooldown"})
            snap_after_income = snap
        else:
            if income_box and "当前可领取" in income_box.text:
                # The clickable balance is below the floating caption.
                point = (round(snap.width * .103), income_box.center[1] + round(snap.height * .035))
            else:
                point = income_box.center if income_box else (round(snap.width * .103), round(snap.height * .13))
            res = session.verified_click(*point, label="左上角地产收益", verify_delta=False)
            steps.append({"stage": "claim_income", **res.to_dict()})
            if not res.ok:
                return _takeover_result(task, "地产收益点击未送达", session, ledger)
            if session.settle_seconds:
                time.sleep(0.85)
            _dismiss_obtained_popup(session)
            snap_after_income = session.sense(annotate=False)
            if any("后可领" in b.text for b in snap_after_income.ocr_boxes):
                ledger.mark_task_completed("estate_income", "已出现收益倒计时")
            elif any("当前可领取" in b.text for b in snap_after_income.ocr_boxes):
                return _takeover_result(task, "收益仍显示可领", session, ledger)
        if snap_after_income.page_state.page_id != "ESTATE":
            return _takeover_result(task, "收取收益后未返回地产页", session, ledger)
        joined_city = " ".join(b.text for b in snap_after_income.ocr_boxes)
        if not any(k in joined_city for k in ("协助总览", "协助报告", "一键协助", "一键派遣", "再次派遣", "召回")):
            assist_res = session.click_text("协助", refresh=False)
            if not assist_res.ok:
                assist_res = session.verified_click(
                    int(round(snap_after_income.width * 0.957)),
                    int(round(snap_after_income.height * 0.153)),
                    label="右侧协助总览",
                    verify_delta=False,
                )
            steps.append({"action": "open_assist", **assist_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.9)

    # Step 3: Collect completed assist rewards & trigger one-click / repeat dispatch
    snap_assist = snap if in_assist else session.sense(annotate=False)
    joined = " ".join(b.text for b in snap_assist.ocr_boxes)
    if not any(word in joined for word in ("协助总览", "协助报告", "一键派遣", "再次派遣", "召回")):
        return _takeover_result(task, "协助总览未打开", session, ledger)
    if ESTATE_COST_RE.search(joined):
        return _takeover_result(
            "claim_estate_and_dispatch",
            "detected paid/acceleration keyword on estate assist page; refused blind dispatch",
            session,
            ledger,
        )

    collect_box = next(
        (
            b
            for lbl in _ESTATE_COLLECT_LABELS
            for b in snap_assist.ocr_boxes
            if lbl in b.text
            and (lbl not in ("收取", "领取") or b.norm_center[1] >= 0.65 or b.norm_center[0] >= 0.75)
        ),
        None,
    )
    if collect_box is not None:
        c_res = session.verified_click(collect_box.center[0], collect_box.center[1], label=collect_box.text)
        steps.append({"action": f"estate:{collect_box.text}", **c_res.to_dict()})
        if session.settle_seconds > 0:
            time.sleep(0.7)
        _dismiss_obtained_popup(session)
        snap_assist = session.sense(annotate=False)
        joined = " ".join(b.text for b in snap_assist.ocr_boxes)
        if ESTATE_COST_RE.search(joined):
            return _takeover_result(
                "claim_estate_and_dispatch",
                "detected paid/acceleration keyword after collecting assist reward",
                session,
                ledger,
            )

    dispatch_ok = False
    repeat_box = next(
        (b for lbl in _ESTATE_REPEAT_LABELS for b in snap_assist.ocr_boxes if lbl in b.text),
        None,
    )
    if repeat_box is not None:
        d_res = session.verified_click(repeat_box.center[0], repeat_box.center[1], label=repeat_box.text)
        steps.append({"action": f"dispatch:{repeat_box.text}", **d_res.to_dict()})
        dispatch_ok = d_res.ok
    elif "协助报告" in joined:
        d_res = session.verified_click(
            int(round(snap_assist.width * 0.633)),
            int(round(snap_assist.height * 0.915)),
            label="协助报告再次派遣",
        )
        steps.append({"action": "dispatch:report_repeat", **d_res.to_dict()})
        dispatch_ok = d_res.ok
    elif "召回" in joined:
        steps.append({"action": "assist_already_busy"})
        ledger.mark_task_completed("estate_dispatch", "income checked + team already assisting")
    else:
        idle_box = next((b for b in snap_assist.ocr_boxes
                         if b.norm_center[0] >= .72 and .18 < b.norm_center[1] < .94
                         and b.text.strip() in ("协助", "空闲", "可派遣")), None)
        if idle_box and "已达到协助上限" not in joined:
            res = session.verified_click(*idle_box.center, label="协助", verify_delta=False)
            if not res.ok:
                return _takeover_result(task, "无法打开协助编队", session, ledger)
            if session.settle_seconds:
                time.sleep(.9)
            team = session.sense(annotate=False)
            choices = []
            for slot in (1, 2):
                words = " ".join(b.text for b in team.ocr_boxes)
                if ESTATE_COST_RE.search(words) or not all(
                    k in words for k in ("请选择参与角色", "协助小队", "开始协助", "12小时")
                ):
                    return _takeover_result(task, "未确认免费 12 小时协助编队", session, ledger)
                # Prefer idle, low-level cards. Do not click arbitrary portrait coordinates.
                candidates = [(int(match[1]), b) for b in team.ocr_boxes
                              if b.norm_center[0] < .69 and .16 < b.norm_center[1] < .93
                              and (match := re.fullmatch(r"LV[.]?(\d{1,2})", b.text.upper()))]
                if slot == 1:
                    choices = [b for _, b in sorted(candidates, key=lambda pair: pair[0])]
                if len(choices) < 2:
                    return _takeover_result(task, "未识别两张可选角色卡", session, ledger)
                card = choices[slot-1]
                if not any(abs(b.center[0] - card.center[0]) < 6 and abs(b.center[1] - card.center[1]) < 6
                           for _, b in candidates):
                    return _takeover_result(task, "编队卡片位置已变，停止选人", session, ledger)
                res = session.verified_click(card.center[0], card.center[1] - round(team.height*.055),
                                             label=f"协助角色{slot}", verify_delta=False)
                if not res.ok:
                    return _takeover_result(task, "选择协助队员失败", session, ledger)
                if session.settle_seconds:
                    time.sleep(.55)
                team = session.sense(annotate=False)
            begin = next((b for b in team.ocr_boxes if b.text.strip() == "开始协助"
                          and b.norm_center[0] > .72 and b.norm_center[1] > .8), None)
            badges = {b.text.strip() for b in team.ocr_boxes if b.norm_center[0] < .71}
            if not begin or not {"1", "2"} <= badges or any(ESTATE_COST_RE.search(b.text) for b in team.ocr_boxes):
                return _takeover_result(task, "未核实编队序号或协助按钮", session, ledger)
            res = session.verified_click(*begin.center, label="开始协助", verify_delta=False)
            steps.append({"stage": "dispatch:begin_assist", **res.to_dict()})
            dispatch_ok = res.ok

    if not dispatch_ok and "召回" not in joined:
        return _takeover_result(task, "未确认协助派遣或在岗状态", session, ledger)
    if dispatch_ok:
        for _ in range(5):
            if session.settle_seconds:
                time.sleep(.55)
            receipt = session.sense(annotate=False)
            if any("召回" in b.text or "协助开始" in b.text for b in receipt.ocr_boxes):
                ledger.mark_task_completed("estate_dispatch", "已确认协助开始或召回按钮")
                break
        else:
            return _takeover_result(task, "未见派遣回执，不重复派遣", session, ledger)

    back = escape_to_world(session, max_steps=5)
    return {
        "task": "claim_estate_and_dispatch",
        "status": "OK" if back.recovered else back.status,
        "steps": steps,
        "recovery": back.to_dict(),
    }


def clear_stamina(
    session: SilverPalaceSession,
    ledger: DailyLedger,
    *,
    dungeon: str = "实战锻炼",
    budget: int = 210,
    tier: int = 0,
    prefer_double: bool = True,
    auto_combat: bool = True,
    progress_key: str = "",
    planned: bool = False,
) -> dict[str, Any]:
    """Enter F2 -> Training, select category & dungeon & tier, and run combat/claim loop."""
    group_name, unit_cost = resolve_dungeon_group(dungeon)
    if not 0 <= tier <= 6:
        raise ValueError("tier must be 0..6")
    if not planned:
        ledger.load()
        ledger.set_budget(min(240, budget))
    summary = ledger.summary()
    if summary.get("pending_claim"):
        return {"task": "clear_stamina", "status": "BLOCKED", "reason": "请先核对上次领奖"}
    budget = min(budget, summary["budget_limit"] - summary["stamina_spent"])
    if group_name == WEEKLY_GROUP:
        budget = min(budget, (WEEKLY_SHARED_CAP - summary["weekly_claims"]) * unit_cost)
    steps: list[dict[str, Any]] = []
    if budget < unit_cost:
        return {
            "task": "clear_stamina",
            "status": "SKIPPED",
            "reason": f"budget {budget} < {unit_cost} for '{dungeon}'",
        }

    snap = session.sense(annotate=False)
    if snap.page_state.page_id in ("IN_COMBAT", "REWARD_SETTLEMENT") and auto_combat:
        if planned and (not any(dungeon in b.text for b in snap.ocr_boxes) or tier):
            return {"task": "clear_stamina", "status": "BLOCKED", "reason": "无法核对当前副本归属，请回到大世界"}
        effective_budget = (budget // unit_cost) * unit_cost
        combat_res = run_dungeon_combat_and_claim(
            session,
            ledger,
            dungeon=dungeon,
            effective_budget=effective_budget,
            unit_cost=unit_cost,
            prefer_double=prefer_double,
            progress_key=progress_key, expected_tier=tier,
        )
        return {
            **combat_res,
            "task": "clear_stamina",
            "entry_steps": [{"action": f"resume_from_{snap.page_state.page_id}"}],
        }
    if snap.page_state.page_id not in ("F2_ROAM_TODO", "F2_TRAINING_LIST", "DUNGEON_DETAIL_MAP"):
        if snap.page_state.page_id != "MAIN_WORLD":
            back = escape_to_world(session, max_steps=4)
            if not back.recovered:
                return {"task": "clear_stamina", **back.to_dict()}
        f2_res = session.press_key("F2")
        steps.append({"action": "open_f2", **f2_res.to_dict()})
        time.sleep(1.0)
        snap = session.sense(annotate=False)

    if snap.page_state.page_id == "F2_ROAM_TODO":
        tab_box = next(
            (b for b in snap.ocr_boxes if "历练" in b.text and 0.12 <= b.norm_center[1] <= 0.36),
            None,
        )
        if tab_box is not None:
            tab_res = session.verified_click(tab_box.center[0], tab_box.center[1], label="历练")
        else:
            tab_res = session.click_text("历练", region_norm=(0.10, 0.10, 0.85, 0.30))
        steps.append({"action": "switch_training_tab", **tab_res.to_dict()})
        if not tab_res.ok:
            return _takeover_result("clear_stamina", "could not switch to 历练 tab", session, ledger)
        if session.settle_seconds > 0:
            time.sleep(0.9)
        snap = session.sense(annotate=False)

    stamina_info = extract_stamina_balance(snap.ocr_boxes)
    if stamina_info is not None:
        current_stamina, cap = stamina_info
        steps.append({"action": "read_stamina", "current": current_stamina, "cap": cap})
        if current_stamina < unit_cost:
            ledger.mark_task_completed("clear_stamina", f"skipped low stamina {current_stamina}/{cap}")
            escape_to_world(session, max_steps=4)
            return {
                "task": "clear_stamina",
                "status": "OK",
                "reason": f"stamina {current_stamina}/{cap} < {unit_cost}, safely skipped",
                "steps": steps,
            }
        effective_budget = min(budget, (current_stamina // unit_cost) * unit_cost)
    else:
        effective_budget = (budget // unit_cost) * unit_cost

    if snap.page_state.page_id == "F2_TRAINING_LIST":
        # Select category tab on left side if visible
        grp_box = next(
            (b for b in snap.ocr_boxes if group_name in b.text and b.norm_center[0] <= 0.30),
            None,
        )
        if grp_box is not None:
            grp_res = session.verified_click(
                grp_box.center[0],
                grp_box.center[1],
                label=group_name,
                verify_delta=False,
            )
            steps.append({"action": f"select_group:{group_name}", **grp_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.6)
            snap = session.sense(annotate=False)

        picked = False
        for attempt in range(5):
            # Guard: never scroll once we have already transitioned to Map or Detail screen
            if snap.page_state.page_id != "F2_TRAINING_LIST":
                picked = True
                break
            target_box = find_dungeon_card_go_button(snap.ocr_boxes, dungeon, snap.width, snap.height)
            if target_box is not None:
                pick_res = session.verified_click(
                    target_box.center[0],
                    target_box.center[1],
                    label=f"{dungeon}:{target_box.text}",
                )
                steps.append({"action": f"select_dungeon:{dungeon}", **pick_res.to_dict()})
                if session.settle_seconds > 0:
                    time.sleep(1.0)
                snap = session.sense(annotate=False)
                if pick_res.ok or snap.page_state.page_id != "F2_TRAINING_LIST":
                    picked = True
                    break
            else:
                scroll_res = session.verified_scroll(
                    -360,
                    x=int(snap.width * 0.72),
                    y=int(snap.height * 0.55),
                )
                steps.append({"action": f"scroll_training_list_{attempt + 1}", **scroll_res.to_dict()})
                if session.settle_seconds > 0:
                    time.sleep(0.4)
                snap = session.sense(annotate=False)

        if not picked:
            return _takeover_result(
                "clear_stamina",
                f"dungeon '{dungeon}' not found on training list",
                session,
                ledger,
            )

    # Guard against un-unlocked dungeon fast travel prompt
    if "思维图钉" in " ".join(b.text for b in snap.ocr_boxes):
        return _takeover_result(
            "clear_stamina",
            f"'{dungeon}' 仅解锁附近思维图钉，请先手动跑到入口解锁快速移动",
            session,
            ledger,
        )

    if planned and (
        snap.page_state.page_id != "DUNGEON_DETAIL_MAP"
        or not any(dungeon in b.text for b in snap.ocr_boxes)
    ):
        return _takeover_result("clear_stamina", f"无法确认已选副本「{dungeon}」", session, ledger)

    # Optional tier selection (1..6 -> 一阶..六阶)
    tier_label = TIER_LABELS[tier]
    travel = any("快速移动" in b.text for b in snap.ocr_boxes)
    if tier and not travel and not any(dungeon in b.text and tier_label in b.text for b in snap.ocr_boxes):
        tier_res = session.click_text(tier_label, verify_delta=False)
        steps.append({"action": f"select_tier:{tier_label}", **tier_res.to_dict()})
        if not tier_res.ok:
            return _takeover_result("clear_stamina", f"未找到指定难度「{tier_label}」", session, ledger)
        if session.settle_seconds > 0:
            time.sleep(0.5)

    # Confirm dungeon detail / travel button (prefer direct 快速移动 before 进入历练/前往)
    go_res = None
    used_travel_word = ""
    if planned and tier and not travel:
        detail = session.sense(annotate=False)
        if not any(dungeon in b.text and tier_label in b.text for b in detail.ocr_boxes):
            return _takeover_result("clear_stamina", f"未确认「{dungeon}」{tier_label}", session, ledger)
    for candidate_word in ("快速移动", "进入历练", "前往", "开启历练", "挑战", "开始战斗"):
        res = session.click_text(candidate_word)
        if res.ok:
            go_res = res
            used_travel_word = candidate_word
            break
        go_res = res
    assert go_res is not None
    steps.append({"action": "enter_dungeon", **go_res.to_dict()})
    if not go_res.ok:
        check_snap = session.sense(annotate=False)
        if check_snap.page_state.page_id == "IN_COMBAT" and auto_combat:
            combat_res = run_dungeon_combat_and_claim(
                session,
                ledger,
                dungeon=dungeon,
                effective_budget=effective_budget,
                unit_cost=unit_cost,
                prefer_double=prefer_double,
                progress_key=progress_key, expected_tier=tier,
            )
            return {
                **combat_res,
                "task": "clear_stamina",
                "entry_steps": steps,
            }
        # Preserve the actual stuck-screen SoM snapshot BEFORE escaping to MAIN_WORLD
        stuck_payload = session.sense(annotate=True).to_payload()
        recovery = escape_to_world(session, max_steps=4)
        if not recovery.recovered:
            return {
                "task": "clear_stamina",
                "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                "reason": f"failed to confirm entry for '{dungeon}' and failed to recover",
                "steps": steps,
                "recovery": recovery.to_dict(),
                "takeover_payload": stuck_payload,
                "ledger": ledger.summary(),
            }
        return {
            "task": "clear_stamina",
            "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
            "reason": f"entered '{dungeon}' detail view but could not locate travel/entry button; escaped to world",
            "steps": steps,
            "recovery": recovery.to_dict(),
            "takeover_payload": stuck_payload,
        }

    # Check if clicking 前往 popped the un-unlocked 思维图钉 confirmation
    post_snap = session.sense(annotate=False)
    if "思维图钉" in " ".join(b.text for b in post_snap.ocr_boxes):
        return _takeover_result(
            "clear_stamina",
            f"'{dungeon}' 仅解锁附近思维图钉，请先手动跑到入口解锁快速移动",
            session,
            ledger,
        )

    if used_travel_word == "快速移动" and session.settle_seconds > 0:
        time.sleep(2.0)

    ledger.record_event(
        "training_entered",
        f"group={group_name}, dungeon={dungeon}, tier={tier}, effective_budget={effective_budget}, prefer_double={prefer_double}",
    )
    if auto_combat:
        combat_res = run_dungeon_combat_and_claim(
            session,
            ledger,
            dungeon=dungeon,
            effective_budget=effective_budget,
            unit_cost=unit_cost,
            prefer_double=prefer_double,
            progress_key=progress_key, expected_tier=tier,
        )
        return {
            **combat_res,
            "task": "clear_stamina",
            "entry_steps": steps,
        }
    return {
        "task": "clear_stamina",
        "status": "IN_PROGRESS_ENTERED",
        "dungeon": dungeon,
        "group": group_name,
        "effective_budget": effective_budget,
        "prefer_double": prefer_double,
        "steps": steps,
        "current_state": session.sense(annotate=True).to_payload(),
    }


def run_planned_stamina(
    session: SilverPalaceSession,
    ledger: DailyLedger,
    cfg: UserConfig,
    *,
    auto_combat: bool = True,
) -> dict[str, Any]:
    """Execute an ordered multi-goal stamina plan derived from UserConfig."""
    ledger.load()
    ledger.set_budget(cfg.budget)
    summary = ledger.summary()
    if summary.get("pending_claim"):
        return {"task": "planned_stamina", "status": "BLOCKED", "reason": "请先核对上次领奖"}
    allocations = plan_stamina_runs(cfg, summary=summary)
    if not allocations:
        return {"task": "planned_stamina", "status": "SKIPPED", "reason": "no runnable stamina allocation"}

    remaining = max(0, cfg.budget - summary["stamina_spent"])
    total_spent = 0
    sub_results: list[dict[str, Any]] = []
    for alloc in allocations:
        if remaining < int(alloc["unit_cost"]):
            continue
        if alloc["group"] == WEEKLY_GROUP and ledger.summary()["weekly_claims"] >= WEEKLY_SHARED_CAP:
            continue
        run_budget = min(remaining, int(alloc["allocated_budget"]))
        res = clear_stamina(
            session,
            ledger,
            dungeon=str(alloc["dungeon"]),
            budget=run_budget,
            tier=int(alloc["tier"]),
            prefer_double=cfg.prefer_double,
            planned=True,
            progress_key=alloc["progress_key"],
            auto_combat=auto_combat,
        )
        sub_results.append(res)
        spent = int(res.get("stamina_spent", 0))
        total_spent += spent
        remaining = max(0, remaining - spent)
        if res.get("status") == "SKIPPED_WEEKLY_CAP":
            ledger.cap_weekly(0)
        elif res.get("status") not in ("OK", "SKIPPED"):
            return {
                "task": "planned_stamina",
                "status": res["status"],
                "reason": res.get("reason", ""),
                "stamina_spent": total_spent,
                "remaining_budget": remaining,
                "sub_results": sub_results,
                "takeover_payload": res.get("takeover_payload"),
            }
    return {
        "task": "planned_stamina",
        "status": "OK",
        "stamina_spent": total_spent,
        "remaining_budget": remaining,
        "sub_results": sub_results,
    }


def claim_roam_and_pass(session: SilverPalaceSession, ledger: DailyLedger) -> dict[str, Any]:
    """Claim F2 Roam daily tasks + 20..100 red-dot gifts, Detective Pass free tiers, and Stage Plan."""
    steps: list[dict[str, Any]] = []
    back = escape_to_world(session, max_steps=4)
    if not back.recovered:
        return {"task": "claim_roam_and_pass", **back.to_dict()}

    # Open F2 reliably (poll for panel open, fallback via ESC -> 待办事项)
    session.press_key("F2")
    snap = session.sense(annotate=False)
    for _ in range(5):
        if snap.page_state.page_id in ("F2_ROAM_TODO", "F2_TRAINING_LIST"):
            break
        if session.settle_seconds > 0:
            time.sleep(0.6)
        snap = session.sense(annotate=False)

    if snap.page_state.page_id not in ("F2_ROAM_TODO", "F2_TRAINING_LIST"):
        session.press_key("ESC")
        if session.settle_seconds > 0:
            time.sleep(0.7)
        menu_snap = session.sense(annotate=False)
        todo_box = next((b for b in menu_snap.ocr_boxes if "待办事项" in b.text), None)
        if todo_box is not None:
            session.verified_click(todo_box.center[0], todo_box.center[1], label="待办事项")
            if session.settle_seconds > 0:
                time.sleep(0.8)
            snap = session.sense(annotate=False)

    activity = None
    confirmed_tiers = []
    existing_tiers = []
    claimed_tasks = 0
    if snap.page_state.page_id in ("F2_ROAM_TODO", "F2_TRAINING_LIST"):
        if snap.page_state.page_id == "F2_TRAINING_LIST":
            roam_tab = next(
                (b for b in snap.ocr_boxes if "城中漫游" in b.text and 0.10 <= b.norm_center[1] <= 0.36),
                None,
            )
            if roam_tab is not None:
                tab_res = session.verified_click(roam_tab.center[0], roam_tab.center[1], label="城中漫游")
            else:
                tab_res = session.verified_click(
                    int(round(snap.width * 0.19)),
                    int(round(snap.height * 0.222)),
                    label="城中漫游",
                )
            steps.append({"action": "switch_roam_tab", **tab_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.7)
            snap = session.sense(annotate=False)

        if snap.page_state.page_id != "F2_ROAM_TODO":
            return _takeover_result("claim_roam_and_pass", "未确认城中漫游页", session, ledger)
        # The tab title appears before the list finishes sliding into place.
        if session.settle_seconds:
            time.sleep(.75)
            snap = session.sense(annotate=False)
            if snap.page_state.page_id != "F2_ROAM_TODO" or not any(
                "城中漫游" in b.text and b.norm_center[1] < .1 for b in snap.ocr_boxes
            ):
                return _takeover_result("claim_roam_and_pass", "未确认城中漫游标题", session, ledger)
        # Claim right-side completed task rows (exact '领取', never '领取奖励')
        for _ in range(8):
            claim_box = next(
                (
                    b
                    for b in snap.ocr_boxes
                    if b.text.strip() == "领取"
                    and b.norm_center[0] >= 0.68
                    and 0.18 <= b.norm_center[1] <= 0.84
                ),
                None,
            )
            if claim_box is None:
                break
            res = session.verified_click(claim_box.center[0], claim_box.center[1], label="领取")
            if not res.ok:
                break
            claimed_tasks += 1
            steps.append({"action": f"claim_roam_task_{claimed_tasks}", **res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.5)
            snap = session.sense(annotate=False)

        if snap.page_state.page_id != "F2_ROAM_TODO":
            return _takeover_result("claim_roam_and_pass", "任务领取后未回到城中漫游", session, ledger)
        if claimed_tasks and session.settle_seconds:
            time.sleep(.85)
            snap = session.sense(annotate=False)
            if snap.page_state.page_id != "F2_ROAM_TODO":
                return _takeover_result("claim_roam_and_pass", "未见稳定足迹读数", session, ledger)
        activity, existing_tiers = read_roam_progress(snap.image, snap.ocr_boxes)
        confirmed_tiers.extend(existing_tiers)
        # Claim left-side 20..100 activity milestone gift boxes via red dots (plus text fallback)
        red_tiers = find_roam_milestone_red_dots(snap.image, snap.ocr_boxes)
        for tier, tx, ty in red_tiers:
            if snap.page_state.page_id != "F2_ROAM_TODO":
                break
            before = {t for t, _, _ in find_roam_milestone_red_dots(snap.image, snap.ocr_boxes)}
            if tier not in before:
                continue
            t_res = session.verified_click(tx, ty, label=f"活跃礼盒{tier}", allow_escalate=False)
            steps.append({"action": f"claim_roam_tier_{tier}", **t_res.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.7)
            _dismiss_obtained_popup(session)
            snap = session.sense(annotate=False)
            if t_res.ok and snap.page_state.page_id == "F2_ROAM_TODO":
                after = {t for t, _, _ in find_roam_milestone_red_dots(snap.image, snap.ocr_boxes)}
                # A single click can collect every available tier on the live client.
                if activity is not None:
                    confirmed_tiers.extend(sorted(t for t in before - after
                                                  if t <= activity and t not in confirmed_tiers))
                elif tier not in after:
                    confirmed_tiers.append(tier)
        if not red_tiers:
            tier_box = next(
                (b for b in snap.ocr_boxes if "可领取" in b.text and b.norm_center[0] <= 0.45),
                None,
            )
            if tier_box is not None:
                tier_res = session.verified_click(tier_box.center[0], tier_box.center[1], label="可领取")
                steps.append({"action": "claim_roam_tiers", **tier_res.to_dict()})
                if session.settle_seconds > 0:
                    time.sleep(0.6)
                _dismiss_obtained_popup(session)
        if 100 in confirmed_tiers:
            ledger.mark_task_completed("roam_daily", "100 档已有勾选" if 100 in existing_tiers else "100 档红点已消失")
        else:
            ledger.record_event("roam_checked", f"任务点击 {claimed_tasks}，未确认 100 档")
    else:
        steps.append({"action": "open_f2_skipped", "page_id": snap.page_state.page_id})

    # Free Detective Pass claims (wait out ~2.85s opening animation before clicking 纪事/行录)
    back = escape_to_world(session, max_steps=4)
    if not back.recovered:
        return {"task": "claim_roam_and_pass", **back.to_dict()}
    session.press_key("ESC")
    if session.settle_seconds > 0:
        time.sleep(0.7)
    pass_open = session.click_text("侦探行令")
    steps.append({"action": "open_detective_pass", **pass_open.to_dict()})
    if pass_open.ok:
        snap_pass = session.sense(annotate=False)
        for _ in range(8):
            if snap_pass.page_state.page_id == "DETECTIVE_PASS" and (
                len(snap_pass.ocr_boxes) >= 10 or session.settle_seconds == 0.0
            ):
                break
            if session.settle_seconds > 0:
                time.sleep(0.55)
            snap_pass = session.sense(annotate=False)

        if snap_pass.page_state.page_id != "DETECTIVE_PASS":
            return _takeover_result("claim_roam_and_pass", "未确认侦探行令页", session, ledger)
        pass_claimed = False
        # Tab 1: 纪事 (skip if weekly XP cap already reached)
        jishi_res = session.click_text("纪事", verify_delta=False, refresh=False)
        if not jishi_res.ok and snap_pass.page_state.page_id == "DETECTIVE_PASS":
            jishi_res = session.verified_click(
                int(round(snap_pass.width * 0.463)),
                int(round(snap_pass.height * 0.060)),
                label="纪事",
                verify_delta=False,
            )
        if session.settle_seconds > 0:
            time.sleep(0.5)
        snap_jishi = session.sense(annotate=False)
        if "已达本周经验上限" in " ".join(b.text for b in snap_jishi.ocr_boxes):
            steps.append({"action": "skip_pass_weekly_cap"})
        else:
            collect_res = session.click_text("一键收取", refresh=False)
            if collect_res.ok:
                pass_claimed = True
                steps.append({"action": "collect_pass_纪事", **collect_res.to_dict()})
                if session.settle_seconds > 0:
                    time.sleep(0.9)
                _dismiss_obtained_popup(session)

        # Tab 2: 行录 (free tier ONLY; SafetyGuard blocks 解锁/购买等级)
        snap_cur = session.sense(annotate=False)
        xinglu_res = session.click_text("行录", verify_delta=False, refresh=False)
        if not xinglu_res.ok and snap_cur.page_state.page_id == "DETECTIVE_PASS":
            xinglu_res = session.verified_click(
                int(round(snap_cur.width * 0.416)),
                int(round(snap_cur.height * 0.060)),
                label="行录",
                verify_delta=False,
            )
        if session.settle_seconds > 0:
            time.sleep(0.5)
        collect_res2 = session.click_text("一键收取")
        if collect_res2.ok:
            pass_claimed = True
            steps.append({"action": "collect_pass_行录", **collect_res2.to_dict()})
            if session.settle_seconds > 0:
                time.sleep(0.9)
            _dismiss_obtained_popup(session)
        if pass_claimed:
            ledger.mark_task_completed("detective_pass_free", "claimed free pass tiers")

    # Stage Plan (阶段计划) free reward check when red dot is present
    back = escape_to_world(session, max_steps=4)
    if not back.recovered:
        return {"task": "claim_roam_and_pass", **back.to_dict()}
    session.press_key("ESC")
    if session.settle_seconds > 0:
        time.sleep(0.7)
    menu_plan = session.sense(annotate=False)
    plan_box = next((b for b in menu_plan.ocr_boxes if "阶段计划" in b.text), None)
    if plan_box is not None and (
        session.settle_seconds == 0.0
        or has_red_dot(menu_plan.image, plan_box.center[0] + 28, plan_box.center[1] - 22, radius=22)
    ):
        plan_open = session.verified_click(plan_box.center[0], plan_box.center[1], label="阶段计划")
        steps.append({"action": "open_stage_plan", **plan_open.to_dict()})
        if plan_open.ok:
            if session.settle_seconds > 0:
                time.sleep(0.9)
            for _ in range(3):
                plan_snap = session.sense(annotate=False)
                p_claim = next(
                    (
                        b
                        for b in plan_snap.ocr_boxes
                        if b.text.strip() == "领取" and 0.60 <= b.norm_center[1] <= 0.92
                    ),
                    None,
                )
                if p_claim is None:
                    break
                p_res = session.verified_click(p_claim.center[0], p_claim.center[1], label="阶段计划领取")
                steps.append({"action": "claim_stage_plan", **p_res.to_dict()})
                if session.settle_seconds > 0:
                    time.sleep(0.7)
                _dismiss_obtained_popup(session)
                ledger.mark_task_completed("stage_plan", "claimed stage plan rewards")

    final_back = escape_to_world(session, max_steps=4)
    return {
        "task": "claim_roam_and_pass",
        "status": "OK" if final_back.recovered else final_back.status,
        "activity": activity,
        "confirmed_tiers": sorted(set(confirmed_tiers)),
        "existing_tiers": existing_tiers,
        "steps": steps,
        "recovery": final_back.to_dict(),
    }


@exclusive_play
def run_daily_suite(
    session: SilverPalaceSession,
    ledger: DailyLedger,
    *,
    budget: int = 210,
    dungeon: str = "实战锻炼",
    tier: int = 0,
    auto_combat: bool = True,
    config: UserConfig | None = None,
    slow_brain: SlowBrainAgent | None = None,
) -> dict[str, Any]:
    """Run the full Fast-Brain daily sequence, handling F8 stop, optional Slow-Brain takeover, and report."""
    session.stop_controller.reset()
    ledger.load()
    if slow_brain is None:
        sb_cfg = load_slow_brain_config()
        if sb_cfg.is_ready():
            slow_brain = SlowBrainAgent(sb_cfg)
    results: list[dict[str, Any]] = []
    requests_before = slow_brain.requests_made if slow_brain else 0
    request_limit = min(20, slow_brain.config.max_takeover_steps) if slow_brain else 0
    suite_result: dict[str, Any] = {
        "suite": "daily_suite",
        "status": "OK",
        "results": results,
    }

    steps_plan: list[tuple[str, Any]] = []
    if ledger.summary().get("pending_claim"):
        suite_result.update(status="BLOCKED", stopped_at="pending_claim", reason="请在控制台核对上次领奖")
    elif config is not None:
        ledger.set_budget(config.budget)
        if config.auto_launch:
            steps_plan.append(
                (
                    "ensure_game_entered",
                    lambda: ensure_game_entered(
                        session,
                        ledger,
                        launcher_path=config.launcher_path,
                        auto_launch=True,
                        claim_monthly=config.claim_monthly_and_mail,
                    ),
                )
            )
        if config.claim_monthly_and_mail:
            steps_plan.append(("claim_monthly_and_mail", lambda: claim_monthly_and_mail(session, ledger)))
        if config.verify_simplified_combat and auto_combat and plan_stamina_runs(config, summary=ledger.summary()):
            steps_plan.append(
                (
                    "ensure_simplified_combat",
                    lambda: ensure_simplified_combat(session, ledger, skip_if_verified=True),
                )
            )
        if config.clear_stamina and config.budget >= 30:
            steps_plan.append(
                (
                    "planned_stamina",
                    lambda: run_planned_stamina(session, ledger, config, auto_combat=auto_combat),
                )
            )
        if config.claim_estate_and_dispatch:
            steps_plan.append(("claim_estate_and_dispatch", lambda: claim_estate_and_dispatch(session, ledger)))
        if config.claim_roam_and_pass:
            steps_plan.append(("claim_roam_and_pass", lambda: claim_roam_and_pass(session, ledger)))
    else:
        steps_plan = [
            ("claim_monthly_and_mail", lambda: claim_monthly_and_mail(session, ledger)),
            (
                "clear_stamina",
                lambda: clear_stamina(
                    session,
                    ledger,
                    dungeon=dungeon,
                    budget=budget,
                    tier=tier,
                    auto_combat=auto_combat,
                ),
            ),
            ("claim_estate_and_dispatch", lambda: claim_estate_and_dispatch(session, ledger)),
            ("claim_roam_and_pass", lambda: claim_roam_and_pass(session, ledger)),
        ]

    halt_statuses = (
        "NEEDS_MANUAL_STORY",
        "IN_PROGRESS_ENTERED",
        "NEEDS_SLOW_BRAIN_TAKEOVER",
        "NEEDS_MANUAL_AUTH",
        "BLOCKED",
        "GAME_NOT_RUNNING",
        "LAUNCHER_NOT_FOUND",
    )

    try:
        for name, fn in steps_plan:
            session.stop_controller.check()
            res = fn()
            results.append(res)
            if hasattr(session, "_audit"):
                session._audit("task", task=name, status=res.get("status", "UNKNOWN"))
            if (res.get("status") == "NEEDS_SLOW_BRAIN_TAKEOVER" and slow_brain is not None
                    and slow_brain.requests_made - requests_before < request_limit):
                sb_res = slow_brain.takeover(
                    session,
                    ledger,
                    max_steps=request_limit - (slow_brain.requests_made - requests_before),
                    goal=f"解除卡顿并推进日常步骤 {name}",
                    reason=str(res.get("reason", "")),
                )
                results.append({"task": f"slow_brain:{name}", **sb_res})
                if hasattr(session, "_audit"):
                    session._audit("slow_brain", task=name, status=sb_res.get("status", "UNKNOWN"))
                if sb_res.get("status") == "RESOLVED":
                    session.stop_controller.check()
                    res = fn()
                    results.append(res)
                    if hasattr(session, "_audit"):
                        session._audit("task", task=f"{name}:retry", status=res.get("status", "UNKNOWN"))

            if res.get("status") in halt_statuses:
                suite_result = {
                    "suite": "daily_suite",
                    "status": res["status"],
                    "stopped_at": name,
                    "reason": res.get("reason", ""),
                    "results": results,
                }
                break
    except EmergencyStopError as exc:
        stop_code = str(exc) if str(exc).startswith("STOPPED_") else "STOPPED_BY_USER_F8"
        suite_result = {
            "suite": "daily_suite",
            "status": stop_code,
            "reason": f"任务已安全中止（{exc}）",
            "results": results,
        }
        if hasattr(session, "_audit"):
            session._audit("task", task="daily_suite", status=stop_code, reason=str(exc))
    finally:
        session.release_all_inputs()

    suite_result["slow_brain_requests"] = slow_brain.requests_made - requests_before if slow_brain else 0
    suite_result["ledger"] = ledger.summary()
    if config:
        suite_result["materials"] = [
            {"character": g.character, "material": g.material, "dungeon": g.dungeon,
             "runs": g.runs_needed, "remaining": left, "drop_per_run": g.drop_per_run}
            for g, left in remaining_goals(config, suite_result["ledger"]) if g.character
        ]
    report_path = write_morning_report(suite_result, ledger)
    suite_result["report_path"] = str(report_path)
    return suite_result
