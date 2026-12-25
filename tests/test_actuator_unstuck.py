from pathlib import Path
from types import SimpleNamespace

import numpy as np

from bettersp.actuator import SilverPalaceSession
from bettersp.perception import OcrBox
from bettersp.unstuck import escape_to_world


class _FakeJob:
    def __init__(self, ok: bool = True):
        self.succeeded = ok

    def wait(self):
        return self


class _FakeController:
    def __init__(self, frames: list[np.ndarray], mode: str):
        self.frames = frames
        self.mode = mode
        self.idx = 0
        self.cached_image = frames[0]
        self.actions: list[str] = []

    def post_screencap(self):
        self.cached_image = self.frames[min(self.idx, len(self.frames) - 1)]
        return _FakeJob(True)

    def _advance_if_effective(self, kind: str):
        self.actions.append(f"{self.mode}:{kind}")
        # Simulate UE5 ignoring background PostMessage!
        if self.mode != "PostMessage":
            self.idx = min(self.idx + 1, len(self.frames) - 1)
            self.cached_image = self.frames[self.idx]

    def post_touch_down(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_touch_up(self, contact: int = 0):
        self._advance_if_effective("click")
        return _FakeJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0):
        return _FakeJob(True)

    def post_scroll(self, dx: int, dy: int):
        self._advance_if_effective("scroll")
        return _FakeJob(True)

    def post_click_key(self, vk: int):
        self._advance_if_effective(f"key({vk})")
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


def test_verified_click_escalates_from_postmessage():
    f0 = _mk_frame(0, 20)
    f1 = _mk_frame(1, 180)
    frames = [f0, f1]
    created_modes: list[str] = []
    shared_ctrl = _FakeController(frames, "PostMessage")

    def factory(hwnd, sc, mouse, kb):
        created_modes.append(mouse)
        shared_ctrl.mode = mouse
        return shared_ctrl

    ocr = _StubOcr(
        {
            0: [_box(1, "实战锻炼", 300, 300)],
            1: [_box(1, "前往", 800, 500)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=123,
        controller=shared_ctrl,
        controller_factory=factory,
        ocr_engine=ocr,
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    sess.sense(annotate=False)
    outcome = sess.click_mark(1)
    assert outcome.ok
    assert outcome.escalated
    assert outcome.method_used == "PostMessageWithCursorPos"
    assert "PostMessageWithCursorPos" in created_modes


def test_escape_to_world_recovers_from_detail_page():
    f0 = _mk_frame(0, 30)  # DUNGEON_DETAIL_MAP
    f1 = _mk_frame(1, 120)  # F2_ROAM_TODO
    f2 = _mk_frame(2, 220)  # MAIN_WORLD
    frames = [f0, f1, f2]
    shared_ctrl = _FakeController(frames, "PostMessage")

    def factory(hwnd, sc, mouse, kb):
        shared_ctrl.mode = kb
        return shared_ctrl

    ocr = _StubOcr(
        {
            0: [_box(1, "实战锻炼", 300, 200), _box(2, "前往", 800, 500)],
            1: [_box(1, "城中漫游", 120, 60), _box(2, "历练", 400, 60)],
            2: [_box(1, "功能轮盘", 100, 620), _box(2, "F2", 1100, 40)],
        }
    )
    sess = SilverPalaceSession(
        hwnd=456,
        controller=shared_ctrl,
        controller_factory=factory,
        ocr_engine=ocr,
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    rep = escape_to_world(sess, max_steps=5)
    assert rep.recovered
    assert rep.status == "RECOVERED"
    assert rep.final_page == "MAIN_WORLD"


def test_escape_to_world_escalates_to_slow_brain_when_stuck(tmp_path: Path):
    f0 = _mk_frame(0, 30)
    shared_ctrl = _FakeController([f0], "PostMessage")

    def factory(hwnd, sc, mouse, kb):
        shared_ctrl.mode = kb
        return shared_ctrl

    ocr = _StubOcr({0: [_box(1, "神秘新活动", 500, 200)]})
    sess = SilverPalaceSession(
        hwnd=789,
        controller=shared_ctrl,
        controller_factory=factory,
        ocr_engine=ocr,
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    rep = escape_to_world(sess, max_steps=4)
    assert not rep.recovered
    assert rep.status == "NEEDS_SLOW_BRAIN_TAKEOVER"
    assert rep.takeover_payload is not None
    assert rep.takeover_payload["som_image_path"]
    assert Path(rep.takeover_payload["som_image_path"]).is_file()
