from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import Callable
from datetime import time
from typing import Any

from quant_system.calendar import is_trade_day
from quant_system.clock import now, today
from quant_system.exceptions import JobWindowError
from quant_system.jobs.context import AppContext
from quant_system.locking import FileLock

WINDOW_REQUIRED_JOBS = frozenset(
    {
        "execute_buy",
        "execute_sell",
        "plan_exits",
        "submit_exit_auction",
        "check_exit_auction",
        "fallback_exit",
    }
)


def canonical_job_name(name: str) -> str:
    """Return the internal snake_case identifier for a CLI or scheduler job name."""

    return name.strip().lower().replace("-", "_")


def check_window(context: AppContext, name: str, force: bool = False) -> None:
    if force:
        broker = getattr(context.settings, "broker", {})
        if str(broker.get("mode", "paper")) != "paper":
            raise JobWindowError("非 Paper 模式禁止使用 --force-window")
        return
    canonical_name = canonical_job_name(name)
    jobs = context.settings.schedule.get("jobs", {})
    window = jobs.get(canonical_name)
    if window is None:
        if canonical_name in WINDOW_REQUIRED_JOBS:
            raise JobWindowError(f"{canonical_name} 缺少交易时间窗配置; 默认拒绝执行")
        return
    start_value = window.get("time")
    if start_value is None and canonical_name in WINDOW_REQUIRED_JOBS:
        raise JobWindowError(f"{canonical_name} 缺少最早执行时间配置; 默认拒绝执行")
    start: time | None = None
    if start_value is not None:
        try:
            start = time.fromisoformat(str(start_value))
        except ValueError as exc:
            raise JobWindowError(
                f"{canonical_name} 的 time 配置无效: {start_value!r}; 默认拒绝执行"
            ) from exc
    latest_value = window.get("latest")
    if latest_value is None:
        raise JobWindowError(f"{canonical_name} 缺少 latest 配置; 默认拒绝执行")
    try:
        latest = time.fromisoformat(str(latest_value))
    except ValueError as exc:
        raise JobWindowError(
            f"{canonical_name} 的 latest 配置无效: {latest_value!r}; 默认拒绝执行"
        ) from exc
    current = now().time().replace(tzinfo=None)
    if start is not None and start > latest:
        raise JobWindowError(f"{canonical_name} 的 time 不得晚于 latest; 默认拒绝执行")
    if start is not None and current < start:
        raise JobWindowError(f"{canonical_name} 早于最早执行时间 {start}; 禁止提前执行")
    if current > latest:
        raise JobWindowError(f"{canonical_name} 已超过最晚执行时间 {latest}; 禁止自动补发")


def run_with_audit(
    context: AppContext,
    name: str,
    function: Callable[[], Any],
    *,
    require_trade_day: bool = True,
    force_window: bool = False,
) -> Any:
    name = canonical_job_name(name)
    run_id = uuid.uuid4().hex
    started = now()
    lock_path = context.settings.resolve(context.settings.app.paths.runtime) / f"{name}.lock"
    stale_after = int(getattr(context.settings.app, "lock_stale_after_seconds", 21_600))
    with FileLock(lock_path, stale_after_seconds=stale_after):
        context.database.initialize(context.settings.root / "migrations")
        context.database.execute(
            "UPDATE job_runs SET ended_at=?,"
            "duration_seconds=MAX(0,(julianday(?)-julianday(started_at))*86400),"
            "status='FAILED',exit_code=2,error=? "
            "WHERE job_name=? AND status='RUNNING' AND started_at<?",
            (
                started.isoformat(timespec="seconds"),
                started.isoformat(timespec="seconds"),
                "检测到执行进程已终止，任务锁已安全恢复",
                name,
                started.isoformat(timespec="seconds"),
            ),
        )
        context.database.execute(
            "INSERT INTO job_runs(run_id,job_name,trade_date,started_at,status,config_hash) VALUES(?,?,?,?,?,?)",
            (
                run_id,
                name,
                today().isoformat(),
                started.isoformat(timespec="seconds"),
                "RUNNING",
                context.settings.config_hash,
            ),
        )
        try:
            if require_trade_day and not is_trade_day(context.database, today()):
                result: Any = {"status": "SKIPPED", "reason": "非交易日"}
            else:
                check_window(context, name, force_window)
                result = function()
            ended = now()
            final_status = (
                "SKIPPED"
                if isinstance(result, dict) and result.get("status") == "SKIPPED"
                else "SUCCESS"
            )
            context.database.execute(
                "UPDATE job_runs SET ended_at=?,duration_seconds=?,status=?,exit_code=? WHERE run_id=?",
                (
                    ended.isoformat(timespec="seconds"),
                    (ended - started).total_seconds(),
                    final_status,
                    0,
                    run_id,
                ),
            )
            return result
        except Exception as exc:
            ended = now()
            detail = "".join(traceback.format_exception(exc))
            context.database.execute(
                "UPDATE job_runs SET ended_at=?,duration_seconds=?,status=?,exit_code=?,error=? WHERE run_id=?",
                (
                    ended.isoformat(timespec="seconds"),
                    (ended - started).total_seconds(),
                    "FAILED",
                    1,
                    detail[-8000:],
                    run_id,
                ),
            )
            logging.getLogger("error").exception(
                "job failed name=%s", name, extra={"run_id": run_id}
            )
            error_path = (
                context.settings.resolve(context.settings.app.paths.runtime)
                / f"error_{name}_{run_id}.txt"
            )
            error_path.write_text(detail, encoding="utf-8")
            raise
