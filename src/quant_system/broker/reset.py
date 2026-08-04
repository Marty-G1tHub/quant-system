from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from quant_system.clock import iso_now, now

if TYPE_CHECKING:
    from quant_system.jobs.context import AppContext


RESET_CONFIRMATION = "RESET-PAPER"
LEDGER_TABLES = (
    "trades",
    "orders",
    "signals",
    "candidates",
    "positions",
    "account_snapshots",
    "risk_events",
    "strategy_daily_report",
)


def reset_paper_account(context: AppContext, confirmation: str) -> dict[str, Any]:
    """Back up and clear only Paper trading ledgers, then seed fresh cash."""

    if confirmation != RESET_CONFIRMATION:
        raise ValueError(f"必须显式传入确认文本 {RESET_CONFIRMATION}")
    if context.settings.app.live_trading or str(context.settings.broker.get("mode")) != "paper":
        raise RuntimeError("账户重置只允许在 LIVE_TRADING=false 且 broker.mode=paper 时执行")

    stamp = now().strftime("%Y%m%d_%H%M%S")
    backup_path = (
        context.settings.resolve(context.settings.app.paths.backups) / f"pre_paper_reset_{stamp}.db"
    )
    context.database.backup(backup_path)
    if not backup_path.is_file() or backup_path.stat().st_size <= 0:
        raise RuntimeError("重置前数据库备份校验失败")

    deleted: dict[str, int] = {}
    reset_id = uuid.uuid4().hex
    reset_at = iso_now()
    initial_cash = float(context.settings.app.initial_cash)
    with context.database.transaction() as connection:
        for table in LEDGER_TABLES:
            count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            connection.execute(f"DELETE FROM {table}")
            deleted[table] = int(count)
        connection.execute(
            "INSERT INTO account_snapshots(event_time,trade_date,cash,frozen_cash,market_value,"
            "equity,daily_pnl,drawdown,data_source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                reset_at,
                date.fromisoformat(reset_at[:10]).isoformat(),
                initial_cash,
                0.0,
                0.0,
                initial_cash,
                0.0,
                0.0,
                "paper_reset",
                reset_at,
            ),
        )
        connection.execute(
            "INSERT INTO system_settings(key,value,updated_at) VALUES('paper_cash',?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (str(initial_cash), reset_at),
        )
        connection.execute(
            "INSERT INTO paper_account_resets(reset_id,reset_at,initial_cash,backup_path,"
            "deleted_counts_json,timezone) VALUES(?,?,?,?,?,?)",
            (
                reset_id,
                reset_at,
                initial_cash,
                str(Path(backup_path).resolve()),
                json.dumps(deleted, ensure_ascii=False, sort_keys=True),
                "Asia/Shanghai",
            ),
        )
    return {
        "reset_id": reset_id,
        "reset_at": reset_at,
        "initial_cash": initial_cash,
        "backup": str(backup_path),
        "deleted_counts": deleted,
        "preserved": ["行情", "交易日历", "股票基础资料", "市场分析", "任务审计", "回测记录"],
    }
