import pytest

from bettersp import fast_tasks, safety
from bettersp.materials import CHARACTER_SOURCES, DROPS, material_sources
from bettersp.planner import (
    DungeonGoal, UserConfig, load_user_config, plan_stamina_runs, remaining_goals,
    resolve_dungeon_group, save_user_config,
)
from bettersp.report import render_morning_report_markdown
from bettersp.safety import DailyLedger
from bettersp.slow_brain import SlowBrainConfig
from bettersp.stop_signal import StopController


def test_material_catalog_and_config(tmp_path):
    assert len(CHARACTER_SOURCES) == 21
    for name, sources in CHARACTER_SOURCES.items():
        assert [resolve_dungeon_group(d)[0] for d in sources] == ["潜质探索", "手法积累", "重案回顾"]
        assert all(material_sources(name)[item] == d for d in sources for item in DROPS[d])
    goal = DungeonGoal.for_material("厄什栗", "精馏高温原液", 3, 10, 3)
    assert goal.runs_needed == 3 and goal.dungeon == "燃烧实验"
    cfg = UserConfig(goals=[goal], budget=210, use_fallback=False)
    path = save_user_config(cfg, tmp_path / "config.json")
    assert load_user_config(path) == cfg
    assert [a["allocated_budget"] for a in plan_stamina_runs(cfg)] == [90]
    with pytest.raises(ValueError):
        DungeonGoal.for_material("厄什栗", "精馏高温原液", 10, 10, 3)
    with pytest.raises(ValueError):
        DungeonGoal("资金筹集", character="厄什栗", material="精馏高温原液", material_gap=7)
    with pytest.raises(ValueError):
        UserConfig(goals=[goal, goal])
    path.write_text("{", encoding="utf-8")
    assert not plan_stamina_runs(load_user_config(path))


def test_daily_duplicates_do_not_reuse_credit():
    cfg = UserConfig(goals=[DungeonGoal("资金筹集", target_runs=2) for _ in range(2)])
    summary = {"daily_runs": {"daily:资金筹集:0": 3}, "stamina_spent": 90}
    assert [left for _, left in remaining_goals(cfg, summary)] == [0, 1]
    assert [a["allocated_budget"] for a in plan_stamina_runs(cfg, summary=summary)] == [30, 90]


def test_persistent_materials_daily_budget_and_weekly_rollover(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "game_day_key", lambda: "2026-12-25")
    path = tmp_path / "ledger.json"
    ledger = DailyLedger(path)
    goal = DungeonGoal.for_material("厄什栗", "不灭的淬火链剑", 0, 5, 1)
    daily = DungeonGoal("实战锻炼", target_runs=2)
    cfg = UserConfig(goals=[goal, daily], use_fallback=False, budget=180)
    ledger.record_stamina(60, goal.dungeon, goal.progress_key)
    ledger.record_stamina(60, daily.dungeon, daily.progress_key)
    ledger.record_stamina(60, "永恒与瞬息")
    assert plan_stamina_runs(cfg, summary=ledger.summary()) == []
    monkeypatch.setattr(safety, "game_day_key", lambda: "2026-12-26")
    assert DailyLedger(path).summary() == ledger.summary()
    assert [a["planned_runs"] for a in plan_stamina_runs(cfg, summary=ledger.summary())] == [1, 2]
    monkeypatch.setattr(safety, "game_day_key", lambda: "2026-12-28")
    assert [a["planned_runs"] for a in plan_stamina_runs(cfg, summary=ledger.summary())] == [3]
    assert ledger.summary()["material_runs"][goal.progress_key] == 1


def test_interrupted_claim_survives_restart_and_new_day(tmp_path, monkeypatch):
    monkeypatch.setattr(safety, "game_day_key", lambda: "2026-12-25")
    ledger = DailyLedger(tmp_path / "ledger.json")
    ledger.begin_claim(60, "燃烧实验", "goal")
    monkeypatch.setattr(safety, "game_day_key", lambda: "2026-12-26")
    ledger = DailyLedger(ledger.path)
    assert not plan_stamina_runs(UserConfig(), summary=ledger.summary())
    assert "待核对" in render_morning_report_markdown({}, ledger.summary())
    ledger.resolve_claim(True)
    assert ledger.summary()["material_runs"]["goal"] == 2
    assert ledger.summary()["stamina_spent"] == 0
    with pytest.raises(ValueError):
        ledger.resolve_claim(True)
    ledger.begin_claim(30, "燃烧实验", "goal")
    ledger.resolve_claim(False)
    assert not DailyLedger(ledger.path).summary()["pending_claim"]
    assert ledger.summary()["material_runs"]["goal"] == 2


def test_real_suite_replans_after_partial_credit_and_caps_vlm(tmp_path, monkeypatch):
    goal = DungeonGoal.for_material("厄什栗", "精馏高温原液", 0, 9, 3)
    cfg = UserConfig(goals=[goal], auto_launch=False, claim_monthly_and_mail=False,
                     verify_simplified_combat=False, claim_roam_and_pass=False, budget=90, use_fallback=False)
    ledger = DailyLedger(tmp_path / "ledger.json")
    budgets = []

    class Session:
        stop_controller = StopController()

        def release_all_inputs(self):
            pass

    class Brain:
        config = SlowBrainConfig(max_takeover_steps=1)
        requests_made = 0

        def takeover(self, session, ledger, **kwargs):
            assert kwargs["max_steps"] == 1
            self.requests_made += 1
            return {"status": "RESOLVED"}

    def fake_clear(session, ledger, **kwargs):
        budgets.append(kwargs["budget"])
        amount = 60 if len(budgets) == 1 else 30
        ledger.record_stamina(amount, kwargs["dungeon"], kwargs["progress_key"])
        return {"status": "NEEDS_SLOW_BRAIN_TAKEOVER" if amount == 60 else "OK", "stamina_spent": amount}

    monkeypatch.setattr(fast_tasks, "clear_stamina", fake_clear)
    monkeypatch.setattr(fast_tasks, "claim_estate_and_dispatch",
                        lambda *_: {"status": "NEEDS_SLOW_BRAIN_TAKEOVER"})
    monkeypatch.setattr(fast_tasks, "write_morning_report", lambda *_: tmp_path)
    res = fast_tasks.run_daily_suite(Session(), ledger, config=cfg, slow_brain=Brain())
    assert budgets == [90, 30]
    assert res["slow_brain_requests"] == 1 and res["stopped_at"] == "claim_estate_and_dispatch"
    assert "已领 3/3" in render_morning_report_markdown(res, ledger.summary())
    assert fast_tasks.run_planned_stamina(Session(), DailyLedger(ledger.path), cfg)["status"] == "SKIPPED"
    assert budgets == [90, 30]


def test_pending_claim_stops_suite_before_launch(tmp_path, monkeypatch):
    ledger = DailyLedger(tmp_path / "ledger.json")
    ledger.begin_claim(30, "实战锻炼", "")

    class Session:
        stop_controller = StopController()

        def release_all_inputs(self):
            pass

    monkeypatch.setattr(fast_tasks, "write_morning_report", lambda *_: tmp_path)
    monkeypatch.setattr(fast_tasks, "ensure_game_entered", lambda *_a, **_k: pytest.fail("unexpected launch"))
    suite = fast_tasks.run_daily_suite(Session(), ledger, config=UserConfig())
    assert suite["status"] == "BLOCKED" and suite["results"] == []
