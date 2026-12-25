"""Tests for BetterSP v0.4.0: F2_TRAINING_LIST fix, stuck-screen SoM preservation, and VLM Slow-Brain."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from bettersp.actuator import ActionOutcome, SenseSnapshot, SilverPalaceSession
from bettersp.fast_tasks import clear_stamina, run_daily_suite
from bettersp.perception import OcrBox, PageClassifier, PageState
from bettersp.planner import UserConfig
from bettersp.safety import DailyLedger, SafetyGuard
from bettersp.slow_brain import (
    SlowBrainAgent,
    SlowBrainConfig,
    load_slow_brain_config,
    parse_slow_brain_action,
    save_slow_brain_config,
)


def _box(mark_id: int, text: str, cx: int = 500, cy: int = 360, w: int = 1152, h: int = 720) -> OcrBox:
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.98,
        bbox=(max(0, cx - 30), max(0, cy - 12), 60, 24),
        center=(cx, cy),
        norm_center=(cx / w, cy / h),
    )


class _DummyJob:
    def __init__(self, succeeded: bool = True, image: np.ndarray | None = None) -> None:
        self.succeeded = succeeded
        self._image = image

    def wait(self) -> _DummyJob:
        return self

    def get(self) -> np.ndarray | None:
        return self._image


class _DummyController:
    def __init__(self, width: int = 1152, height: int = 720) -> None:
        self.width = width
        self.height = height
        self._step = 0
        self.clicks: list[tuple[int, int]] = []
        self.keys: list[int] = []

    def _frame(self) -> np.ndarray:
        self._step += 1
        img = np.full((self.height, self.width, 3), (self._step * 27) % 250, dtype=np.uint8)
        return img

    def post_connection(self) -> _DummyJob:
        return _DummyJob(True)

    def post_screencap(self) -> _DummyJob:
        return _DummyJob(True, self._frame())

    def post_click(self, x: int, y: int) -> _DummyJob:
        self.clicks.append((x, y))
        return _DummyJob(True)

    def post_touch_down(self, x: int, y: int, contact: int = 0, pressure: int = 1) -> _DummyJob:
        self.clicks.append((x, y))
        return _DummyJob(True)

    def post_touch_up(self, contact: int = 0) -> _DummyJob:
        return _DummyJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0) -> _DummyJob:
        return _DummyJob(True)

    def post_click_key(self, vk: int) -> _DummyJob:
        self.keys.append(vk)
        return _DummyJob(True)

    def post_key_down(self, vk: int) -> _DummyJob:
        return _DummyJob(True)

    def post_key_up(self, vk: int) -> _DummyJob:
        return _DummyJob(True)

    def post_scroll(self, dx: int, dy: int) -> _DummyJob:
        return _DummyJob(True)

    def set_screenshot_target_short_side(self, side: int) -> None:
        pass


class _ScriptedOcrEngine:
    def __init__(self, frames: list[list[OcrBox]]) -> None:
        self._frames = frames
        self._idx = 0

    def recognize(self, image: np.ndarray, region_norm: Any = None) -> list[OcrBox]:
        if not self._frames:
            return []
        cur = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return cur


def test_f2_training_list_on_other_categories_not_misclassified_as_roam() -> None:
    # Real bug from 2026-12-24 00:19:26: top tab bar still says 城中漫游 & 历练,
    # while OCR misses 动机分析/资金筹集 or opens another category tab.
    boxes_only_group = [
        _box(1, "城中漫游", 220, 178),
        _box(2, "历练", 398, 178),
        _box(3, "潜质探索", 160, 260),
        _box(4, "燃烧实验", 480, 300),
        _box(5, "前往", 480, 480),
        _box(6, "180/240", 980, 80),
    ]
    state = PageClassifier.classify(boxes_only_group)
    assert state.page_id == "F2_TRAINING_LIST"

    # Also when OCR drops the category label and only catches 实战锻炼 + 前往 + top tabs
    boxes_partial_daily = [
        _box(1, "城中漫游", 220, 178),
        _box(2, "历练", 398, 178),
        _box(3, "实战锻炼", 500, 260),
        _box(4, "前往", 500, 470),
    ]
    state2 = PageClassifier.classify(boxes_partial_daily)
    assert state2.page_id == "F2_TRAINING_LIST"

    # Genuine F2_ROAM_TODO must still classify as F2_ROAM_TODO
    roam_boxes = [
        _box(1, "城中漫游", 220, 178),
        _box(2, "历练", 398, 178),
        _box(3, "待办事项", 180, 260),
        _box(4, "活跃", 260, 380),
        _box(5, "领取", 860, 420),
    ]
    assert PageClassifier.classify(roam_boxes).page_id == "F2_ROAM_TODO"


def test_slow_brain_config_never_exposes_api_key_in_public_dict(tmp_path: Path) -> None:
    secret = "sk-test-super-secret-value-999"
    cfg = SlowBrainConfig(
        enabled=True,
        base_url="http://127.0.0.1:11434/v1",
        model="qwen2.5-vl:7b",
        api_key=secret,
        max_takeover_steps=5,
        timeout_s=20.0,
    )
    assert cfg.is_ready() is True
    pub = cfg.to_public_dict()
    assert pub["api_key_set"] is True
    assert "api_key" not in pub
    assert secret not in json.dumps(pub)

    cfg_path = tmp_path / "slow_brain.json"
    save_slow_brain_config(cfg, path=cfg_path)
    loaded = load_slow_brain_config(path=cfg_path)
    assert loaded.api_key == secret
    assert loaded.model == "qwen2.5-vl:7b"
    assert loaded.max_takeover_steps == 5


def test_parse_slow_brain_action_handles_code_fence() -> None:
    parsed = parse_slow_brain_action('```json\n{"action":"click_mark","mark_id":7,"reason":"点前往"}\n```')
    assert parsed == {"action": "click_mark", "mark_id": 7, "reason": "点前往"}


def test_slow_brain_agent_takes_over_clicks_mark_and_resolves(tmp_path: Path) -> None:
    ctrl = _DummyController()
    frames = [
        [_box(1, "未知弹窗", 500, 260), _box(2, "知道了", 500, 460)],
        [_box(1, "功能轮盘", 980, 620), _box(2, "召唤马匹", 120, 620)],
    ]
    session = SilverPalaceSession(
        controller=ctrl,
        ocr_engine=_ScriptedOcrEngine(frames),
        safety_guard=SafetyGuard(),
        settle_seconds=0.0,
        delta_threshold=1.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    responses = [
        '{"action":"click_mark","mark_id":2,"reason":"关闭安全提示"}',
        '{"action":"done","reason":"已回到大世界"}',
    ]
    seen_payloads: list[dict[str, Any]] = []

    def _fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float) -> dict[str, Any]:
        seen_payloads.append(payload)
        assert url == "http://127.0.0.1:11434/v1/chat/completions"
        content = responses.pop(0)
        return {"choices": [{"message": {"content": content}}]}

    agent = SlowBrainAgent(
        SlowBrainConfig(enabled=True, base_url="http://127.0.0.1:11434/v1", model="dummy-vl"),
        transport_fn=_fake_transport,
    )
    res = agent.takeover(session, ledger, goal="恢复到主界面")
    assert res["status"] == "RESOLVED"
    assert ctrl.clicks == [(500, 460)]
    assert len(seen_payloads) == 2


def test_slow_brain_agent_still_blocked_by_safety_guard(tmp_path: Path) -> None:
    ctrl = _DummyController()
    frames = [
        [_box(1, "购买等级", 600, 420)],
    ]
    session = SilverPalaceSession(
        controller=ctrl,
        ocr_engine=_ScriptedOcrEngine(frames),
        safety_guard=SafetyGuard(),
        settle_seconds=0.0,
        delta_threshold=1.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")

    def _fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float) -> dict[str, Any]:
        return {"choices": [{"message": {"content": '{"action":"click_mark","mark_id":1,"reason":"误点付费"}'}}]}

    agent = SlowBrainAgent(
        SlowBrainConfig(enabled=True, base_url="http://127.0.0.1:11434/v1", model="dummy-vl"),
        transport_fn=_fake_transport,
    )
    res = agent.takeover(session, ledger, goal="处理弹窗")
    assert res["status"] == "NEEDS_SLOW_BRAIN_TAKEOVER"
    assert "SafetyGuard" in res["reason"]
    assert ctrl.clicks == []


def test_clear_stamina_preserves_stuck_som_before_escape(tmp_path: Path) -> None:
    class _FakeSession:
        def __init__(self) -> None:
            self.settle_seconds = 0.0
            self.stop_controller = type("_S", (), {"check": lambda self: None})()
            self.escaped = False
            self.sense_calls = 0

        def sense(self, annotate: bool = False, region_norm: Any = None) -> SenseSnapshot:
            self.sense_calls += 1
            img = np.zeros((720, 1152, 3), dtype=np.uint8)
            if self.escaped:
                return SenseSnapshot(
                    image=img,
                    width=1152,
                    height=720,
                    ocr_boxes=[_box(1, "功能轮盘")],
                    page_state=PageState("MAIN_WORLD", 0.9, ["功能轮盘"], []),
                )
            return SenseSnapshot(
                image=img,
                width=1152,
                height=720,
                ocr_boxes=[_box(1, "卡住的详情页"), _box(2, "消耗", 400, 400)],
                page_state=PageState("DUNGEON_DETAIL_MAP", 0.9, ["消耗"], []),
            )

        def click_text(self, text: str, **kwargs: Any) -> ActionOutcome:
            return ActionOutcome(False, f"click_text({text})", "PostMessage", 0.0, reason="not found")

        def press_key(self, key: str, **kwargs: Any) -> ActionOutcome:
            self.escaped = True
            return ActionOutcome(True, f"key({key})", "PostMessage", 20.0)

        def release_all_inputs(self) -> None:
            pass

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    fake = _FakeSession()
    res = clear_stamina(fake, ledger, dungeon="实战锻炼", budget=60, auto_combat=False)  # type: ignore[arg-type]
    assert res["status"] == "NEEDS_SLOW_BRAIN_TAKEOVER"
    # Takeover payload must reflect DUNGEON_DETAIL_MAP BEFORE escaping to MAIN_WORLD!
    assert res["takeover_payload"]["page"]["page_id"] == "DUNGEON_DETAIL_MAP"


def test_run_daily_suite_auto_invokes_slow_brain_and_recovers(tmp_path: Path, monkeypatch: Any) -> None:
    import bettersp.fast_tasks as ft

    attempts = {"estate": 0}
    takeover_called = {"count": 0}

    def _fake_estate(session: Any, ledger: Any) -> dict[str, Any]:
        attempts["estate"] += 1
        if attempts["estate"] == 1:
            return {"task": "claim_estate_and_dispatch", "status": "NEEDS_SLOW_BRAIN_TAKEOVER", "reason": "popup"}
        return {"task": "claim_estate_and_dispatch", "status": "OK"}

    monkeypatch.setattr(ft, "claim_estate_and_dispatch", _fake_estate)

    class _FakeSlowBrain:
        requests_made = 0
        config = SlowBrainConfig()

        def takeover(self, session: Any, ledger: Any, *, goal: str, reason: str = "", max_steps: int = 6) -> dict[str, Any]:
            takeover_called["count"] += 1
            return {"status": "RESOLVED", "final_page": "MAIN_WORLD", "steps": []}

    class _StubSession:
        def __init__(self) -> None:
            self.stop_controller = type("_S", (), {"reset": lambda self: None, "check": lambda self: None})()

        def release_all_inputs(self) -> None:
            pass

    cfg = UserConfig(
        auto_launch=False,
        claim_monthly_and_mail=False,
        verify_simplified_combat=False,
        clear_stamina=False,
        claim_estate_and_dispatch=True,
        claim_roam_and_pass=False,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    suite = run_daily_suite(
        _StubSession(),  # type: ignore[arg-type]
        ledger,
        config=cfg,
        slow_brain=_FakeSlowBrain(),  # type: ignore[arg-type]
    )
    assert takeover_called["count"] == 1
    assert attempts["estate"] == 2
    assert suite["status"] == "OK"
