from collections import deque

import numpy as np
import pytest

from bettersp.actuator import ActionOutcome, SenseSnapshot
from bettersp.combat import run_dungeon_combat_and_claim
from bettersp.fast_tasks import claim_estate_and_dispatch, clear_stamina
from bettersp.perception import OcrBox, PageState, checked_reward_row
from bettersp.safety import DailyLedger
from bettersp.stop_signal import StopController
from bettersp.story import skip_current_story
from bettersp.unstuck import escape_to_world


def frame(page, *labels, width=1152):
    boxes = [
        OcrBox(i, text, 0.99, (x - 20, y - 10, 40, 20), (x, y), (x / width, y / 720))
        for i, (text, x, y) in enumerate(labels, 1)
    ]
    return SenseSnapshot(np.zeros((720, width, 3), np.uint8), width, 720, boxes, PageState(page, .98, [], []))


class Replay:
    settle_seconds = 0

    def __init__(self, *frames):
        self.frames = deque(frames)
        self.stop_controller = StopController()
        self.clicks = []
        self.promoted = self.released = False

    def sense(self, **kwargs):
        return self.frames.popleft() if len(self.frames) > 1 else self.frames[0]

    def verified_click(self, x, y, label, **kwargs):
        self.clicks.append((x, y, label))
        return ActionOutcome(True, label, "mock", 2.2)

    def promote_menu_input(self):
        self.promoted = True

    def release_all_inputs(self):
        self.released = True


def test_estate_retry_only_after_unchanged_menu(tmp_path):
    menu = frame("GAME_MENU", ("地产", 812, 395), ("破幕", 812, 323))
    assist = frame("ESTATE", ("协助总览", 80, 40), ("召回", 880, 480))
    replay = Replay(*([menu] * 6), assist, frame("MAIN_WORLD"))
    result = claim_estate_and_dispatch(replay, DailyLedger(tmp_path / "ledger.json"))
    assert result["status"] == "OK"
    assert replay.promoted and replay.clicks == [(812, 395, "地产"), (812, 371, "地产")]


def test_estate_transition_never_clicks_blindly(tmp_path):
    replay = Replay(frame("GAME_MENU", ("地产", 812, 395)), frame("UNKNOWN_MODAL"))
    result = claim_estate_and_dispatch(replay, DailyLedger(tmp_path / "ledger.json"))
    assert result["status"] == "NEEDS_SLOW_BRAIN_TAKEOVER"
    assert replay.clicks == [(812, 395, "地产")]


@pytest.mark.parametrize("width", [1152, 1280])
def test_checked_circle_must_be_unique(width, checked_radio):
    snap = frame("REWARD_SETTLEMENT", ("消耗30获取奖励", 550, 320), ("消耗60获取2倍奖励", 550, 408), width=width)
    assert checked_reward_row(snap.image, snap.ocr_boxes) is None
    checked_radio(snap.image, 408)
    assert checked_reward_row(snap.image, snap.ocr_boxes) == snap.ocr_boxes[1]
    checked_radio(snap.image, 320)
    assert checked_reward_row(snap.image, snap.ocr_boxes) is None


@pytest.mark.parametrize("scenario", ["wrong_price", "missing_balance", "wrong_radio", "header", "blank", "receipt"])
def test_one_click_requires_price_selection_and_receipt(tmp_path, checked_radio, scenario):
    labels = [("领取奖励", 320, 210), ("消耗30获取奖励", 500, 320),
              ("消耗60获取2倍奖励", 500, 408)]
    if scenario == "wrong_price":
        labels[1] = ("消耗60获取奖励", 500, 320)
    if scenario != "missing_balance":
        labels.append(("120/240", 960, 35))
    if scenario != "header":
        labels.append(("领取奖励", 680, 490))
    choice = frame("REWARD_SETTLEMENT", *labels)
    checked_radio(choice.image, 408 if scenario == "wrong_radio" else 320)
    frames = [choice, choice, frame("UNKNOWN_MODAL")]
    if scenario == "receipt":
        frames += [frame("REWARD_SETTLEMENT", ("历练结算", 580, 110)), frame("MAIN_WORLD")]
    session = Replay(*frames)
    ledger = DailyLedger(tmp_path / "ledger.json")
    result = run_dungeon_combat_and_claim(session, ledger, effective_budget=30, progress_key="goal")
    assert result["status"] == ("OK" if scenario == "receipt" else "BLOCKED")
    assert session.clicks.count((680, 490, "领取奖励")) == int(scenario in ("blank", "receipt"))
    assert (320, 210, "领取奖励") not in session.clicks
    assert ledger.summary()["stamina_spent"] == (30 if scenario == "receipt" else 0)
    assert bool(ledger.summary()["pending_claim"]) == (scenario == "blank")
    if scenario == "blank":
        assert clear_stamina(Replay(), DailyLedger(ledger.path))["status"] == "BLOCKED"


def test_story_limited_to_current_scene_and_summary():
    scene = frame("DIALOGUE_STORY", ("自动播放", 810, 50), ("跳过", 982, 50))
    summary = frame("DIALOGUE_STORY", ("剧情梗概", 540, 100), ("继续观看", 410, 560), ("跳过剧情", 710, 560))
    replay = Replay(scene, scene, scene, summary, summary, frame("MAIN_WORLD"))
    assert skip_current_story(replay)["status"] == "OK"
    assert replay.released and replay.clicks == [(982, 50, "跳过"), (710, 560, "跳过剧情")]
    assert escape_to_world(Replay(scene)).status == "NEEDS_MANUAL_STORY"


@pytest.mark.parametrize("extra", ["购买", "消耗", "做出选择", "我来调查", "跳过"])
def test_story_declines_branch_spend_or_ambiguous_controls(extra):
    scene = frame("DIALOGUE_STORY", ("自动播放", 810, 50), ("跳过", 982, 50), (extra, 880, 370))
    replay = Replay(scene)
    assert skip_current_story(replay)["status"] == "NEEDS_MANUAL_STORY"
    assert not replay.clicks


def test_wrong_tier_stops_before_entering(tmp_path):
    detail = frame("DUNGEON_DETAIL_MAP", ("燃烧实验 二阶", 960, 80), ("进入历练", 950, 650))
    replay = Replay(detail)
    result = run_dungeon_combat_and_claim(replay, DailyLedger(tmp_path / "ledger.json"),
                                          dungeon="燃烧实验", expected_tier=3)
    assert result["status"] == "BLOCKED" and not replay.clicks


def test_weekly_single_claim_does_not_require_double_control(tmp_path):
    choice = frame("REWARD_SETTLEMENT", ("消耗60获取奖励", 500, 320), ("120/240", 960, 35),
                   ("本周可收取奖励次数 1/3", 540, 215), ("领取奖励", 680, 490))
    replay = Replay(choice, frame("REWARD_SETTLEMENT", ("历练结算", 580, 110)), frame("MAIN_WORLD"))
    ledger = DailyLedger(tmp_path / "ledger.json")
    result = run_dungeon_combat_and_claim(replay, ledger, dungeon="告别与焚毁",
                                         unit_cost=60, effective_budget=120)
    assert result["stamina_spent"] == 60 and ledger.summary()["weekly_claims"] == 3
    assert replay.clicks == [(680, 490, "领取奖励")]


def test_corrupt_ledger_never_silently_resets_spending(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        DailyLedger(path)
    assert path.read_text(encoding="utf-8") == "{"
