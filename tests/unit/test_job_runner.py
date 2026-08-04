from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from quant_system.database import Database
from quant_system.exceptions import JobWindowError
from quant_system.jobs import runner
from quant_system.settings import load_settings


def _context(jobs: dict[str, dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(settings=SimpleNamespace(schedule={"jobs": jobs}))


def _set_time(monkeypatch: pytest.MonkeyPatch, hour: int, minute: int, second: int = 0) -> None:
    current = datetime(2026, 7, 27, hour, minute, second, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(runner, "now", lambda: current)


@pytest.mark.parametrize("name", ["execute-buy", "execute_buy"])
def test_buy_window_aliases_are_blocked_after_latest(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _set_time(monkeypatch, 14, 45, 1)
    context = _context({"execute_buy": {"time": "14:30", "latest": "14:45"}})

    with pytest.raises(JobWindowError, match="禁止自动补发"):
        runner.check_window(context, name)


@pytest.mark.parametrize("name", ["execute-sell", "execute_sell"])
def test_sell_window_aliases_are_blocked_after_latest(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _set_time(monkeypatch, 9, 32, 1)
    context = _context({"execute_sell": {"time": "09:25", "latest": "09:32"}})

    with pytest.raises(JobWindowError, match="禁止自动补发"):
        runner.check_window(context, name)


def test_exact_latest_boundary_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 14, 45)
    context = _context({"execute_buy": {"time": "14:30", "latest": "14:45"}})

    runner.check_window(context, "execute-buy")


def test_buy_window_is_blocked_before_start(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 14, 29, 59)
    context = _context({"execute_buy": {"time": "14:30", "latest": "14:45"}})

    with pytest.raises(JobWindowError, match="早于最早执行时间"):
        runner.check_window(context, "execute-buy")


def test_sell_window_is_blocked_before_start(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 9, 24, 59)
    context = _context({"execute_sell": {"time": "09:25", "latest": "09:32"}})

    with pytest.raises(JobWindowError, match="早于最早执行时间"):
        runner.check_window(context, "execute-sell")


def test_force_window_is_rejected_in_non_paper_mode() -> None:
    context = SimpleNamespace(
        settings=SimpleNamespace(
            broker={"mode": "unsupported"},
            schedule={"jobs": {}},
        )
    )

    with pytest.raises(JobWindowError, match="禁止"):
        runner.check_window(context, "execute-buy", force=True)


def test_missing_required_window_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 14, 30)

    with pytest.raises(JobWindowError, match="缺少交易时间窗配置"):
        runner.check_window(_context({}), "execute-buy")


def test_invalid_latest_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 14, 30)
    context = _context({"execute_buy": {"time": "14:30", "latest": "not-a-time"}})

    with pytest.raises(JobWindowError, match="latest 配置无效"):
        runner.check_window(context, "execute-buy")


def test_close_update_uses_its_own_window(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_time(monkeypatch, 15, 2)
    context = _context(
        {
            "update_snapshot": {"latest": "14:32"},
            "close_update": {"latest": "16:00"},
        }
    )

    runner.check_window(context, "close-update")
    with pytest.raises(JobWindowError, match="14:32"):
        runner.check_window(context, "update-snapshot")


def test_non_trade_day_is_persisted_as_skipped(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "jobs.db")
    context = SimpleNamespace(settings=settings, database=database)
    monkeypatch.setattr(runner, "is_trade_day", lambda *_: False)

    result = runner.run_with_audit(context, "execute-buy", lambda: {"ran": True})

    row = database.fetch_one("SELECT status,exit_code FROM job_runs")
    assert result == {"status": "SKIPPED", "reason": "非交易日"}
    assert row == {"status": "SKIPPED", "exit_code": 0}


def test_abandoned_running_job_is_closed_before_retry(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = load_settings().model_copy(deep=True)
    settings.app.paths.runtime = tmp_path / "runtime"
    database = Database(tmp_path / "jobs.db")
    database.initialize(settings.root / "migrations")
    database.execute(
        "INSERT INTO job_runs(run_id,job_name,trade_date,started_at,status,config_hash) "
        "VALUES(?,?,?,?,?,?)",
        (
            "abandoned",
            "execute_buy",
            "2026-07-27",
            "2026-07-27T14:30:00+08:00",
            "RUNNING",
            settings.config_hash,
        ),
    )
    context = SimpleNamespace(settings=settings, database=database)
    monkeypatch.setattr(runner, "is_trade_day", lambda *_: False)

    runner.run_with_audit(context, "execute-buy", lambda: {"ran": True})

    abandoned = database.fetch_one(
        "SELECT status,exit_code,error FROM job_runs WHERE run_id='abandoned'"
    )
    assert abandoned == {
        "status": "FAILED",
        "exit_code": 2,
        "error": "检测到执行进程已终止，任务锁已安全恢复",
    }
