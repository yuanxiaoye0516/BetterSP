"""Regressions from the live 16:10 client, with synthetic readings only."""

from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from bettersp.combat import _claim_option, reward_marker_step
from bettersp.launcher import classify_startup_screen
from bettersp.perception import OcrBox, checked_reward_row, mail_claim_disabled, read_roam_progress


def box(text, x=570, y=620):
    return OcrBox(1, text, .99, (x-25, y-10, 50, 20), (x, y), (x/1152, y/720))


@pytest.mark.parametrize("message", ["正在检查资源完整性", "编译着色器，请耐心等待"])
def test_startup_busy_never_escapes_or_clicks(message):
    result = classify_startup_screen([box("适龄提示"), box(message), box("47.72%"), box("CLICK TO START")])
    assert result["stage"] == "LOADING" and result["action"] == "wait"


def test_split_animated_title():
    marks = [box("登出"), box("公告"), box("CLICKTO", 521, 493), box("STAR", 644, 493)]
    assert classify_startup_screen(marks)["stage"] == "CLICK_TO_ENTER"
    assert classify_startup_screen(marks[2:])["action"] == "wait"


@pytest.mark.parametrize(("price", "expected"), [
    ("消耗 x60 获取2倍奖励", True), ("消耗×60取2倍奖励", True),
    ("消耗x600获取2倍奖励", False), ("消耗x60获取奖励", False),
    ("消耗晶钻x60获取2倍奖励", False), ("消耗x30获取2倍奖励", False),
])
def test_exact_live_claim_price(price, expected):
    assert bool(_claim_option([box(price)], 2, 60)) == expected


def test_selected_live_radio_requires_dot():
    frame = np.full((720, 1152, 3), 82, np.uint8)
    yy, xx = np.ogrid[:720, :1152]
    d = np.hypot(xx-788, yy-403)
    frame[d < 9] = 230
    frame[d < 6] = 12
    rows = [box("消耗x30获取奖励", 481, 323), box("消耗x60取2倍奖励", 491, 403)]
    assert checked_reward_row(frame, rows) is None
    frame[d < 3] = 218
    assert checked_reward_row(frame, rows) == rows[1]


def test_world_motion_follows_edge_then_backs_up():
    assert [reward_marker_step(p, 1152, 720) for p in
            ((158, 320), (982, 278), (736, 134), (155, 370))] == ["A", "D", "S", "S"]


def test_mail_requires_dim_label_and_mail_anchors():
    frame = np.full((720, 1152, 3), 37, np.uint8)
    labels = [box("领取全部", 228, 660), box("邮件附件", 405, 540)]
    frame[656:663, 235:248] = 119
    assert mail_claim_disabled(frame, labels)
    assert not mail_claim_disabled(frame, labels[:1])
    frame[655:665, 230:246] = 234
    assert not mail_claim_disabled(frame, labels)


def test_live_score_can_exceed_last_tier_and_only_ticks_count():
    image = np.full((720, 1152, 3), 48, np.uint8)
    labels = [box(str(tier), 242, round(500 - 2.6*tier)) for tier in range(20, 101, 20)]
    labels.append(box("260", 225, 524))
    assert read_roam_progress(image, labels) == (260, [])
    for y in (241, 293, 345, 397, 449):
        cv2.polylines(image, [np.int32([(188, y-1), (194, y+5), (206, y-6)])],
                      False, (205, 200, 193), 2, cv2.LINE_AA)
    assert read_roam_progress(image, labels) == (260, [20, 40, 60, 80, 100])
    cv2.circle(image, (211, 229), 4, (10, 15, 255), -1)
    assert read_roam_progress(image, labels) == (260, [20, 40, 60, 80])
    assert read_roam_progress(image, labels[:-1]) == (None, [])


def test_centered_marker_near_or_far_should_approach():
    assert reward_marker_step((584, 243), 1152, 720) == "W"
    assert reward_marker_step((521, 120), 1152, 720, (515, 230)) == "W"
    assert reward_marker_step((521, 120), 1152, 720, (190, 380)) == "S"


def test_field_step_is_limited_and_requires_live_world(monkeypatch):
    from bettersp import server

    session = Mock()
    monkeypatch.setattr(server, "_session", session)
    for args in ({"action": "F"}, {"action": "W", "duration_ms": 9999},
                 {"action": "turn", "dy": 170}, {"action": "turn", "dx": -301}):
        assert server.sp_field_step(**args)["blocked"]
    session.sense.assert_not_called()
    snap = SimpleNamespace(page_state=SimpleNamespace(page_id="GAME_MENU"), ocr_boxes=[])
    session.sense.return_value = snap
    assert server.sp_field_step("W")["blocked"]
    snap.page_state.page_id = "MAIN_WORLD"
    assert server.sp_field_step("turn")["blocked"]
    snap.ocr_boxes.append(box("功能轮盘", 1080, 692))
    assert server.sp_field_step("grab")["blocked"]
    session.verified_click.assert_not_called()
    server.sp_field_step("D", duration_ms=270)
    session.hold_key.assert_called_once_with("D", duration_s=.27)
    snap.ocr_boxes.append(box("观察", 1090, 570))
    snap.width, snap.height = 1152, 720
    server.sp_field_step("observe")
    session.verified_click.assert_called_once_with(
        576, 360, button=1, label="观察", duration_ms=300, verify_delta=False, allow_escalate=False
    )


def test_stop_during_mouse_down_always_releases():
    from bettersp.actuator import SilverPalaceSession
    from bettersp.stop_signal import EmergencyStopError, StopController

    stop = StopController()
    controller = Mock()
    session = SilverPalaceSession(controller=controller, stop_controller=stop)
    stop.request_stop("STOPPED_BY_USER_F8")
    with pytest.raises(EmergencyStopError):
        session._raw_click(576, 360, duration_ms=800)
    controller.post_touch_up.assert_called_once_with(contact=0)


def test_estate_first_dispatch_verifies_both_badges_and_receipt(tmp_path):
    from collections import deque
    from bettersp.actuator import ActionOutcome
    from bettersp.fast_tasks import claim_estate_and_dispatch
    from bettersp.safety import DailyLedger

    def snap(*labels, page="ESTATE"):
        return SimpleNamespace(page_state=SimpleNamespace(page_id=page), ocr_boxes=list(labels),
                               width=1152, height=720)
    team = [box("请选择参与角色"), box("12小时"), box("协助小队"), box("开始协助", 967, 650),
            box("Lv.20", 127, 225), box("Lv.1", 234, 225), box("Lv.1", 340, 225)]
    frames = deque([
        snap(box("协助总览"), box("协助", 110, 132), box("协助", 1017, 191)),
        snap(*team), snap(*team, box("1", 256, 150)), snap(*team, box("1", 256, 150), box("2", 360, 150)),
        snap(box("召回"), box("1/1")), snap(page="MAIN_WORLD"),
    ])
    session = Mock(settle_seconds=0)
    session.sense.side_effect = lambda **kw: frames.popleft()
    session.verified_click.return_value = ActionOutcome(True, "click", "mock", 0)
    ledger = DailyLedger(tmp_path / "ledger.json")
    assert claim_estate_and_dispatch(session, ledger)["status"] == "OK"
    assert [item.args[0] for item in session.verified_click.call_args_list] == [1017, 234, 340, 967]
    assert "estate_dispatch" in ledger.summary()["completed_tasks"]
