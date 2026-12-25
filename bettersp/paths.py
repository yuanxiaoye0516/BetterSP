"""Unified path management and offline OCR asset bridging for BetterSP."""

from __future__ import annotations

import shutil
from pathlib import Path

OCR_REQUIRED_FILES = ("det.onnx", "rec.onnx", "keys.txt")


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_assets_dir() -> Path:
    return get_project_root() / "assets"


def get_resource_dir() -> Path:
    return get_assets_dir() / "resource"


def get_ocr_dir() -> Path:
    return get_resource_dir() / "model" / "ocr"


def get_pipeline_dir() -> Path:
    return get_resource_dir() / "pipeline"


def get_runtime_dir() -> Path:
    return get_project_root() / "runtime"


def get_screenshots_dir() -> Path:
    return get_runtime_dir() / "screenshots"


def get_logs_dir() -> Path:
    return get_runtime_dir() / "logs"


def get_ledger_path() -> Path:
    return get_runtime_dir() / "ledger.json"


def ensure_runtime_dirs() -> None:
    for d in (get_runtime_dir(), get_screenshots_dir(), get_logs_dir()):
        d.mkdir(parents=True, exist_ok=True)


def check_local_ocr_ready() -> bool:
    ocr_dir = get_ocr_dir()
    return all((ocr_dir / name).is_file() and (ocr_dir / name).stat().st_size > 0 for name in OCR_REQUIRED_FILES)


def bridge_ocr_to_maamcp() -> Path | None:
    """Copy bundled ppocr_v5 weights into maa_mcp's user data dir so legacy maa_mcp.ocr() works offline."""
    src_dir = get_ocr_dir()
    if not check_local_ocr_ready():
        return None
    try:
        from maa_mcp.paths import get_ocr_dir as maamcp_ocr_dir
    except ImportError:
        return None

    dst_dir = maamcp_ocr_dir()
    dst_dir.mkdir(parents=True, exist_ok=True)
    for name in OCR_REQUIRED_FILES:
        src = src_dir / name
        dst = dst_dir / name
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
    return dst_dir
