"""BetterSP MCP Server: mounts upstream MaaMCP 1.3.0 tools + Dual-Brain Silver Palace tools."""

from __future__ import annotations

import argparse
from typing import Any, Optional

from bettersp import __version__
from bettersp.activities import ACTIVITIES, run_activity
from bettersp.actuator import SilverPalaceSession
from bettersp.audit import get_audit_logger
from bettersp.combat import ensure_simplified_combat
from bettersp.fast_tasks import (
    claim_estate_and_dispatch,
    claim_monthly_and_mail,
    claim_roam_and_pass,
    clear_stamina,
    run_daily_suite,
)
from bettersp.launcher import discover_launcher_path, ensure_game_entered
from bettersp.paths import (
    bridge_ocr_to_maamcp,
    check_local_ocr_ready,
    ensure_runtime_dirs,
    get_ocr_dir,
    get_resource_dir,
)
from bettersp.materials import CHARACTER_SOURCES, DROPS
from bettersp.planner import (
    DUNGEON_GROUPS,
    PREP_MATERIAL_LABELS,
    TIER_LABELS,
    DungeonGoal,
    load_user_config,
    plan_stamina_runs,
    save_user_config,
)
from bettersp.report import read_latest_morning_report
from bettersp.safety import DailyLedger
from bettersp.slow_brain import load_slow_brain_config, save_slow_brain_config
from bettersp.stop_signal import get_stop_controller
from bettersp.story import skip_current_story
from bettersp.unstuck import escape_to_world
from bettersp.win32_admin import (
    find_silver_palace_launcher_windows,
    find_silver_palace_windows,
    is_current_process_admin,
)

# Prepare directories and offline OCR bridge before importing upstream maa_mcp tools
ensure_runtime_dirs()
bridge_ocr_to_maamcp()

import maa_mcp.main  # noqa: E402,F401  registers all upstream MaaMCP tools onto maa_mcp.core.mcp
from maa_mcp.core import mcp  # noqa: E402
from maa_mcp.resource import add_resource_path  # noqa: E402

# Register BetterSP's Silver Palace MaaFramework resource bundle into upstream MaaMCP
add_resource_path(str(get_resource_dir()))

_session = SilverPalaceSession()
_ledger = DailyLedger()


def get_session() -> SilverPalaceSession:
    return _session


def get_ledger() -> DailyLedger:
    return _ledger


@mcp.tool(
    name="sp_status",
    description=(
        "Diagnostic snapshot for BetterSP: live SilverPalace windows, resolution/aspect ratio, "
        "Windows UIPI elevation gap, local ppocr_v5 readiness, and today's DailyLedger."
    ),
)
def sp_status() -> dict[str, Any]:
    windows = find_silver_palace_windows()
    return {
        "name": "BetterSP",
        "version": __version__,
        "caller_is_admin": is_current_process_admin(),
        "ocr_model_ready": check_local_ocr_ready(),
        "ocr_model_dir": str(get_ocr_dir()),
        "resource_dir": str(get_resource_dir()),
        "game_windows": windows,
        "launcher_windows": find_silver_palace_launcher_windows(),
        "discovered_launcher": str(discover_launcher_path() or ""),
        "connected": _session._controller is not None,
        "current_mouse_method": _session.mouse_method,
        "current_keyboard_method": _session.keyboard_method,
        "user_config": load_user_config().to_dict(),
        "ledger": DailyLedger().summary(),
    }


@mcp.tool(
    name="sp_connect_game",
    description=(
        "Connect directly to the running SilverPalace PC window with MaaFramework Win32Controller. "
        "Default uses FramePool + PostMessage with automatic runtime escalation on input failures."
    ),
)
def sp_connect_game(
    screencap_method: str = "FramePool",
    mouse_method: str = "PostMessage",
    keyboard_method: str = "PostMessage",
    target_short_side: Optional[int] = 720,
) -> dict[str, Any]:
    return _session.connect(
        screencap_method=screencap_method,
        mouse_method=mouse_method,
        keyboard_method=keyboard_method,
        target_short_side=target_short_side,
    )


@mcp.tool(
    name="sp_sense",
    description=(
        "One-shot Slow-Brain perception: captures the live SilverPalace window, runs offline ppocr_v5 OCR, "
        "classifies the current UI page (13 Silver Palace states), masks bottom-left UID, "
        "and renders a Set-of-Mark [#id] annotated screenshot for zero-coordinate-error control."
    ),
)
def sp_sense(annotate: bool = True) -> dict[str, Any]:
    snap = _session.sense(annotate=annotate)
    return snap.to_payload()


@mcp.tool(
    name="sp_click_mark",
    description=(
        "Click a numbered [#mark_id] returned by sp_sense(). Enforces SafetyGuard (blocks paid/gacha/refill "
        "clicks), verifies visual frame delta, and escalates PostMessage -> PostMessageWithCursorPos -> Seize."
    ),
)
def sp_click_mark(
    mark_id: int,
    verify_delta: bool = True,
    allow_escalate: bool = True,
) -> dict[str, Any]:
    return _session.click_mark(mark_id, verify_delta=verify_delta, allow_escalate=allow_escalate).to_dict()


@mcp.tool(
    name="sp_click_text",
    description=(
        "Find and click visible Chinese/English UI text with SafetyGuard protection, "
        "pixel-delta verification, and automatic 3-tier Win32 input escalation."
    ),
)
def sp_click_text(
    text: str,
    verify_delta: bool = True,
    allow_escalate: bool = True,
) -> dict[str, Any]:
    return _session.click_text(text, verify_delta=verify_delta, allow_escalate=allow_escalate).to_dict()


@mcp.tool(
    name="sp_safe_click",
    description=(
        "Click an explicit pixel coordinate (x, y) in controller screenshot space after checking "
        "SafetyGuard against nearby forbidden paid/gacha/refill OCR elements."
    ),
)
def sp_safe_click(
    x: int,
    y: int,
    label: str = "",
    verify_delta: bool = True,
    allow_escalate: bool = True,
) -> dict[str, Any]:
    return _session.verified_click(
        x, y, label=label, verify_delta=verify_delta, allow_escalate=allow_escalate
    ).to_dict()


@mcp.tool(name="sp_field_step", description="One bounded world move, camera adjustment, grab or observation.")
def sp_field_step(action: str, duration_ms: int = 300, dx: int = 0, dy: int = 0) -> dict[str, Any]:
    """No free-form key codes or menu actions. Reacquire the HUD before every step."""
    if action not in ("W", "A", "S", "D", "turn", "observe", "grab"):
        return {"ok": False, "blocked": True, "reason": "unsupported action"}
    if not (50 <= duration_ms <= 1200 and abs(dx) <= 300 and abs(dy) <= 160):
        return {"ok": False, "blocked": True, "reason": "out of range"}
    _session.stop_controller.check()
    snap = _session.sense(annotate=False)
    if snap.page_state.page_id != "MAIN_WORLD" or not any(
        word in b.text for b in snap.ocr_boxes for word in ("功能轮盘", "召唤马匹", "下马")
    ):
        return {"ok": False, "blocked": True, "reason": "world HUD required"}
    if action == "turn":
        return _session.turn_camera(dx, dy).to_dict()
    if action in ("W", "A", "S", "D"):
        return _session.hold_key(action, duration_s=duration_ms / 1000).to_dict()
    label = "观察" if action == "observe" else "抓取"
    if not any(label in b.text and b.norm_center[0] > .85 for b in snap.ocr_boxes):
        return {"ok": False, "blocked": True, "reason": "missing interaction hint"}
    return _session.verified_click(
        snap.width // 2, snap.height // 2, label=label, button=int(action == "observe"),
        duration_ms=duration_ms, verify_delta=False, allow_escalate=False,
    ).to_dict()


@mcp.tool(
    name="sp_verified_scroll",
    description=(
        "Scroll at optional (x, y) with pixel-delta verification. Automatically escalates "
        "from background PostMessage wheel to cursor-positioned / foreground Seize if UE5 ignores the wheel."
    ),
)
def sp_verified_scroll(
    dy: int,
    x: Optional[int] = None,
    y: Optional[int] = None,
    allow_escalate: bool = True,
) -> dict[str, Any]:
    return _session.verified_scroll(dy, x=x, y=y, allow_escalate=allow_escalate).to_dict()


@mcp.tool(
    name="sp_press_key",
    description=(
        "Press a semantic key (e.g. 'ESC', 'F2', 'F', 'E', 'Q', 'SPACE', 'ENTER') "
        "with visual verification and automatic PostMessage -> Seize escalation."
    ),
)
def sp_press_key(
    key: str,
    verify_delta: bool = True,
    allow_escalate: bool = True,
) -> dict[str, Any]:
    return _session.press_key(key, verify_delta=verify_delta, allow_escalate=allow_escalate).to_dict()


@mcp.tool(
    name="sp_escape_to_world",
    description=(
        "Self-healing recovery: dismisses safe popups/modals or presses Esc until MAIN_WORLD is confirmed. "
        "Returns NEEDS_SLOW_BRAIN_TAKEOVER with an annotated SoM screenshot if stuck."
    ),
)
def sp_escape_to_world(max_steps: int = 6) -> dict[str, Any]:
    return escape_to_world(_session, max_steps=max_steps).to_dict()


@mcp.tool(
    name="sp_run_task",
    description=(
        "Run a Fast-Brain Silver Palace module: 'daily_suite', 'monthly_mail', 'estate_dispatch', "
        "'clear_stamina', 'roam_pass', 'hotel', 'coffee', 'vine', 'skip_story' (explicit current scene only), 'verify_combat', 'launch_and_enter', or 'escape_to_world'."
    ),
)
def sp_run_task(
    task_name: str = "daily_suite",
    budget: int = 210,
    dungeon: str = "实战锻炼",
    tier: int = 0,
    auto_combat: bool = True,
    use_saved_config: bool = False,
    scheduled: bool = False,
) -> dict[str, Any]:
    key = task_name.strip().lower()
    if scheduled:
        from bettersp.wake import desktop_ready
        if not use_saved_config or key not in ("daily_suite", *ACTIVITIES) or not desktop_ready():
            return {"status": "BLOCKED", "reason": "定时触发条件未满足"}
        # A daemon can outlive many game processes. Never reuse yesterday's HWND.
        fresh = SilverPalaceSession(stop_controller=get_stop_controller())
        ledger, config = DailyLedger(), load_user_config()
        windows = find_silver_palace_windows()
        if not windows and not config.auto_launch:
            return {"status": "GAME_NOT_RUNNING"}
        if windows and (len(windows) != 1 or windows[0]["minimized"] or windows[0]["uipi_blocked"]):
            return {"status": "BLOCKED", "reason": "请检查游戏窗口数量、最小化状态和权限"}
        if key == "daily_suite":
            return run_daily_suite(fresh, ledger, config=config)
        return run_activity(fresh, ledger, key, config=config)
    _ledger.load()
    if key in ACTIVITIES:
        return run_activity(_session, _ledger, key, auto_combat=auto_combat,
                            config=load_user_config() if use_saved_config else None)
    if key == "daily_suite":
        cfg = load_user_config() if use_saved_config else None
        return run_daily_suite(
            _session,
            _ledger,
            budget=budget,
            dungeon=dungeon,
            tier=tier,
            auto_combat=auto_combat,
            config=cfg,
        )
    if key == "skip_story":
        return skip_current_story(_session)
    if key == "monthly_mail":
        return claim_monthly_and_mail(_session, _ledger)
    if key == "estate_dispatch":
        return claim_estate_and_dispatch(_session, _ledger)
    if key == "clear_stamina":
        return clear_stamina(_session, _ledger, dungeon=dungeon, budget=budget, tier=tier, auto_combat=auto_combat)
    if key == "roam_pass":
        return claim_roam_and_pass(_session, _ledger)
    if key == "verify_combat":
        return ensure_simplified_combat(_session, _ledger)
    if key == "launch_and_enter":
        cfg = load_user_config()
        return ensure_game_entered(
            _session,
            _ledger,
            launcher_path=cfg.launcher_path,
            auto_launch=cfg.auto_launch,
            claim_monthly=cfg.claim_monthly_and_mail,
        )
    if key == "escape_to_world":
        return escape_to_world(_session).to_dict()
    raise ValueError(
        f"Unknown task_name={task_name!r}. Choose one of: daily_suite, monthly_mail, "
        "estate_dispatch, clear_stamina, roam_pass, hotel, coffee, vine, verify_combat, skip_story, launch_and_enter, escape_to_world"
    )


@mcp.tool(
    name="sp_launch_and_enter",
    description="Cold-start official Silver Palace Launcher (saved one-click account only, never types credentials) until MAIN_WORLD.",
)
def sp_launch_and_enter(
    auto_launch: bool = True,
    claim_monthly: bool = True,
    timeout_s: float = 180.0,
) -> dict[str, Any]:
    cfg = load_user_config()
    return ensure_game_entered(
        _session,
        _ledger,
        launcher_path=cfg.launcher_path,
        auto_launch=auto_launch,
        claim_monthly=claim_monthly,
        timeout_s=timeout_s,
    )


@mcp.tool(
    name="sp_get_catalog",
    description="Return the full 26-dungeon Silver Palace catalog, tier labels, and current saved UserConfig.",
)
def sp_get_catalog() -> dict[str, Any]:
    cfg = load_user_config()
    return {
        "groups": {k: list(v) for k, v in DUNGEON_GROUPS.items()},
        "character_sources": CHARACTER_SOURCES,
        "drops": DROPS,
        "prep_materials": PREP_MATERIAL_LABELS,
        "tiers": list(TIER_LABELS),
        "user_config": cfg.to_dict(),
        "planned_runs": plan_stamina_runs(cfg, summary=DailyLedger().summary()),
    }


@mcp.tool(
    name="sp_configure_plan",
    description=("Save daily cap and ordered goals. For a material goal send dungeon, character, material, "
                 "material_gap, drop_per_run. Retain progress_id on edits. Material goals disable fallback "
                 "unless use_fallback is explicitly true."),
)
def sp_configure_plan(
    dungeon: Optional[str] = None,
    budget: Optional[int] = None,
    tier: Optional[int] = None,
    prefer_double: Optional[bool] = None,
    auto_launch: Optional[bool] = None,
    goals: Optional[list[dict[str, Any]]] = None,
    use_fallback: Optional[bool] = None,
) -> dict[str, Any]:
    cfg = load_user_config()
    if dungeon is not None:
        cfg.dungeon = dungeon
    if budget is not None:
        cfg.budget = int(budget)
    if tier is not None:
        cfg.tier = int(tier)
    if prefer_double is not None:
        cfg.prefer_double = bool(prefer_double)
    if auto_launch is not None:
        cfg.auto_launch = bool(auto_launch)
    if goals is not None:
        cfg.goals = [DungeonGoal(**g) for g in goals]
        if any(g.character for g in cfg.goals):
            cfg.use_fallback = False
    if use_fallback is not None:
        cfg.use_fallback = use_fallback
    saved_path = save_user_config(cfg)
    return {
        "saved_path": str(saved_path),
        "user_config": cfg.to_dict(),
        "planned_runs": plan_stamina_runs(cfg, summary=DailyLedger().summary()),
    }


@mcp.tool(
    name="sp_get_morning_report",
    description="Return the latest Morning Battle Report Markdown and DailyLedger summary.",
)
def sp_get_morning_report() -> dict[str, Any]:
    return read_latest_morning_report()


@mcp.tool(
    name="sp_stop",
    description="Trigger emergency stop and release all held mouse/keyboard inputs immediately.",
)
def sp_stop() -> dict[str, Any]:
    get_stop_controller().request_stop("STOPPED_BY_MCP")
    _session.release_all_inputs()
    return {"stopped": True, "reason": "STOPPED_BY_MCP"}


@mcp.tool(
    name="sp_ensure_simplified_combat",
    description=(
        "Navigate to Settings and verify Silver Palace '简化模式' is selected, "
        "then return cleanly to MAIN_WORLD."
    ),
)
def sp_ensure_simplified_combat() -> dict[str, Any]:
    return ensure_simplified_combat(_session, _ledger)


@mcp.tool(
    name="sp_slow_brain_status",
    description="Return built-in VLM Slow-Brain readiness and public config (never exposes api_key).",
)
def sp_slow_brain_status() -> dict[str, Any]:
    return load_slow_brain_config().to_public_dict()


@mcp.tool(
    name="sp_configure_slow_brain",
    description=(
        "Configure the built-in OpenAI-compatible Vision Slow-Brain agent for autonomous stuck-screen takeover. "
        "API key is stored locally in runtime/slow_brain.json and never echoed back."
    ),
)
def sp_configure_slow_brain(
    enabled: Optional[bool] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    max_takeover_steps: Optional[int] = None,
) -> dict[str, Any]:
    cfg = load_slow_brain_config()
    if enabled is not None:
        cfg.enabled = bool(enabled)
    if base_url is not None:
        cfg.base_url = base_url.strip()
    if model is not None:
        cfg.model = model.strip()
    if api_key is not None:
        cfg.api_key = api_key
    if max_takeover_steps is not None:
        cfg.max_takeover_steps = max(1, min(20, int(max_takeover_steps)))
    saved_path = save_slow_brain_config(cfg)
    return {
        "saved_path": str(saved_path),
        "slow_brain": cfg.to_public_dict(),
    }


@mcp.tool(
    name="sp_recent_audit",
    description="Return recent redacted JSONL audit trail entries (connect, sense, action, recovery, task).",
)
def sp_recent_audit(limit: int = 30, kind: Optional[str] = None) -> dict[str, Any]:
    return {"entries": get_audit_logger().tail(limit=limit, kind=kind)}


@mcp.tool(
    name="sp_get_ledger",
    description="Return today's Silver Palace DailyLedger (game day rolls over at 04:00 local time).",
)
def sp_get_ledger() -> dict[str, Any]:
    return DailyLedger().summary()


def run_server(transport: str = "stdio", host: str = "127.0.0.1", port: int = 18765) -> None:
    if transport == "streamable-http":
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"Security guardrail: refusing to bind BetterSP HTTP daemon to non-loopback host {host!r}")
        mcp.run(transport="streamable-http", host=host, port=port)
    else:
        mcp.run()


def main_stdio() -> None:
    run_server(transport="stdio")


def main_http() -> None:
    parser = argparse.ArgumentParser(description="BetterSP Elevated Local Streamable-HTTP MCP Daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    run_server(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BetterSP Dual-Brain MCP Server")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    run_server(transport=args.transport, host=args.host, port=args.port)
