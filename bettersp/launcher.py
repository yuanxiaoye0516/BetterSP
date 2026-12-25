"""Cold-start official launcher discovery, login gate, and game-world entry flow."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from bettersp.actuator import SilverPalaceSession
from bettersp.paths import get_project_root
from bettersp.perception import OcrBox
from bettersp.safety import DailyLedger
from bettersp.unstuck import escape_to_world
from bettersp.win32_admin import find_silver_palace_launcher_windows, find_silver_palace_windows

IN_GAME_PAGES: frozenset[str] = frozenset(
    {
        "GAME_MENU",
        "SETTINGS",
        "F2_ROAM_TODO",
        "F2_TRAINING_LIST",
        "DUNGEON_DETAIL_MAP",
        "ESTATE",
        "DETECTIVE_PASS",
        "REWARD_SETTLEMENT",
    }
)

MANUAL_AUTH_RE = re.compile(
    r"密码|验证码|扫码|二维码|手机登录|短信登录|实名|人脸验证|隐私政策|用户协议|同意并|服务条款|年龄确认"
)
LAUNCHER_BUSY_RE = re.compile(r"游戏运行中|正在启动|下载中|更新中|正在更新|校验中")
LAUNCHER_START_RE = re.compile(r"启动游戏|开始游戏|进入游戏")
ONE_CLICK_LOGIN_RE = re.compile(r"一?键登[录陆]")
OTHER_ACCOUNT_RE = re.compile(r"登[录陆]其他[账帐]号")
TITLE_ENTER_RE = re.compile(r"点击进入游戏|开始游戏|进入白银之城|CLICKTOSTART|^CLICK$", re.IGNORECASE)
LOADING_RE = re.compile(r"正在加载|载入中|加载中|编译着色器|连接中|连接成功|资源校验|检查资源完整性|重归白银城")


def _compact(text: str) -> str:
    return "".join(text.split())


def _resolve_windows_shortcut(link_path: Path) -> Path | None:
    if sys.platform != "win32" or not link_path.is_file():
        return None
    try:
        import pythoncom  # type: ignore[import-not-found]
        from win32com.shell import shell  # type: ignore[import-not-found]

        shortcut = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink,
            None,
            pythoncom.CLSCTX_INPROC_SERVER,
            shell.IID_IShellLink,
        )
        shortcut.QueryInterface(pythoncom.IID_IPersistFile).Load(str(link_path))
        target = shortcut.GetPath(0)[0]
        p = Path(target)
        return p if p.is_file() else None
    except Exception:
        return None


def discover_launcher_path(
    configured_path: str = "",
    workspace_root: Path | None = None,
) -> Path | None:
    """Locate official Silver Palace PC Launcher.exe without modifying anything."""
    if configured_path:
        cand = Path(configured_path)
        if cand.is_file():
            return cand

    ws = workspace_root or get_project_root().parent
    launcher_root = ws / "SilverPalaceLauncherCN"
    direct = launcher_root / "Launcher.exe"
    if direct.is_file():
        return direct

    if launcher_root.is_dir():
        for versioned in sorted(launcher_root.glob("*/SilverPalaceLauncherCN.exe"), reverse=True):
            if versioned.is_file():
                return versioned

    desktop = Path.home() / "Desktop" / "白银之城.lnk"
    resolved = _resolve_windows_shortcut(desktop)
    if resolved is not None:
        return resolved
    return None


def classify_startup_screen(boxes: Sequence[OcrBox], *, is_launcher: bool = False) -> dict[str, Any]:
    """Classify launcher, login, title, monthly card, or loading state safely."""
    compact_boxes = [(_compact(b.text), b) for b in boxes if b.text and b.text.strip()]
    words = "".join(t for t, _ in compact_boxes)

    # Rule 1: Never auto-fill passwords, captchas, or accept legal agreements
    if MANUAL_AUTH_RE.search(words):
        return {
            "stage": "NEEDS_MANUAL_AUTH",
            "action": "wait_manual",
            "target": None,
            "reason": "账号登录/验证码/协议确认需人工手动完成",
        }

    # Rule 2: Official Launcher window
    if is_launcher:
        if LAUNCHER_BUSY_RE.search(words):
            return {"stage": "LAUNCHER_BUSY", "action": "wait", "target": None}
        for txt, box in compact_boxes:
            if LAUNCHER_START_RE.search(txt):
                return {"stage": "LAUNCHER_START", "action": "click", "target": box}
        return {"stage": "LAUNCHER_IDLE", "action": "wait", "target": None}

    # Rule 3: Update-completed restart dialog
    if "更新已完成" in words:
        for txt, box in compact_boxes:
            if txt in ("确认", "确定"):
                return {"stage": "UPDATE_RESTART", "action": "click", "target": box}

    # Rule 4: Saved one-click login (strictly requires both buttons present)
    login_box = next((b for t, b in compact_boxes if ONE_CLICK_LOGIN_RE.fullmatch(t)), None)
    has_other = any(OTHER_ACCOUNT_RE.search(t) for t, _ in compact_boxes)
    if login_box is not None and has_other:
        return {"stage": "SAVED_ONE_CLICK_LOGIN", "action": "click", "target": login_box}

    # Rule 5: Monthly card claim / dismiss
    for txt, box in compact_boxes:
        if "点击领取" in txt:
            return {"stage": "MONTHLY_CLAIM", "action": "click", "target": box}
    for phrase in ("点击空白区域关闭", "点击空白处继续", "点击空白"):
        for txt, box in compact_boxes:
            if phrase in txt:
                return {"stage": "MONTHLY_CLOSE", "action": "click", "target": box}

    # Loading may overlap an animated title. Do not click through the overlay.
    if LOADING_RE.search(words):
        return {"stage": "LOADING", "action": "wait", "target": None}

    # Rule 6: Title screen enter game
    for txt, box in compact_boxes:
        if TITLE_ENTER_RE.search(txt):
            return {"stage": "CLICK_TO_ENTER", "action": "click", "target": box}

    # At 16:10 the animated title can split CLICK TO START into several boxes.
    if "登出" in words and "公告" in words:
        row = sorted(((t.upper(), b) for t, b in compact_boxes
                      if 0.34 < b.norm_center[0] < 0.66 and 0.63 < b.norm_center[1] < 0.74),
                     key=lambda item: item[1].center[0])
        if re.fullmatch(r"CLICKTOSTART?", "".join(t for t, _ in row)):
            return {"stage": "CLICK_TO_ENTER", "action": "click", "target": row[len(row) // 2][1]}

    return {"stage": "UNKNOWN_STARTUP", "action": "wait", "target": None}


def ensure_game_entered(
    session: SilverPalaceSession,
    ledger: DailyLedger,
    *,
    launcher_path: str = "",
    auto_launch: bool = True,
    claim_monthly: bool = True,
    timeout_s: float = 180.0,
    poll_s: float = 2.0,
    popen_fn: Callable[..., Any] = subprocess.Popen,
) -> dict[str, Any]:
    """Ensure Silver Palace is running, launched, logged in (saved account only), and on MAIN_WORLD."""
    session.stop_controller.check()
    steps: list[dict[str, Any]] = []
    deadline = time.monotonic() + max(5.0, float(timeout_s))

    # Step A: If no mock controller is injected and game isn't running, drive official launcher
    if session._controller is None:
        game_wins = find_silver_palace_windows()
        if not game_wins:
            if not auto_launch:
                return {
                    "task": "ensure_game_entered",
                    "status": "GAME_NOT_RUNNING",
                    "reason": "SilverPalace 未运行且未开启 auto_launch",
                    "steps": steps,
                }
            launcher_wins = find_silver_palace_launcher_windows()
            if not launcher_wins:
                exe = discover_launcher_path(launcher_path)
                if exe is None:
                    return {
                        "task": "ensure_game_entered",
                        "status": "LAUNCHER_NOT_FOUND",
                        "reason": "未找到官方启动器 Launcher.exe",
                        "steps": steps,
                    }
                popen_fn([str(exe)], cwd=str(exe.parent))
                steps.append({"action": "spawn_launcher", "path": str(exe)})
                wait_end = min(deadline, time.monotonic() + 15.0)
                while time.monotonic() < wait_end:
                    session.stop_controller.check()
                    game_wins = find_silver_palace_windows()
                    launcher_wins = find_silver_palace_launcher_windows()
                    if game_wins or launcher_wins:
                        break
                    time.sleep(min(1.0, poll_s))

            clicked_start = False
            launch_end = min(deadline, time.monotonic() + 45.0)
            while not game_wins and time.monotonic() < launch_end:
                session.stop_controller.check()
                launcher_wins = find_silver_palace_launcher_windows()
                if launcher_wins and not launcher_wins[0].get("minimized") and not clicked_start:
                    lw = launcher_wins[0]
                    if lw.get("uipi_blocked"):
                        return {
                            "task": "ensure_game_entered",
                            "status": "BLOCKED",
                            "reason": "UIPI_BLOCKED: 启动器以管理员权限运行，请提权启动 BetterSP",
                            "steps": steps,
                        }
                    tmp_sess = SilverPalaceSession(
                        hwnd=int(lw["hwnd"]),
                        screencap_method="PrintWindow",
                        mouse_method="PostMessageWithCursorPos",
                        keyboard_method="PostMessage",
                        audit_logger=session.audit_logger,
                        stop_controller=session.stop_controller,
                    )
                    try:
                        tmp_sess.connect(hwnd=int(lw["hwnd"]), auto_fallback_screencap=True)
                        lsnap = tmp_sess.sense(annotate=False)
                        lcue = classify_startup_screen(lsnap.ocr_boxes, is_launcher=True)
                        steps.append({"action": "sense_launcher", "stage": lcue["stage"]})
                        if lcue["stage"] == "LAUNCHER_START" and lcue["target"] is not None:
                            btn = lcue["target"]
                            out = tmp_sess.verified_click(
                                btn.center[0],
                                btn.center[1],
                                label=btn.text,
                                verify_delta=False,
                            )
                            steps.append({"action": "click_launcher_start", **out.to_dict()})
                            clicked_start = out.ok
                    except Exception as exc:
                        steps.append({"action": "launcher_probe_error", "error": str(exc)})
                time.sleep(min(2.0, poll_s))
                game_wins = find_silver_palace_windows()

            if not game_wins:
                return {
                    "task": "ensure_game_entered",
                    "status": "GAME_NOT_RUNNING",
                    "reason": "启动器未能在超时内拉起游戏窗口，请检查启动器更新或弹窗",
                    "steps": steps,
                }

    # Step B: Connect to game window and step through startup screens until MAIN_WORLD
    session.ensure_connected()
    if session.uipi_blocked:
        return {
            "task": "ensure_game_entered",
            "status": "BLOCKED",
            "reason": "UIPI_BLOCKED: 请以管理员身份启动 BetterSP",
            "steps": steps,
        }

    unknown_streak = 0
    title_attempts = 0
    while time.monotonic() < deadline:
        session.stop_controller.check()
        snap = session.sense(annotate=False)
        page_id = snap.page_state.page_id
        if page_id == "MAIN_WORLD":
            # Short grace check in case delayed monthly card popup appears over HUD
            grace_s = min(1.5, poll_s)
            if grace_s > 0:
                time.sleep(grace_s)
            check_snap = session.sense(annotate=False)
            if check_snap.page_state.page_id == "MAIN_WORLD":
                ledger.record_event("game_entered", "confirmed MAIN_WORLD")
                if hasattr(session, "_audit"):
                    session._audit("task", task="ensure_game_entered", status="OK")
                return {"task": "ensure_game_entered", "status": "OK", "steps": steps}
            snap = check_snap
            page_id = snap.page_state.page_id

        if page_id in IN_GAME_PAGES:
            rec = escape_to_world(session, max_steps=5)
            steps.append({"action": "recover_in_game_to_world", "from_page": page_id, "status": rec.status})
            if rec.recovered:
                ledger.record_event("game_entered", f"recovered from {page_id} to MAIN_WORLD")
                if hasattr(session, "_audit"):
                    session._audit("task", task="ensure_game_entered", status="OK", recovered_from=page_id)
                return {
                    "task": "ensure_game_entered",
                    "status": "OK",
                    "recovered_from": page_id,
                    "steps": steps,
                }
            return {
                "task": "ensure_game_entered",
                "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                "reason": f"已在游戏内 ({page_id}) 但自动返回大世界失败",
                "steps": steps,
                "takeover_payload": rec.takeover_payload,
            }

        if page_id == "DIALOGUE_STORY":
            som = session.sense(annotate=True)
            return {
                "task": "ensure_game_entered",
                "status": "NEEDS_MANUAL_STORY",
                "reason": "当前正在剧情对话中，请先结束剧情或返回大世界后再启动日常",
                "steps": steps,
                "takeover_payload": som.to_payload(),
            }

        cue = classify_startup_screen(snap.ocr_boxes, is_launcher=False)
        if cue["stage"] == "NEEDS_MANUAL_AUTH":
            som = session.sense(annotate=True)
            ledger.record_event("needs_manual_auth", cue["reason"], snapshot_path=str(som.som_path or ""))
            return {
                "task": "ensure_game_entered",
                "status": "NEEDS_MANUAL_AUTH",
                "reason": cue["reason"],
                "steps": steps,
                "takeover_payload": som.to_payload(),
            }

        if cue["stage"] in ("MONTHLY_CLAIM", "MONTHLY_CLOSE") and not claim_monthly:
            som = session.sense(annotate=True)
            return {
                "task": "ensure_game_entered",
                "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                "reason": "检测到小月卡弹窗但已关闭自动领取",
                "steps": steps,
                "takeover_payload": som.to_payload(),
            }

        if cue["action"] == "click" and cue["target"] is not None:
            unknown_streak = 0
            btn = cue["target"]
            if cue["stage"] == "CLICK_TO_ENTER":
                # An animated title changes pixels even if UE ignored PostMessage.
                if title_attempts == 2 and hasattr(session, "promote_menu_input"):
                    session.promote_menu_input()
                if title_attempts >= 5:
                    return {"task": "ensure_game_entered", "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                            "reason": "标题页点击后仍未进入游戏", "steps": steps}
                title_attempts += 1
            out = session.verified_click(btn.center[0], btn.center[1], label=btn.text, verify_delta=True)
            steps.append({"action": cue["stage"], **out.to_dict()})
            if cue["stage"] == "MONTHLY_CLAIM" and out.ok:
                ledger.mark_task_completed("monthly_card", "claimed on login")
        elif cue["stage"] == "LOADING":
            unknown_streak = 0
            steps.append({"action": "wait", "stage": cue["stage"]})
        else:
            unknown_streak += 1
            steps.append({"action": "wait", "stage": cue["stage"]})
            if unknown_streak >= (12 if title_attempts else 4) and len(snap.ocr_boxes) >= 3:
                rec = escape_to_world(session, max_steps=3)
                if rec.recovered:
                    ledger.record_event("game_entered", "recovered from unknown in-game overlay")
                    return {"task": "ensure_game_entered", "status": "OK", "steps": steps}
                payload = rec.takeover_payload or session.sense(annotate=True).to_payload()
                return {
                    "task": "ensure_game_entered",
                    "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                    "reason": "当前停留在剧情对话或未识别画面（非大世界/非登录页），已停止干等；请先切回大世界或查看预览图",
                    "steps": steps,
                    "takeover_payload": payload,
                }

        if poll_s > 0:
            time.sleep(poll_s)

    som = session.sense(annotate=True)
    return {
        "task": "ensure_game_entered",
        "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
        "reason": "进入大世界超时，请查看脱敏 SoM 截图",
        "steps": steps,
        "takeover_payload": som.to_payload(),
    }
