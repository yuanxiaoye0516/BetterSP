import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import numpy as np
import pytest

from bettersp.actuator import SilverPalaceSession
from bettersp.audit import AuditLogger
from bettersp.combat import detect_central_combat_qte
from bettersp.fast_tasks import run_daily_suite
from bettersp.gui import build_gui
from bettersp.launcher import classify_startup_screen, ensure_game_entered
from bettersp.perception import OcrBox
from bettersp.planner import (
    ALL_DUNGEONS,
    DUNGEON_GROUPS,
    DungeonGoal,
    UserConfig,
    load_user_config,
    plan_stamina_runs,
    resolve_dungeon_group,
    save_user_config,
)
from bettersp.report import write_morning_report
from bettersp.safety import DailyLedger
from bettersp.stop_signal import StopController
from bettersp.win32_admin import (
    is_silver_palace_game_window,
    is_silver_palace_launcher_window,
)


def _box(mark_id: int, text: str, x: int, y: int, w: int = 120, h: int = 40) -> OcrBox:
    cx, cy = x + w // 2, y + h // 2
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.99,
        bbox=(x, y, w, h),
        center=(cx, cy),
        norm_center=(round(cx / 1280.0, 4), round(cy / 720.0, 4)),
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
        self.released = 0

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
        self.released += 1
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
    arr = np.full((720, 1280, 3), fill, dtype=np.uint8)
    arr[0, 0, 0] = marker
    return arr


def test_strict_game_vs_launcher_window_classification():
    assert not is_silver_palace_game_window("白银之城", "Qt5152QWindowIcon", "SilverPalaceLauncherCN.exe")
    assert not is_silver_palace_game_window("GitHub - ok-sp 白银之城 - Microsoft Edge", "Chrome_WidgetWin_1", "msedge.exe")
    assert is_silver_palace_game_window("SilverPalace  ", "UnrealWindow", "SilverPalaceClient-Win64-Shipping.exe")
    assert is_silver_palace_game_window("SilverPalace", "UnrealWindow", "")

    assert is_silver_palace_launcher_window("白银之城", "Qt5152QWindowIcon", "SilverPalaceLauncherCN.exe")
    assert not is_silver_palace_launcher_window("SilverPalace", "UnrealWindow", "SilverPalaceClient-Win64-Shipping.exe")
    assert not is_silver_palace_launcher_window("白银之城 - Microsoft Edge", "Chrome_WidgetWin_1", "msedge.exe")


def test_full_26_dungeon_catalog_and_planner(tmp_path: Path):
    assert len(DUNGEON_GROUPS) == 5
    assert len(ALL_DUNGEONS) == 26
    assert resolve_dungeon_group("实战锻炼") == ("日常筹备", 30)
    assert resolve_dungeon_group("狼王的狩猎") == ("行装整顿", 30)
    assert resolve_dungeon_group("永恒与瞬息") == ("重案回顾", 60)

    cfg = UserConfig(
        dungeon="资金筹集",
        budget=210,
        goals=[
            DungeonGoal(dungeon="永恒与瞬息", target_runs=1),  # 60
            DungeonGoal(dungeon="狼王的狩猎", target_runs=2),  # 60
        ],
    )
    allocs = plan_stamina_runs(cfg, weekly_remaining=3)
    assert [(a["dungeon"], a["allocated_budget"], a["source"]) for a in allocs] == [
        ("永恒与瞬息", 60, "goal"),
        ("狼王的狩猎", 60, "goal"),
        ("资金筹集", 90, "fallback"),
    ]

    # When only 30 stamina remains, a 60-cost weekly goal is skipped so fallback gets 30
    cfg_low = UserConfig(
        dungeon="实战锻炼",
        budget=30,
        goals=[DungeonGoal(dungeon="告别与焚毁", target_runs=1)],
    )
    allocs_low = plan_stamina_runs(cfg_low, available_stamina=30, weekly_remaining=3)
    assert [(a["dungeon"], a["allocated_budget"]) for a in allocs_low] == [("实战锻炼", 30)]

    # Save / load round-trip and corrupt backup recovery
    cfg_path = tmp_path / "user_config.json"
    save_user_config(cfg, cfg_path)
    loaded = load_user_config(cfg_path)
    assert loaded.dungeon == "资金筹集"
    assert len(loaded.goals) == 2

    cfg_path.write_text("{bad json", encoding="utf-8")
    fallback = load_user_config(cfg_path)
    assert fallback.dungeon == "实战锻炼"
    assert cfg_path.with_suffix(".corrupt.json").is_file()


def test_startup_classifier_and_login_flow(tmp_path: Path):
    # Manual auth / captcha / legal agreements must never be clicked
    auth = classify_startup_screen([_box(1, "请输入短信验证码", 500, 300), _box(2, "登录", 500, 420)])
    assert auth["stage"] == "NEEDS_MANUAL_AUTH"
    assert auth["target"] is None

    # Saved one-click login + monthly card claim + dismiss + MAIN_WORLD
    f0 = _mk_frame(0, 20)
    f1 = _mk_frame(1, 70)
    f2 = _mk_frame(2, 130)
    f3 = _mk_frame(3, 210)
    ctrl = _ScriptedController([f0, f1, f2, f3])
    ocr = _StubOcr(
        {
            0: [_box(1, "一键登录", 580, 430), _box(2, "登录其他账号", 580, 480)],
            1: [_box(1, "剩余天数:12天", 580, 180), _box(2, "点击领取", 580, 540)],
            2: [_box(1, "点击空白区域关闭", 580, 540)],
            3: [_box(1, "功能轮盘", 1040, 620)],  # Folded HUD MAIN_WORLD check
        }
    )
    sess = SilverPalaceSession(
        hwnd=555,
        controller=ctrl,
        ocr_engine=ocr,
        audit_logger=AuditLogger(log_dir=tmp_path),
        settle_seconds=0.0,
        delta_threshold=5.0,
    )
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = ensure_game_entered(sess, ledger, timeout_s=10.0, poll_s=0.0)
    assert res["status"] == "OK"
    assert "monthly_card" in ledger.summary()["completed_tasks"]


def test_central_combat_qte_ignores_right_side_hud_legend():
    right_legend = [_box(1, "化解", 1140, 360), _box(2, "闪避", 1140, 420)]
    assert detect_central_combat_qte(right_legend) == ""

    center_dodge = [_box(1, "闪避", 580, 440)]
    assert detect_central_combat_qte(center_dodge) == "dodge"

    center_parry = [_box(1, "化解", 580, 440)]
    assert detect_central_combat_qte(center_parry) == "parry"


def test_f8_stop_halts_daily_suite_and_writes_redacted_report(tmp_path: Path, monkeypatch):
    import bettersp.report as report_mod

    monkeypatch.setattr(report_mod, "get_reports_dir", lambda: tmp_path / "reports")

    stop = StopController(poll_hotkey=False)
    stop.request_stop("STOPPED_BY_USER_F8")
    f0 = _mk_frame(0, 40)
    ctrl = _ScriptedController([f0])
    sess = SilverPalaceSession(
        hwnd=666,
        controller=ctrl,
        ocr_engine=_StubOcr({0: [_box(1, "功能轮盘", 1040, 620)]}),
        stop_controller=stop,
        settle_seconds=0.0,
    )
    # Note: run_daily_suite calls stop.reset(); use a subclass to simulate pressing F8 mid-run
    class _PressF8AfterReset(StopController):
        def reset(self) -> None:
            super().reset()
            self.request_stop("STOPPED_BY_USER_F8")

    sess.stop_controller = _PressF8AfterReset(poll_hotkey=False)
    ledger = DailyLedger(path=tmp_path / "ledger.json")
    res = run_daily_suite(sess, ledger, budget=60, dungeon="实战锻炼")
    assert res["status"] == "STOPPED_BY_USER_F8"
    assert Path(res["report_path"]).is_file()
    assert ctrl.released > 0

    rep_path = write_morning_report({"status": "OK", "reason": "UID:1234567890", "results": []}, ledger)
    content = rep_path.read_text(encoding="utf-8")
    assert "1234567890" not in content
    assert "UID:[REDACTED]" in content


def test_gui_builds_withdrawn_and_saves_config(tmp_path: Path, monkeypatch):
    import bettersp.gui as gui_mod

    cfg_path = tmp_path / "user_config.json"
    monkeypatch.setattr(gui_mod, "load_user_config", lambda: load_user_config(cfg_path))
    monkeypatch.setattr(gui_mod, "save_user_config", lambda cfg: save_user_config(cfg, cfg_path))

    try:
        root, app = build_gui(withdraw=True, auto_poll=False)
    except tk.TclError as exc:
        pytest.skip(f"Headless Tk unavailable: {exc}")
        return
    try:
        app.var_budget.set(180)
        app.var_group.set("行装整顿")
        app._update_dungeon_options(keep_current=False)
        app.var_goal_runs.set(2)
        app.add_selected_goal()
        saved = app.save_config()
        assert saved == cfg_path
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert data["budget"] == 180
        assert len(data["goals"]) == 1
        assert data["goals"][0]["dungeon"] == "狼王的狩猎"
        assert data["goals"][0]["target_runs"] == 2

        app.clear_goals()
        app._add_material()
        dialog = next(c for c in root.winfo_children() if isinstance(c, tk.Toplevel))
        widgets = dialog.winfo_children()
        character, item, tier = [c for c in widgets if isinstance(c, ttk.Combobox)]
        character.set("厄什栗")
        assert "精馏高温原液" in item["values"]
        item.set("精馏高温原液")
        tier.current(3)
        for entry, value in zip([c for c in widgets if type(c) is ttk.Entry], ("3", "10", "3"), strict=True):
            entry.delete(0, tk.END)
            entry.insert(0, value)
        next(c for c in widgets if isinstance(c, tk.Button)).invoke()
        saved = load_user_config(app.save_config())
        assert not saved.use_fallback
        assert saved.goals[0].runs_needed == 3 and saved.goals[0].tier == 3
        assert saved.goals[0].dungeon == "燃烧实验"
        app.lst_goals.selection_set(0)
        app._remove_goal()
        assert not app.collect_config().goals
    finally:
        root.destroy()
