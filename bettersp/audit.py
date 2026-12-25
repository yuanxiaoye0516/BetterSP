"""Structured, redacted JSONL runtime audit logger for BetterSP traceability."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from bettersp.paths import get_logs_dir
from bettersp.perception import redact_uid_text
from bettersp.safety import game_day_key

SECRET_TEXT_RE = re.compile(r"(?i)((?:token|password|secret|api[_-]?key)\s*[:=]\s*)\S+")


def sanitize_audit_value(val: Any) -> Any:
    """Recursively redact player UIDs and credential-like strings before persisting."""
    if isinstance(val, str):
        cleaned = redact_uid_text(val)
        return SECRET_TEXT_RE.sub(r"\1[REDACTED]", cleaned)
    if isinstance(val, Path):
        return sanitize_audit_value(str(val))
    if isinstance(val, dict):
        return {str(k): sanitize_audit_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [sanitize_audit_value(v) for v in val]
    if isinstance(val, tuple):
        return [sanitize_audit_value(v) for v in val]
    return val


class AuditLogger:
    """Append-only JSONL audit trail partitioned by Silver Palace game day (04:00 rollover)."""

    def __init__(self, log_dir: Path | None = None) -> None:
        self.log_dir = log_dir or get_logs_dir()

    def current_log_path(self, now: datetime | None = None) -> Path:
        return self.log_dir / f"audit_{game_day_key(now)}.jsonl"

    def record(self, kind: str, **fields: Any) -> dict[str, Any]:
        """Sanitize and append one structured event; never raises on disk I/O errors."""
        now = datetime.now()
        entry: dict[str, Any] = {
            "ts": now.isoformat(timespec="milliseconds"),
            "game_day": game_day_key(now),
            "kind": kind,
            **sanitize_audit_value(fields),
        }
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.current_log_path(now)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return entry

    def tail(self, limit: int = 30, kind: str | None = None) -> list[dict[str, Any]]:
        """Read the latest audit entries across the most recent 2 game-day log files."""
        if not self.log_dir.is_dir():
            return []
        files = sorted(self.log_dir.glob("audit_*.jsonl"))[-2:]
        entries: list[dict[str, Any]] = []
        for path in files:
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                if kind is not None and item.get("kind") != kind:
                    continue
                entries.append(item)
        return entries[-max(1, limit) :]


_shared_audit_logger: AuditLogger | None = None


def get_audit_logger() -> AuditLogger:
    global _shared_audit_logger
    if _shared_audit_logger is None:
        _shared_audit_logger = AuditLogger()
    return _shared_audit_logger
