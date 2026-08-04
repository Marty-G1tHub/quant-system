from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from typing import Any
from zoneinfo import ZoneInfo

from quant_system.broker.external import ExternalLiveBroker, live_readiness
from quant_system.calendar import is_trade_day
from quant_system.clock import iso_now, today
from quant_system.jobs.context import AppContext
from quant_system.risk import read_kill_switches


def _command(command: list[str]) -> dict[str, Any]:
    try:
        completed = subprocess.run(command, capture_output=True, timeout=15, check=False)
        raw_output = completed.stdout or completed.stderr or b""
        output = ""
        for encoding in ("utf-8", "gb18030"):
            try:
                output = raw_output.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            output = raw_output.decode("utf-8", errors="replace")
        return {
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "output": output[-1000:],
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": repr(exc)}


def run_doctor(context: AppContext, online: bool = True) -> dict[str, Any]:
    settings, database = context.settings, context.database
    database.initialize(settings.root / "migrations")
    broker_mode = str(settings.broker.get("mode", "paper")).lower()
    live = settings.broker.get("live", {})
    live_status = live_readiness(settings)
    module_name = str(live.get("adapter_module") or "").strip()
    module_available = False
    if module_name:
        try:
            module_available = importlib.util.find_spec(module_name) is not None
        except (ImportError, AttributeError, ValueError):
            module_available = False
    account_id = str(live.get("account_id") or "")
    kill_switches = read_kill_switches(settings.resolve(settings.app.paths.runtime))
    masked_account = (
        f"***{account_id[-4:]}" if len(account_id) > 4 else ("***" if account_id else "")
    )
    checks: dict[str, Any] = {
        "checked_at": iso_now(),
        "python": {"version": sys.version, "supported": (3, 12) <= sys.version_info[:2] < (3, 14)},
        "windows": {"platform": platform.platform(), "is_windows": os.name == "nt"},
        "project": {"root": str(settings.root), "writable": os.access(settings.root, os.W_OK)},
        "config": {
            "ok": True,
            "hash": settings.config_hash,
            "files": sorted(path.name for path in (settings.root / "config").glob("*.yaml")),
        },
        "environment": {
            "broker_mode": broker_mode,
            "live_trading": settings.app.live_trading,
            "live_confirmed": os.getenv("QUANT_LIVE_CONFIRM", "").strip().upper() == "YES",
            "live_account_id_set": bool(os.getenv("QUANT_LIVE_ACCOUNT_ID", "").strip()),
        },
        "live_adapter": {
            "configured": bool(module_name),
            "module": module_name,
            "module_available": module_available,
            "factory": str(live.get("adapter_factory") or ""),
            "configured_account": masked_account,
            "readiness": live_status,
            "note": "行情接口不等于交易接口；Doctor 不会发送委托",
        },
        "sqlite": {
            "version": sqlite3.sqlite_version,
            "path": str(database.path),
            "writable": database.writable(),
        },
        "timezone": {
            "name": settings.app.timezone,
            "available": bool(ZoneInfo(settings.app.timezone)),
        },
        "trade_day": {
            "date": today().isoformat(),
            "is_trade_day": is_trade_day(database, today()),
        },
        "latest_data": database.fetch_one(
            "SELECT MAX(fetched_at) AS fetched_at,COUNT(*) AS rows FROM intraday_snapshots"
        ),
        "latest_market_analysis": database.fetch_one(
            "SELECT trade_date,analysis_type,as_of_time,regime,score,confidence,is_actionable,"
            "data_source FROM market_analysis_results ORDER BY as_of_time DESC,id DESC LIMIT 1"
        ),
        "latest_market_quality": database.fetch_one(
            "SELECT trade_date,as_of_time,quality_status,quote_coverage,source_lag_seconds,"
            "quoted_count,universe_count FROM market_intraday_snapshots "
            "ORDER BY as_of_time DESC,id DESC LIMIT 1"
        ),
        "copilot": {
            "enabled": settings.copilot.enabled,
            "engine": settings.copilot.engine_version,
            "advisory_only": settings.copilot.advisory_only,
            "execution_authority": settings.copilot.execution_authority,
            "requires_human_confirmation": settings.copilot.requires_human_confirmation,
            "latest": database.fetch_one(
                "SELECT reasoning_id,trade_date,as_of_time,stance,market_regime,confidence,"
                "status,execution_authority,report_path FROM copilot_reasoning_runs "
                "ORDER BY as_of_time DESC,updated_at DESC LIMIT 1"
            ),
        },
        "broker": {},
        "disk": dict(zip(("total", "used", "free"), shutil.disk_usage(settings.root), strict=True)),
        "kill_switch": kill_switches.blocks_new_entries,
        "kill_switches": kill_switches.to_dict(),
        "mode": "LIVE" if broker_mode == "live" else "PAPER",
    }
    try:
        if isinstance(context.broker, ExternalLiveBroker) and not live_status["ready"]:
            checks["broker"] = context.broker.health_check()
        else:
            context.broker.connect()
            checks["broker"] = context.broker.health_check()
    except Exception as exc:
        checks["broker"] = {
            "broker": settings.broker.get("mode", "paper"),
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    if online:
        checks["data_sources"] = context.providers.health_check()
    else:
        checks["data_sources"] = {"skipped": "--offline"}
    if os.name == "nt":
        checks["task_scheduler"] = _command(
            ["schtasks", "/Query", "/TN", "QuantSystem\\UpdateSnapshot"]
        )
        checks["wake_timers"] = _command(["powercfg", "/waketimers"])
    else:
        checks["task_scheduler"] = {"ok": False, "reason": "仅支持 Windows"}
        checks["wake_timers"] = {"ok": False, "reason": "仅支持 Windows"}
    return checks


def format_doctor(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2, default=str)
