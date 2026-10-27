from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from quant_system.clock import iso_now
from quant_system.exceptions import QuantSystemError


class FileLock:
    """基于 O_EXCL 的跨进程幂等锁，并安全回收已死亡进程的遗留锁。"""

    def __init__(self, path: Path, stale_after_seconds: int = 21_600) -> None:
        self.path = path
        self.fd: int | None = None
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds 必须大于 0")
        self.stale_after_seconds = stale_after_seconds

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        if os.name == "nt":
            # 仅 Windows 才导入 ctypes.WinDLL；顶层导入会让 Linux/macOS 无法 import 本模块。
            from ctypes import WinDLL, byref, get_last_error
            from ctypes.wintypes import DWORD

            process_query_limited_information = 0x1000
            still_active = 259
            kernel32 = WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
            if not handle:
                # Access denied means the process exists but cannot be queried.
                return get_last_error() == 5
            try:
                exit_code = DWORD()
                if not kernel32.GetExitCodeProcess(handle, byref(exit_code)):
                    return True
                return exit_code.value == still_active
            finally:
                kernel32.CloseHandle(handle)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def _read_metadata(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _reclaim_if_stale(self) -> None:
        metadata = self._read_metadata()
        pid = metadata.get("pid")
        if isinstance(pid, int) and self._pid_alive(pid):
            return
        try:
            age_seconds = max(0.0, time.time() - self.path.stat().st_mtime)
        except OSError:
            return
        pid_is_dead = isinstance(pid, int) and not self._pid_alive(pid)
        if pid_is_dead or age_seconds > self.stale_after_seconds:
            self.path.unlink(missing_ok=True)

    def __enter__(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, json.dumps({"pid": os.getpid(), "created_at": iso_now()}).encode())
        except FileExistsError as exc:
            self._reclaim_if_stale()
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(
                    self.fd,
                    json.dumps({"pid": os.getpid(), "created_at": iso_now()}).encode(),
                )
                return self
            except FileExistsError:
                pass
            raise QuantSystemError(f"任务已在运行或遗留锁未清理: {self.path}") from exc
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self.fd is not None:
            os.close(self.fd)
        self.path.unlink(missing_ok=True)
