"""Opt-in Windows wake timers. No passwords, privilege requests or GUI unlocks."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import subprocess
import sys

from bettersp import __version__
from bettersp.activities import ACTIVITIES
from bettersp.audit import get_audit_logger
from bettersp.paths import get_project_root

TASKS = ("daily_suite", *ACTIVITIES)
DAYS = ("Daily", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def schedule(mode, task, at="", day="Daily"):
    if task not in TASKS or day not in DAYS or mode not in ("preview", "enable", "disable", "status"):
        raise ValueError("无效的计划参数")
    script = get_project_root() / "scripts" / "wake.ps1"
    args = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(script),
        "-Mode",
        mode,
        "-Activity",
        task,
    ]
    if mode in ("enable", "preview"):
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
            raise ValueError("请输入本地时间 HH:mm")
        args += ["-At", at, "-Day", day]
    proc = subprocess.run(args, capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        raise RuntimeError("Windows 计划任务操作失败，请检查同名任务、脚本执行策略和权限")
    return json.loads(proc.stdout)


def desktop_ready():
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = (wintypes.HANDLE,)
    user.GetUserObjectInformationW.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPDWORD,
    )
    handle = user.OpenInputDesktop(0, False, 1)
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(128)
        needed = wintypes.DWORD()
        return bool(
            user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), ctypes.byref(needed))
            and name.value.lower() == "default"
        )
    finally:
        user.CloseDesktop(handle)


async def trigger(task):
    from fastmcp import Client

    # The scheduler runs this in a separate normal-user process, using only the
    # already running BetterSP service. Never forward a local action to a proxy.
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    async with Client("http://127.0.0.1:18765/mcp", timeout=3600) as client:
        status = (await client.call_tool("sp_status", {})).data
        if status.get("version") != __version__:
            return "RESTART_MCP_REQUIRED"
        if not any(
            t.name == "sp_run_task" and "scheduled" in t.inputSchema.get("properties", {})
            for t in await client.list_tools()
        ):
            return "RESTART_MCP_REQUIRED"
        if not status.get("ocr_model_ready") or not status.get("caller_is_admin"):
            return "SERVICE_NOT_READY"
        if status["ledger"].get("pending_claim"):
            return "PENDING_CLAIM"
        if not desktop_ready():
            return "LOCKED_DESKTOP"
        result = await client.call_tool(
            "sp_run_task", {"task_name": task, "use_saved_config": True, "scheduled": True}
        )
        return result.data["status"]


def main(task):
    if task not in TASKS:
        return 2
    try:
        status = asyncio.run(trigger(task)) if desktop_ready() else "LOCKED_DESKTOP"
    except Exception as exc:
        # Ignore transport exception contents, which can include raw responses.
        status = "MCP_ERROR_" + type(exc).__name__
    get_audit_logger().record("wake", task=task, status=status)
    return 0 if status in ("OK", "SKIPPED", "SKIPPED_WEEKLY_CAP") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
