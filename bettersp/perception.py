"""Cross-aspect-ratio normalized perception, PageClassifier, and Set-of-Mark rendering."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bettersp.planner import ALL_DUNGEONS, DUNGEON_GROUPS
from bettersp.paths import get_resource_dir, get_screenshots_dir
from bettersp.win32_admin import mask_uid_region

UID_TEXT_RE = re.compile(r"(?i)(uid\s*[:：]?\s*)\d{5,12}")


def redact_uid_text(text: str) -> str:
    """Redact numeric player UIDs from OCR text so logs, JSON, and MCP payloads never leak account IDs."""
    return UID_TEXT_RE.sub(r"\1[REDACTED]", text)


@dataclass(frozen=True)
class OcrBox:
    mark_id: int
    text: str
    score: float
    bbox: tuple[int, int, int, int]  # (x, y, w, h) in controller image pixels
    center: tuple[int, int]
    norm_center: tuple[float, float]  # (nx, ny) in [0.0, 1.0]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PageState:
    page_id: str
    confidence: float
    evidence: list[str]
    suggested_actions: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


GAME_MENU_ANCHORS: tuple[str, ...] = (
    "城中大事", "待办事项", "角色", "搭档", "商城", "破幕", "侦探行令",
    "地图", "城中动向", "背包", "委托", "同谋", "能力映现", "危情等级",
    "地产", "菜单", "邮件", "设置", "脱离卡死",
)

SETTINGS_ANCHORS: tuple[str, ...] = (
    "操作模式", "简化模式", "经典模式", "辅助化解", "进攻辅助", "自动释放",
    "图像质量", "显示模式", "分辨率", "图像颜色设置", "人群密度", "帧率",
    "垂直同步", "场景质量", "当前设备负载", "主音量", "音效音量", "按键设置",
)

MAIN_WORLD_SOLO_ANCHORS: tuple[str, ...] = ("功能轮盘", "召唤马匹", "下马")
MAIN_WORLD_MULTI_ANCHORS: tuple[str, ...] = (
    "功能轮盘", "召唤马匹", "下马", "抓取", "观察", "缓行", "冲刺", "跳跃",
    "待办", "漫游", "F2", "F3", "F1", "Tab", "Alt",
)

TRAINING_LIST_ANCHORS: tuple[str, ...] = (*DUNGEON_GROUPS, "培养目标", *ALL_DUNGEONS)

WORLD_OR_ENTRY_EXCLUSIONS: tuple[str, ...] = (
    "功能轮盘", "召唤马匹", "下马", "抓取", "观察", "冲刺", "跳跃",
    "开启历练", "进入历练", "快速移动", "开始战斗", "击败所有敌人",
)

COMBAT_HUD_ANCHORS: tuple[str, ...] = ("化解", "闪避", "锁定", "处决", "大招")


ESTATE_ANCHORS: tuple[str, ...] = (
    "城市地产", "当前可领取", "房产证券", "协助总览", "协助报告",
    "协助编队", "一键协助", "一键派遣", "再次派遣", "开始协助", "流动沙龙",
)


def locate_reward_marker(image: np.ndarray) -> tuple[int, int] | None:
    """White, split book symbol over the reward orb or on the edge of the view."""
    if image is None or image.ndim != 3 or not image.size:
        return None
    h, w = image.shape[:2]
    scale = h / 720
    if scale < .5:
        return None
    # Model the two pages, bottom rules and central diamond, without game assets.
    glyph = np.zeros((19, 25), np.uint8)
    cv2.fillConvexPoly(glyph, np.int32([(7, 4), (9, 4), (11, 7), (11, 11), (6, 10)]), 230)
    cv2.line(glyph, (5, 5), (2, 12), 180, 1)
    cv2.line(glyph, (3, 12), (10, 12), 168, 1)
    glyph[15:17, 5:11] = 220
    glyph = np.maximum(glyph, glyph[:, ::-1])
    glyph[3:5, 12] = 215
    glyph[13:15, 12] = 190
    glyph = cv2.resize(cv2.GaussianBlur(glyph, (3, 3), .55), None, fx=scale, fy=scale)
    y0, y1 = round(h * .11), round(h * .76)
    gray = cv2.cvtColor(image[y0:y1], cv2.COLOR_BGR2GRAY)
    gray[:round(.11*h), :round(.17*w)] = 0
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(gray, glyph, cv2.TM_CCOEFF_NORMED))
    patch = gray[y:y + glyph.shape[0], x:x + glyph.shape[1]]
    if score < .735 or patch.max() < 207 or patch.std() < 36:
        return None
    return x + glyph.shape[1] // 2, y + y0 + glyph.shape[0] // 2


def locate_reward_beacon(image: np.ndarray) -> tuple[int, int] | None:
    """Locate the glowing blue-white post-combat reward beacon while masking minimap and HUD."""
    if image is None or getattr(image, "size", 0) == 0 or image.ndim != 3:
        return None
    h, w = image.shape[:2]
    y1, y2 = int(h * 0.10), int(h * 0.78)
    roi = image[y1:y2, :]
    b, g, r = cv2.split(roi)
    glow = (
        ((b > 205) & (g > 165) & (r > 145) & ((b.astype(np.int16) - r.astype(np.int16)) >= 8))
        | ((b > 225) & (g > 225) & (r > 225))
    ).astype(np.uint8)

    # Mask out top-left minimap and bottom-right shortcut HUD
    minimap_y = max(0, int(h * 0.26) - y1)
    minimap_x = int(w * 0.19)
    if minimap_y > 0:
        glow[:minimap_y, :minimap_x] = 0
    hud_y = max(0, int(h * 0.42) - y1)
    hud_x = int(w * 0.85)
    if hud_y < glow.shape[0]:
        glow[hud_y:, hud_x:] = 0

    closed = cv2.morphologyEx(glow, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    num, _labels, stats, cents = cv2.connectedComponentsWithStats(closed, 8)
    min_area = max(120, int(h * w * 0.00022))
    min_h = int(h * 0.03)
    best: tuple[int, int, int] | None = None
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        comp_h = int(stats[i, cv2.CC_STAT_HEIGHT])
        if area < min_area or comp_h < min_h:
            continue
        cx = int(round(float(cents[i][0])))
        cy = int(round(float(cents[i][1]) + y1))
        if best is None or area > best[0]:
            best = (area, cx, cy)
    return (best[1], best[2]) if best is not None else None


def mail_claim_disabled(image: np.ndarray, boxes: Sequence[OcrBox]) -> bool:
    """Require both mail controls and the dim grey disabled button, outside the UID mask."""
    h, w = image.shape[:2]
    labels = [b for b in boxes if b.text.strip() == "领取全部"
              and .15 < b.norm_center[0] < .27 and b.norm_center[1] > .86]
    if len(labels) != 1 or not any("删除已读" in b.text or "邮件附件" in b.text for b in boxes):
        return False
    x, y = labels[0].center
    roi = image[max(0, y - round(h * .014)):y + round(h * .014), x:x + round(w * .044)]
    if not roi.size:
        return False
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return 18 <= np.median(gray) < 85 and 60 < np.percentile(gray, 98) < 168


def has_red_dot(image: np.ndarray, cx: int, cy: int, radius: int = 16) -> bool:
    """Return True if a bright red notification dot appears inside the given square neighborhood."""
    if image is None or getattr(image, "size", 0) == 0 or image.ndim != 3:
        return False
    h, w = image.shape[:2]
    x1, x2 = max(0, cx - radius), min(w, cx + radius + 1)
    y1, y2 = max(0, cy - radius), min(h, cy + radius + 1)
    if x2 <= x1 or y2 <= y1:
        return False
    b, g, r = cv2.split(image[y1:y2, x1:x2])
    return int(np.count_nonzero((r > 180) & (g < 115) & (b < 100))) >= 6


def find_roam_milestone_red_dots(
    image: np.ndarray,
    ocr_boxes: Sequence[OcrBox],
) -> list[tuple[int, int, int]]:
    """Detect claimable 20/40/60/80/100 activity gift boxes on F2_ROAM_TODO by red dots."""
    if image is None or getattr(image, "size", 0) == 0 or image.ndim != 3:
        return []
    h, w = image.shape[:2]
    click_x = int(round(w * 0.171))
    dx_dot = int(round(w * 0.014))
    dy_dot = int(round(h * 0.019))
    r_small = max(12, int(h * 0.025))
    r_large = max(16, int(h * 0.032))
    results: list[tuple[int, int, int]] = []
    for idx, tier in enumerate((20, 40, 60, 80, 100)):
        anchored = next(
            (b for b in ocr_boxes if b.norm_center[0] <= 0.28 and .27 < b.norm_center[1] < .68 and b.text.strip() == str(tier)),
            None,
        )
        click_y = anchored.center[1] if anchored is not None else int(round(h * (0.638 - idx * 0.080)))
        if has_red_dot(image, click_x + dx_dot, click_y - dy_dot, radius=r_small) or has_red_dot(
            image, click_x, click_y, radius=r_large
        ):
            results.append((tier, click_x, click_y))
    return results


def read_roam_progress(image: np.ndarray, boxes: Sequence[OcrBox]) -> tuple[int | None, list[int]]:
    """Read the separate score and verify claimed ticks on the live 720p milestone column."""
    score = None
    for box in boxes:
        x, y = box.norm_center
        text = "".join(box.text.split())
        match = re.fullmatch(r"(?:活跃度)?([0-9]{1,3})/100", text)
        if match and x < .45:
            score = int(match[1])
        if .13 < x < .26 and .70 < y < .76 and re.fullmatch(r"[0-9]{1,3}", text):
            score = int(text)
    if score is None or score < 20:
        return score, []
    h, w = image.shape[:2]
    scale = h / 720
    anchors = [b for b in boxes if .10 < b.norm_center[0] < .28 and .30 < b.norm_center[1] < .66
               and b.text.strip() in ("20", "40", "60", "80", "100")]
    if len({b.text.strip() for b in anchors}) < 3:
        return score, []
    x = round(np.median([b.center[0] for b in anchors]) - 45 * scale)
    if x < 20 * scale or x >= w:
        return score, []
    tick = np.zeros((17, 23), np.uint8)
    cv2.polylines(tick, [np.int32([(2, 7), (8, 13), (20, 2)])], False, 255, 2, cv2.LINE_AA)
    confirmed = []
    for tier in range(20, min(score, 100) + 1, 20):
        y = round((501 - 2.6 * tier) * scale)
        crop = image[y-round(14*scale):y+round(14*scale), x-round(16*scale):x+round(16*scale)]
        if not crop.size or has_red_dot(image, x + round(14*scale), y - round(12*scale), round(7*scale)):
            continue
        gray = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (32, 28))
        if cv2.matchTemplate(gray, tick, cv2.TM_CCOEFF_NORMED).max() > .64:
            confirmed.append(tier)
    return score, confirmed


def find_dungeon_card_go_button(
    ocr_boxes: Sequence[OcrBox],
    dungeon: str,
    width: int,
    height: int,
) -> OcrBox | None:
    """Pair a dungeon title on F2_TRAINING_LIST with its clickable 前往 button (grid or list layout)."""
    title_box = next((b for b in ocr_boxes if dungeon in b.text), None)
    if title_box is None:
        return None
    go_boxes = [b for b in ocr_boxes if b.text.strip() == "前往"]

    # Grid-card layout (日常筹备 / 潜质探索): 前往 sits below the title in the same column
    below = [
        g
        for g in go_boxes
        if abs(g.center[0] - title_box.center[0]) <= width * 0.11
        and height * 0.04 <= (g.center[1] - title_box.center[1]) <= height * 0.58
    ]
    if below:
        return min(below, key=lambda g: g.center[1] - title_box.center[1])

    # Row-list layout (行装整顿 / 手法积累 / 重案回顾): 前往 sits right of the title on the same row
    same_row = [
        g
        for g in go_boxes
        if g.center[0] > title_box.center[0]
        and abs(g.center[1] - title_box.center[1]) <= height * 0.06
    ]
    if same_row:
        return min(same_row, key=lambda g: g.center[0] - title_box.center[0])

    return title_box


def locate_menu_icon(
    ocr_boxes: Sequence[OcrBox],
    width: int,
    height: int,
    page_id: str,
    icon: str,
) -> tuple[int, int] | None:
    """Locate Mail envelope or Settings gear icon on GAME_MENU, preferring literal OCR text."""
    literal = "邮件" if icon == "mail" else "设置"
    lit_box = next((b for b in ocr_boxes if literal in b.text), None)
    if lit_box is not None:
        return lit_box.center

    if page_id != "GAME_MENU":
        return None

    row1_labels = ("城中大事", "待办事项", "角色", "搭档", "商城", "破幕", "侦探行令", "地图")
    row1 = [b for b in ocr_boxes if any(lbl in b.text for lbl in row1_labels)]
    if row1:
        row1_y = int(round(sum(b.center[1] for b in row1) / len(row1)))
    else:
        row1_y = int(round(height * 0.4486))
    icon_y = max(20, row1_y - int(round(height * 0.128)))

    if icon == "mail":
        b1 = next((b for b in ocr_boxes if "破幕" in b.text), None)
        b2 = next((b for b in ocr_boxes if "侦探行令" in b.text), None)
        if b1 is not None and b2 is not None:
            icon_x = (b1.center[0] + b2.center[0]) // 2
        else:
            icon_x = int(round(width * 0.738))
        return (icon_x, icon_y)

    if icon == "settings":
        icon_x = int(round(width * 0.812))
        return (icon_x, icon_y)

    return None


# 13 canonical UI states for Silver Palace (resolution-independent anchor matching)
PAGE_RULES: tuple[tuple[str, tuple[str, ...], int, list[str]], ...] = (
    (
        "MONTHLY_CARD_POPUP",
        ("点击领取", "点击空白区域关闭", "月卡", "剩余天数"),
        1,
        ["Click '点击领取' or '点击空白区域关闭'"],
    ),
    (
        "REWARD_SETTLEMENT",
        ("挑战成功", "消耗精力", "再来一次", "领取成功", "点击空白", "领取奖励", "单倍", "双倍", "继续挑战"),
        1,
        ["Verify reward settlement, click '再来一次' if budget allows or close"],
    ),
    (
        "DETECTIVE_PASS",
        ("侦探行令", "行录", "纪事", "一键收取", "本周经验"),
        1,
        ["Click '一键收取' for free tier ONLY (never touch '购买等级'/'解锁行录')"],
    ),
    (
        "ESTATE",
        ESTATE_ANCHORS,
        1,
        ["Claim top-left estate income, then open right Assist Overview and collect/dispatch"],
    ),
    (
        "F2_TRAINING_LIST",
        TRAINING_LIST_ANCHORS,
        2,
        ["Read stamina, click target dungeon card (e.g. '实战锻炼')"],
    ),
    (
        "DUNGEON_DETAIL_MAP",
        ("前往", "挑战", "开启历练", "进入历练", "消耗", "精力", "一阶", "二阶", "三阶", "四阶", "五阶", "六阶", "快速移动", "思维图钉", "探索度", "追踪"),
        2,
        ["Confirm dungeon name and cost, then click '快速移动'/'进入历练'/'前往'"],
    ),
    (
        "F2_ROAM_TODO",
        ("城中漫游", "待办事项", "活跃", "历练", "领取"),
        2,
        ["Claim completed tasks ('领取'), claim 20..100 tiers, or switch to '历练' tab"],
    ),
    (
        "SETTINGS",
        SETTINGS_ANCHORS,
        2,
        ["Use E/Q to switch to Combat Settings, verify 简化模式, then press Esc"],
    ),
    (
        "GAME_MENU",
        GAME_MENU_ANCHORS,
        3,
        ["Click Mail/Settings icon or tile, or press Esc to return to MAIN_WORLD"],
    ),
    (
        "IN_COMBAT",
        ("化解", "闪避", "大招", "处决", "锁定"),
        2,
        ["Combat active - hold basic attack and react to central parry/dodge cues"],
    ),
    (
        "DIALOGUE_STORY",
        ("跳过", "剧情梗概", "自动", "继续观看", "回顾"),
        1,
        ["Story/dialogue active - click '跳过' or handle manual branch choice"],
    ),
    (
        "MAIN_WORLD",
        MAIN_WORLD_MULTI_ANCHORS,
        2,
        ["Main world ready - press F2 for Roam/Training or Esc for Menu/Mail"],
    ),
    (
        "UNKNOWN_MODAL",
        ("关闭", "返回", "取消", "知道了", "确定", "确认", "提示"),
        1,
        ["Unknown modal - attempt safe close/Esc or request Slow-Brain takeover"],
    ),
)


class PageClassifier:
    """Aspect-ratio-independent UI state classifier driven purely by normalized OCR boxes."""

    @classmethod
    def classify(
        cls,
        ocr_boxes: Sequence[OcrBox],
        image_shape: tuple[int, int] | None = None,
    ) -> PageState:
        if not ocr_boxes:
            return PageState(
                page_id="UNKNOWN_MODAL",
                confidence=0.0,
                evidence=[],
                suggested_actions=["No OCR text detected - check capture backend or request Slow-Brain screenshot review"],
            )

        texts = [b.text.strip() for b in ocr_boxes if b.text.strip()]
        joined = " | ".join(texts)

        # High-priority exact combinations first
        if "跳过" in joined and ("剧情梗概" in joined or "继续观看" in joined):
            return PageState(
                page_id="DIALOGUE_STORY",
                confidence=0.95,
                evidence=["跳过", "剧情梗概"],
                suggested_actions=["Click '跳过剧情' to skip summary confirmation"],
            )
        has_settings_only = any(
            k in joined for k in ("操作模式", "经典模式", "辅助化解", "进攻辅助", "图像质量", "显示模式", "分辨率", "主音量")
        )
        combat_hits = [k for k in COMBAT_HUD_ANCHORS if k in joined]
        if not has_settings_only and (
            "击败所有敌人" in joined
            or len(combat_hits) >= 2
            or ("简化模式" in joined and len(combat_hits) >= 1)
        ):
            ev = (["击败所有敌人"] if "击败所有敌人" in joined else []) + combat_hits
            return PageState(
                page_id="IN_COMBAT",
                confidence=0.94,
                evidence=ev[:6],
                suggested_actions=["Combat active - hold basic attack (Seize), lock target, react to central QTE"],
            )
        training_hits = [k for k in TRAINING_LIST_ANCHORS if k in joined]
        if len(training_hits) >= 2 or (
            len(training_hits) >= 1 and ("/240" in joined or "历练" in joined or "前往" in joined)
        ):
            if not any(d in joined for d in WORLD_OR_ENTRY_EXCLUSIONS):
                return PageState(
                    page_id="F2_TRAINING_LIST",
                    confidence=0.95,
                    evidence=training_hits[:6],
                    suggested_actions=["Read stamina balance and click target dungeon's 前往 button"],
                )
        if "操作模式" in joined and ("简化模式" in joined or "经典模式" in joined or "辅助化解" in joined):
            return PageState(
                page_id="SETTINGS",
                confidence=0.95,
                evidence=[k for k in ("操作模式", "简化模式", "经典模式", "辅助化解", "进攻辅助") if k in joined],
                suggested_actions=["Verify simplified combat switches, then press Esc"],
            )
        if "城中漫游" in joined and ("历练" in joined or "待办" in joined):
            return PageState(
                page_id="F2_ROAM_TODO",
                confidence=0.92,
                evidence=[k for k in ("城中漫游", "历练", "待办", "领取") if k in joined],
                suggested_actions=["Claim completed tasks or switch to '历练' tab"],
            )
        menu_hits = [k for k in GAME_MENU_ANCHORS if k in joined]
        if (
            len(menu_hits) >= 3
            and "一键收取" not in joined
            and "本周经验" not in joined
            and "领取全部" not in joined
            and "删除已读" not in joined
        ):
            return PageState(
                page_id="GAME_MENU",
                confidence=0.96,
                evidence=menu_hits[:6],
                suggested_actions=["Click Mail/Settings icon or tile, or press Esc to return to MAIN_WORLD"],
            )
        if "领取全部" in joined or "删除已读" in joined:
            return PageState(
                page_id="UNKNOWN_MODAL",
                confidence=0.82,
                evidence=[k for k in ("领取全部", "删除已读", "邮件") if k in joined],
                suggested_actions=["Claim mail rewards ('领取全部') or press Esc to exit"],
            )
        settings_hits = [k for k in SETTINGS_ANCHORS if k in joined]
        if len(settings_hits) >= 2:
            return PageState(
                page_id="SETTINGS",
                confidence=0.95,
                evidence=settings_hits[:6],
                suggested_actions=["Use E/Q to switch to Combat Settings, verify 简化模式, then press Esc"],
            )
        if "侦探行令" in joined:
            return PageState(
                page_id="DETECTIVE_PASS",
                confidence=0.92,
                evidence=[k for k in ("侦探行令", "行录", "一键收取") if k in joined],
                suggested_actions=["Click '一键收取' (free rewards only; SafetyGuard blocks paid tiers)"],
            )
        estate_hits = [k for k in ESTATE_ANCHORS if k in joined]
        if estate_hits:
            return PageState(
                page_id="ESTATE",
                confidence=0.92,
                evidence=estate_hits[:6],
                suggested_actions=["Claim top-left estate income and run one-click assist dispatch"],
            )
        if "点击领取" in joined and ("月卡" in joined or "剩余" in joined or "点击空白" in joined):
            return PageState(
                page_id="MONTHLY_CARD_POPUP",
                confidence=0.92,
                evidence=[k for k in ("点击领取", "点击空白", "月卡", "剩余") if k in joined],
                suggested_actions=["Click '点击领取' or '点击空白区域关闭'"],
            )
        if (
            (any(k in joined for k in ("消耗精力", "再来一次", "挑战成功", "历练结算"))
             or ("领取奖励" in joined and "获取" in joined and "消耗" in joined))
            and not any(x in joined for x in ("快速移动", "进入历练", "开启历练", "思维图钉", "击败所有敌人"))
        ):
            return PageState(
                page_id="REWARD_SETTLEMENT",
                confidence=0.92,
                evidence=[k for k in ("消耗精力", "再来一次", "挑战成功") if k in joined],
                suggested_actions=["Close settlement or repeat dungeon within stamina budget"],
            )
        has_world_hud = any(
            w in joined for w in ("功能轮盘", "召唤马匹", "下马", "抓取", "观察", "冲刺", "跳跃", "开启历练")
        )
        if ("进入历练" in joined or "快速移动" in joined or ("前往" in joined and not has_world_hud)) and any(
            k in joined
            for k in (
                "实战锻炼", "动机分析", "资金筹集", "消耗", "精力",
                "一阶", "二阶", "三阶", "四阶", "五阶", "六阶",
            )
        ):
            return PageState(
                page_id="DUNGEON_DETAIL_MAP",
                confidence=0.9,
                evidence=[
                    k
                    for k in ("进入历练", "快速移动", "前往", "实战锻炼", "动机分析", "资金筹集", "消耗", "精力")
                    if k in joined
                ][:6],
                suggested_actions=["Verify dungeon name/cost and click '快速移动'/'进入历练'/'前往'"],
            )

        best_state = "UNKNOWN_MODAL"
        best_score = 0.0
        best_evidence: list[str] = []
        best_actions: list[str] = ["Inspect SoM screenshot and decide next step"]

        for state_id, keywords, min_hits, actions in PAGE_RULES:
            hits = [kw for kw in keywords if kw in joined]
            if len(hits) >= min_hits:
                score = min(0.89, 0.45 + 0.14 * len(hits))
                if score > best_score:
                    best_state = state_id
                    best_score = score
                    best_evidence = hits
                    best_actions = actions

        # Folded main-world HUD after exiting Settings/F2 can drop 功能轮盘 while keeping exploration keys
        solo_world = [k for k in MAIN_WORLD_SOLO_ANCHORS if k in joined]
        multi_world = [k for k in MAIN_WORLD_MULTI_ANCHORS if k in joined]
        if (solo_world or len(multi_world) >= 2) and best_state in ("UNKNOWN_MODAL", "MAIN_WORLD") and best_score < 0.85:
            best_state = "MAIN_WORLD"
            best_score = 0.85 if len(multi_world) >= 2 else 0.80
            best_evidence = (solo_world + [k for k in multi_world if k not in solo_world])[:6]
            best_actions = ["Main world ready - press F2 for Roam/Training or Esc for Menu"]

        return PageState(
            page_id=best_state,
            confidence=round(best_score, 3),
            evidence=best_evidence,
            suggested_actions=best_actions,
        )


def compute_frame_delta(img_before: np.ndarray | None, img_after: np.ndarray | None) -> float:
    """Compute normalized mean absolute pixel delta in [0.0, 255.0] between two frames."""
    if img_before is None or img_after is None:
        return 0.0
    if img_before.size == 0 or img_after.size == 0:
        return 0.0
    a = img_before
    b = img_after
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
    # Downsample for sub-millisecond comparison
    small_a = cv2.resize(a, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
    small_b = cv2.resize(b, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)
    return float(np.mean(np.abs(small_a - small_b)))


def checked_reward_row(image: np.ndarray, options: Sequence[OcrBox]) -> OcrBox | None:
    """Find a filled radio circle in exactly one price row, anchored to panel center."""
    h, w = image.shape[:2]
    scale = h / 720
    # The standard 720-high UI has a bright central dot, a dark gap and a bright rim.
    yy, xx = np.ogrid[-10:11, -10:11]
    distance = np.hypot(xx, yy)
    templates = []
    for rim, gap, dot in ((9.8, 6.7, 3.5), (8.7, 5.8, 2.8)):
        template = np.full((21, 21), 95, np.uint8)
        template[distance <= rim] = 220
        template[distance <= gap] = 16
        template[distance <= dot] = 205
        template = cv2.GaussianBlur(template, (3, 3), 0.6)
        templates.append(cv2.resize(template, None, fx=scale, fy=scale))
    found = []
    for option in options:
        y = option.center[1]
        roi = image[max(0, y - round(19 * scale)):y + round(19 * scale),
                    int(w / 2 + 170 * scale):int(w / 2 + 265 * scale)]
        if min(roi.shape[:2]) < templates[0].shape[0]:
            continue
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        for template in templates:
            score = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, (x, y) = cv2.minMaxLoc(score)
            selected = gray[y:y + template.shape[0], x:x + template.shape[1]]
            center = cv2.resize(selected, (21, 21))
            if best >= 0.76 and center[8:13, 8:13].mean() > center[(distance >= 4.5) & (distance <= 5.5)].mean() + 65:
                found.append(option)
                break
    return found[0] if len(found) == 1 else None


def extract_stamina_balance(ocr_boxes: Sequence[OcrBox]) -> tuple[int, int] | None:
    """Parse stamina like '240/240' or '120 / 240' from OCR boxes (prefers top half)."""
    pat = re.compile(r"(\d{1,3})\s*/\s*(240)")
    for box in ocr_boxes:
        if box.norm_center[1] > 0.35:
            continue
        m = pat.search(box.text)
        if m:
            cur, cap = int(m.group(1)), int(m.group(2))
            if 0 <= cur <= 500:
                return cur, cap
    return None


def _load_cn_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_som_screenshot(
    image: np.ndarray,
    ocr_boxes: Sequence[OcrBox],
    page_state: PageState,
    *,
    mask_uid: bool = True,
    output_path: Path | None = None,
) -> Path:
    """Render a Set-of-Mark annotated PNG with [#id] badges and masked bottom-left UID."""
    base = mask_uid_region(image) if mask_uid else image.copy()
    rgb = cv2.cvtColor(base, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    draw = ImageDraw.Draw(pil_img)
    w, h = pil_img.size

    badge_font = _load_cn_font(max(13, int(h * 0.019)))
    banner_font = _load_cn_font(max(15, int(h * 0.022)))

    # Palette cycling for visual separation of adjacent boxes
    palette = (
        (0, 220, 130),
        (255, 196, 0),
        (80, 180, 255),
        (255, 110, 140),
        (190, 140, 255),
    )

    for box in ocr_boxes:
        x, y, bw, bh = box.bbox
        color = palette[box.mark_id % len(palette)]
        draw.rectangle([x, y, x + bw, y + bh], outline=color, width=2)
        tag = f"#{box.mark_id}"
        tb = draw.textbbox((0, 0), tag, font=badge_font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx = max(0, min(x, w - tw - 6))
        ty = max(0, y - th - 4) if y - th - 4 >= 26 else y
        draw.rectangle([tx, ty, tx + tw + 6, ty + th + 4], fill=color)
        draw.text((tx + 3, ty + 1), tag, fill=(10, 12, 16), font=badge_font)

    # Top status banner
    banner_h = max(28, int(h * 0.042))
    draw.rectangle([0, 0, w, banner_h], fill=(16, 20, 28))
    ev = ", ".join(page_state.evidence[:4])
    banner_text = (
        f"BetterSP SoM | Page: {page_state.page_id} ({page_state.confidence:.2f}) | "
        f"Marks: {len(ocr_boxes)} | {w}x{h}" + (f" | [{ev}]" if ev else "")
    )
    draw.text((10, max(4, (banner_h - 18) // 2)), banner_text, fill=(235, 242, 255), font=banner_font)

    if output_path is None:
        shots_dir = get_screenshots_dir()
        shots_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        output_path = shots_dir / f"som_{stamp}_{page_state.page_id.lower()}.png"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)
    pil_img.save(str(output_path), format="PNG")
    return output_path


class MaaOcrEngine:
    """Thread-safe wrapper around MaaFramework's native ppocr_v5 JOCR recognizer."""

    def __init__(self, resource_dir: Path | None = None) -> None:
        self.resource_dir = resource_dir or get_resource_dir()
        self._resource = None
        self._tasker = None
        self._controller = None

    def _ensure_mem_tasker(self):
        if self._tasker is not None:
            return self._tasker
        from maa.controller import CustomController
        from maa.resource import Resource
        from maa.tasker import Tasker
        from maa.toolkit import Toolkit

        Toolkit.init_option(str(self.resource_dir.parent.parent / "runtime"), {"stdout_level": 0})
        res = Resource()
        if not res.post_bundle(str(self.resource_dir)).wait().succeeded:
            raise RuntimeError(f"Failed to load MaaFramework resource bundle from {self.resource_dir}")

        class _StaticMemController(CustomController):
            def __init__(self) -> None:
                super().__init__()
                self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)

            def connect(self) -> bool:
                return True

            def request_uuid(self) -> str:
                return "bettersp-mem-ocr"

            def start_app(self, intent: str) -> bool:
                return True

            def stop_app(self, intent: str) -> bool:
                return True

            def screencap(self) -> np.ndarray:
                return self.frame

            def click(self, x: int, y: int) -> bool:
                return True

            def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
                return True

            def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
                return True

            def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
                return True

            def touch_up(self, contact: int) -> bool:
                return True

            def click_key(self, key: int) -> bool:
                return True

            def input_text(self, text: str) -> bool:
                return True

            def key_down(self, key: int) -> bool:
                return True

            def key_up(self, key: int) -> bool:
                return True

            def scroll(self, dx: int, dy: int) -> bool:
                return True

        ctrl = _StaticMemController()
        ctrl.post_connection().wait()
        tasker = Tasker()
        tasker.bind(res, ctrl)
        if not tasker.inited:
            raise RuntimeError("Failed to initialize MaaFramework Tasker for OCR")
        self._resource = res
        self._controller = ctrl
        self._tasker = tasker
        return tasker

    def recognize(
        self,
        image: np.ndarray,
        region_norm: tuple[float, float, float, float] | None = None,
        min_score: float = 0.35,
    ) -> list[OcrBox]:
        """Run OCR over full frame or normalized (nx, ny, nw, nh) region and return OcrBoxes."""
        from maa.pipeline import JOCR, JRecognitionType

        h, w = image.shape[:2]
        if region_norm is not None:
            nx, ny, nw, nh = region_norm
            rx = max(0, min(w - 1, int(round(nx * w))))
            ry = max(0, min(h - 1, int(round(ny * h))))
            rw = max(1, min(w - rx, int(round(nw * w))))
            rh = max(1, min(h - ry, int(round(nh * h))))
            roi = [rx, ry, rw, rh]
        else:
            roi = [0, 0, w, h]

        tasker = self._ensure_mem_tasker()
        detail = tasker.post_recognition(
            JRecognitionType.OCR,
            JOCR(roi=tuple(roi)),
            image,
        ).wait().get()
        if not detail or not detail.nodes:
            raw_items = []
        else:
            reco = detail.nodes[0].recognition
            raw_items = list(reco.all_results or []) if reco else []
        boxes: list[OcrBox] = []
        mark_id = 1
        for item in raw_items:
            text = (getattr(item, "text", "") or "").strip()
            text = redact_uid_text(text)
            score = float(getattr(item, "score", 0.0) or 0.0)
            if not text or score < min_score:
                continue
            bx, by, bw, bh = getattr(item, "box", (0, 0, 0, 0))
            bx, by, bw, bh = int(bx), int(by), int(bw), int(bh)
            cx = bx + bw // 2
            cy = by + bh // 2
            boxes.append(
                OcrBox(
                    mark_id=mark_id,
                    text=text,
                    score=round(score, 4),
                    bbox=(bx, by, bw, bh),
                    center=(cx, cy),
                    norm_center=(round(cx / max(1, w), 4), round(cy / max(1, h), 4)),
                )
            )
            mark_id += 1
        # Stable reading order: top-to-bottom bands, then left-to-right
        boxes.sort(key=lambda b: (b.bbox[1] // 24, b.bbox[0]))
        return [
            OcrBox(
                mark_id=idx,
                text=b.text,
                score=b.score,
                bbox=b.bbox,
                center=b.center,
                norm_center=b.norm_center,
            )
            for idx, b in enumerate(boxes, start=1)
        ]


_shared_ocr_engine: MaaOcrEngine | None = None


def get_ocr_engine() -> MaaOcrEngine:
    global _shared_ocr_engine
    if _shared_ocr_engine is None:
        _shared_ocr_engine = MaaOcrEngine()
    return _shared_ocr_engine
