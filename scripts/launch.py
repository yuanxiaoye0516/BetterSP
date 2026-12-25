"""Unified UTF-8 Python launcher for BetterSP GUI, daily CLI, and elevated MCP daemon.

Kept strictly decoupled from .cmd batch parsing so Windows cmd.exe only ever runs
pure-ASCII CRLF wrapper lines.
"""

from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
VENV_PYTHONW = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
LOGS_DIR = PROJECT_ROOT / "runtime" / "logs"
CRASH_LOG = LOGS_DIR / "gui_crash.log"
SMOKE_MARKER = LOGS_DIR / ".gui_smoke_ok"


def _safe_redact(text: str) -> str:
    try:
        from bettersp.perception import redact_uid_text

        return redact_uid_text(text)
    except Exception:
        return text


def _report_crash(title: str, exc: BaseException, *, show_dialog: bool = True) -> None:
    tb = _safe_redact(traceback.format_exc())
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().isoformat(timespec="seconds")
        with CRASH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== [{stamp}] {title} ===\n{tb}\n")
    except OSError:
        pass
    if show_dialog and sys.platform == "win32":
        msg = _safe_redact(
            f"BetterSP 启动失败：{exc}\n\n详细日志已写入：\n{CRASH_LOG}"
        )
        try:
            ctypes.windll.user32.MessageBoxW(0, msg, title, 0x10)
        except OSError:
            pass


def _elevate_via_runas(exe: Path, args: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            str(exe),
            args,
            str(PROJECT_ROOT),
            1,
        )
        return int(rc) > 32
    except OSError:
        return False


def _is_admin() -> bool:
    try:
        from bettersp.win32_admin import is_current_process_admin

        return is_current_process_admin()
    except Exception:
        return False


def _is_pythonw() -> bool:
    return Path(sys.executable).name.lower() == "pythonw.exe"


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _run_smoke_worker() -> int:
    try:
        from bettersp.gui import build_gui

        root, app = build_gui(withdraw=True, auto_poll=True)
        root.update_idletasks()
        app.refresh_status()
        root.destroy()
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        SMOKE_MARKER.write_text("OK", encoding="utf-8")
        return 0
    except BaseException as exc:
        _report_crash("BetterSP GUI Smoke Error", exc, show_dialog=False)
        return 1


def _run_smoke_parent() -> int:
    exe = VENV_PYTHONW if VENV_PYTHONW.is_file() else Path(sys.executable)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    SMOKE_MARKER.unlink(missing_ok=True)
    proc = subprocess.run(
        [str(exe), str(Path(__file__).resolve()), "gui", "--smoke-gui-worker"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
    )
    ok = proc.returncode == 0 and SMOKE_MARKER.is_file()
    SMOKE_MARKER.unlink(missing_ok=True)
    if ok:
        print("SMOKE_GUI_OK")
        return 0
    print(f"SMOKE_GUI_FAIL rc={proc.returncode} err={proc.stderr.strip()}", file=sys.stderr)
    return 1


def _run_gui(args: argparse.Namespace) -> int:
    script = str(Path(__file__).resolve())
    if args.smoke_gui_worker:
        return _run_smoke_worker()
    if args.smoke_gui:
        return _run_smoke_parent()

    is_admin = _is_admin()
    if sys.platform == "win32" and not is_admin and not args.elevated and not args.no_elevate:
        target_exe = VENV_PYTHONW if VENV_PYTHONW.is_file() else Path(sys.executable)
        if _elevate_via_runas(target_exe, f'"{script}" gui --elevated --foreground'):
            return 0
        # User declined UAC or elevation unavailable: fall through to non-admin GUI

    if not args.foreground and not _is_pythonw() and VENV_PYTHONW.is_file():
        flag = "--elevated" if is_admin else "--no-elevate"
        subprocess.Popen(
            [str(VENV_PYTHONW), script, "gui", flag, "--foreground"],
            cwd=str(PROJECT_ROOT),
        )
        return 0

    try:
        from bettersp.gui import main as gui_main

        return int(gui_main() or 0)
    except BaseException as exc:
        _report_crash("BetterSP 可视化控制台启动失败", exc, show_dialog=True)
        return 1


def _run_daily(args: argparse.Namespace) -> int:
    script = str(Path(__file__).resolve())
    if sys.platform == "win32" and not _is_admin() and not args.elevated and not args.no_elevate:
        target_exe = VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable)
        if _elevate_via_runas(target_exe, f'"{script}" daily --elevated'):
            return 0

    try:
        from bettersp import __version__
        from bettersp.cli import main as cli_main

        print("=" * 56)
        print(f"  BetterSP v{__version__} - 快脑日常清体力执行窗口")
        print("  按 F8 可随时紧急停止；完成后自动打印晨间代肝战报")
        print("=" * 56)
        rc = cli_main(["run", "--task", "daily_suite", "--use-config"])
        print("\n" + "=" * 20 + " 晨间代肝战报 " + "=" * 20)
        cli_main(["report"])
        return rc
    except BaseException as exc:
        _report_crash("BetterSP 日常任务异常", exc, show_dialog=False)
        print(f"\n[BetterSP] 运行出错：{exc}\n详细日志：{CRASH_LOG}", file=sys.stderr)
        return 1
    finally:
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                input("\n按回车键关闭窗口...")
            except EOFError:
                pass


def _run_mcp(args: argparse.Namespace) -> int:
    script = str(Path(__file__).resolve())
    if sys.platform == "win32" and not _is_admin() and not args.elevated and not args.no_elevate:
        target_exe = VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable)
        if _elevate_via_runas(target_exe, f'"{script}" mcp --elevated --port {args.port}'):
            return 0

    try:
        from bettersp import __version__
        from bettersp.server import run_server

        print("=" * 56)
        print(f"  BetterSP v{__version__} - 本地管理员 MCP 服务 (127.0.0.1:{args.port}/mcp)")
        print("  仅绑定本机回环地址；按 Ctrl+C 停止服务")
        print("=" * 56)
        run_server(transport="streamable-http", host="127.0.0.1", port=args.port)
        return 0
    except KeyboardInterrupt:
        print("\n[BetterSP] MCP 服务已手动停止。")
        return 0
    except BaseException as exc:
        _report_crash("BetterSP MCP 服务异常", exc, show_dialog=False)
        print(f"\n[BetterSP] MCP 服务出错：{exc}\n详细日志：{CRASH_LOG}", file=sys.stderr)
        return 1
    finally:
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                input("\n按回车键关闭窗口...")
            except EOFError:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(description="BetterSP Unified Launcher")
    parser.add_argument("mode", choices=("gui", "daily", "mcp"))
    parser.add_argument("--port", type=int, choices=(18765, 18766), default=18765)
    parser.add_argument("--elevated", action="store_true")
    parser.add_argument("--no-elevate", action="store_true")
    parser.add_argument("--foreground", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--smoke-gui", action="store_true")
    parser.add_argument("--smoke-gui-worker", action="store_true")
    args = parser.parse_args(argv)

    if args.dry_run:
        print(f"DRY_RUN_OK:{args.mode}")
        return 0

    if args.mode == "gui":
        return _run_gui(args)
    if args.mode == "daily":
        return _run_daily(args)
    if args.mode == "mcp":
        return _run_mcp(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
