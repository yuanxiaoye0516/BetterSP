"""One controller owner across the GUI, CLI and scheduled MCP suites on Windows."""

import sys
from functools import wraps

from bettersp.paths import get_runtime_dir


def exclusive_play(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        if sys.platform != "win32":
            return fn(*args, **kwargs)
        import msvcrt

        lock = get_runtime_dir() / "active-game.lock"
        lock.parent.mkdir(exist_ok=True, parents=True)
        with lock.open("a+b") as stream:
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return {"status": "BLOCKED", "reason": "已有日常或活动运行中", "results": []}
            try:
                return fn(*args, **kwargs)
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    return run
