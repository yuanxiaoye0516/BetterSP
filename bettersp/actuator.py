"""Closed-loop Win32 actuator with pixel-delta verification and 3-tier input escalation."""

from __future__ import annotations

import ctypes
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from bettersp.audit import AuditLogger, get_audit_logger
from bettersp.perception import (
    MaaOcrEngine,
    OcrBox,
    PageClassifier,
    PageState,
    compute_frame_delta,
    get_ocr_engine,
    render_som_screenshot,
)
from bettersp.safety import SafetyDecision, SafetyGuard
from bettersp.stop_signal import StopController, get_stop_controller
from bettersp.win32_admin import find_silver_palace_windows, is_current_process_admin

INPUT_ESCALATION_ORDER: tuple[str, ...] = (
    "PostMessage",
    "PostMessageWithCursorPos",
    "Seize",
)

SEMANTIC_KEYS: dict[str, int] = {
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "SPACE": 0x20,
    "TAB": 0x09,
    "SHIFT": 0x10,
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
    "0": 0x30,
    "1": 0x31,
    "2": 0x32,
    "3": 0x33,
    "4": 0x34,
    "5": 0x35,
    "6": 0x36,
    "7": 0x37,
    "8": 0x38,
    "9": 0x39,
    "F": 0x46,
    "E": 0x45,
    "Q": 0x51,
    "W": 0x57,
    "A": 0x41,
    "S": 0x53,
    "D": 0x44,
}


@dataclass
class SenseSnapshot:
    image: np.ndarray
    width: int
    height: int
    ocr_boxes: list[OcrBox]
    page_state: PageState
    som_path: Path | None = None
    timestamp: float = field(default_factory=time.time)

    def to_payload(self, max_marks: int = 80) -> dict[str, Any]:
        return {
            "page": self.page_state.to_dict(),
            "resolution": {"width": self.width, "height": self.height},
            "mark_count": len(self.ocr_boxes),
            "marks": [b.to_dict() for b in self.ocr_boxes[:max_marks]],
            "som_image_path": str(self.som_path) if self.som_path else None,
            "timestamp": round(self.timestamp, 3),
        }


@dataclass
class ActionOutcome:
    ok: bool
    action: str
    method_used: str
    delta: float
    escalated: bool = False
    blocked: bool = False
    reason: str = ""
    safety_decision: SafetyDecision | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "method_used": self.method_used,
            "frame_delta": round(self.delta, 3),
            "escalated": self.escalated,
            "blocked": self.blocked,
            "reason": self.reason,
        }


def resolve_vk_code(key: str | int) -> int:
    if isinstance(key, int):
        return key
    upper = key.strip().upper()
    if upper in SEMANTIC_KEYS:
        return SEMANTIC_KEYS[upper]
    if len(upper) == 1 and ("A" <= upper <= "Z" or "0" <= upper <= "9"):
        return ord(upper)
    raise ValueError(f"Unsupported semantic key: {key!r}")


class SilverPalaceSession:
    """Manages connection, perception caching, SafetyGuard, and closed-loop Win32 actions."""

    def __init__(
        self,
        *,
        controller: Any | None = None,
        controller_factory: Callable[[int, str, str, str], Any] | None = None,
        ocr_engine: MaaOcrEngine | None = None,
        safety_guard: SafetyGuard | None = None,
        hwnd: int | None = None,
        screencap_method: str = "FramePool",
        mouse_method: str = "PostMessage",
        keyboard_method: str = "PostMessage",
        target_short_side: int | None = 720,
        delta_threshold: float = 1.2,
        settle_seconds: float = 0.45,
        uipi_blocked: bool = False,
        audit_logger: AuditLogger | None = None,
        stop_controller: StopController | None = None,
    ) -> None:
        self._controller = controller
        self._controller_factory = controller_factory or self._default_win32_factory
        self._ocr_engine = ocr_engine
        self.safety_guard = safety_guard or SafetyGuard()
        self.hwnd = hwnd
        self.screencap_method = screencap_method
        self.mouse_method = mouse_method
        self.keyboard_method = keyboard_method
        self.target_short_side = target_short_side
        self.delta_threshold = delta_threshold
        self.settle_seconds = settle_seconds
        self.uipi_blocked = uipi_blocked
        self.audit_logger = (
            audit_logger
            if audit_logger is not None
            else (get_audit_logger() if controller is None else None)
        )
        self.stop_controller = (
            stop_controller
            if stop_controller is not None
            else (get_stop_controller() if controller is None else StopController(poll_hotkey=False))
        )
        self.last_snapshot: SenseSnapshot | None = None
        self.window_info: dict[str, Any] = {}

    def _audit(self, kind: str, **fields: Any) -> None:
        if self.audit_logger is not None:
            self.audit_logger.record(kind, **fields)

    def _finish_action(self, outcome: ActionOutcome) -> ActionOutcome:
        self._audit("action", **outcome.to_dict())
        return outcome

    def _default_win32_factory(
        self, hwnd: int, screencap_method: str, mouse_method: str, keyboard_method: str
    ) -> Any:
        from maa.controller import Win32Controller
        from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

        sc_map = {
            "FramePool": MaaWin32ScreencapMethodEnum.FramePool,
            "PrintWindow": MaaWin32ScreencapMethodEnum.PrintWindow,
            "GDI": MaaWin32ScreencapMethodEnum.GDI,
            "DXGI_DesktopDup_Window": MaaWin32ScreencapMethodEnum.DXGI_DesktopDup_Window,
            "ScreenDC": MaaWin32ScreencapMethodEnum.ScreenDC,
        }
        in_map = {
            "PostMessage": MaaWin32InputMethodEnum.PostMessage,
            "PostMessageWithCursorPos": MaaWin32InputMethodEnum.PostMessageWithCursorPos,
            "Seize": MaaWin32InputMethodEnum.Seize,
        }
        ctrl = Win32Controller(
            hwnd,
            screencap_method=sc_map.get(screencap_method, MaaWin32ScreencapMethodEnum.FramePool),
            mouse_method=in_map.get(mouse_method, MaaWin32InputMethodEnum.PostMessage),
            keyboard_method=in_map.get(keyboard_method, MaaWin32InputMethodEnum.PostMessage),
        )
        if self.target_short_side is None:
            ctrl.set_screenshot_use_raw_size(True)
        else:
            ctrl.set_screenshot_target_short_side(self.target_short_side)
        if not ctrl.post_connection().wait().succeeded:
            raise RuntimeError(f"Win32Controller connection failed for hwnd={hwnd} ({screencap_method}/{mouse_method})")
        return ctrl

    def connect(
        self,
        *,
        hwnd: int | None = None,
        screencap_method: str | None = None,
        mouse_method: str | None = None,
        keyboard_method: str | None = None,
        target_short_side: int | None = 720,
        auto_fallback_screencap: bool = True,
    ) -> dict[str, Any]:
        if screencap_method:
            self.screencap_method = screencap_method
        if mouse_method:
            self.mouse_method = mouse_method
        if keyboard_method:
            self.keyboard_method = keyboard_method
        self.target_short_side = target_short_side

        if hwnd is None:
            wins = find_silver_palace_windows()
            if not wins:
                raise RuntimeError("No running SilverPalace window found. Launch the game first.")
            info = wins[0]
            self.hwnd = int(info["hwnd"])
            self.uipi_blocked = bool(info["uipi_blocked"])
            self.window_info = info
        else:
            self.hwnd = int(hwnd)
            self.window_info = {"hwnd": self.hwnd, "caller_is_admin": is_current_process_admin()}

        if self.window_info.get("minimized"):
            raise RuntimeError("SilverPalace window is minimized. Restore it (do not minimize) before connecting.")

        chosen_ctrl = None
        chosen_sc = self.screencap_method
        if auto_fallback_screencap and self._controller_factory == self._default_win32_factory:
            sc_candidates = tuple(dict.fromkeys((self.screencap_method, "FramePool", "PrintWindow", "GDI")))
            first_ctrl = None
            first_sc = self.screencap_method
            for sc in sc_candidates:
                try:
                    cand = self._controller_factory(self.hwnd, sc, self.mouse_method, self.keyboard_method)
                except Exception:
                    continue
                if first_ctrl is None:
                    first_ctrl = cand
                    first_sc = sc
                try:
                    job = cand.post_screencap().wait()
                    img = job.get() if (job.succeeded and hasattr(job, "get")) else getattr(cand, "cached_image", None)
                    if img is not None and getattr(img, "size", 0) > 0 and int(img[::16, ::16].max()) >= 3:
                        chosen_ctrl = cand
                        chosen_sc = sc
                        break
                except Exception:
                    continue
            if chosen_ctrl is None:
                if first_ctrl is None:
                    raise RuntimeError(f"All screencap backends failed for hwnd={self.hwnd}")
                chosen_ctrl = first_ctrl
                chosen_sc = first_sc
            if chosen_sc != self.screencap_method:
                self._audit("screencap_fallback", requested=self.screencap_method, selected=chosen_sc, hwnd=self.hwnd)
                self.screencap_method = chosen_sc
        else:
            chosen_ctrl = self._controller_factory(
                self.hwnd, self.screencap_method, self.mouse_method, self.keyboard_method
            )

        self._controller = chosen_ctrl
        self._audit(
            "connect",
            hwnd=self.hwnd,
            screencap=self.screencap_method,
            mouse=self.mouse_method,
            uipi_blocked=self.uipi_blocked,
            client_width=self.window_info.get("client_width"),
            client_height=self.window_info.get("client_height"),
        )
        return {
            "connected": True,
            "hwnd": self.hwnd,
            "screencap_method": self.screencap_method,
            "mouse_method": self.mouse_method,
            "keyboard_method": self.keyboard_method,
            "target_short_side": self.target_short_side,
            "uipi_blocked": self.uipi_blocked,
            "read_only_warning": (
                "Target game runs elevated while BetterSP is non-admin: screenshots work, "
                "but Windows UIPI will block input. Run scripts/BetterSP-启动管理员MCP服务.cmd."
                if self.uipi_blocked
                else ""
            ),
            "window": self.window_info,
        }

    def ensure_connected(self) -> Any:
        if self._controller is None:
            self.connect()
        return self._controller

    def grab(self) -> np.ndarray:
        self.stop_controller.check()
        ctrl = self.ensure_connected()
        job = ctrl.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError("Screencap failed on controller")
        img = job.get() if hasattr(job, "get") else getattr(ctrl, "cached_image", None)
        if img is None:
            img = getattr(ctrl, "cached_image", None)
        if img is None or getattr(img, "size", 0) == 0:
            raise RuntimeError("Controller returned empty screencap image")
        return img

    def sense(
        self,
        *,
        annotate: bool = True,
        region_norm: tuple[float, float, float, float] | None = None,
    ) -> SenseSnapshot:
        image = self.grab()
        engine = self._ocr_engine or get_ocr_engine()
        boxes = engine.recognize(image, region_norm=region_norm)
        page_state = PageClassifier.classify(boxes, image_shape=image.shape[:2])
        som_path = render_som_screenshot(image, boxes, page_state, mask_uid=True) if annotate else None
        snap = SenseSnapshot(
            image=image,
            width=int(image.shape[1]),
            height=int(image.shape[0]),
            ocr_boxes=boxes,
            page_state=page_state,
            som_path=som_path,
        )
        self.last_snapshot = snap
        self._audit(
            "sense",
            page_id=page_state.page_id,
            confidence=page_state.confidence,
            width=snap.width,
            height=snap.height,
            mark_count=len(boxes),
            som_path=str(som_path) if som_path else None,
        )
        return snap

    def _switch_input_method(self, mouse_method: str, keyboard_method: str | None = None) -> None:
        kb = keyboard_method or ("Seize" if mouse_method == "Seize" else self.keyboard_method)
        self.mouse_method = mouse_method
        self.keyboard_method = kb
        if self.hwnd is not None:
            self._controller = self._controller_factory(self.hwnd, self.screencap_method, mouse_method, kb)

    def promote_menu_input(self) -> None:
        """A still-visible menu is stronger evidence of missed input than a moving background."""
        self.stop_controller.check()
        if self.hwnd and self.window_info and not self.uipi_blocked and self.mouse_method != "Seize":
            self._switch_input_method("Seize")
            self._audit("recovery", reason="menu_unchanged", mouse=self.mouse_method)

    def ensure_seize_for_combat(self) -> None:
        """Ensure foreground Seize input mode for UE5 3D combat so attacks/WASD/skills are not dropped."""
        if self.hwnd is None or self.uipi_blocked or not self.window_info:
            return
        if self.mouse_method != "Seize" or self.keyboard_method != "Seize":
            self._switch_input_method("Seize", keyboard_method="Seize")
            self._audit("combat_input_seize", mouse=self.mouse_method, keyboard=self.keyboard_method)

    def turn_camera(self, dx: int, dy: int = 0) -> ActionOutcome:
        """Send a relative 3D camera yaw/pitch turn via Win32 SendInput (with PostMessage fallback)."""
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"turn_camera(dx={dx})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED",
                )
            )
        if self.hwnd is None or not self.window_info:
            return self._finish_action(
                ActionOutcome(
                    ok=True,
                    action=f"turn_camera(dx={dx})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    reason="mock_camera_turn",
                )
            )
        if sys.platform == "win32":
            self.ensure_seize_for_combat()
            user32 = ctypes.windll.user32
            if user32.GetForegroundWindow() != int(self.hwnd):
                try:
                    user32.SetForegroundWindow(int(self.hwnd))
                    time.sleep(0.04)
                except OSError:
                    pass

            class _MOUSEINPUT(ctypes.Structure):
                _fields_ = [
                    ("dx", ctypes.c_long),
                    ("dy", ctypes.c_long),
                    ("mouseData", ctypes.c_ulong),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_size_t),
                ]

            class _INPUT_UNION(ctypes.Union):
                _fields_ = [("mi", _MOUSEINPUT)]

            class _INPUT(ctypes.Structure):
                _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_UNION)]

            inp = _INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(int(dx), int(dy), 0, 0x0001, 0, 0)))
            sent = int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)))
            if sent == 0:
                # Fallback to WM_MOUSEMOVE relative step if SendInput is unavailable
                w = self.last_snapshot.width if self.last_snapshot is not None else 1152
                h = self.last_snapshot.height if self.last_snapshot is not None else 720
                cx, cy = w // 2, h // 2
                tx = max(0, min(w - 1, cx + int(dx)))
                ty = max(0, min(h - 1, cy + int(dy)))
                user32.PostMessageW(int(self.hwnd), 0x0200, 0, (cy << 16) | cx)
                user32.PostMessageW(int(self.hwnd), 0x0200, 0, (ty << 16) | tx)
        return self._finish_action(
            ActionOutcome(
                ok=True,
                action=f"turn_camera(dx={dx})",
                method_used="Seize",
                delta=0.0,
                reason="camera_yaw_sent",
            )
        )

    def _raw_click(self, x: int, y: int, button: int = 0, duration_ms: int = 60) -> bool:
        ctrl = self.ensure_connected()
        if not ctrl.post_touch_down(int(x), int(y), contact=button).wait().succeeded:
            return False
        try:
            if duration_ms > 0:
                self._wait_held(duration_ms / 1000.0)
        finally:
            released = ctrl.post_touch_up(contact=button).wait().succeeded
        return bool(released)

    def _wait_held(self, duration_s: float) -> None:
        # Check F8 while a movement or attack pulse is active, and release in finally.
        while duration_s > 0:
            self.stop_controller.check()
            interval = min(.05, duration_s)
            time.sleep(interval)
            duration_s -= interval

    def _raw_scroll(self, dx: int, dy: int) -> bool:
        ctrl = self.ensure_connected()
        return bool(ctrl.post_scroll(int(dx), int(dy)).wait().succeeded)

    def _raw_key(self, vk: int) -> bool:
        ctrl = self.ensure_connected()
        return bool(ctrl.post_click_key(int(vk)).wait().succeeded)

    def verified_click(
        self,
        x: int,
        y: int,
        *,
        label: str = "",
        button: int = 0,
        duration_ms: int = 60,
        verify_delta: bool = True,
        allow_escalate: bool = True,
    ) -> ActionOutcome:
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click({x},{y})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED: BetterSP is not elevated; run scripts/BetterSP-启动管理员MCP服务.cmd",
                )
            )

        snap = self.last_snapshot or self.sense(annotate=False)
        decision = self.safety_guard.check_click(x, y, snap.ocr_boxes, image_shape=snap.image.shape[:2])
        if not decision.allowed:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click({x},{y})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason=decision.reason,
                    safety_decision=decision,
                )
            )

        before = self.grab() if verify_delta else None
        start_idx = (
            INPUT_ESCALATION_ORDER.index(self.mouse_method)
            if self.mouse_method in INPUT_ESCALATION_ORDER
            else 0
        )
        candidates = INPUT_ESCALATION_ORDER[start_idx:] if allow_escalate else (self.mouse_method,)

        last_delta = 0.0
        for step_idx, method in enumerate(candidates):
            if step_idx > 0:
                self._switch_input_method(method)
            posted = self._raw_click(x, y, button=button, duration_ms=duration_ms)
            if not verify_delta:
                return self._finish_action(
                    ActionOutcome(
                        ok=posted,
                        action=f"click({x},{y}){' ' + label if label else ''}",
                        method_used=method,
                        delta=0.0,
                        escalated=step_idx > 0,
                        reason="unverified_click_posted" if posted else "post_failed",
                    )
                )
            time.sleep(self.settle_seconds)
            after = self.grab()
            last_delta = compute_frame_delta(before, after)
            if last_delta >= self.delta_threshold:
                return self._finish_action(
                    ActionOutcome(
                        ok=True,
                        action=f"click({x},{y}){' ' + label if label else ''}",
                        method_used=method,
                        delta=last_delta,
                        escalated=step_idx > 0,
                        reason="verified_visual_change",
                    )
                )
            before = after

        return self._finish_action(
            ActionOutcome(
                ok=False,
                action=f"click({x},{y}){' ' + label if label else ''}",
                method_used=self.mouse_method,
                delta=last_delta,
                escalated=len(candidates) > 1,
                reason=f"no_visual_change_after_escalation (delta={last_delta:.2f} < {self.delta_threshold})",
            )
        )

    def click_mark(self, mark_id: int, *, verify_delta: bool = True, allow_escalate: bool = True) -> ActionOutcome:
        if self.last_snapshot is None:
            self.sense(annotate=False)
        assert self.last_snapshot is not None
        target = next((b for b in self.last_snapshot.ocr_boxes if b.mark_id == mark_id), None)
        if target is None:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click_mark(#{mark_id})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    reason=f"mark_id #{mark_id} not found in latest snapshot (run sp_sense first)",
                )
            )
        decision = self.safety_guard.check_text_target(target.text)
        if not decision.allowed:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click_mark(#{mark_id}:{target.text})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason=decision.reason,
                    safety_decision=decision,
                )
            )
        return self.verified_click(
            target.center[0],
            target.center[1],
            label=target.text,
            verify_delta=verify_delta,
            allow_escalate=allow_escalate,
        )

    def click_text(
        self,
        text_pattern: str,
        *,
        region_norm: tuple[float, float, float, float] | None = None,
        verify_delta: bool = True,
        allow_escalate: bool = True,
        refresh: bool = True,
    ) -> ActionOutcome:
        snap = self.sense(annotate=False, region_norm=region_norm) if (refresh or self.last_snapshot is None) else self.last_snapshot
        matches = [b for b in snap.ocr_boxes if text_pattern in b.text]
        if not matches:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click_text({text_pattern})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    reason=f"text '{text_pattern}' not visible on current screen ({snap.page_state.page_id})",
                )
            )
        target = matches[0]
        decision = self.safety_guard.check_text_target(target.text)
        if not decision.allowed:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"click_text({text_pattern})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason=decision.reason,
                    safety_decision=decision,
                )
            )
        return self.verified_click(
            target.center[0],
            target.center[1],
            label=target.text,
            verify_delta=verify_delta,
            allow_escalate=allow_escalate,
        )

    def verified_scroll(
        self,
        dy: int,
        *,
        dx: int = 0,
        x: int | None = None,
        y: int | None = None,
        allow_escalate: bool = True,
    ) -> ActionOutcome:
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"scroll(dx={dx},dy={dy})",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED: BetterSP is not elevated",
                )
            )
        ctrl = self.ensure_connected()
        before = self.grab()
        if x is not None and y is not None:
            ctrl.post_touch_move(int(x), int(y), contact=0).wait()

        start_idx = (
            INPUT_ESCALATION_ORDER.index(self.mouse_method)
            if self.mouse_method in INPUT_ESCALATION_ORDER
            else 0
        )
        candidates = INPUT_ESCALATION_ORDER[start_idx:] if allow_escalate else (self.mouse_method,)
        last_delta = 0.0
        for step_idx, method in enumerate(candidates):
            if step_idx > 0:
                self._switch_input_method(method)
                if x is not None and y is not None:
                    self.ensure_connected().post_touch_move(int(x), int(y), contact=0).wait()
            self._raw_scroll(dx, dy)
            time.sleep(self.settle_seconds)
            after = self.grab()
            last_delta = compute_frame_delta(before, after)
            if last_delta >= self.delta_threshold:
                return self._finish_action(
                    ActionOutcome(
                        ok=True,
                        action=f"scroll(dx={dx},dy={dy})",
                        method_used=method,
                        delta=last_delta,
                        escalated=step_idx > 0,
                        reason="verified_scroll_change",
                    )
                )
            before = after
        return self._finish_action(
            ActionOutcome(
                ok=False,
                action=f"scroll(dx={dx},dy={dy})",
                method_used=self.mouse_method,
                delta=last_delta,
                escalated=len(candidates) > 1,
                reason=f"scroll_no_visual_change (delta={last_delta:.2f} < {self.delta_threshold})",
            )
        )

    def hold_mouse_left(
        self,
        duration_s: float = 0.55,
        x: int | None = None,
        y: int | None = None,
    ) -> ActionOutcome:
        """Send a timed left-mouse hold pulse for simplified combat basic attacks."""
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action="hold_attack",
                    method_used=self.mouse_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED",
                )
            )
        if x is not None and y is not None:
            tx, ty = int(x), int(y)
        elif self.last_snapshot is not None:
            tx, ty = self.last_snapshot.width // 2, self.last_snapshot.height // 2
        else:
            tx, ty = 640, 360
        posted = self._raw_click(tx, ty, button=0, duration_ms=max(50, int(duration_s * 1000)))
        return self._finish_action(
            ActionOutcome(
                ok=posted,
                action=f"hold_attack({duration_s:.2f}s)",
                method_used=self.mouse_method,
                delta=0.0,
                reason="combat_attack_pulse" if posted else "post_failed",
            )
        )

    def hold_key(
        self, key: str | int, duration_s: float = 0.25, *,
        until: Callable[[np.ndarray], bool] | None = None,
    ) -> ActionOutcome:
        """Hold a semantic key briefly (e.g. 'W' to approach post-combat reward beacon)."""
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"hold_key({key})",
                    method_used=self.keyboard_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED",
                )
            )
        vk = resolve_vk_code(key)
        ctrl = self.ensure_connected()
        posted = False
        if hasattr(ctrl, "post_key_down") and hasattr(ctrl, "post_key_up"):
            if ctrl.post_key_down(int(vk)).wait().succeeded:
                try:
                    if until is not None:
                        deadline = time.monotonic() + duration_s
                        while time.monotonic() < deadline:
                            if until(self.grab()):
                                break
                            self._wait_held(.008)
                    elif duration_s > 0:
                        self._wait_held(duration_s)
                finally:
                    posted = bool(ctrl.post_key_up(int(vk)).wait().succeeded)
        elif until is None:
            posted = self._raw_key(vk)
        return self._finish_action(
            ActionOutcome(
                ok=posted,
                action=f"hold_key({key},{duration_s:.2f}s)",
                method_used=self.keyboard_method,
                delta=0.0,
                reason="key_hold_sent" if posted else "post_failed",
            )
        )

    def lock_target(self) -> ActionOutcome:
        """Press middle mouse button at screen center once to lock enemy target in combat."""
        self.stop_controller.check()
        if self.last_snapshot is not None:
            cx, cy = self.last_snapshot.width // 2, self.last_snapshot.height // 2
        else:
            cx, cy = 640, 360
        return self.verified_click(
            cx,
            cy,
            label="lock_target(MMB)",
            button=2,
            duration_ms=50,
            verify_delta=False,
            allow_escalate=False,
        )

    def release_all_inputs(self) -> None:
        """Best-effort release of mouse buttons and movement key on task exit or F8 stop."""
        ctrl = self._controller
        if ctrl is None:
            return
        for fn in (
            lambda: ctrl.post_touch_up(contact=0).wait(),
            lambda: ctrl.post_touch_up(contact=1).wait(),
            *(lambda code=ord(key): ctrl.post_key_up(code).wait()
              for key in "WASD" if hasattr(ctrl, "post_key_up")),
        ):
            try:
                fn()
            except Exception:
                pass

    def press_key(
        self,
        key: str | int,
        *,
        verify_delta: bool = True,
        allow_escalate: bool = True,
    ) -> ActionOutcome:
        self.stop_controller.check()
        if self.uipi_blocked:
            return self._finish_action(
                ActionOutcome(
                    ok=False,
                    action=f"key({key})",
                    method_used=self.keyboard_method,
                    delta=0.0,
                    blocked=True,
                    reason="UIPI_BLOCKED: BetterSP is not elevated",
                )
            )
        vk = resolve_vk_code(key)
        before = self.grab() if verify_delta else None
        candidates = (
            ("PostMessage", "Seize") if (allow_escalate and self.keyboard_method != "Seize") else (self.keyboard_method,)
        )
        last_delta = 0.0
        for step_idx, kb_method in enumerate(candidates):
            if step_idx > 0:
                self._switch_input_method(self.mouse_method, keyboard_method=kb_method)
            posted = self._raw_key(vk)
            if not verify_delta:
                return self._finish_action(
                    ActionOutcome(
                        ok=posted,
                        action=f"key({key})",
                        method_used=kb_method,
                        delta=0.0,
                        escalated=step_idx > 0,
                        reason="unverified_key_posted" if posted else "post_failed",
                    )
                )
            time.sleep(self.settle_seconds)
            after = self.grab()
            last_delta = compute_frame_delta(before, after)
            if last_delta >= self.delta_threshold:
                return self._finish_action(
                    ActionOutcome(
                        ok=True,
                        action=f"key({key})",
                        method_used=kb_method,
                        delta=last_delta,
                        escalated=step_idx > 0,
                        reason="verified_key_change",
                    )
                )
            before = after
        return self._finish_action(
            ActionOutcome(
                ok=False,
                action=f"key({key})",
                method_used=self.keyboard_method,
                delta=last_delta,
                escalated=len(candidates) > 1,
                reason=f"key_no_visual_change (delta={last_delta:.2f} < {self.delta_threshold})",
            )
        )
