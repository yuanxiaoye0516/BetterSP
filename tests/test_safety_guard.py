from datetime import datetime
from pathlib import Path

from bettersp.perception import OcrBox, redact_uid_text
from bettersp.safety import DailyLedger, SafetyGuard, game_day_key
from bettersp.win32_admin import mask_uid_region
import numpy as np


def _box(mark_id: int, text: str, x: int, y: int, w: int = 120, h: int = 40) -> OcrBox:
    return OcrBox(
        mark_id=mark_id,
        text=text,
        score=0.99,
        bbox=(x, y, w, h),
        center=(x + w // 2, y + h // 2),
        norm_center=((x + w // 2) / 1280.0, (y + h // 2) / 720.0),
    )


def test_blocks_forbidden_paid_and_gacha_targets():
    guard = SafetyGuard()
    for word in ("破幕", "免费领取唤取", "购买等级", "解锁行录", "充值", "唤取十连", "补充精力", "购买体力", "销毁"):
        dec = guard.check_text_target(word)
        assert not dec.allowed
        assert dec.code == "BLOCKED_BY_SAFETY_GUARD"


def test_allows_safe_free_reward_targets():
    guard = SafetyGuard()
    for word in ("一键收取", "领取", "实战锻炼", "城中漫游", "免费领取", "当前可领取"):
        dec = guard.check_text_target(word)
        assert dec.allowed, f"Unexpectedly blocked safe label: {word}"


def test_blocks_click_on_confirm_inside_dangerous_modal():
    guard = SafetyGuard()
    items = [
        _box(1, "是否消耗晶钻补充精力？", 480, 260, 320, 40),
        _box(2, "确认", 700, 430, 120, 45),
        _box(3, "取消", 460, 430, 120, 45),
    ]
    assert not guard.check_click(750, 450, items, image_shape=(720, 1280)).allowed
    assert guard.check_click(510, 450, items, image_shape=(720, 1280)).allowed


def test_blocks_click_near_forbidden_button():
    guard = SafetyGuard()
    items = [_box(1, "解锁行录", 900, 600, 140, 45)]
    # Even slightly outside box edge within proximity_norm should be blocked
    assert not guard.check_click(890, 610, items, image_shape=(720, 1280)).allowed
    assert guard.check_click(200, 200, items, image_shape=(720, 1280)).allowed


def test_mask_uid_region_modifies_only_bottom_left():
    img = np.full((720, 1280, 3), 200, dtype=np.uint8)
    masked = mask_uid_region(img)
    assert masked.shape == img.shape
    # Bottom-left must be darkened
    assert float(masked[690:715, 20:180].mean()) < 60.0
    # Center untouched
    assert int(masked[360, 640, 0]) == 200


def test_daily_ledger_and_rollover(tmp_path: Path):
    assert game_day_key(datetime(2026, 12, 22, 3, 59)) == "2026-12-21"
    assert game_day_key(datetime(2026, 12, 22, 4, 0)) == "2026-12-22"

    ledger = DailyLedger(path=tmp_path / "ledger.json")
    ledger.set_budget(210)
    ledger.record_stamina(60, "实战锻炼")
    ledger.mark_task_completed("mail", "all")

    reloaded = DailyLedger(path=tmp_path / "ledger.json")
    summary = reloaded.summary()
    assert summary["stamina_spent"] == 60
    assert summary["budget_limit"] == 210
    assert "mail" in summary["completed_tasks"]


def test_redact_uid_text_variants():
    assert redact_uid_text("UID:1234567890") == "UID:[REDACTED]"
    assert redact_uid_text("uid：98765432") == "uid：[REDACTED]"
    assert redact_uid_text("白银之城 UID 100200300") == "白银之城 UID [REDACTED]"
    assert redact_uid_text("240/240") == "240/240"
    assert redact_uid_text("146m") == "146m"
