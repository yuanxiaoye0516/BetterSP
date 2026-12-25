"""Morning battle report generator for BetterSP daily runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bettersp.paths import get_runtime_dir
from bettersp.perception import redact_uid_text
from bettersp.safety import DailyLedger

STATUS_LABELS: dict[str, str] = {
    "OK": "所选流程已结束",
    "NEEDS_SLOW_BRAIN_TAKEOVER": "需慢脑 / 人工接管",
    "NEEDS_MANUAL_STORY": "遇到剧情，等待手动选择",
    "NEEDS_MANUAL_AUTH": "待手动登录 / 验证码",
    "STOPPED_BY_USER_F8": "已按 F8 紧急停止",
    "STOPPED_BY_GUI_BUTTON": "已在控制台停止",
    "STOPPED_BY_MCP": "已通过 MCP 停止",
    "BLOCKED": "已停止，需核对原因",
    "GAME_NOT_RUNNING": "游戏未启动",
    "LAUNCHER_NOT_FOUND": "未找到官方启动器",
    "SKIPPED_WEEKLY_CAP": "周本次数已满跳过",
}


def get_reports_dir() -> Path:
    return get_runtime_dir() / "reports"


def render_morning_report_markdown(
    suite_result: dict[str, Any],
    ledger_summary: dict[str, Any],
) -> str:
    game_day = str(ledger_summary.get("game_day", "unknown"))
    raw_status = str(suite_result.get("status", "UNKNOWN"))
    status_label = STATUS_LABELS.get(raw_status, raw_status)
    spent = int(ledger_summary.get("stamina_spent", 0))
    budget = int(ledger_summary.get("budget_limit", 0))
    completed = list(ledger_summary.get("completed_tasks", []))

    lines = [
        f"# BetterSP 晨间代肝战报 ({game_day})",
        "",
        "| 指标 | 结果 |",
        "| --- | --- |",
        f"| 执行状态 | **{status_label}** (`{raw_status}`) |",
        f"| 本次视觉模型请求 | {suite_result.get('slow_brain_requests', 0)} 次 |",
        f"| 今日已清体力 | **{spent} / {budget}** 点 |",
        f"| 已完成项目 | {', '.join(completed) if completed else '无'} |",
    ]
    if suite_result.get("stopped_at"):
        lines.append(f"| 中断步骤 | `{suite_result['stopped_at']}` |")
    if suite_result.get("reason"):
        lines.append(f"| 说明 | {redact_uid_text(str(suite_result['reason']))} |")

    pending = ledger_summary.get("pending_claim")
    if pending:
        lines.append(f"| 待核对，未计入已花费 | {pending['dungeon']} · {pending['amount']} 点 |")
    if suite_result.get("materials"):
        lines.extend(["", "## 角色培养进度", "", "按领奖份数估算，未读取背包库存。", ""])
        for goal in suite_result["materials"]:
            done = goal["runs"] - goal["remaining"]
            lines.append(f"- {goal['character']} · {goal['material']}（{goal['dungeon']}）"
                         f"已领 {done}/{goal['runs']} 份，还需 {goal['remaining']} 份")
    lines.extend(["", "## 分步明细", ""])
    task_labels = {
        "claim_monthly_and_mail": "月卡与邮件",
        "clear_stamina": "历练",
        "claim_estate_and_dispatch": "地产与协助",
        "claim_roam_and_pass": "城中漫游、行令与阶段计划",
    }
    results = list(suite_result.get("results", []))
    if not results:
        lines.append("- （本次无分步执行记录）")
    for idx, step in enumerate(results, start=1):
        task_name = str(step.get("task", step.get("suite", f"step_{idx}")))
        st = str(step.get("status", "UNKNOWN"))
        detail_parts: list[str] = []
        if "confirmed_tiers" in step:
            activity = step.get("activity")
            detail_parts.append(f"足迹 {activity} 点" if activity is not None else "足迹读数未知")
            if 100 in step.get("existing_tiers", []):
                detail_parts.append("检查时 100 档已领")
            elif 100 in step["confirmed_tiers"]:
                detail_parts.append("本次确认领取 100 档")
            if 100 not in step["confirmed_tiers"]:
                detail_parts.append("未确认 100 档领取，请核对漫游")
        if "stamina_spent" in step:
            detail_parts.append(f"体力 {step['stamina_spent']}")
        if "rounds_claimed" in step:
            detail_parts.append(f"领取 {step['rounds_claimed']} 次")
        if step.get("reason"):
            detail_parts.append(redact_uid_text(str(step["reason"])))
        extra = f" — {'，'.join(detail_parts)}" if detail_parts else ""
        lines.append(f"{idx}. **{task_labels.get(task_name, task_name)}**  `{st}`{extra}")
        payload = step.get("takeover_payload")
        if isinstance(payload, dict) and payload.get("som_image_path"):
            lines.append(f"   - 脱敏接管截图：`{payload['som_image_path']}`")

    return redact_uid_text("\n".join(lines).rstrip() + "\n")


def write_morning_report(suite_result: dict[str, Any], ledger: DailyLedger) -> Path:
    summary = ledger.summary()
    game_day = str(summary.get("game_day", "unknown"))
    reports_dir = get_reports_dir()
    reports_dir.mkdir(parents=True, exist_ok=True)
    md = render_morning_report_markdown(suite_result, summary)
    dated_path = reports_dir / f"report_{game_day}.md"
    latest_path = reports_dir / "latest_report.md"
    dated_path.write_text(md, encoding="utf-8")
    latest_path.write_text(md, encoding="utf-8")
    return dated_path


def read_latest_morning_report() -> dict[str, Any]:
    latest_path = get_reports_dir() / "latest_report.md"
    summary = DailyLedger().summary()
    if not latest_path.is_file():
        return {
            "exists": False,
            "path": str(latest_path),
            "markdown": "# BetterSP 晨间代肝战报\n\n暂无历史战报，请先运行一次日常任务。\n",
            "ledger": summary,
        }
    md = latest_path.read_text(encoding="utf-8", errors="replace")
    return {
        "exists": True,
        "path": str(latest_path),
        "markdown": redact_uid_text(md),
        "ledger": summary,
    }
