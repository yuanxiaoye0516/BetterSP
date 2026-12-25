"""Tests for BetterSP v0.4.1 live combat calibration & dungeon-entry fixes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from bettersp.actuator import ActionOutcome, SenseSnapshot
from bettersp.combat import run_dungeon_combat_and_claim
from bettersp.fast_tasks import clear_stamina
from bettersp.perception import OcrBox, PageClassifier, PageState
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


def test_main_world_at_dungeon_gate_with_training_tracker_not_misclassified_as_training_list() -> None:
    # Real 2026-12-24 00:34:45–00:35:30 state: standing in MAIN_WORLD facing the hourglass gate
    # while quest tracker shows 实战锻炼 + 历练/前往. Must NOT match F2_TRAINING_LIST.
    boxes = [
        _box(1, "实战锻炼", 110, 180),
        _box(2, "历练", 110, 210),
        _box(3, "前往", 170, 210),
        _box(4, "召唤马匹", 120, 620),
        _box(5, "跳跃", 1020, 620),
        _box(6, "观察", 1060, 560),
    ]
    state = PageClassifier.classify(boxes)
    assert state.page_id == "MAIN_WORLD"

    gate_prompt_boxes = [
        _box(1, "实战锻炼", 110, 180),
        _box(2, "开启历练", 680, 410),
        _box(3, "前往", 170, 210),
    ]
    assert PageClassifier.classify(gate_prompt_boxes).page_id != "F2_TRAINING_LIST"


def test_in_combat_screen_with_simplified_legend_classified_as_in_combat_not_settings() -> None:
    # Real screenshot som_20261224_003558_583_in_combat.png
    boxes = [
        _box(1, "Esc", 40, 50),
        _box(2, "02:14.81", 570, 105),
        _box(3, "击败所有敌人: 0/10", 100, 160),
        _box(4, "简化模式", 1080, 380),
        _box(5, "锁定", 1090, 405),
        _box(6, "化解", 1090, 430),
        _box(7, "闪避 Shift", 1080, 455),
    ]
    state = PageClassifier.classify(boxes)
    assert state.page_id == "IN_COMBAT"

    # Genuine SETTINGS screen must still classify as SETTINGS
    settings_boxes = [
        _box(1, "操作模式", 240, 220),
        _box(2, "简化模式", 900, 220),
        _box(3, "辅助化解", 240, 290),
    ]
    assert PageClassifier.classify(settings_boxes).page_id == "SETTINGS"


def test_map_detail_with_stamina_cost_and_fast_travel_not_classified_as_reward_settlement() -> None:
    # Real 2026-12-24 00:34:35.859 state: map detail panel with 消耗精力 + 快速移动
    boxes = [
        _box(1, "实战锻炼", 920, 160),
        _box(2, "消耗精力", 920, 560),
        _box(3, "30", 990, 560),
        _box(4, "快速移动", 974, 664),
    ]
    state = PageClassifier.classify(boxes)
    assert state.page_id != "REWARD_SETTLEMENT"
    assert state.page_id == "DUNGEON_DETAIL_MAP"


def test_clear_stamina_already_in_combat_fights_immediately_without_pressing_esc(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import bettersp.fast_tasks as ft

    combat_called = {"count": 0}
    esc_called = {"count": 0}

    def _fake_combat(session: Any, ledger: Any, **kwargs: Any) -> dict[str, Any]:
        combat_called["count"] += 1
        return {
            "task": "dungeon_combat_claim",
            "status": "OK",
            "rounds_claimed": 1,
            "stamina_spent": 60,
        }

    def _fail_escape(*args: Any, **kwargs: Any) -> Any:
        esc_called["count"] += 1
        raise AssertionError("escape_to_world / ESC must NOT be called when already IN_COMBAT")

    monkeypatch.setattr(ft, "run_dungeon_combat_and_claim", _fake_combat)
    monkeypatch.setattr(ft, "escape_to_world", _fail_escape)

    class _CombatSession:
        def __init__(self) -> None:
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            return SenseSnapshot(
                image=np.zeros((720, 1152, 3), dtype=np.uint8),
                width=1152,
                height=720,
                ocr_boxes=[_box(1, "击败所有敌人: 0/10"), _box(2, "化解", 1090, 430)],
                page_state=PageState("IN_COMBAT", 0.94, ["击败所有敌人", "化解"], []),
            )

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            if key.upper() == "ESC":
                esc_called["count"] += 1
            return ActionOutcome(True, f"key({key})", "Seize", 10.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = clear_stamina(_CombatSession(), ledger, dungeon="实战锻炼", budget=60, auto_combat=True)  # type: ignore[arg-type]
    assert res["status"] == "OK"
    assert combat_called["count"] == 1
    assert esc_called["count"] == 0
    assert res["entry_steps"][0]["action"] == "resume_from_IN_COMBAT"


def test_combat_loop_does_not_bill_on_pre_entry_screen_and_sustains_attack_in_combat(tmp_path: Path, checked_radio) -> None:
    events: list[str] = []
    frames = [
        # Frame 0: pre-entry detail panel with 消耗精力 + 进入历练 -> must NOT trigger billing!
        SenseSnapshot(
            image=np.zeros((720, 1152, 3), dtype=np.uint8),
            width=1152,
            height=720,
            ocr_boxes=[_box(1, "消耗精力", 900, 560), _box(2, "进入历练", 1001, 664)],
            page_state=PageState("DUNGEON_DETAIL_MAP", 0.9, ["进入历练"], []),
        ),
        # Frame 1: active combat
        SenseSnapshot(
            image=np.zeros((720, 1152, 3), dtype=np.uint8),
            width=1152,
            height=720,
            ocr_boxes=[_box(1, "击败所有敌人: 0/10"), _box(2, "简化模式", 1080, 380)],
            page_state=PageState("IN_COMBAT", 0.94, ["击败所有敌人"], []),
        ),
        # Frame 2: genuine settlement screen
        SenseSnapshot(
            image=np.zeros((720, 1152, 3), dtype=np.uint8),
            width=1152,
            height=720,
            ocr_boxes=[_box(1, "挑战成功", 570, 220), _box(2, "消耗60获取2倍奖励", 492, 403), _box(3, "领取奖励", 570, 580), _box(4, "240/240", 980, 40)],
            page_state=PageState("REWARD_SETTLEMENT", 0.92, ["挑战成功"], []),
        ),
        SenseSnapshot(np.zeros((720, 1152, 3), dtype=np.uint8), 1152, 720,
                      [_box(1, "历练结算", 570, 190)], PageState("REWARD_SETTLEMENT", 0.92, [], [])),
        # Back in MAIN_WORLD
        SenseSnapshot(
            image=np.zeros((720, 1152, 3), dtype=np.uint8),
            width=1152,
            height=720,
            ocr_boxes=[_box(1, "功能轮盘", 980, 620), _box(2, "召唤马匹", 120, 620)],
            page_state=PageState("MAIN_WORLD", 0.9, ["功能轮盘"], []),
        ),
    ]

    checked_radio(frames[2].image, 403)
    frames.insert(3, frames[2])

    class _LoopSession:
        def __init__(self) -> None:
            self._idx = 0
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            snap = frames[min(self._idx, len(frames) - 1)]
            self._idx += 1
            return snap

        def ensure_seize_for_combat(self) -> None:
            events.append("seize")

        def lock_target(self) -> ActionOutcome:
            events.append("lock")
            return ActionOutcome(True, "lock_target", "Seize", 0.0)

        def hold_mouse_left(self, duration_s: float = 0.55, **kwargs: Any) -> ActionOutcome:
            events.append(f"attack:{duration_s:.2f}")
            return ActionOutcome(True, "hold_attack", "Seize", 0.0)

        def verified_click(self, x: int, y: int, label: str = "", **kwargs: Any) -> ActionOutcome:
            events.append(f"click:{label}")
            return ActionOutcome(True, f"click({x},{y})", "Seize", 15.0)

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            events.append(f"key:{key}")
            return ActionOutcome(True, f"key({key})", "Seize", 10.0)

        def release_all_inputs(self) -> None:
            events.append("release")

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = run_dungeon_combat_and_claim(
        _LoopSession(),  # type: ignore[arg-type]
        ledger,
        dungeon="实战锻炼",
        effective_budget=60,
        unit_cost=30,
        prefer_double=True,
        max_rounds=2,
        max_ticks_per_round=10,
        tick_sleep_s=0.0,
    )
    assert res["status"] == "OK"
    assert res["stamina_spent"] == 60
    assert res["rounds_claimed"] == 1
    assert "click:进入历练" in events
    assert "seize" in events
    assert "lock" in events
    assert any(e.startswith("attack:") for e in events)
    assert "click:获取2倍奖励" in events
    assert events.index("click:进入历练") < events.index("seize") < events.index("click:获取2倍奖励")
