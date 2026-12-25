from pathlib import Path

import numpy as np

from bettersp.actuator import SilverPalaceSession
from bettersp.audit import AuditLogger
from bettersp.fast_tasks import clear_stamina
from bettersp.perception import OcrBox, PageClassifier, find_dungeon_card_go_button
from bettersp.safety import DailyLedger


def _box(mark_id: int, text: str, cx: int, cy: int, w: int = 80, h: int = 24, sw: int = 1152, sh: int = 720) -> OcrBox:
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.98,
        bbox=(cx - w // 2, cy - h // 2, w, h),
        center=(cx, cy),
        norm_center=(round(cx / sw, 4), round(cy / sh, 4)),
    )


class _FakeJob:
    def __init__(self, ok: bool = True):
        self.succeeded = ok

    def wait(self):
        return self


class _ScriptedController:
    def __init__(self, frames: list[np.ndarray]):
        self.frames = frames
        self.idx = 0
        self.cached_image = frames[0]
        self.clicks: list[tuple[int, int]] = []
        self._pending_xy: tuple[int, int] = (0, 0)

    def _advance(self) -> None:
        if self.idx < len(self.frames) - 1:
            self.idx += 1
            self.cached_image = self.frames[self.idx]

    def post_screencap(self):
        self.cached_image = self.frames[self.idx]
        return _FakeJob(True)

    def post_touch_down(self, x: int, y: int, contact: int = 0):
        self._pending_xy = (x, y)
        return _FakeJob(True)

    def post_touch_up(self, contact: int = 0):
        self.clicks.append(self._pending_xy)
        self._advance()
        return _FakeJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_scroll(self, dx: int, dy: int):
        self._advance()
        return _FakeJob(True)

    def post_click_key(self, vk: int):
        self._advance()
        return _FakeJob(True)


class _StubOcr:
    def __init__(self, mapping: dict[int, list[OcrBox]]):
        self.mapping = mapping

    def recognize(self, image: np.ndarray, region_norm=None, min_score=0.35):
        return self.mapping.get(int(image[0, 0, 0]), [])


def _mk_frame(marker: int, fill: int) -> np.ndarray:
    arr = np.full((720, 1152, 3), fill, dtype=np.uint8)
    arr[0, 0, 0] = marker
    return arr


def test_folded_main_world_with_summon_horse_and_grasp_classified_as_main_world():
    boxes = [
        _box(1, "抓取", 1096, 540),
        _box(2, "观察", 1096, 565),
        _box(3, "召唤马匹 V", 1096, 595),
        _box(4, "跳跃", 1096, 620),
        _box(5, "冲刺", 1096, 645),
    ]
    state = PageClassifier.classify(boxes, image_shape=(720, 1152))
    assert state.page_id == "MAIN_WORLD"


def test_mail_screen_with_claim_all_not_misclassified_as_game_menu():
    boxes = [
        _box(1, "邮件", 100, 40),
        _box(2, "背包", 200, 40),
        _box(3, "角色", 300, 40),
        _box(4, "领取全部", 227, 660),
    ]
    state = PageClassifier.classify(boxes, image_shape=(720, 1152))
    assert state.page_id != "GAME_MENU"


def test_find_dungeon_card_go_button_grid_and_row_layouts():
    grid_boxes = [
        _box(1, "实战锻炼", 508, 229),
        _box(2, "动机分析", 760, 229),
        _box(3, "前往", 508, 320),
        _box(4, "前往", 760, 320),
    ]
    b1 = find_dungeon_card_go_button(grid_boxes, "实战锻炼", 1152, 720)
    b2 = find_dungeon_card_go_button(grid_boxes, "动机分析", 1152, 720)
    assert b1 is not None and b1.center == (508, 320)
    assert b2 is not None and b2.center == (760, 320)

    row_boxes = [
        _box(1, "狼王的狩猎", 450, 300),
        _box(2, "前往", 980, 300),
        _box(3, "督察的管制", 450, 400),
        _box(4, "前往", 980, 400),
    ]
    r1 = find_dungeon_card_go_button(row_boxes, "狼王的狩猎", 1152, 720)
    assert r1 is not None and r1.center == (980, 300)


def test_clear_stamina_switches_to_training_tab_at_y_0243_and_clicks_card_go_and_enter(tmp_path: Path, checked_radio):
    f0 = _mk_frame(0, 15)   # F2_ROAM_TODO with 历练 at ny=0.243
    f1 = _mk_frame(1, 50)   # F2_TRAINING_LIST with 日常筹备 + 实战锻炼 + 前往
    f2 = _mk_frame(2, 90)   # F2_TRAINING_LIST after clicking 日常筹备
    f3 = _mk_frame(3, 130)  # DUNGEON_DETAIL_MAP with 快速移动
    f4 = _mk_frame(4, 165)  # Post-click 快速移动 check
    f5 = _mk_frame(5, 195)  # Gate prompt 开启历练
    f6 = _mk_frame(6, 215)  # Detail screen with 进入历练
    f7 = _mk_frame(7, 230)  # Combat screen
    f8 = _mk_frame(8, 180)  # Billing popup: 消耗60获取2倍奖励 + 领取奖励
    f9 = _mk_frame(9, 120)  # After clicking 获取2倍奖励
    f10 = _mk_frame(10, 60) # After clicking 领取奖励
    f11 = _mk_frame(11, 240)# Back on MAIN_WORLD
    checked_radio(f9, 408)
    ctrl = _ScriptedController([f0, f1, f2, f3, f4, f5, f6, f7, f7, f8, f9, f10, f11])
    ocr = _StubOcr(
        {
            0: [_box(1, "城中漫游", 210, 175), _box(2, "历练", 400, 175), _box(3, "待办事项", 110, 40)],
            1: [_box(1, "日常筹备", 210, 289), _box(2, "实战锻炼", 508, 229), _box(3, "动机分析", 760, 229), _box(4, "前往", 508, 320), _box(5, "240/240", 1040, 40)],
            2: [_box(1, "日常筹备", 210, 289), _box(2, "实战锻炼", 508, 229), _box(3, "动机分析", 760, 229), _box(4, "前往", 508, 320), _box(5, "240/240", 1040, 40)],
            3: [_box(1, "实战锻炼", 980, 45), _box(2, "消耗30", 980, 600), _box(3, "快速移动", 980, 660)],
            4: [_box(1, "功能轮盘", 1040, 620)],
            5: [_box(1, "F", 620, 370), _box(2, "开启历练", 720, 370)],
            6: [_box(1, "实战锻炼 二阶", 980, 60), _box(2, "进入历练", 980, 660)],
            7: [_box(1, "锁定", 640, 360)],
            8: [_box(1, "消耗60获取2倍奖励", 560, 408), _box(2, "领取奖励", 680, 510), _box(3, "240/240", 980, 40)],
            9: [_box(1, "消耗60获取2倍奖励", 560, 408), _box(2, "领取奖励", 680, 510), _box(3, "240/240", 980, 40)],
            10: [_box(1, "点击空白", 580, 650), _box(2, "已获得", 580, 180)],
            11: [_box(1, "召唤马匹", 1096, 595), _box(2, "抓取", 1096, 540)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=801,
        controller=ctrl,
        controller_factory=lambda _h, _s, _m, _k: ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = clear_stamina(sess, ledger, dungeon="实战锻炼", budget=60, prefer_double=True, auto_combat=True)
    assert res["status"] == "OK"
    assert res["stamina_spent"] == 60
    assert res["rounds_claimed"] == 1
    assert (400, 175) in ctrl.clicks, f"Expected F2 历练 tab click (400,175), got {ctrl.clicks}"
    assert (508, 320) in ctrl.clicks, f"Expected paired 前往 click (508,320), got {ctrl.clicks}"
    assert (980, 660) in ctrl.clicks, f"Expected 快速移动/进入历练 click (980,660), got {ctrl.clicks}"
