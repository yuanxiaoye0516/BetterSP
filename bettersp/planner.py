"""Full 26-dungeon Silver Palace catalog, persistent UserConfig, and multi-target stamina planner."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from bettersp.materials import material_sources
from bettersp.paths import get_runtime_dir

PREP_MATERIAL_LABELS: dict[str, str] = {
    "实战锻炼": "角色经验",
    "动机分析": "武器经验",
    "资金筹集": "盎司",
}

DUNGEON_GROUPS: dict[str, tuple[str, ...]] = {
    "日常筹备": ("实战锻炼", "动机分析", "资金筹集"),
    "潜质探索": ("燃烧实验", "凝结实验", "电激实验", "重力实验", "辐射实验", "纯化实验", "腐化实验"),
    "行装整顿": (
        "狼王的狩猎",
        "督察的管制",
        "乱党的骚动",
        "滚石的炮火",
        "异国的挑战",
        "骑士的决斗",
        "飞驰的灯影",
        "逃犯的计谋",
    ),
    "手法积累": ("英雄的道路", "护卫的刚韧", "凶手的执意", "亡者的谕示", "救星的援手", "证人的裁决"),
    "重案回顾": ("永恒与瞬息", "告别与焚毁"),
}

TIER_LABELS: tuple[str, ...] = ("沿用游戏所选", "一阶", "二阶", "三阶", "四阶", "五阶", "六阶")
WEEKLY_GROUP = "重案回顾"
WEEKLY_SHARED_CAP = 3

ALL_DUNGEONS: tuple[str, ...] = tuple(name for names in DUNGEON_GROUPS.values() for name in names)
_DUNGEON_TO_GROUP: dict[str, str] = {
    name: group for group, names in DUNGEON_GROUPS.items() for name in names
}


def resolve_dungeon_group(dungeon: str) -> tuple[str, int]:
    """Return (group_name, unit_stamina_cost) for a Silver Palace dungeon."""
    key = dungeon.strip()
    group = _DUNGEON_TO_GROUP.get(key)
    if group is None:
        raise ValueError(
            f"Unknown dungeon {dungeon!r}. Valid dungeons ({len(ALL_DUNGEONS)}): {', '.join(ALL_DUNGEONS)}"
        )
    unit = 60 if group == WEEKLY_GROUP else 30
    return group, unit


def format_dungeon_display(dungeon: str) -> str:
    label = PREP_MATERIAL_LABELS.get(dungeon)
    return f"{label} · {dungeon}" if label else dungeon


def parse_dungeon_display(display: str) -> str:
    text = display.strip()
    if "·" in text:
        return text.split("·")[-1].strip()
    return text


@dataclass
class DungeonGoal:
    dungeon: str
    tier: int = 0
    target_runs: int = 0
    material_gap: int = 0
    drop_per_run: int = 1
    enabled: bool = True
    character: str = ""
    material: str = ""
    progress_id: str = ""

    def __post_init__(self) -> None:
        self.dungeon = self.dungeon.strip()
        resolve_dungeon_group(self.dungeon)
        if not (0 <= int(self.tier) <= 6):
            raise ValueError(f"tier must be 0..6, got {self.tier}")
        self.tier = int(self.tier)
        self.target_runs = max(0, int(self.target_runs))
        self.material_gap = max(0, int(self.material_gap))
        self.drop_per_run = int(self.drop_per_run)
        if self.drop_per_run <= 0:
            raise ValueError("每份预计掉落必须为正数")
        self.enabled = bool(self.enabled)
        if self.character or self.material or self.progress_id:
            if not self.character or not self.material or self.target_runs or not self.material_gap:
                raise ValueError("角色培养需要材料及正数缺口，不能同时指定每日份数")
            if material_sources(self.character).get(self.material) != self.dungeon:
                raise ValueError("角色、材料与副本来源不匹配")
            self.progress_id = UUID(self.progress_id).hex if self.progress_id else uuid4().hex

    @classmethod
    def for_material(cls, character: str, material: str, owned: int, target: int,
                     drop_per_run: int, tier: int = 0) -> DungeonGoal:
        if owned < 0 or target <= owned or drop_per_run < 1:
            raise ValueError("目标须大于现有数量，每份预计掉落至少为 1")
        sources = material_sources(character)
        if material not in sources:
            raise ValueError("该角色没有对应材料")
        return cls(dungeon=sources[material], character=character,
                   material=material, material_gap=target - owned, drop_per_run=drop_per_run, tier=tier)

    @property
    def progress_key(self) -> str:
        return self.progress_id or f"daily:{self.dungeon}:{self.tier}"

    @property
    def runs_needed(self) -> int:
        if self.target_runs > 0:
            return self.target_runs
        if self.material_gap > 0:
            return (self.material_gap + self.drop_per_run - 1) // self.drop_per_run
        return 0


@dataclass
class UserConfig:
    auto_launch: bool = True
    claim_monthly_and_mail: bool = True
    verify_simplified_combat: bool = True
    clear_stamina: bool = True
    dungeon: str = "实战锻炼"
    tier: int = 0
    budget: int = 210
    prefer_double: bool = True
    use_fallback: bool = True
    claim_estate_and_dispatch: bool = True
    claim_roam_and_pass: bool = True
    allow_green_consumable_topup: bool = False
    launcher_path: str = ""
    goals: list[DungeonGoal] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        self.dungeon = self.dungeon.strip()
        resolve_dungeon_group(self.dungeon)
        if not (0 <= int(self.tier) <= 6):
            raise ValueError(f"tier must be 0..6, got {self.tier}")
        self.tier = int(self.tier)
        if not (0 <= int(self.budget) <= 240):
            raise ValueError(f"budget must be 0..240, got {self.budget}")
        self.budget = int(self.budget)
        normalized: list[DungeonGoal] = []
        for g in self.goals:
            if isinstance(g, DungeonGoal):
                normalized.append(g)
            elif isinstance(g, dict):
                normalized.append(DungeonGoal(**g))
            else:
                raise ValueError(f"Invalid goal entry: {g!r}")
        ids = [g.progress_id for g in normalized if g.progress_id]
        if len(set(ids)) != len(ids):
            raise ValueError("培养目标编号重复")
        self.goals = normalized

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def get_user_config_path() -> Path:
    return get_runtime_dir() / "user_config.json"


def save_user_config(cfg: UserConfig, path: Path | None = None) -> Path:
    cfg.validate()
    target = path or get_user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def load_user_config(path: Path | None = None) -> UserConfig:
    target = path or get_user_config_path()
    if not target.is_file():
        return UserConfig()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("user_config root must be an object")
        known_keys = set(UserConfig.__dataclass_fields__.keys())
        filtered = {k: v for k, v in raw.items() if k in known_keys}
        return UserConfig(**filtered)
    except Exception:
        # Preserve corrupt config for inspection and fall back safely to defaults
        try:
            corrupt = target.with_suffix(".corrupt.json")
            shutil.copy2(target, corrupt)
        except OSError:
            pass
        return UserConfig(clear_stamina=False, budget=0, use_fallback=False)


def remaining_goals(cfg: UserConfig, summary: dict[str, Any]):
    """Allocate previously credited daily runs once, even across duplicate rows."""
    credits = {**summary.get("daily_runs", {}), **summary.get("material_runs", {})}
    for goal in cfg.goals:
        if not goal.enabled:
            continue
        key = goal.progress_key
        credited = min(goal.runs_needed, credits.get(key, 0))
        credits[key] = credits.get(key, 0) - credited
        yield goal, goal.runs_needed - credited


def plan_stamina_runs(
    cfg: UserConfig,
    available_stamina: int | None = None,
    weekly_remaining: int = WEEKLY_SHARED_CAP,
    *, summary: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build an ordered stamina allocation plan across goals plus fallback dungeon."""
    summary = summary or {}
    usable = max(0, cfg.budget - summary.get("stamina_spent", 0))
    if available_stamina is not None:
        usable = min(usable, max(0, int(available_stamina)))
    weekly_left = max(0, min(WEEKLY_SHARED_CAP - summary.get("weekly_claims", 0), int(weekly_remaining)))
    if not cfg.clear_stamina or summary.get("pending_claim"):
        return []
    plan: list[dict[str, Any]] = []

    def _append_alloc(group: str, dungeon: str, tier: int, unit: int, runs: int, source: str, key: str = "") -> None:
        if runs <= 0:
            return
        if plan and plan[-1]["dungeon"] == dungeon and plan[-1]["tier"] == tier and plan[-1]["progress_key"] == key:
            plan[-1]["planned_runs"] += runs
            plan[-1]["allocated_budget"] += runs * unit
        else:
            plan.append(
                {
                    "group": group,
                    "dungeon": dungeon,
                    "tier": tier,
                    "unit_cost": unit,
                    "allocated_budget": runs * unit,
                    "planned_runs": runs,
                    "source": source,
                    "progress_key": key,
                }
            )

    for goal, needed in remaining_goals(cfg, summary):
        if needed <= 0:
            continue
        group, unit = resolve_dungeon_group(goal.dungeon)
        if usable < unit:
            continue
        max_runs = min(needed, usable // unit)
        if group == WEEKLY_GROUP:
            max_runs = min(max_runs, weekly_left)
            if max_runs <= 0:
                continue
            weekly_left -= max_runs
        _append_alloc(group, goal.dungeon, goal.tier, unit, max_runs, "goal", goal.progress_key)
        usable -= max_runs * unit

    fb_group, fb_unit = resolve_dungeon_group(cfg.dungeon)
    if cfg.use_fallback and usable >= fb_unit:
        fb_runs = usable // fb_unit
        if fb_group == WEEKLY_GROUP:
            fb_runs = min(fb_runs, weekly_left)
        _append_alloc(fb_group, cfg.dungeon, cfg.tier, fb_unit, fb_runs, "fallback")

    return plan
