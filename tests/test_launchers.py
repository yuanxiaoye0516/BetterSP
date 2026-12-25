import subprocess
from pathlib import Path

from bettersp.paths import get_project_root


def _all_cmd_files() -> list[Path]:
    root = get_project_root()
    files = sorted((root / "scripts").glob("*.cmd"))
    top_cmd = root.parent / "启动-BetterSP可视化控制台.cmd"
    if top_cmd.is_file():
        files.append(top_cmd)
    return files


def test_cmd_files_are_pure_ascii_with_strict_crlf():
    files = _all_cmd_files()
    assert len(files) >= 3
    for path in files:
        raw = path.read_bytes()
        assert all(b < 128 for b in raw), f"Non-ASCII byte found in {path}"
        bare_lf = raw.replace(b"\r\n", b"").count(b"\n")
        crlf = raw.count(b"\r\n")
        assert bare_lf == 0, f"Bare LF found in {path} (cmd.exe mangles UTF-8/LF offsets)"
        assert crlf >= 4, f"Unexpectedly few CRLF lines in {path}: {crlf}"


def test_cmd_launchers_dry_run_via_real_cmd_exe():
    root = get_project_root()
    cases = [
        (root.parent / "启动-BetterSP可视化控制台.cmd", "DRY_RUN_OK:gui"),
        (root / "scripts" / "BetterSP-可视化控制台.cmd", "DRY_RUN_OK:gui"),
        (root / "scripts" / "BetterSP-一键双脑清日常.cmd", "DRY_RUN_OK:daily"),
        (root / "scripts" / "BetterSP-启动管理员MCP服务.cmd", "DRY_RUN_OK:mcp"),
    ]
    for path, expected in cases:
        if not path.is_file():
            continue
        proc = subprocess.run(
            ["cmd.exe", "/c", str(path), "--dry-run"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        assert proc.returncode == 0, f"{path} failed rc={proc.returncode} err={proc.stderr!r} out={proc.stdout!r}"
        assert proc.stderr.strip() == "", f"Unexpected stderr for {path}: {proc.stderr!r}"
        assert expected in proc.stdout, f"Missing {expected!r} in stdout for {path}: {proc.stdout!r}"


def test_gui_cmd_smoke_via_real_cmd_and_pythonw():
    root = get_project_root()
    top_cmd = root.parent / "启动-BetterSP可视化控制台.cmd"
    if not top_cmd.is_file():
        top_cmd = root / "scripts" / "BetterSP-可视化控制台.cmd"
    proc = subprocess.run(
        ["cmd.exe", "/c", str(top_cmd), "--smoke-gui"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    assert proc.returncode == 0, f"Smoke GUI failed rc={proc.returncode} err={proc.stderr!r} out={proc.stdout!r}"
    assert "SMOKE_GUI_OK" in proc.stdout, f"Missing SMOKE_GUI_OK: {proc.stdout!r}"
