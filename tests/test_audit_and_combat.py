from pathlib import Path

import numpy as np

from bettersp.actuator import SilverPalaceSession
from bettersp.audit import AuditLogger
from bettersp.combat import ensure_simplified_combat, run_dungeon_combat_and_claim
from bettersp.perception import OcrBox
from bettersp.safety import DailyLedger


class _FakeJob:
    def __init__(self, ok: bool = True):
        self.succeeded = ok

    def wait(self):
        return self


class _ScriptedController:
    """Fake Win32 controller advancing through a scripted sequence of frames."""

    def __init__(self, frames: list[np.ndarray]):
        self.frames = frames
        self.idx = 0
        self.cached_image = frames[0]
        self.events: list[str] = []

    def _advance(self, label: str) -> None:
        self.events.append(label)
        if self.idx < len(self.frames) - 1:
            self.idx += 1
            self.cached_image = self.frames[self.idx]

    def post_screencap(self):
        self.cached_image = self.frames[self.idx]
        return _FakeJob(True)

    def post_touch_down(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_touch_up(self, contact: int = 0):
        self._advance("click")
        return _FakeJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_scroll(self, dx: int, dy: int):
        self._advance("scroll")
        return _FakeJob(True)

    def post_click_key(self, vk: int):
        self._advance(f"key({vk})")
        return _FakeJob(True)


class _StubOcr:
    def __init__(self, mapping: dict[int, list[OcrBox]]):
        self.mapping = mapping

    def recognize(self, image: np.ndarray, region_norm=None, min_score=0.35):
        marker = int(image[0, 0, 0])
        return self.mapping.get(marker, [])


def _mk_frame(marker: int, fill: int) -> np.ndarray:
    arr = np.full((720, 1280, 3), fill, dtype=np.uint8)
    arr[0, 0, 0] = marker
    return arr


def _box(mark_id: int, text: str, x: int, y: int, w: int = 120, h: int = 40) -> OcrBox:
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.99,
        bbox=(x, y, w, h),
        center=(x + w // 2, y + h // 2),
        norm_center=((x + w // 2) / 1280.0, (y + h // 2) / 720.0),
    )


def test_audit_logger_redacts_uid_and_secrets(tmp_path: Path):
    audit = AuditLogger(log_dir=tmp_path)
    audit.record("sense", note="UID:1234567890 token=super_secret_val")
    audit.record("action", ok=True, action="click(100,200)", method_used="PostMessage")

    all_entries = audit.tail(limit=10)
    assert len(all_entries) == 2
    assert "1234567890" not in all_entries[0]["note"]
    assert "super_secret_val" not in all_entries[0]["note"]
    assert "UID:[REDACTED]" in all_entries[0]["note"]
    assert "token=[REDACTED]" in all_entries[0]["note"]

    only_actions = audit.tail(limit=10, kind="action")
    assert len(only_actions) == 1
    assert only_actions[0]["kind"] == "action"


def test_session_emits_audit_entries_when_attached(tmp_path: Path):
    f0 = _mk_frame(0, 25)
    f1 = _mk_frame(1, 180)
    ctrl = _ScriptedController([f0, f1])
    audit = AuditLogger(log_dir=tmp_path)
    ocr = _StubOcr({0: [_box(1, "实战锻炼", 300, 300)], 1: [_box(1, "前往", 800, 500)]})

    sess = SilverPalaceSession(
        hwnd=101,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=audit,
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    sess.sense(annotate=False)
    outcome = sess.click_mark(1)
    assert outcome.ok

    entries = audit.tail(limit=10)
    kinds = [e["kind"] for e in entries]
    assert "sense" in kinds
    assert "action" in kinds


def test_ensure_simplified_combat_roundtrip(tmp_path: Path):
    f0 = _mk_frame(0, 20)   # MAIN_WORLD
    f1 = _mk_frame(1, 80)   # GAME_MENU
    f2 = _mk_frame(2, 140)  # SETTINGS
    f3 = _mk_frame(3, 200)  # SETTINGS after clicking 简化模式
    f4 = _mk_frame(4, 240)  # MAIN_WORLD after ESC
    ctrl = _ScriptedController([f0, f1, f2, f3, f4])
    ocr = _StubOcr(
        {
            0: [_box(1, "功能轮盘", 80, 620), _box(2, "F2", 1100, 40)],
            1: [_box(1, "菜单", 100, 60), _box(2, "邮件", 200, 200), _box(3, "设置", 200, 300)],
            2: [_box(1, "操作模式", 160, 180), _box(2, "简化模式", 720, 180)],
            3: [_box(1, "操作模式", 160, 180), _box(2, "简化模式", 720, 180)],
            4: [_box(1, "功能轮盘", 80, 620), _box(2, "F2", 1100, 40)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=202,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = ensure_simplified_combat(sess, ledger)
    assert res["status"] == "OK"
    assert res["recovery"]["final_page"] == "MAIN_WORLD"
    assert any(ev["kind"] == "simplified_combat_verified" for ev in ledger.summary()["events"])


def test_dungeon_combat_double_claim_and_ledger_billing(tmp_path: Path, checked_radio):
    f0 = _mk_frame(0, 30)   # IN_COMBAT
    f1 = _mk_frame(1, 100)  # REWARD_SETTLEMENT with 双倍 & 领取奖励
    f2 = _mk_frame(2, 170)  # After clicking 双倍 (stays on settlement)
    f3 = _mk_frame(3, 210)  # After clicking 领取奖励 (click 退出/ESC)
    f4 = _mk_frame(4, 245)  # Back on MAIN_WORLD
    checked_radio(f2, 360)
    ctrl = _ScriptedController([f0, f0, f1, f2, f3, f4])
    ocr = _StubOcr(
        {
            0: [_box(1, "锁定", 640, 360)],
            1: [
                _box(1, "挑战成功", 540, 120),
                _box(2, "消耗60获取2倍奖励", 640, 340),
                _box(4, "240/240", 900, 50),
                _box(3, "领取奖励", 640, 500),
            ],
            2: [
                _box(1, "挑战成功", 540, 120),
                _box(2, "消耗60获取2倍奖励", 640, 340),
                _box(4, "240/240", 900, 50),
                _box(3, "领取奖励", 640, 500),
            ],
            3: [_box(1, "点击空白", 640, 620), _box(2, "已获得", 640, 200)],
            4: [_box(1, "功能轮盘", 80, 620), _box(2, "F2", 1100, 40)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=303,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    ledger.set_budget(60)
    res = run_dungeon_combat_and_claim(
        sess,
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
    assert res["rounds_claimed"] == 1
    assert res["stamina_spent"] == 60
    assert res["remaining_budget"] == 0
    assert ledger.summary()["stamina_spent"] == 60
    assert "clear_stamina" in ledger.summary()["completed_tasks"]


def test_dungeon_combat_stops_safely_on_mind_pin(tmp_path: Path):
    f0 = _mk_frame(0, 40)
    ctrl = _ScriptedController([f0])
    ocr = _StubOcr({0: [_box(1, "快速移动到最近的思维图钉", 420, 320)]})
    sess = SilverPalaceSession(
        hwnd=404,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = run_dungeon_combat_and_claim(
        sess,
        ledger,
        dungeon="动机分析",
        effective_budget=60,
        max_ticks_per_round=5,
        tick_sleep_s=0.0,
    )
    assert res["status"] == "NEEDS_SLOW_BRAIN_TAKEOVER"
    assert "思维图钉" in res["reason"]
    assert res["takeover_payload"]["som_image_path"]
    assert Path(res["takeover_payload"]["som_image_path"]).is_file()
