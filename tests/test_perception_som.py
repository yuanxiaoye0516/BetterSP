from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from bettersp.perception import (
    PageClassifier,
    compute_frame_delta,
    extract_stamina_balance,
    get_ocr_engine,
    render_som_screenshot,
)


def _render_ui(size: tuple[int, int], labels: list[tuple[float, float, str]]) -> np.ndarray:
    w, h = size
    img = Image.new("RGB", (w, h), (26, 30, 38))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", max(20, int(h * 0.042)))
    for nx, ny, text in labels:
        draw.text((int(w * nx), int(h * ny)), text, fill=(245, 245, 245), font=font)
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


@pytest.mark.parametrize("resolution", [(1280, 720), (1920, 1080), (1462, 914)])
def test_real_maafw_ocr_across_aspect_ratios_including_16_10(resolution, tmp_path: Path):
    """End-to-end MaaFramework ppocr_v5 check across 16:9 and 16:10 (1462x914) frames."""
    frame = _render_ui(
        resolution,
        [
            (0.08, 0.14, "日常筹备"),
            (0.75, 0.06, "240/240"),
            (0.28, 0.34, "实战锻炼"),
            (0.56, 0.34, "动机分析"),
            (0.28, 0.56, "资金筹集"),
            (0.08, 0.72, "操作模式"),
        ],
    )
    engine = get_ocr_engine()
    boxes = engine.recognize(frame)
    joined = " ".join(b.text for b in boxes)

    for expected in ("实战锻炼", "动机分析", "资金筹集", "操作模式"):
        assert expected in joined, f"Missing '{expected}' at {resolution}; got: {joined}"

    stamina = extract_stamina_balance(boxes)
    assert stamina == (240, 240), f"Expected (240, 240) at {resolution}, got {stamina}"

    state = PageClassifier.classify(boxes, image_shape=frame.shape[:2])
    assert state.page_id == "F2_TRAINING_LIST"

    som_file = tmp_path / f"som_{resolution[0]}x{resolution[1]}.png"
    out_path = render_som_screenshot(frame, boxes, state, mask_uid=True, output_path=som_file)
    assert out_path.is_file() and out_path.stat().st_size > 1000


def test_frame_delta_and_settings_classification():
    a = np.zeros((720, 1280, 3), dtype=np.uint8)
    b = a.copy()
    assert compute_frame_delta(a, b) == 0.0
    b[100:400, 200:700] = 255
    assert compute_frame_delta(a, b) > 10.0

    frame = _render_ui(
        (1462, 914),
        [
            (0.10, 0.25, "操作模式"),
            (0.65, 0.25, "简化模式"),
            (0.10, 0.42, "辅助化解"),
        ],
    )
    boxes = get_ocr_engine().recognize(frame)
    state = PageClassifier.classify(boxes, image_shape=frame.shape[:2])
    assert state.page_id == "SETTINGS"


def test_real_ocr_redacts_player_uid_in_boxes():
    frame = _render_ui(
        (1280, 720),
        [
            (0.04, 0.90, "UID:1234567890"),
            (0.80, 0.90, "功能轮盘"),
        ],
    )
    boxes = get_ocr_engine().recognize(frame)
    joined = " ".join(b.text for b in boxes)
    assert "1234567890" not in joined, f"Raw UID leaked in OCR output: {joined}"
    assert "[REDACTED]" in joined, f"Expected [REDACTED] marker in OCR output: {joined}"
