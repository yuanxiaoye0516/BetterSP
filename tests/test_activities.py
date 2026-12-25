from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from bettersp import coffee, hilbert, vine, wake
from bettersp.activities import Halt, Runner, Screen
from bettersp.actuator import SenseSnapshot, SilverPalaceSession
from bettersp.perception import OcrBox, PageState
from bettersp.play_lock import exclusive_play
from bettersp.stop_signal import StopController, EmergencyStopError
from bettersp.vendor import cards, score
from bettersp.vendor.coffee import UI


def screen(*items, page="UNKNOWN_MODAL", image=None):
    boxes = [
        OcrBox(i, t, 0.98, (x - 10, y - 8, 20, 16), (x, y), (x / 1152, y / 720))
        for i, (t, x, y) in enumerate(items)
    ]
    if image is None:
        image = np.zeros((720, 1152, 3), np.uint8)
    return Screen(SenseSnapshot(image, 1152, 720, boxes, PageState(page, 0.9, [], [])))


class Fake:
    settle_seconds = 0

    def __init__(self, *screens):
        self.frames = iter(screens)
        self.posts = []
        self.stop_controller = StopController()

    def sense(self, **kwargs):
        return next(self.frames).snap

    def _wait_held(self, delay):
        assert not delay

    def press_key(self, key, **kwargs):
        self.posts.append(key)
        return SimpleNamespace(ok=True)

    def verified_click(self, x, y, label, **kwargs):
        self.posts.append(label)
        return SimpleNamespace(ok=True)


def test_coffee_locked_from_world_and_ambiguous_prompt():
    f = Fake(
        screen(page="MAIN_WORLD"),
        screen(("城中动向", 271, 394), page="GAME_MENU"),
        screen(("城中动向", 76, 38), ("万能事务", 576, 240)),
        screen(("城中动向", 76, 38), ("万能事务", 94, 46), ("咖啡工坊", 109, 506)),
        screen(("相关活动地点", 89, 93), ("咖啡工坊", 872, 35), ("快速移动", 970, 664)),
        screen(),
        screen(("咖啡工坊", 658, 373), page="MAIN_WORLD"),
        screen(("咖啡工坊", 658, 373), page="MAIN_WORLD"),
        screen(("咖啡工坊", 95, 38), ("日常营业", 106, 73), ("峰值营业", 252, 73)),
        screen(("需要通关经典模式", 985, 635)),
    )
    with pytest.raises(Halt) as caught:
        coffee.run(Runner(f, "coffee"))
    assert caught.value.status == "LOCKED"
    assert f.posts == ["ESC", "城中动向", "万能事务", "咖啡工坊", "快速移动", "F", "峰值营业"]


def test_no_spending_on_reward():
    f = Fake(screen(("消耗：5", 784, 633), ("领取奖励", 784, 664)))
    with pytest.raises(Halt) as caught:
        vine.run(Runner(f, "vine"))
    assert caught.value.status == "AWAITING_REWARD"
    assert not f.posts


@pytest.mark.parametrize("text", ["空闲行程补充", "消耗精力获得住宿激励", "确认购买", "充值"])
def test_activity_modal_blocks(text):
    with pytest.raises(Halt) as caught:
        Runner(Fake(screen((text, 180, 350))), "hotel").read()
    assert caught.value.status == "BLOCKED"


def test_hotel_weekly_panel_crosscheck():
    assert hilbert.points(screen(("希尔伯特旅馆", 109, 47), ("每周积分1700/3000", 250, 249))) == 1700
    assert hilbert.points(screen(("希尔伯特旅馆", 109, 47), ("700/3000", 85, 204))) is None
    panel = screen(
        ("每周报酬", 405, 243),
        ("功绩进度", 963, 491),
        ("1700", 1005, 512),
        ("/3000", 1062, 521),
        ("规则说明", 1014, 39),
    )
    for i in range(3):
        cv2.circle(panel.snap.image, (round(353 + 89.6 * i), 336), 11, (20, 210, 167), -1)
    f = Fake()
    r = Runner(f, "hotel")
    r.metrics["weekly_points"] = 700
    with pytest.raises(Halt):
        hilbert.weekly(r, panel)
    assert not f.posts
    r.metrics["weekly_points"] = 1700
    hilbert.weekly(r, panel)
    assert f.posts == ["关闭周报酬"] and r.metrics["weekly_tiers"] == 3


def test_hotel_unverified_room_never_starts():
    s = screen(
        ("进度", 46, 79),
        ("1/12", 49, 99),
        ("辉煌岁月层级难度", 90, 152),
        ("与目标交互后开启战斗", 94, 184),
        ("开启战斗", 658, 373),
        page="MAIN_WORLD",
    )
    assert hilbert.room_number(s) == 1
    f = Fake()
    with pytest.raises(Halt):
        hilbert.rooms(Runner(f, "hotel"), s, False)
    assert f.posts == []


def test_vine_hand_and_selection():
    assert score.solve("AM AS AF KF JR 9S 8S 5S")[0]["位置"] == [1, 2, 3]
    s = screen(
        ("回合1/10", 1010, 51), ("对方：150", 1080, 92), ("弃牌（4）", 414, 485), ("出牌(4)", 735, 486)
    )
    assert vine.play_button(s).center == (735, 486)
    h = [dict(card=c) for c in "AM AS AF KF JR 9S 8S 5S".split()]
    assert vine.choose(s, h) == ([1, 2, 3], False)
    assert vine.hand_frame(s).shape == (1080, 1920, 3)
    assert vine.read_flat(s) == []
    assert set(cards.TEMPLATES) == set(cards.RANKS)


def test_vine_draw_uses_bounded_slots():
    s = screen(("回合4/10", 1010, 51), ("对方：1000", 1080, 92), ("弃牌(4)", 414, 485), ("出牌(4)", 735, 486))
    h = [dict(card=c) for c in "AM QS 9F KF JR 7S 8S 5R".split()]
    picks, discard = vine.choose(s, h)
    assert discard and 1 <= len(set(picks)) <= 5 and set(picks) <= set(range(1, 9))


def test_coffee_templates_and_empty():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    x, y = UI["beansxy"]
    h, w = UI["beans"].shape[:2]
    frame[y : y + h, x : x + w] = UI["beans"]
    assert coffee.vision.match(frame, "beans") > 0.98
    assert coffee.vision.order(frame, 0) is None
    assert coffee.vision.heat_target(frame) is None
    assert coffee.vision.foam(frame, None) == (None, False)


def test_heat_key_released_on_exception():
    keys = []

    class Ctrl:
        def post_key_down(self, vk):
            keys.append(("down", vk))
            return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True))

        def post_key_up(self, vk):
            keys.append(("up", vk))
            return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True))

    session = SilverPalaceSession(controller=Ctrl())

    def grabbed():
        raise EmergencyStopError()

    session.grab = grabbed
    with pytest.raises(EmergencyStopError):
        session.hold_key("SPACE", until=lambda image: True)
    assert keys == [("down", 32), ("up", 32)]


@pytest.mark.parametrize("at", ["", "07:60", "24:00", "12:00 -arg", "8:35"])
def test_wake_invalid(at):
    with pytest.raises(ValueError):
        wake.schedule("enable", "hotel", at)


def test_wake_no_desktop(monkeypatch):
    logger = SimpleNamespace(record=lambda *a, **kw: events.append(kw))
    events = []
    monkeypatch.setattr(wake, "desktop_ready", lambda: False)
    monkeypatch.setattr(wake, "get_audit_logger", lambda: logger)
    assert wake.main("coffee") == 1
    assert events == [{"task": "coffee", "status": "LOCKED_DESKTOP"}]


@pytest.mark.skipif(wake.sys.platform != "win32", reason="Windows file lock")
def test_wake_overlap(monkeypatch, tmp_path):
    monkeypatch.setattr("bettersp.play_lock.get_runtime_dir", lambda: tmp_path)
    inner = exclusive_play(lambda: "entered")
    assert exclusive_play(inner)()["status"] == "BLOCKED"
    assert inner() == "entered"


def test_hotel_room_loading_combat_and_rewards():
    room = screen(
        ("进度", 46, 79),
        ("1/12", 49, 99),
        ("辉煌岁月层级难度", 90, 152),
        ("与目标交互后开启战斗", 94, 184),
        ("开启战斗", 658, 373),
        page="MAIN_WORLD",
    )
    combat = screen(("简化模式", 1080, 370), ("击败所有敌人：0/6", 98, 161), page="IN_COMBAT")
    f = Fake(room, combat, screen(("战斗胜利", 575, 223)), screen(("客房寻珍", 270, 100), ("积分", 360, 220)))
    f.lock_target = lambda: f.press_key("lock")
    f.hold_mouse_left = lambda duration_s: f.press_key("attack")
    hilbert.rooms(Runner(f, "hotel"), room, True)
    assert f.posts == ["F", "lock", "attack"]


def test_buff_requires_bright_confirm():
    first = screen(
        ("礼宾卡选择", 101, 38),
        ("查看礼宾卡", 845, 36),
        ("全队角色受治疗效果", 308, 330),
        ("全队角色防御力提升", 570, 330),
        ("全队角色暴击率提升", 840, 330),
    )
    after = screen(("礼宾卡选择", 101, 38), ("F确认", 1030, 664))
    f = Fake(after)
    with pytest.raises(Halt):
        hilbert.pick_buff(Runner(f, "hotel"), first)
    assert f.posts == ["旅馆免费增益"]
    after.snap.image[645:680, 960:1100] = 225
    f = Fake(after)
    assert hilbert.pick_buff(Runner(f, "hotel"), first)
    assert f.posts == ["旅馆免费增益", "确认旅馆增益"]


@pytest.mark.parametrize("animation", [False, True])
def test_classic_skip_preserves_free_first_clear(animation):
    done = screen(
        ("营业完成", 575, 119),
        ("获得道具", 575, 278),
        ("耗费空闲行程", 576, 421),
        ("跳过", 423, 664),
        ("领取奖励", 728, 664),
    )
    receipt = screen(("营业完成", 575, 119), ("首通", 558, 317), ("重新挑战", 729, 664))
    menu = screen(("咖啡工坊", 95, 38), ("日常营业", 106, 73))
    f = Fake(done, receipt, menu) if animation else Fake(receipt, menu)
    r = Runner(f, "coffee")
    coffee.finish_classic(r, done)
    assert r.metrics["classic_cleared"]
    assert f.posts == ["跳过"] * (1 + int(animation)) + ["退出本关"]


def test_blank_or_missing_classic_never_starts():
    f = Fake(screen(("营业目标", 366, 247)))
    with pytest.raises(Halt):
        coffee.prerequisite(Runner(f, "coffee"), screen(("咖啡工坊", 95, 38), ("日常营业", 106, 73)))
    assert f.posts == ["日常营业"]


def test_scheduler_contract(monkeypatch):
    import asyncio
    import fastmcp

    calls = []

    class Client:
        def __init__(self, url, **kwargs):
            assert url == "http://127.0.0.1:18765/mcp"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def list_tools(self):
            return [SimpleNamespace(name="sp_run_task", inputSchema={"properties": {"scheduled": {}}})]

        async def call_tool(self, name, args):
            if name == "sp_status":
                return SimpleNamespace(
                    data=dict(version=wake.__version__, caller_is_admin=True, ocr_model_ready=True, ledger={})
                )
            calls.append((name, args))
            return SimpleNamespace(data={"status": "OK"})

    monkeypatch.setattr(fastmcp, "Client", Client)
    monkeypatch.setattr(wake, "desktop_ready", lambda: True)
    monkeypatch.setattr(wake.os, "environ", {})
    assert asyncio.run(wake.trigger("vine")) == "OK"
    assert calls == [("sp_run_task", dict(task_name="vine", scheduled=True, use_saved_config=True))]


def test_scheduled_mcp_blocks_locked_desktop(monkeypatch):
    from bettersp.server import sp_run_task

    monkeypatch.setattr(wake, "desktop_ready", lambda: False)
    invoke = getattr(sp_run_task, "fn", sp_run_task)
    assert invoke(task_name="vine", scheduled=True, use_saved_config=True)["status"] == "BLOCKED"


def test_16_10_coffee_separate_anchors():
    image = np.zeros((720, 1152, 3), np.uint8)
    image[:4] = 110
    image[-4:] = 200
    assert coffee.frame(image)[0].mean() == 110
    assert coffee.frame(image, 0.5)[0].mean() == 0
    assert coffee.frame(image, 1)[-1].mean() == 200


def test_green_feathers_require_two_thresholds():
    hsv = np.zeros((152, 128, 3), np.uint8)
    hsv[50:130, 13:90] = (82, 61, 175)
    assert cards.suit(cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB), 0, 0)[0] == "?"
    hsv[50:70, 13:90] = (82, 76, 175)
    assert cards.suit(cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB), 0, 0)[0] == "F"


@pytest.mark.parametrize("animation", [False, True])
def test_peak_receipt_shows_real_cost_without_claiming(animation):
    score_screen = screen(
        ("营业完成", 575, 119),
        ("经营评分", 575, 329),
        ("完成订单数量", 434, 426),
        ("点击空白处继续", 575, 671),
    )
    settlement = screen(
        ("营业完成", 575, 119), ("耗费空闲行程", 575, 421), ("消耗：4", 779, 633), ("领取奖励", 778, 664)
    )
    f = Fake(score_screen, score_screen, settlement) if animation else Fake(score_screen, settlement)
    r = Runner(f, "coffee")
    with pytest.raises(Halt) as caught:
        coffee.run(r)
    assert caught.value.status == "AWAITING_REWARD"
    assert r.metrics["optional_cost"] == 4 and r.metrics["peak_finished"]
    assert f.posts == ["点击空白处继续"] * (1 + int(animation))


def test_peak_eaten_tile_click_has_one_retry(monkeypatch):
    monkeypatch.setattr(coffee.vision, "match", lambda a, k: int(k == "beans"))
    monkeypatch.setattr(coffee.vision, "order", lambda a, step: [0])
    monkeypatch.setattr(coffee.vision, "selected", lambda a, step: [])
    f = Fake(*[screen() for _ in range(6)])
    r = Runner(f, "coffee")
    with pytest.raises(Halt, match="停止重试"):
        coffee.run(r)
    assert f.posts == ["订单配料"] * 2
