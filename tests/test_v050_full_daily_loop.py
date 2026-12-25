"""Tests for BetterSP v0.5.0: multi-round claim/retry, 3D reward beacon, full estate dispatch, and roam/pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from bettersp.actuator import ActionOutcome, SenseSnapshot
from bettersp.combat import run_dungeon_combat_and_claim
from bettersp.fast_tasks import claim_estate_and_dispatch, claim_roam_and_pass
from bettersp.perception import (
    OcrBox,
    PageState,
    find_roam_milestone_red_dots,
    locate_reward_beacon,
)
from bettersp.safety import DailyLedger


def _box(mark_id: int, text: str, cx: int = 500, cy: int = 360, w: int = 1152, h: int = 720) -> OcrBox:
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.98,
        bbox=(max(0, cx - 30), max(0, cy - 12), 60, 24),
        center=(cx, cy),
        norm_center=(cx / w, cy / h),
    )


def test_locate_reward_beacon_finds_blue_white_orb_and_ignores_minimap_and_hud() -> None:
    # Synthetic image: white noise inside minimap (top-left) and shortcut HUD (bottom-right),
    # plus a genuine glowing blue-white beacon on the left arena side.
    img = np.zeros((720, 1152, 3), dtype=np.uint8)
    img[20:140, 20:180] = (255, 255, 255)      # minimap (must be masked)
    img[500:680, 1000:1140] = (255, 255, 255)  # right HUD (must be masked)
    img[220:320, 240:275] = (240, 205, 185)    # blue-white glowing orb
    pt = locate_reward_beacon(img)
    assert pt is not None
    assert 230 <= pt[0] <= 290 and 210 <= pt[1] <= 330

    # Also verify against the real 2026-12-24 18:54:12 screenshot if present locally
    real_shot = Path(r"D:\白银之城\BetterSP\runtime\screenshots\som_20261224_185412_644_main_world.png")
    if real_shot.is_file():
        real_img = cv2.imdecode(np.fromfile(str(real_shot), dtype=np.uint8), cv2.IMREAD_COLOR)
        if real_img is not None:
            real_pt = locate_reward_beacon(real_img)
            assert real_pt is not None
            assert real_pt[0] < 100 and 150 <= real_pt[1] <= 320


def test_two_stage_claim_clicks_bottom_confirm_not_top_header_and_repeats_multi_round_until_budget_spent(
    tmp_path: Path, checked_radio,
) -> None:
    # 180 budget, unit_cost=30, prefer_double=True -> 3 rounds of 2x30=60 = 180 spent!
    # Every Stage 1 frame includes a DECOY top header '领取奖励' at (327, 209) and real button at (678, 492).
    clicks: list[tuple[int, int, str]] = []
    stage1_boxes = [
        _box(4, "240/240", 980, 40),
        _box(1, "领取奖励", 327, 209),           # modal header (MUST NOT CLICK!)
        _box(2, "消耗60获取2倍奖励", 491, 403),  # multiplier row
        _box(3, "领取奖励", 678, 492),           # real bottom-right confirm button
    ]
    stage2_boxes = [
        _box(1, "挑战成功", 576, 180),
        _box(2, "退出", 423, 594),
        _box(3, "再来一次", 729, 594),
    ]
    world_boxes = [_box(1, "功能轮盘", 980, 620), _box(2, "召唤马匹", 120, 620)]

    frames = [
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage1_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage2_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage1_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage2_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage1_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, stage2_boxes, PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720, world_boxes, PageState("MAIN_WORLD", 0.9, [], [])),
    ]

    for index in (4, 2, 0):
        checked_radio(frames[index].image, 403)
        frames.insert(index + 1, frames[index])

    class _MultiRoundSession:
        def __init__(self) -> None:
            self._idx = 0
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            snap = frames[min(self._idx, len(frames) - 1)]
            self._idx += 1
            return snap

        def verified_click(self, x: int, y: int, label: str = "", **kwargs: Any) -> ActionOutcome:
            clicks.append((x, y, label))
            return ActionOutcome(True, f"click({x},{y}) {label}", "Seize", 15.0)

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            return ActionOutcome(True, f"key({key})", "Seize", 10.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = run_dungeon_combat_and_claim(
        _MultiRoundSession(),  # type: ignore[arg-type]
        ledger,
        dungeon="实战锻炼",
        effective_budget=180,
        unit_cost=30,
        prefer_double=True,
        max_rounds=6,
        max_ticks_per_round=10,
        tick_sleep_s=0.0,
    )
    assert res["status"] == "OK"
    assert res["rounds_claimed"] == 3
    assert res["stamina_spent"] == 180
    assert all((x, y) != (327, 209) for x, y, _ in clicks), f"Clicked modal header! {clicks}"
    assert sum(1 for x, y, lbl in clicks if (x, y) == (678, 492) and lbl == "领取奖励") == 3
    assert sum(1 for _x, _y, lbl in clicks if lbl == "再来一次") == 2
    assert sum(1 for _x, _y, lbl in clicks if lbl == "退出") == 1


def test_post_combat_peace_ticks_ignores_brief_ultimate_hud_hide_and_turns_camera_toward_beacon(
    tmp_path: Path, checked_radio,
) -> None:
    events: list[str] = []
    # Non-black world frame with glowing beacon far on the left (x~160)
    beacon_img = np.full((720, 1152, 3), 25, dtype=np.uint8)
    beacon_img[220:320, 140:180] = (240, 205, 185)

    frames = [
        # Frame 0: active combat
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "击败所有敌人: 1/10")], PageState("IN_COMBAT", 0.94, [], [])),
        # Frame 1 & 2: brief ultimate animation hiding HUD (peace_ticks 1 & 2 -> MUST NOT walk/turn!)
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "...")], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "...")], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Frame 3: peace_tick 3 -> beacon visible on left -> MUST turn_camera negative!
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.89, [], [])),
        # Frame 4: world F prompt appears -> press F
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "F", 620, 370), _box(2, "领取奖励", 700, 370)], PageState("MAIN_WORLD", 0.89, [], [])),
        # Frame 5: Stage 1 claim modal
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "领取奖励", 678, 492), _box(2, "消耗30获取奖励", 491, 320), _box(3, "240/240", 980, 40)], PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "历练结算", 570, 190)], PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        # Stage 2 exited / back in MAIN_WORLD
        SenseSnapshot(beacon_img, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.89, [], [])),
    ]

    checked_radio(frames[5].image, 320)
    frames.insert(6, frames[5])

    class _BeaconSession:
        def __init__(self) -> None:
            self._idx = 0
            self.settle_seconds = 0.01  # non-zero so peace_ticks >= 3 gate is active!
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            snap = frames[min(self._idx, len(frames) - 1)]
            self._idx += 1
            return snap

        def ensure_seize_for_combat(self) -> None:
            events.append("seize")

        def lock_target(self) -> ActionOutcome:
            return ActionOutcome(True, "lock", "Seize", 0.0)

        def hold_mouse_left(self, duration_s: float = 0.55, **kwargs: Any) -> ActionOutcome:
            events.append("attack")
            return ActionOutcome(True, "attack", "Seize", 0.0)

        def hold_key(self, key: str, duration_s: float = 0.25) -> ActionOutcome:
            events.append(f"hold:{key}")
            return ActionOutcome(True, f"hold({key})", "Seize", 0.0)

        def turn_camera(self, dx: int, dy: int = 0) -> ActionOutcome:
            events.append(f"turn:{dx}")
            return ActionOutcome(True, f"turn({dx})", "Seize", 0.0)

        def verified_click(self, x: int, y: int, label: str = "", **kwargs: Any) -> ActionOutcome:
            events.append(f"click:{label}")
            return ActionOutcome(True, f"click({x},{y})", "Seize", 15.0)

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            events.append(f"key:{key}")
            return ActionOutcome(True, f"key({key})", "Seize", 10.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = run_dungeon_combat_and_claim(
        _BeaconSession(),  # type: ignore[arg-type]
        ledger,
        dungeon="实战锻炼",
        effective_budget=30,
        unit_cost=30,
        prefer_double=False,
        max_rounds=2,
        max_ticks_per_round=10,
        tick_sleep_s=0.0,
    )
    assert res["status"] == "OK"
    assert res["stamina_spent"] == 30
    assert any(e.startswith("turn:-") for e in events), f"Expected negative camera yaw toward left beacon, got {events}"
    assert "key:F" in events


def test_estate_claims_top_left_income_opens_assist_overview_collects_and_repeats_dispatch(
    tmp_path: Path,
) -> None:
    clicks: list[tuple[int, int, str]] = []
    img = np.zeros((720, 1152, 3), dtype=np.uint8)
    frames = [
        # Initial MAIN_WORLD
        SenseSnapshot(img, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
        # GAME_MENU after ESC
        SenseSnapshot(img, 1152, 720, [_box(1, "地产", 812, 395), _box(2, "城中大事", 300, 320)], PageState("GAME_MENU", 0.96, [], [])),
        # City Estate map (no literal 当前可领取 / 协助 text!)
        SenseSnapshot(img, 1152, 720, [_box(1, "城市地产", 120, 40)], PageState("ESTATE", 0.92, [], [])),
        # After clicking top-left income: 已获得 overlay
        SenseSnapshot(img, 1152, 720, [_box(1, "已获得", 576, 120), _box(2, "点击空白", 576, 650)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Back on City Estate map -> click right-hand Assist Overview icon
        SenseSnapshot(img, 1152, 720, [_box(1, "城市地产", 120, 40)], PageState("ESTATE", 0.92, [], [])),
        # Assist Overview with collect + repeat buttons
        SenseSnapshot(img, 1152, 720, [_box(1, "协助总览", 160, 40), _box(2, "一键收取", 980, 620)], PageState("ESTATE", 0.92, [], [])),
        # Dismiss reward popup after collect
        SenseSnapshot(img, 1152, 720, [_box(1, "已获得", 576, 120), _box(2, "点击空白", 576, 650)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Assist Overview now offers 一键派遣
        SenseSnapshot(img, 1152, 720, [_box(1, "协助总览", 160, 40), _box(2, "一键派遣", 980, 620)], PageState("ESTATE", 0.92, [], [])),
        SenseSnapshot(img, 1152, 720, [_box(1, "召回", 980, 200)], PageState("ESTATE", 0.92, [], [])),
        # Final escape to MAIN_WORLD
        SenseSnapshot(img, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
    ]

    class _EstateSession:
        def __init__(self) -> None:
            self._idx = 0
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            snap = frames[min(self._idx, len(frames) - 1)]
            self._idx += 1
            return snap

        def click_text(self, text: str, refresh: bool = True, **kwargs: Any) -> ActionOutcome:
            snap = frames[min(max(0, self._idx - 1), len(frames) - 1)]
            box = next((b for b in snap.ocr_boxes if text in b.text), None)
            if box is None:
                return ActionOutcome(False, f"click_text({text})", "Seize", 0.0)
            clicks.append((box.center[0], box.center[1], text))
            return ActionOutcome(True, f"click_text({text})", "Seize", 15.0)

        def verified_click(self, x: int, y: int, label: str = "", **kwargs: Any) -> ActionOutcome:
            clicks.append((x, y, label))
            return ActionOutcome(True, f"click({x},{y}) {label}", "Seize", 15.0)

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            return ActionOutcome(True, f"key({key})", "Seize", 15.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = claim_estate_and_dispatch(_EstateSession(), ledger)  # type: ignore[arg-type]
    assert res["status"] == "OK"
    labels = [lbl for _x, _y, lbl in clicks]
    assert "左上角地产收益" in labels
    assert "右侧协助总览" in labels
    assert "一键收取" in labels
    assert "一键派遣" in labels
    assert "estate_dispatch" in ledger.summary()["completed_tasks"]


def test_roam_switches_from_training_tab_claims_red_dot_milestones_and_waits_for_detective_pass_animation(
    tmp_path: Path,
) -> None:
    clicks: list[str] = []
    # Draw red dots at tiers 20 (idx 0) and 40 (idx 1) on left milestone column
    roam_img = np.zeros((720, 1152, 3), dtype=np.uint8)
    for idx in (0, 1):
        cx = int(round(1152 * 0.171)) + int(round(1152 * 0.014))
        cy = int(round(720 * (0.638 - idx * 0.080))) - int(round(720 * 0.019))
        roam_img[cy - 4 : cy + 5, cx - 4 : cx + 5] = (30, 40, 240)  # bright red in BGR

    dots = find_roam_milestone_red_dots(roam_img, [])
    assert [t for t, _, _ in dots] == [20, 40]

    blank = np.zeros((720, 1152, 3), dtype=np.uint8)
    frames = [
        # escape_to_world
        SenseSnapshot(blank, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
        # F2 opened on F2_TRAINING_LIST -> must switch to 城中漫游!
        SenseSnapshot(blank, 1152, 720, [_box(1, "城中漫游", 220, 160), _box(2, "历练", 400, 160)], PageState("F2_TRAINING_LIST", 0.95, [], [])),
        # F2_ROAM_TODO with one right-side '领取' + red dots at 20 & 40
        SenseSnapshot(roam_img, 1152, 720, [_box(1, "城中漫游", 220, 160), _box(2, "领取", 920, 320)], PageState("F2_ROAM_TODO", 0.92, [], [])),
        # After claiming task '领取'
        SenseSnapshot(roam_img, 1152, 720, [_box(1, "城中漫游", 220, 160)], PageState("F2_ROAM_TODO", 0.92, [], [])),
        # Tier 20 popup dismiss + re-sense
        SenseSnapshot(blank, 1152, 720, [_box(1, "已获得", 576, 120)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        SenseSnapshot(roam_img, 1152, 720, [_box(1, "城中漫游", 220, 160)], PageState("F2_ROAM_TODO", 0.92, [], [])),
        # Tier 40 popup dismiss + re-sense
        SenseSnapshot(blank, 1152, 720, [_box(1, "已获得", 576, 120)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        SenseSnapshot(blank, 1152, 720, [_box(1, "城中漫游", 220, 160)], PageState("F2_ROAM_TODO", 0.92, [], [])),
        # Back to world before Detective Pass
        SenseSnapshot(blank, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
        # GAME_MENU -> click 侦探行令
        SenseSnapshot(blank, 1152, 720, [_box(1, "侦探行令", 878, 324)], PageState("GAME_MENU", 0.96, [], [])),
        # Opening animation frames (UNKNOWN_MODAL, 4 marks) -> must wait!
        SenseSnapshot(blank, 1152, 720, [_box(1, "a"), _box(2, "b")], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        SenseSnapshot(blank, 1152, 720, [_box(1, "a"), _box(2, "b")], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Detective Pass ready!
        SenseSnapshot(blank, 1152, 720, [_box(1, "侦探行令", 120, 40), _box(2, "纪事", 533, 43), _box(3, "一键收取", 980, 660)], PageState("DETECTIVE_PASS", 0.92, [], [])),
        # After clicking 纪事
        SenseSnapshot(blank, 1152, 720, [_box(1, "侦探行令", 120, 40), _box(2, "纪事", 533, 43), _box(3, "一键收取", 980, 660)], PageState("DETECTIVE_PASS", 0.92, [], [])),
        # Dismiss popup
        SenseSnapshot(blank, 1152, 720, [_box(1, "已获得", 576, 120)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Switch to 行录
        SenseSnapshot(blank, 1152, 720, [_box(1, "侦探行令", 120, 40), _box(2, "行录", 479, 43), _box(3, "一键收取", 980, 660)], PageState("DETECTIVE_PASS", 0.92, [], [])),
        SenseSnapshot(blank, 1152, 720, [_box(1, "已获得", 576, 120)], PageState("UNKNOWN_MODAL", 0.0, [], [])),
        # Back to world -> Stage Plan menu (no 阶段计划 tile) -> done
        SenseSnapshot(blank, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
        SenseSnapshot(blank, 1152, 720, [_box(1, "角色", 300, 320)], PageState("GAME_MENU", 0.96, [], [])),
        SenseSnapshot(blank, 1152, 720, [_box(1, "功能轮盘", 980, 620)], PageState("MAIN_WORLD", 0.9, [], [])),
    ]

    class _RoamPassSession:
        def __init__(self) -> None:
            self._idx = 0
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            snap = frames[min(self._idx, len(frames) - 1)]
            self._idx += 1
            return snap

        def click_text(self, text: str, refresh: bool = True, **kwargs: Any) -> ActionOutcome:
            if refresh:
                snap = self.sense(annotate=False)
            else:
                snap = frames[min(max(0, self._idx - 1), len(frames) - 1)]
            box = next((b for b in snap.ocr_boxes if text in b.text), None)
            if box is None:
                return ActionOutcome(False, f"click_text({text})", "Seize", 0.0)
            clicks.append(text)
            return ActionOutcome(True, f"click_text({text})", "Seize", 15.0)

        def verified_click(self, x: int, y: int, label: str = "", **kwargs: Any) -> ActionOutcome:
            clicks.append(label)
            return ActionOutcome(True, f"click({x},{y}) {label}", "Seize", 15.0)

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            return ActionOutcome(True, f"key({key})", "Seize", 15.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = claim_roam_and_pass(_RoamPassSession(), ledger)  # type: ignore[arg-type]
    assert res["status"] == "OK"
    assert "城中漫游" in clicks
    assert "领取" in clicks
    assert "活跃礼盒20" in clicks
    assert "活跃礼盒40" in clicks
    assert "侦探行令" in clicks
    assert clicks.count("一键收取") >= 1
    assert "roam_daily" not in ledger.summary()["completed_tasks"]
    assert res["confirmed_tiers"] == [40]
    assert "detective_pass_free" in ledger.summary()["completed_tasks"]
