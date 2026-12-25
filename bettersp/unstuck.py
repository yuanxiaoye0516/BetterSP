"""Self-healing recovery engine to escape stuck modals/details back to MAIN_WORLD."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from bettersp.actuator import SilverPalaceSession

SAFE_DISMISS_LABELS: tuple[str, ...] = (
    "点击空白区域关闭",
    "点击空白",
    "知道了",
    "返回",
    "关闭",
    "取消",
)


@dataclass
class RecoveryReport:
    recovered: bool
    status: str  # "RECOVERED" | "NEEDS_SLOW_BRAIN_TAKEOVER" | "BLOCKED"
    steps_taken: int
    final_page: str
    trace: list[dict[str, Any]] = field(default_factory=list)
    takeover_payload: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "recovered": self.recovered,
            "status": self.status,
            "steps_taken": self.steps_taken,
            "final_page": self.final_page,
            "trace": self.trace,
            "takeover_payload": self.takeover_payload,
        }


def _emit_recovery(session: SilverPalaceSession, rep: RecoveryReport) -> RecoveryReport:
    if hasattr(session, "_audit"):
        session._audit(
            "recovery",
            recovered=rep.recovered,
            status=rep.status,
            steps_taken=rep.steps_taken,
            final_page=rep.final_page,
        )
    return rep


def escape_to_world(session: SilverPalaceSession, max_steps: int = 6) -> RecoveryReport:
    """Iteratively dismiss safe popups / press Esc until MAIN_WORLD is reached.

    If recovery loops or exhausts max_steps, captures an annotated SoM screenshot
    and returns NEEDS_SLOW_BRAIN_TAKEOVER so an AI Slow-Brain can inspect and resolve.
    """
    trace: list[dict[str, Any]] = []
    seen_signatures: dict[tuple[str, tuple[str, ...]], int] = {}
    last_esc_delta = 0.0

    for step_idx in range(1, max_steps + 1):
        snap = session.sense(annotate=False)
        page_id = snap.page_state.page_id
        # Guard against transient fade-in frames right after ESC closes GAME_MENU
        if page_id == "UNKNOWN_MODAL" and len(snap.ocr_boxes) <= 4 and last_esc_delta >= 15.0:
            if session.settle_seconds > 0:
                time.sleep(min(0.85, session.settle_seconds * 1.8))
            snap = session.sense(annotate=False)
            page_id = snap.page_state.page_id
        if page_id == "MAIN_WORLD":
            return _emit_recovery(
                session,
                RecoveryReport(
                    recovered=True,
                    status="RECOVERED",
                    steps_taken=step_idx - 1,
                    final_page=page_id,
                    trace=trace,
                ),
            )

        if page_id == "DIALOGUE_STORY":
            return _emit_recovery(session, RecoveryReport(
                recovered=False, status="NEEDS_MANUAL_STORY", steps_taken=step_idx - 1,
                final_page=page_id, trace=trace,
            ))

        sig = (page_id, tuple(b.text for b in snap.ocr_boxes[:12]))
        seen_signatures[sig] = seen_signatures.get(sig, 0) + 1
        if seen_signatures[sig] >= 3:
            # Detected stuck loop - immediately escalate to Slow-Brain
            takeover_snap = session.sense(annotate=True)
            return _emit_recovery(
                session,
                RecoveryReport(
                    recovered=False,
                    status="NEEDS_SLOW_BRAIN_TAKEOVER",
                    steps_taken=step_idx - 1,
                    final_page=page_id,
                    trace=trace,
                    takeover_payload=takeover_snap.to_payload(),
                ),
            )

        if page_id == "SETTINGS":
            # Combat settings can swallow ESC while the control has keyboard focus.
            close = next((b for b in snap.ocr_boxes if b.text.strip() in ("X", "×", "x")
                          and b.norm_center[0] > 0.92 and b.norm_center[1] < 0.09), None)
            if close and step_idx == 1:
                result = session.verified_click(*close.center, label="关闭设置", verify_delta=False)
                trace.append({"step": step_idx, "page": page_id, "action": result.to_dict()})
                if result.blocked:
                    return _emit_recovery(session, RecoveryReport(False, "BLOCKED", step_idx, page_id, trace))
                if session.settle_seconds:
                    time.sleep(0.8)
                continue

        # Priority 1: click an explicit safe dismiss/close control if visible
        dismiss_box = next(
            (b for lbl in SAFE_DISMISS_LABELS for b in snap.ocr_boxes if lbl in b.text),
            None,
        )
        if dismiss_box is not None and page_id in (
            "MONTHLY_CARD_POPUP",
            "REWARD_SETTLEMENT",
            "UNKNOWN_MODAL",
        ):
            outcome = session.verified_click(
                dismiss_box.center[0],
                dismiss_box.center[1],
                label=dismiss_box.text,
            )
            trace.append({"step": step_idx, "page": page_id, "action": outcome.to_dict()})
            if outcome.blocked:
                takeover_snap = session.sense(annotate=True)
                return _emit_recovery(
                    session,
                    RecoveryReport(
                        recovered=False,
                        status="BLOCKED",
                        steps_taken=step_idx,
                        final_page=page_id,
                        trace=trace,
                        takeover_payload=takeover_snap.to_payload(),
                    ),
                )
            continue

        # Priority 2: send Escape key (with automatic escalation from PostMessage -> Seize)
        outcome = session.press_key("ESC", verify_delta=True, allow_escalate=True)
        last_esc_delta = outcome.delta
        trace.append({"step": step_idx, "page": page_id, "action": outcome.to_dict()})
        if outcome.ok and outcome.delta >= 15.0 and session.settle_seconds > 0:
            time.sleep(min(0.90, session.settle_seconds * 2.0))
        if outcome.blocked:
            takeover_snap = session.sense(annotate=True)
            return _emit_recovery(
                session,
                RecoveryReport(
                    recovered=False,
                    status="BLOCKED",
                    steps_taken=step_idx,
                    final_page=page_id,
                    trace=trace,
                    takeover_payload=takeover_snap.to_payload(),
                ),
            )

        # If Esc produced no change on a modal, try clicking safe top-left/bottom-center dismiss
        if not outcome.ok and dismiss_box is not None:
            fallback = session.verified_click(
                dismiss_box.center[0],
                dismiss_box.center[1],
                label=f"fallback:{dismiss_box.text}",
            )
            trace.append({"step": step_idx, "page": page_id, "fallback": fallback.to_dict()})

    # Final check after max_steps
    final_snap = session.sense(annotate=True)
    if final_snap.page_state.page_id == "MAIN_WORLD":
        return _emit_recovery(
            session,
            RecoveryReport(
                recovered=True,
                status="RECOVERED",
                steps_taken=max_steps,
                final_page="MAIN_WORLD",
                trace=trace,
            ),
        )
    return _emit_recovery(
        session,
        RecoveryReport(
            recovered=False,
            status="NEEDS_SLOW_BRAIN_TAKEOVER",
            steps_taken=max_steps,
            final_page=final_snap.page_state.page_id,
            trace=trace,
            takeover_payload=final_snap.to_payload(),
        ),
    )
