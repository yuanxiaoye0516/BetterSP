from pathlib import Path

import numpy as np

from bettersp.actuator import SilverPalaceSession
from bettersp.audit import AuditLogger
from bettersp.launcher import ensure_game_entered
from bettersp.perception import OcrBox, PageClassifier, locate_menu_icon
from bettersp.safety import DailyLedger
from bettersp.unstuck import escape_to_world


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
        self.keys: list[int] = []

    def _advance(self) -> None:
        if self.idx < len(self.frames) - 1:
            self.idx += 1
            self.cached_image = self.frames[self.idx]

    def post_screencap(self):
        self.cached_image = self.frames[self.idx]
        return _FakeJob(True)

    def post_touch_down(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_touch_up(self, contact: int = 0):
        self._advance()
        return _FakeJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_scroll(self, dx: int, dy: int):
        self._advance()
        return _FakeJob(True)

    def post_click_key(self, vk: int):
        self.keys.append(vk)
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


def _real_game_menu_boxes() -> list[OcrBox]:
    return [
        _box(1, "危情等级", 771, 176),
        _box(2, "城中大事", 270, 323),
        _box(3, "待办事项", 334, 323),
        _box(4, "角色", 400, 323),
        _box(5, "搭档", 467, 323),
        _box(6, "商城", 749, 323),
        _box(7, "破幕", 812, 323),
        _box(8, "侦探行令", 879, 324),
        _box(9, "地图", 949, 323),
        _box(10, "地产", 812, 393),
    ]


def test_real_game_menu_classified_as_game_menu_not_detective_pass():
    boxes = _real_game_menu_boxes()
    state = PageClassifier.classify(boxes, image_shape=(720, 1152))
    assert state.page_id == "GAME_MENU"


def test_real_settings_graphics_tab_classified_as_settings():
    boxes = [
        _box(1, "当前设备负载：", 73, 83),
        _box(2, "图像质量", 69, 165),
        _box(3, "显示模式", 71, 224),
        _box(4, "分辨率", 64, 284),
        _box(5, "帧率", 56, 495),
        _box(6, "垂直同步", 71, 553),
    ]
    state = PageClassifier.classify(boxes, image_shape=(720, 1152))
    assert state.page_id == "SETTINGS"


def test_locate_menu_icon_finds_mail_and_settings_and_prefers_literal():
    boxes = _real_game_menu_boxes()
    mail_pt = locate_menu_icon(boxes, 1152, 720, "GAME_MENU", "mail")
    settings_pt = locate_menu_icon(boxes, 1152, 720, "GAME_MENU", "settings")
    assert mail_pt is not None and 830 <= mail_pt[0] <= 860 and 220 <= mail_pt[1] <= 245
    assert settings_pt is not None and 920 <= settings_pt[0] <= 950 and 220 <= settings_pt[1] <= 245

    lit_boxes = [*boxes, _box(11, "邮件", 200, 200)]
    assert locate_menu_icon(lit_boxes, 1152, 720, "GAME_MENU", "mail") == (200, 200)


def test_ensure_game_entered_recovers_from_settings_immediately(tmp_path: Path):
    f0 = _mk_frame(0, 20)   # SETTINGS
    f1 = _mk_frame(1, 180)  # MAIN_WORLD
    ctrl = _ScriptedController([f0, f1])
    ocr = _StubOcr(
        {
            0: [_box(1, "图像质量", 69, 165), _box(2, "分辨率", 64, 284)],
            1: [_box(1, "功能轮盘", 1040, 620)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=701,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    res = ensure_game_entered(sess, DailyLedger(path=tmp_path / "ledger.json"), timeout_s=10.0, poll_s=0.0)
    assert res["status"] == "OK"
    assert res["recovered_from"] == "SETTINGS"


def test_ensure_game_entered_fast_fails_on_dialogue(tmp_path: Path):
    f0 = _mk_frame(0, 40)
    ctrl = _ScriptedController([f0])
    ocr = _StubOcr(
        {
            0: [
                _box(1, "法索·医生：", 345, 607),
                _box(2, "他们跟我说，霍华德是心脏病发作死亡的", 617, 607),
                _box(3, "作为他曾经的医生我不信任这个说法", 563, 627),
            ]
        }
    )
    sess = SilverPalaceSession(
        hwnd=702,
        controller=ctrl,
        controller_factory=lambda _h, _s, _m, _k: ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    res = ensure_game_entered(sess, DailyLedger(path=tmp_path / "ledger.json"), timeout_s=180.0, poll_s=0.0)
    assert res["status"] == "NEEDS_SLOW_BRAIN_TAKEOVER"
    assert Path(res["takeover_payload"]["som_image_path"]).is_file()


def test_escape_to_world_waits_past_transient_fade_without_double_esc():
    f0 = _mk_frame(0, 20)   # GAME_MENU
    f1 = _mk_frame(1, 160)  # Transient 2-mark fade right after ESC
    f2 = _mk_frame(2, 220)  # MAIN_WORLD settled
    # Custom controller where fade-in resolves on the 2nd sense call after ESC
    class _FadeController(_ScriptedController):
        def __init__(self):
            super().__init__([f0, f1, f2])
            self.f1_reads = 0

        def post_screencap(self):
            if self.idx == 1:
                self.f1_reads += 1
                if self.f1_reads >= 2:
                    self.idx = 2
            self.cached_image = self.frames[self.idx]
            return _FakeJob(True)

    ctrl = _FadeController()
    ocr = _StubOcr(
        {
            0: _real_game_menu_boxes(),
            1: [_box(1, " loading ", 500, 360), _box(2, "·", 520, 360)],
            2: [_box(1, "功能轮盘", 1040, 620)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=703,
        controller=ctrl,
        ocr_engine=ocr,
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    rep = escape_to_world(sess, max_steps=4)
    assert rep.recovered
    assert rep.final_page == "MAIN_WORLD"
    assert ctrl.keys == [0x1B], f"Expected exactly 1 ESC without ping-pong, got {ctrl.keys}"
