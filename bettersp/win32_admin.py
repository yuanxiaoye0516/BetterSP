"""Win32 window discovery, elevation/UIPI diagnostics, and UID privacy masking."""

from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from typing import Any

import cv2
import numpy as np

SILVER_PALACE_TITLE_RE = re.compile(r"^SilverPalace\s*$", re.IGNORECASE)
IGNORED_SUBSTRINGS = ("ok-sp", "bettersp", "installer", "monitor")
GAME_EXE_NAME = "silverpalaceclient-win64-shipping.exe"
LAUNCHER_EXE_NAMES = ("launcher.exe", "silverpalacelaunchercn.exe")
EXCLUDED_LAUNCHER_CLASSES = (
    "UnrealWindow",
    "CabinetWClass",
    "Chrome_WidgetWin_1",
    "CASCADIA_HOSTING_WINDOW_CLASS",
    "ConsoleWindowClass",
    "MozillaWindowClass",
)


def get_window_class_name(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    try:
        length = ctypes.windll.user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
        return buf.value if length > 0 else ""
    except OSError:
        return ""


def get_process_image_name(pid: int) -> str:
    """Return executable basename (e.g. SilverPalaceClient-Win64-Shipping.exe) or '' on denial."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        ok = kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size))
        if not ok or not buf.value:
            return ""
        full = buf.value.replace("/", "\\")
        return full.rsplit("\\", 1)[-1]
    except OSError:
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def is_silver_palace_game_window(title: str, class_name: str, exe_name: str) -> bool:
    """Strictly match only the actual UE5 Silver Palace game client window."""
    low_title = (title or "").lower()
    if any(s in low_title for s in IGNORED_SUBSTRINGS):
        return False
    low_exe = (exe_name or "").strip().lower()
    if low_exe:
        return low_exe == GAME_EXE_NAME and (
            class_name == "UnrealWindow" or bool(SILVER_PALACE_TITLE_RE.match(title or ""))
        )
    # When exe name is unreadable due to elevation gap, require exact UnrealWindow + title
    return class_name == "UnrealWindow" and bool(SILVER_PALACE_TITLE_RE.match(title or ""))


def is_silver_palace_launcher_window(title: str, class_name: str, exe_name: str) -> bool:
    """Match only the official Silver Palace PC launcher window (never browsers/Explorer/game)."""
    low_title = (title or "").lower()
    if any(s in low_title for s in IGNORED_SUBSTRINGS):
        return False
    if class_name in EXCLUDED_LAUNCHER_CLASSES:
        return False
    low_exe = (exe_name or "").strip().lower()
    if low_exe in LAUNCHER_EXE_NAMES:
        return ("白银之城" in (title or "")) or ("silverpalace" in low_title) or ("launcher" in low_title)
    if not low_exe and (title or "").strip() == "白银之城":
        return True
    return False


def is_current_process_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def _is_pid_elevated(pid: int) -> bool | None:
    """Return True if target PID runs elevated, False if non-elevated, None if unknown."""
    if sys.platform != "win32" or pid <= 0:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20

    kernel32 = ctypes.windll.kernel32
    advapi32 = ctypes.windll.advapi32

    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        # Access denied from a non-admin caller almost always means elevated/protected process
        return True if not is_current_process_admin() else None
    try:
        h_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_token)):
            return None
        try:
            elevation = wintypes.DWORD(0)
            ret_len = wintypes.DWORD(0)
            ok = advapi32.GetTokenInformation(
                h_token,
                TokenElevation,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(ret_len),
            )
            if not ok:
                return None
            return bool(elevation.value)
        finally:
            kernel32.CloseHandle(h_token)
    finally:
        kernel32.CloseHandle(h_proc)


def get_window_metrics(hwnd: int) -> dict[str, Any]:
    """Query client rect, logical DPI, minimized flag, and aspect ratio for a Win32 hwnd."""
    if sys.platform != "win32" or not hwnd:
        return {
            "client_width": 0,
            "client_height": 0,
            "aspect_ratio": 0.0,
            "dpi": 96,
            "minimized": False,
        }
    user32 = ctypes.windll.user32
    rc = wintypes.RECT()
    ok = user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rc))
    w = int(rc.right - rc.left) if ok else 0
    h = int(rc.bottom - rc.top) if ok else 0
    minimized = bool(user32.IsIconic(wintypes.HWND(hwnd)))
    dpi = 96
    try:
        val = user32.GetDpiForWindow(wintypes.HWND(hwnd))
        if val:
            dpi = int(val)
    except AttributeError:
        pass
    ratio = round(w / h, 4) if h > 0 else 0.0
    return {
        "client_width": w,
        "client_height": h,
        "aspect_ratio": ratio,
        "dpi": dpi,
        "minimized": minimized,
    }


def _enumerate_matching_windows(matcher) -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    caller_admin = is_current_process_admin()
    results: list[dict[str, Any]] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return True
        length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
        title = buf.value
        class_name = get_window_class_name(int(hwnd))
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        exe_name = get_process_image_name(int(pid.value))
        if not matcher(title, class_name, exe_name):
            return True

        metrics = get_window_metrics(int(hwnd))
        target_elevated = _is_pid_elevated(int(pid.value))
        uipi_blocked = bool(target_elevated is True and not caller_admin)

        results.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "trimmed_title": title.strip(),
                "class_name": class_name,
                "exe_name": exe_name,
                "is_elevated": target_elevated,
                "caller_is_admin": caller_admin,
                "uipi_blocked": uipi_blocked,
                **metrics,
            }
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    results.sort(key=lambda r: r["client_width"] * r["client_height"], reverse=True)
    return results


def find_silver_palace_windows() -> list[dict[str, Any]]:
    """Enumerate live Silver Palace UE5 game client windows with UIPI diagnostics."""
    return _enumerate_matching_windows(is_silver_palace_game_window)


def find_silver_palace_launcher_windows() -> list[dict[str, Any]]:
    """Enumerate live official Silver Palace launcher windows with UIPI diagnostics."""
    return _enumerate_matching_windows(is_silver_palace_launcher_window)


def mask_uid_region(image: np.ndarray) -> np.ndarray:
    """Return a copy with the bottom-left UID region masked out for privacy."""
    out = image.copy()
    h, w = out.shape[:2]
    x2 = int(round(w * 0.20))
    y1 = int(round(h * 0.91))
    cv2.rectangle(out, (0, y1), (x2, h), (18, 18, 22), thickness=-1)
    cv2.putText(
        out,
        "UID MASKED",
        (max(6, int(w * 0.01)), min(h - 6, y1 + int((h - y1) * 0.65))),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(0.4, h / 1400.0),
        (190, 200, 215),
        1,
        cv2.LINE_AA,
    )
    return out
