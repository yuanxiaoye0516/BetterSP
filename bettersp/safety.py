"""Account-safety hard guardrails and atomic daily resource ledger."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from bettersp.paths import get_ledger_path
from bettersp.planner import WEEKLY_GROUP, WEEKLY_SHARED_CAP, resolve_dungeon_group

# Hard-blocked text patterns: paid currency, gacha pulls, stamina refills, destructive actions.
FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "购买等级",
    "解锁行录",
    "解锁付费",
    "充值",
    "立即购买",
    "确认购买",
    "付费解锁",
    "破幕",
    "唤取",
    "寻访",
    "十连",
    "单抽",
    "补充精力",
    "购买体力",
    "恢复精力",
    "消费晶",
    "消耗原石",
    "销毁",
    "分解",
    "出售知情者",
    "商城",
)

# Modal warning phrases indicating a spend/refill confirmation prompt.
DANGEROUS_MODAL_KEYWORDS: tuple[str, ...] = (
    "补充精力",
    "购买体力",
    "是否消耗",
    "解锁高级",
    "购买等级",
    "立即充值",
)

CONFIRM_WORDS: tuple[str, ...] = ("确认", "确定", "购买", "补充", "解锁", "兑换", "继续")


@dataclass(frozen=True)
class SafetyDecision:
    allowed: bool
    reason: str
    matched_text: str = ""
    code: str = "OK"


class SafetyGuard:
    """Server-side guardrail preventing Fast-Brain or Slow-Brain from spending paid assets."""

    def __init__(self, forbidden_keywords: tuple[str, ...] = FORBIDDEN_KEYWORDS) -> None:
        self.forbidden_keywords = forbidden_keywords

    def _match_forbidden(self, text: str) -> str:
        compact = "".join(text.split())
        for kw in self.forbidden_keywords:
            if kw in compact:
                return kw
        return ""

    def check_text_target(self, target_text: str) -> SafetyDecision:
        hit = self._match_forbidden(target_text)
        if hit:
            return SafetyDecision(
                allowed=False,
                reason=f"BLOCKED_BY_SAFETY_GUARD: target matches forbidden keyword '{hit}'",
                matched_text=target_text,
                code="BLOCKED_BY_SAFETY_GUARD",
            )
        return SafetyDecision(allowed=True, reason="safe_text")

    def check_click(
        self,
        x: int,
        y: int,
        ocr_items: Iterable[Any],
        image_shape: tuple[int, int] | None = None,
        proximity_norm: float = 0.035,
    ) -> SafetyDecision:
        """Validate a click coordinate (x, y) against all OCR boxes on screen."""
        items = list(ocr_items)
        if not items:
            return SafetyDecision(allowed=True, reason="no_ocr_context")

        ref_w = image_shape[1] if image_shape else 1280
        ref_h = image_shape[0] if image_shape else 720
        pad_x = int(round(ref_w * proximity_norm))
        pad_y = int(round(ref_h * proximity_norm))

        all_text = " ".join(getattr(it, "text", "") for it in items)
        dangerous_modal_hit = next((kw for kw in DANGEROUS_MODAL_KEYWORDS if kw in all_text), "")

        for it in items:
            bx, by, bw, bh = it.bbox
            text = getattr(it, "text", "")
            inside_expanded = (bx - pad_x <= x <= bx + bw + pad_x) and (by - pad_y <= y <= by + bh + pad_y)
            if not inside_expanded:
                continue

            hit = self._match_forbidden(text)
            if hit:
                return SafetyDecision(
                    allowed=False,
                    reason=(
                        f"BLOCKED_BY_SAFETY_GUARD: click ({x},{y}) hits/near forbidden text "
                        f"'{text}' (keyword='{hit}')"
                    ),
                    matched_text=text,
                    code="BLOCKED_BY_SAFETY_GUARD",
                )

            if dangerous_modal_hit and any(cw in text for cw in CONFIRM_WORDS):
                return SafetyDecision(
                    allowed=False,
                    reason=(
                        f"BLOCKED_BY_SAFETY_GUARD: click ({x},{y}) attempts confirm '{text}' "
                        f"inside dangerous modal containing '{dangerous_modal_hit}'"
                    ),
                    matched_text=text,
                    code="BLOCKED_BY_SAFETY_GUARD",
                )

        return SafetyDecision(allowed=True, reason="safe_click")


def game_day_key(now: datetime | None = None, reset_hour: int = 4) -> str:
    """Return YYYY-MM-DD for the Silver Palace server day (rolls over at 04:00 local time)."""
    dt = now or datetime.now()
    shifted = dt - timedelta(hours=reset_hour)
    return shifted.strftime("%Y-%m-%d")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


@dataclass
class DailyLedger:
    path: Path = field(default_factory=get_ledger_path)
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.load()

    def _fresh_day(self, day_key: str) -> dict[str, Any]:
        date = datetime.fromisoformat(day_key)
        week = (date - timedelta(days=date.weekday())).date().isoformat()
        return {
            "week": week,
            "weekly_claims": self.data.get("weekly_claims", 0) if self.data.get("week") == week else 0,
            "material_runs": self.data.get("material_runs", {}),
            "daily_runs": {},
            "pending_claim": self.data.get("pending_claim"),
            "game_day": day_key,
            "stamina_spent": 0,
            "budget_limit": 210,
            "completed_tasks": [],
            "events": [],
            "last_snapshot": "",
        }

    def load(self) -> dict[str, Any]:
        today = game_day_key()
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
                    fresh = self._fresh_day(today)
                    self.data = {**fresh, **loaded} if loaded.get("game_day") == today else fresh
                    return self.data
            except (OSError, ValueError) as exc:
                raise ValueError("无法读取精力账单，已停止操作并保留原件") from exc
            raise ValueError("账单格式错误，已停止操作并保留原件")
        self.data = self._fresh_day(today)
        return self.data

    def save(self) -> None:
        _atomic_write_json(self.path, self.data)

    def ensure_today(self) -> None:
        today = game_day_key()
        if self.data.get("game_day") != today:
            self.data = self._fresh_day(today)

    def set_budget(self, budget_limit: int) -> None:
        self.ensure_today()
        self.data["budget_limit"] = max(0, int(budget_limit))
        self.save()

    def cap_weekly(self, remaining: int) -> None:
        self.ensure_today()
        self.data["weekly_claims"] = max(self.data["weekly_claims"], WEEKLY_SHARED_CAP - remaining)
        self.save()

    def begin_claim(self, amount: int, dungeon: str, key: str) -> None:
        """Persist before the one irreversible click, including across F8 or a crash."""
        self.ensure_today()
        if self.data.get("pending_claim"):
            raise ValueError("上次领奖尚未核对")
        self.data["pending_claim"] = dict(amount=amount, dungeon=dungeon, key=key,
                                          day=self.data["game_day"], week=self.data["week"])
        self.save()

    def resolve_claim(self, delivered: bool) -> None:
        self.ensure_today()
        claim = self.data.get("pending_claim")
        if not claim:
            raise ValueError("没有待核对的领奖")
        self.data["pending_claim"] = None
        if delivered:
            self.record_stamina(claim["amount"], claim["dungeon"], claim["key"],
                                day=claim["day"], week=claim["week"])
        else:
            self.record_event("claim_cancelled", claim["dungeon"])

    def record_stamina(self, amount: int, dungeon: str = "", key: str = "",
                       *, day: str = "", week: str = "") -> None:
        self.ensure_today()
        same_day = not day or day == self.data["game_day"]
        if same_day:
            self.data["stamina_spent"] += int(amount)
        if dungeon:
            group, cost = resolve_dungeon_group(dungeon)
            runs = amount // cost
            if group == WEEKLY_GROUP and (not week or week == self.data["week"]):
                self.data["weekly_claims"] += runs
            daily = key.startswith("daily:")
            if key and (same_day or not daily):
                progress = self.data["daily_runs" if daily else "material_runs"]
                progress[key] = progress.get(key, 0) + runs
        self.record_event("stamina_spent", f"+{amount} ({dungeon})" if dungeon else f"+{amount}")

    def mark_task_completed(self, task_name: str, detail: str = "") -> None:
        self.ensure_today()
        completed: list[str] = self.data.setdefault("completed_tasks", [])
        if task_name not in completed:
            completed.append(task_name)
        self.record_event("task_completed", f"{task_name}: {detail}" if detail else task_name)

    def record_event(self, kind: str, message: str, snapshot_path: str = "") -> None:
        self.ensure_today()
        events: list[dict[str, str]] = self.data.setdefault("events", [])
        events.append(
            {
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "kind": kind,
                "message": message,
            }
        )
        # Keep bounded ring of last 100 events
        if len(events) > 100:
            self.data["events"] = events[-100:]
        if snapshot_path:
            self.data["last_snapshot"] = snapshot_path
        self.save()

    def summary(self) -> dict[str, Any]:
        self.ensure_today()
        return dict(self.data)
