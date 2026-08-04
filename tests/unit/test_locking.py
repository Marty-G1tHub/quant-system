from __future__ import annotations

import json
import os

import pytest

from quant_system.exceptions import QuantSystemError
from quant_system.locking import FileLock


def test_dead_process_lock_is_reclaimed(tmp_path) -> None:
    path = tmp_path / "job.lock"
    path.write_text(json.dumps({"pid": 2_147_483_647}), encoding="utf-8")

    with FileLock(path):
        metadata = json.loads(path.read_text(encoding="utf-8"))
        assert metadata["pid"] == os.getpid()

    assert not path.exists()


def test_live_process_lock_is_not_reclaimed(tmp_path) -> None:
    path = tmp_path / "job.lock"
    path.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")

    with pytest.raises(QuantSystemError, match="遗留锁未清理"), FileLock(path):
        raise AssertionError("活动进程锁不应被回收")

    assert path.exists()
