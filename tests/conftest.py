"""Synthetic visual controls for offline claim replays."""

import cv2
import pytest


@pytest.fixture
def checked_radio():
    def paint(image, y):
        center = (image.shape[1] // 2 + 236, y)
        for radius, level in [(12, 95), (9, 220), (6, 16), (3, 205)]:
            cv2.circle(image, center, radius, (level,) * 3, -1, lineType=cv2.LINE_AA)
        return image

    return paint


@pytest.fixture(autouse=True)
def isolated_reports(monkeypatch, tmp_path):
    """A mocked daily run must not overwrite either of the player's real reports."""
    monkeypatch.setattr("bettersp.report.get_reports_dir", lambda: tmp_path / "reports")
