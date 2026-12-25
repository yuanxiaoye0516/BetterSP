"""Built-in OpenAI-compatible Vision Slow-Brain agent for autonomous stuck-screen takeover."""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from bettersp.actuator import SenseSnapshot, SilverPalaceSession
from bettersp.paths import get_runtime_dir
from bettersp.perception import redact_uid_text
from bettersp.safety import DailyLedger
from bettersp.stop_signal import EmergencyStopError

ALLOWED_ACTIONS: tuple[str, ...] = (
    "click_mark",
    "click_norm",
    "press_key",
    "scroll",
    "wait",
    "done",
    "abort",
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

_SYSTEM_PROMPT = """你是 BetterSP 的视觉慢脑（Slow-Brain），负责在确定性脚本（Fast-Brain）卡住时接管《白银之城》PC 端界面。
安全红线（绝对遵守）：
1. 严禁点击任何付费、充值、购买等级、解锁行录、抽卡/破幕、买体力/补充精力、消耗钻石/水晶类按钮。
2. 严禁输入账号密码、验证码或处理协议弹窗。
3. 优先使用 click_mark（依据带编号 [#mark_id] 的 OCR 标记）；仅在目标是纯图标且无文字时才用 click_norm (nx, ny ∈ [0, 1])。
4. 只返回一个严格合法的 JSON 对象，不要附加解释文字。允许的 action：
   - {"action":"click_mark","mark_id":12,"reason":"..."}
   - {"action":"click_norm","nx":0.5,"ny":0.5,"reason":"..."}
   - {"action":"press_key","key":"ESC","reason":"..."}
   - {"action":"scroll","dy":-360,"nx":0.7,"ny":0.55,"reason":"..."}
   - {"action":"wait","seconds":1.0,"reason":"..."}
   - {"action":"done","reason":"已到达目标状态或解除卡死"}
   - {"action":"abort","reason":"遇到需人工处理的登录/付费/未知风险界面"}
"""


@dataclass
class SlowBrainConfig:
    enabled: bool = False
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    max_takeover_steps: int = 6
    timeout_s: float = 35.0

    def is_ready(self) -> bool:
        return bool(self.enabled and self.base_url.strip() and self.model.strip())

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "base_url": self.base_url.strip(),
            "model": self.model.strip(),
            "api_key": self.api_key,
            "max_takeover_steps": max(1, min(20, int(self.max_takeover_steps))),
            "timeout_s": max(5.0, min(120.0, float(self.timeout_s))),
        }

    def to_public_dict(self) -> dict[str, Any]:
        """Safe representation for MCP, GUI status, and logs — never leaks api_key."""
        return {
            "enabled": bool(self.enabled),
            "ready": self.is_ready(),
            "base_url": self.base_url.strip(),
            "model": self.model.strip(),
            "api_key_set": bool(self.api_key),
            "max_takeover_steps": max(1, min(20, int(self.max_takeover_steps))),
            "timeout_s": max(5.0, min(120.0, float(self.timeout_s))),
        }


def get_slow_brain_config_path() -> Path:
    return get_runtime_dir() / "slow_brain.json"


def load_slow_brain_config(path: Path | None = None) -> SlowBrainConfig:
    cfg_path = path or get_slow_brain_config_path()
    if not cfg_path.is_file():
        return SlowBrainConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return SlowBrainConfig()
        return SlowBrainConfig(
            enabled=bool(raw.get("enabled", False)),
            base_url=str(raw.get("base_url", "")).strip(),
            model=str(raw.get("model", "")).strip(),
            api_key=str(raw.get("api_key", "")),
            max_takeover_steps=max(1, min(20, int(raw.get("max_takeover_steps", 6)))),
            timeout_s=max(5.0, min(120.0, float(raw.get("timeout_s", 35.0)))),
        )
    except (OSError, ValueError, TypeError):
        return SlowBrainConfig()


def save_slow_brain_config(cfg: SlowBrainConfig, path: Path | None = None) -> Path:
    cfg_path = path or get_slow_brain_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(cfg.to_storage_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, cfg_path)
    return cfg_path


def parse_slow_brain_action(raw_text: str) -> dict[str, Any]:
    """Parse and validate a single JSON action emitted by the Vision Slow-Brain."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Empty Slow-Brain response")
    text = raw_text.strip()
    m = _JSON_FENCE_RE.search(text)
    if m:
        candidate = m.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"No JSON object found in Slow-Brain response: {redact_uid_text(text[:120])}")
        candidate = text[start : end + 1]
    obj = json.loads(candidate)
    if not isinstance(obj, dict):
        raise ValueError("Slow-Brain action must be a JSON object")
    action = str(obj.get("action", "")).strip().lower()
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Unsupported Slow-Brain action: {action!r}")

    normalized: dict[str, Any] = {
        "action": action,
        "reason": redact_uid_text(str(obj.get("reason", "")))[:200],
    }
    if action == "click_mark":
        normalized["mark_id"] = int(obj["mark_id"])
    elif action == "click_norm":
        nx = float(obj["nx"])
        ny = float(obj["ny"])
        if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
            raise ValueError(f"click_norm coordinates out of range [0, 1]: ({nx}, {ny})")
        normalized["nx"] = nx
        normalized["ny"] = ny
    elif action == "press_key":
        key = str(obj["key"]).strip().upper()
        if not key:
            raise ValueError("press_key requires non-empty 'key'")
        normalized["key"] = key
    elif action == "scroll":
        normalized["dy"] = int(obj.get("dy", -360))
        if "nx" in obj:
            normalized["nx"] = max(0.0, min(1.0, float(obj["nx"])))
        if "ny" in obj:
            normalized["ny"] = max(0.0, min(1.0, float(obj["ny"])))
    elif action == "wait":
        normalized["seconds"] = max(0.1, min(5.0, float(obj.get("seconds", 1.0))))
    return normalized


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
    return host in _LOOPBACK_HOSTS


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_s: float,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        if _is_loopback_url(url):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            resp_ctx = opener.open(req, timeout=timeout_s)
        else:
            resp_ctx = urllib.request.urlopen(req, timeout=timeout_s)
        with resp_ctx as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        raise RuntimeError(f"Slow-Brain HTTP {exc.code}: {redact_uid_text(err_body)}") from None
    return json.loads(raw)


def _encode_image_data_uri(img_path: Path | None) -> str | None:
    if img_path is None or not img_path.is_file():
        return None
    data = img_path.read_bytes()
    if not data:
        return None
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/png;base64,{b64}"


TransportFn = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]


class SlowBrainAgent:
    """Autonomous OpenAI-compatible Vision Slow-Brain executing strictly through SilverPalaceSession."""

    def __init__(
        self,
        config: SlowBrainConfig,
        *,
        transport_fn: TransportFn | None = None,
    ) -> None:
        self.config = config
        self.requests_made = 0
        self._transport_fn = transport_fn or _http_post_json

    def decide_next_action(
        self,
        snap: SenseSnapshot,
        goal: str,
        history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        marks_lines = []
        for box in snap.ocr_boxes[:45]:
            safe_text = redact_uid_text(box.text)
            marks_lines.append(
                f"[#{box.mark_id}] {safe_text} ({box.norm_center[0]:.3f}, {box.norm_center[1]:.3f})"
            )
        recent_hist = history[-4:]
        user_text = (
            f"当前目标：{goal}\n"
            f"当前识别页面：{snap.page_state.page_id} (conf={snap.page_state.confidence:.2f}, evidence={snap.page_state.evidence})\n"
            f"分辨率：{snap.width}x{snap.height}\n"
            f"最近历史操作：{json.dumps(recent_hist, ensure_ascii=False)}\n"
            f"屏幕 OCR 标记（已脱敏）：\n" + ("\n".join(marks_lines) if marks_lines else "（无可见文字）")
        )

        content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        data_uri = _encode_image_data_uri(snap.som_path)
        if data_uri is not None:
            content_parts.append({"type": "image_url", "image_url": {"url": data_uri}})

        endpoint = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        payload = {
            "model": self.config.model,
            "temperature": 0.1,
            "max_tokens": 256,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": content_parts},
            ],
        }
        self.requests_made += 1
        resp = self._transport_fn(endpoint, payload, headers, float(self.config.timeout_s))
        choices = resp.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError("Slow-Brain response missing 'choices'")
        msg = choices[0].get("message") or {}
        raw_content = msg.get("content", "")
        if isinstance(raw_content, list):
            raw_content = " ".join(
                str(part.get("text", "")) for part in raw_content if isinstance(part, dict)
            )
        return parse_slow_brain_action(str(raw_content))

    def takeover(
        self,
        session: SilverPalaceSession,
        ledger: DailyLedger,
        *,
        goal: str,
        reason: str = "",
        target_pages: tuple[str, ...] = (),
        max_steps: int | None = None,
    ) -> dict[str, Any]:
        """Run bounded VLM-guided recovery strictly guarded by SafetyGuard and F8 stop."""
        if not self.config.is_ready():
            return {
                "status": "SLOW_BRAIN_ERROR",
                "reason": "built-in Slow-Brain is not enabled or missing base_url/model",
                "steps": [],
            }

        limit = max(1, min(20, int(max_steps or self.config.max_takeover_steps)))
        history: list[dict[str, Any]] = []
        full_goal = f"{goal}（接管原因：{reason}）" if reason else goal

        for step_idx in range(1, limit + 1):
            session.stop_controller.check()
            snap = session.sense(annotate=True)
            if (snap.page_state.page_id in ("DIALOGUE_STORY", "REWARD_SETTLEMENT")
                    or ledger.summary().get("pending_claim")
                    or any("领取奖励" in b.text or "跳过剧情" in b.text for b in snap.ocr_boxes)):
                return {"status": "BLOCKED", "reason": "剧情或计费页面不可自动接管", "steps": history}
            if target_pages and snap.page_state.page_id in target_pages:
                if hasattr(session, "_audit"):
                    session._audit(
                        "slow_brain",
                        step=step_idx,
                        action="resolved_target_page",
                        page_id=snap.page_state.page_id,
                    )
                ledger.record_event("slow_brain_resolved", f"reached {snap.page_state.page_id} in {step_idx - 1} steps")
                return {
                    "status": "RESOLVED",
                    "final_page": snap.page_state.page_id,
                    "steps": history,
                }

            try:
                decision = self.decide_next_action(snap, full_goal, history)
            except EmergencyStopError:
                raise
            except Exception as exc:
                err_msg = redact_uid_text(str(exc))
                if self.config.api_key and self.config.api_key in err_msg:
                    err_msg = err_msg.replace(self.config.api_key, "[REDACTED]")
                if hasattr(session, "_audit"):
                    session._audit("slow_brain", step=step_idx, action="error", reason=err_msg)
                return {
                    "status": "SLOW_BRAIN_ERROR",
                    "reason": err_msg,
                    "steps": history,
                    "takeover_payload": snap.to_payload(),
                }

            action = decision["action"]
            if hasattr(session, "_audit"):
                session._audit(
                    "slow_brain",
                    step=step_idx,
                    action=action,
                    reason=decision.get("reason", ""),
                    som_path=str(snap.som_path) if snap.som_path else None,
                )

            if action == "done":
                ledger.record_event("slow_brain_resolved", decision.get("reason", "done"))
                return {
                    "status": "RESOLVED",
                    "final_page": snap.page_state.page_id,
                    "reason": decision.get("reason", ""),
                    "steps": [*history, decision],
                }
            if action == "abort":
                return {
                    "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                    "final_page": snap.page_state.page_id,
                    "reason": decision.get("reason", "slow brain aborted"),
                    "steps": [*history, decision],
                    "takeover_payload": snap.to_payload(),
                }

            exec_info: dict[str, Any]
            if action == "click_mark":
                outcome = session.click_mark(int(decision["mark_id"]))
                exec_info = outcome.to_dict()
            elif action == "click_norm":
                x = int(round(float(decision["nx"]) * snap.width))
                y = int(round(float(decision["ny"]) * snap.height))
                outcome = session.verified_click(x, y, label="slow_brain_norm")
                exec_info = outcome.to_dict()
            elif action == "press_key":
                outcome = session.press_key(str(decision["key"]))
                exec_info = outcome.to_dict()
            elif action == "scroll":
                sx = int(round(float(decision["nx"]) * snap.width)) if "nx" in decision else None
                sy = int(round(float(decision["ny"]) * snap.height)) if "ny" in decision else None
                outcome = session.verified_scroll(int(decision["dy"]), x=sx, y=sy)
                exec_info = outcome.to_dict()
            elif action == "wait":
                time.sleep(float(decision["seconds"]))
                exec_info = {"ok": True, "blocked": False, "action": "wait", "reason": "waited"}
            else:
                exec_info = {"ok": False, "blocked": False, "action": action, "reason": "unhandled"}

            history.append({"step": step_idx, "decision": decision, "outcome": exec_info})
            if exec_info.get("blocked"):
                return {
                    "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
                    "final_page": snap.page_state.page_id,
                    "reason": f"SafetyGuard blocked Slow-Brain action: {exec_info.get('reason', '')}",
                    "steps": history,
                    "takeover_payload": snap.to_payload(),
                }
            if session.settle_seconds > 0 and action != "wait":
                time.sleep(min(0.8, session.settle_seconds))

        final_snap = session.sense(annotate=True)
        return {
            "status": "NEEDS_SLOW_BRAIN_TAKEOVER",
            "final_page": final_snap.page_state.page_id,
            "reason": f"Slow-Brain exhausted max_steps={limit} without resolving",
            "steps": history,
            "takeover_payload": final_snap.to_payload(),
        }
