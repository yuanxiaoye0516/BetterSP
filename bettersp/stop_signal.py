"""Global F8 emergency stop controller for BetterSP."""

from __future__ import annotations

import ctypes
import sys
import threading

VK_F8 = 0x77


class EmergencyStopError(RuntimeError):
    """Raised immediately when the user triggers emergency stop (GUI button, MCP, or F8)."""


class StopController:
    """Thread-safe cooperative stop signal with optional Windows global F8 polling."""

    def __init__(self, *, poll_hotkey: bool = False) -> None:
        self.poll_hotkey = bool(poll_hotkey)
        self._event = threading.Event()
        self._reason = "STOPPED_BY_USER"
        self._lock = threading.Lock()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def reset(self) -> None:
        """Clear prior stop state and prime Win32 async key state."""
        with self._lock:
            self._reason = "STOPPED_BY_USER"
            self._event.clear()
        if self.poll_hotkey and sys.platform == "win32":
            try:
                ctypes.windll.user32.GetAsyncKeyState(VK_F8)
            except OSError:
                pass

    def request_stop(self, reason: str = "STOPPED_BY_USER") -> None:
        with self._lock:
            self._reason = reason
            self._event.set()

    def is_stopped(self) -> bool:
        if self._event.is_set():
            return True
        if self.poll_hotkey and sys.platform == "win32":
            try:
                if ctypes.windll.user32.GetAsyncKeyState(VK_F8) & 0x8000:
                    self.request_stop("STOPPED_BY_USER_F8")
                    return True
            except OSError:
                pass
        return False

    def check(self) -> None:
        if self.is_stopped():
            raise EmergencyStopError(self.reason)


_shared_stop_controller: StopController | None = None


def get_stop_controller() -> StopController:
    global _shared_stop_controller
    if _shared_stop_controller is None:
        _shared_stop_controller = StopController(poll_hotkey=(sys.platform == "win32"))
    return _shared_stop_controller
