from __future__ import annotations

import csv
import json
import secrets
import threading
import traceback
from datetime import date, time
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from quant_system import __version__
from quant_system.clock import iso_now, now, parse_datetime, today
from quant_system.database import Database
from quant_system.risk import read_kill_switches
from quant_system.settings import Settings

LOG_NAMES = {"system", "data", "strategy", "broker", "risk", "audit", "error"}
MARKET_TABLES = {
    "market_intraday_snapshots",
    "market_analysis_results",
    "sector_rotation_snapshots",
    "market_daily_summaries",
    "copilot_reasoning_runs",
    "intelligence_evidence",
}
MARKET_JSON_FIELDS = (
    "indexes_json",
    "indices_json",
    "core_indices_json",
    "source_status_json",
    "reasons_json",
    "warnings_json",
    "risks_json",
    "metrics_json",
    "data_quality_json",
    "quality_json",
    "summary_json",
    "comparisons_json",
    "limitations_json",
    "observations_json",
    "leading_sectors_json",
    "lagging_sectors_json",
)

ACTION_SPECS: dict[str, dict[str, Any]] = {
    "doctor": {"label": "运行本机自检", "description": "只读检查配置、数据库和模拟账户"},
    "smoke-test": {
        "label": "运行模拟验收",
        "description": "真实公开数据端到端验证，不修改真实账户",
        "paper_only": True,
    },
    "market-realtime": {"label": "生成今日大盘", "description": "获取当前公开行情并生成实时分析"},
    "update-snapshot": {"label": "更新尾盘行情", "description": "更新股票快照，不生成委托"},
    "generate-signals": {"label": "生成选股信号", "description": "执行特征、评分和风控"},
    "execute-buy": {
        "label": "执行模拟买入",
        "description": "仅 PAPER 模式，仍受交易时间窗和风控限制",
        "paper_only": True,
    },
    "execute-sell": {
        "label": "兼容卖出编排",
        "description": "按当前时刻只运行合法阶段，不会补发过期集合竞价单",
        "paper_only": True,
    },
    "plan-exits": {
        "label": "生成早盘卖出计划",
        "description": "09:10 检查 T+1、持仓、行情、规则与对账状态",
        "paper_only": True,
    },
    "submit-exit-auction": {
        "label": "提交集合竞价卖单",
        "description": "09:15 提交委托；提交不代表成交",
        "paper_only": True,
    },
    "check-exit-auction": {
        "label": "检查集合竞价结果",
        "description": "09:25 查询成交、部分成交及阻塞状态",
        "paper_only": True,
    },
    "fallback-exit": {
        "label": "连续竞价退出兜底",
        "description": "09:30 后仅处理剩余数量并限制重试和滑点",
        "paper_only": True,
    },
    "reconcile": {"label": "账户对账", "description": "同步模拟账户、持仓、委托和成交"},
    "market-eod": {
        "label": "生成盘后分析",
        "description": "收盘质量检查通过后生成大盘复盘",
        "accepts_date": True,
    },
    "copilot": {
        "label": "生成认知报告",
        "description": "基于已验证数据生成只读市场假设；执行权限永久为 NONE",
        "accepts_date": True,
    },
    "copilot-review": {
        "label": "校准历史判断",
        "description": "用下一完整交易日客观数据支持或证伪历史假设，不生成交易信号",
        "accepts_date": True,
    },
    "eod": {"label": "完成每日复盘", "description": "生成日报并固化当日记录"},
    "report": {
        "label": "重新生成日报",
        "description": "按所选交易日生成 HTML/JSON/CSV 报告",
        "accepts_date": True,
    },
    "backup": {"label": "备份数据库", "description": "创建可恢复的 SQLite 在线备份"},
    "backtest": {
        "label": "运行区间回测",
        "description": "日线代理、100万元独立资金；不修改模拟交易账户",
        "paper_only": True,
        "accepts_range": True,
    },
}


def _dashboard_mode(settings: Settings) -> str:
    return (
        "LIVE"
        if settings.app.live_trading and str(settings.broker.get("mode", "paper")).lower() == "live"
        else "PAPER"
    )


class DashboardActionRunner:
    """Run a small allowlist of batch jobs without accepting shell commands."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._records: dict[str, dict[str, Any]] = {}

    def list_specs(self) -> list[dict[str, Any]]:
        mode = _dashboard_mode(self.settings)
        return [
            {
                "name": name,
                **spec,
                "enabled": not bool(spec.get("paper_only")) or mode == "PAPER",
            }
            for name, spec in ACTION_SPECS.items()
        ]

    def start(
        self,
        name: str,
        trade_date: date | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        spec = ACTION_SPECS.get(name)
        if spec is None:
            raise HTTPException(status_code=404, detail="未知操作")
        if spec.get("paper_only") and _dashboard_mode(self.settings) != "PAPER":
            raise HTTPException(status_code=403, detail="页面交易按钮只允许在 PAPER 模式使用")
        if trade_date is not None and not spec.get("accepts_date"):
            raise HTTPException(status_code=422, detail="该操作不接受交易日参数")
        if (start_date is not None or end_date is not None) and not spec.get("accepts_range"):
            raise HTTPException(status_code=422, detail="该操作不接受日期范围参数")
        if spec.get("accepts_range") and (start_date is None or end_date is None):
            raise HTTPException(status_code=422, detail="回测必须同时指定开始和结束日期")
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=422, detail="回测开始日期不得晚于结束日期")
        with self._lock:
            for record in self._records.values():
                if record["status"] not in {"QUEUED", "RUNNING"}:
                    continue
                # Same action: idempotent return; other actions share paper DB — reject.
                if record["name"] == name:
                    return dict(record)
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"已有操作进行中: {record['label']}（{record['name']}），"
                        "请等待完成后再启动其他任务"
                    ),
                )
            action_id = uuid4().hex
            record = {
                "action_id": action_id,
                "name": name,
                "label": spec["label"],
                "trade_date": trade_date.isoformat() if trade_date else None,
                "start_date": start_date.isoformat() if start_date else None,
                "end_date": end_date.isoformat() if end_date else None,
                "status": "QUEUED",
                "started_at": None,
                "ended_at": None,
                "result": None,
                "error": None,
            }
            self._records[action_id] = record
        threading.Thread(
            target=self._execute,
            args=(action_id, name, trade_date, start_date, end_date),
            name=f"dashboard-{name}",
            daemon=True,
        ).start()
        return dict(record)

    def get(self, action_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._records.get(action_id)
            if record is None:
                raise HTTPException(status_code=404, detail="操作记录不存在或服务已重启")
            return dict(record)

    def _execute(
        self,
        action_id: str,
        name: str,
        trade_date: date | None,
        start_date: date | None,
        end_date: date | None,
    ) -> None:
        from quant_system.jobs.context import build_context
        from quant_system.jobs.tasks import run_named_job, smoke_test
        from quant_system.monitoring.doctor import run_doctor

        with self._lock:
            self._records[action_id]["status"] = "RUNNING"
            self._records[action_id]["started_at"] = iso_now()
        try:
            context = build_context(self.settings)
            if name == "doctor":
                result: Any = run_doctor(context, online=False)
            elif name == "smoke-test":
                result = smoke_test(context, "latest")
            else:
                result = run_named_job(
                    context,
                    name,
                    report_date=trade_date,
                    backtest_start=start_date,
                    backtest_end=end_date,
                )
            with self._lock:
                self._records[action_id]["status"] = "SUCCESS"
                self._records[action_id]["result"] = result
        except Exception as exc:  # noqa: BLE001 - boundary records the full job failure
            with self._lock:
                self._records[action_id]["status"] = "FAILED"
                self._records[action_id]["error"] = str(exc)
                self._records[action_id]["traceback"] = traceback.format_exc(limit=12)
        finally:
            with self._lock:
                self._records[action_id]["ended_at"] = iso_now()


def _decode_json_fields(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> None:
    for row in rows:
        for field in fields:
            raw = row.get(field)
            if not isinstance(raw, str):
                continue
            try:
                row[field.removesuffix("_json")] = json.loads(raw)
            except json.JSONDecodeError:
                row[field.removesuffix("_json")] = raw


def _attach_stock_names(
    database: Database, rows: list[dict[str, Any]] | list[Any]
) -> list[dict[str, Any]]:
    """Enrich rows that have ``symbol`` with ``name`` from stock_basic (display only)."""

    materialised: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            materialised.append(dict(row))
        else:
            materialised.append(dict(row))
    if not materialised:
        return materialised
    symbols = sorted(
        {
            str(row.get("symbol") or "").strip()
            for row in materialised
            if str(row.get("symbol") or "").strip()
        }
    )
    name_map: dict[str, str] = {}
    if symbols:
        placeholders = ",".join("?" for _ in symbols)
        for item in database.fetch_all(
            f"SELECT symbol,name FROM stock_basic WHERE symbol IN ({placeholders})",
            tuple(symbols),
        ):
            name_map[str(item["symbol"])] = str(item["name"] or "")
    for row in materialised:
        symbol = str(row.get("symbol") or "").strip()
        if not symbol:
            row.setdefault("name", "")
            continue
        existing = row.get("name")
        if existing is not None and str(existing).strip():
            continue
        row["name"] = name_map.get(symbol, "")
    return materialised


def _activity_dates(database: Database) -> list[str]:
    tables = [
        "candidates",
        "signals",
        "orders",
        "trades",
        "market_regimes",
        "account_snapshots",
    ]
    tables.extend(table for table in MARKET_TABLES if _table_exists(database, table))
    union = " UNION ".join(f"SELECT trade_date FROM {table}" for table in tables)
    rows = database.fetch_all(f"SELECT trade_date FROM ({union}) ORDER BY trade_date DESC LIMIT 90")
    return [str(row["trade_date"]) for row in rows]


def _table_exists(database: Database, table: str) -> bool:
    if table not in MARKET_TABLES:
        return False
    return (
        database.fetch_one(
            "SELECT 1 AS present FROM sqlite_master WHERE type='table' AND name=?", (table,)
        )
        is not None
    )


def _table_columns(database: Database, table: str) -> set[str]:
    if table not in MARKET_TABLES or not _table_exists(database, table):
        return set()
    return {str(row["name"]) for row in database.fetch_all(f"PRAGMA table_info({table})")}


def _validated_date(requested: str | None) -> str | None:
    if requested is None:
        return None
    try:
        return date.fromisoformat(requested).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期必须为 YYYY-MM-DD") from exc


def _market_dates(database: Database) -> list[str]:
    tables = [table for table in MARKET_TABLES if _table_exists(database, table)]
    if not tables:
        return []
    union = " UNION ".join(f"SELECT trade_date FROM {table}" for table in tables)
    rows = database.fetch_all(f"SELECT trade_date FROM ({union}) ORDER BY trade_date DESC LIMIT 90")
    return [str(row["trade_date"]) for row in rows]


def _market_date(database: Database, requested: str | None) -> tuple[str, list[str]]:
    dates = _market_dates(database)
    value = _validated_date(requested)
    if value:
        return value, dates
    return (dates[0] if dates else today().isoformat()), dates


def _order_clause(columns: set[str], preferred: tuple[str, ...]) -> str:
    selected = [f"{column} DESC" for column in preferred if column in columns]
    return ",".join(selected) or "rowid DESC"


def _market_rows(
    database: Database,
    table: str,
    trade_date: str,
    *,
    limit: int,
    analysis_type: str | None = None,
) -> list[dict[str, Any]]:
    columns = _table_columns(database, table)
    if not columns or "trade_date" not in columns:
        return []
    where = "trade_date=?"
    parameters: list[Any] = [trade_date]
    if analysis_type and "analysis_type" in columns:
        where += " AND UPPER(analysis_type)=?"
        parameters.append(analysis_type.upper())
    order = _order_clause(columns, ("as_of_time", "event_time", "fetched_at", "created_at", "id"))
    rows = database.fetch_all(
        f"SELECT * FROM {table} WHERE {where} ORDER BY {order} LIMIT ?",
        (*parameters, limit),
    )
    _decode_json_fields(rows, MARKET_JSON_FIELDS)
    for row in rows:
        _normalize_market_row(table, row)
    return rows


def _normalize_market_row(table: str, row: dict[str, Any]) -> None:
    if table == "market_intraday_snapshots":
        aliases = {
            "session": "market_session",
            "indexes": "indices",
            "advancers": "up_count",
            "decliners": "down_count",
            "total_symbols": "universe_count",
            "median_pct_change": "median_change_pct",
            "max_lag_seconds": "source_lag_seconds",
        }
    elif table == "market_analysis_results":
        aliases = {"warnings": "risks", "data_quality": "quality"}
    elif table == "sector_rotation_snapshots":
        aliases = {
            "up_ratio": "advancing_ratio",
            "amount": "total_amount",
            "rotation_score": "momentum_score",
        }
    elif table == "market_daily_summaries":
        aliases = {
            "regime": "market_regime",
            "indexes": "core_indices",
            "total_symbols": "universe_count",
            "up_ratio": "advancing_ratio",
            "warnings": "risks",
            "limitations": "risks",
            "data_quality": "quality",
            "comparisons": "metrics",
        }
    else:
        aliases = {}
    for target, source in aliases.items():
        if row.get(target) is None and row.get(source) is not None:
            row[target] = row[source]
    if table == "market_daily_summaries" and isinstance(row.get("quality"), dict):
        quality = row["quality"]
        row.setdefault("quote_coverage", quality.get("stock_coverage_ratio"))
        row.setdefault("max_lag_seconds", quality.get("max_lag_seconds"))


def _latest_sector_rows(
    database: Database,
    trade_date: str,
    as_of_time: str | None = None,
    analysis_type: str | None = None,
) -> list[dict[str, Any]]:
    table = "sector_rotation_snapshots"
    columns = _table_columns(database, table)
    if not columns or "trade_date" not in columns:
        return []
    where = "trade_date=?"
    parameters: list[Any] = [trade_date]
    if analysis_type and "analysis_type" in columns:
        where += " AND UPPER(analysis_type)=?"
        parameters.append(analysis_type.upper())
    if "as_of_time" in columns:
        latest = as_of_time
        if latest is None:
            row = database.fetch_one(
                f"SELECT MAX(as_of_time) AS value FROM {table} WHERE {where}", parameters
            )
            latest = str(row["value"]) if row and row.get("value") else None
        if latest:
            where += " AND as_of_time=?"
            parameters.append(latest)
    if "rank_no" in columns:
        order = "rank_no ASC"
    elif "rotation_score" in columns:
        order = "rotation_score DESC"
    else:
        order = "sector_name ASC"
    rows = database.fetch_all(
        f"SELECT * FROM {table} WHERE {where} ORDER BY {order},sector_name LIMIT 100",
        parameters,
    )
    _decode_json_fields(rows, MARKET_JSON_FIELDS)
    for row in rows:
        _normalize_market_row(table, row)
    return rows


def _normalized_indexes(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if not isinstance(value, dict):
        return []
    result: list[dict[str, Any]] = []
    for symbol, item in value.items():
        if isinstance(item, dict):
            result.append({"symbol": symbol, **item})
        else:
            result.append({"symbol": symbol, "value": item})
    return result


def market_realtime_payload(
    database: Database, settings: Settings, requested: str | None
) -> dict[str, Any]:
    trade_date, dates = _market_date(database, requested)
    analyses = _market_rows(
        database,
        "market_analysis_results",
        trade_date,
        limit=72,
        analysis_type="REALTIME",
    )
    analysis = analyses[0] if analyses else None
    all_snapshots = _market_rows(database, "market_intraday_snapshots", trade_date, limit=144)
    realtime_snapshot_ids = {
        int(row["market_snapshot_id"])
        for row in analyses
        if row.get("market_snapshot_id") is not None
    }
    snapshots = [row for row in all_snapshots if int(row.get("id") or -1) in realtime_snapshot_ids]
    snapshot = snapshots[0] if snapshots else None
    if snapshot is not None:
        metrics = analysis.get("metrics") if analysis else None
        snapshot["scope"] = "沪深A股"
        snapshot["amount_change_pct"] = None
        snapshot["amount_comparison_basis"] = "预计全天成交额较5日均值"
        if isinstance(metrics, dict):
            snapshot["mean_pct_change"] = metrics.get("market_mean_change_pct")
            snapshot["projected_total_amount"] = metrics.get("projected_market_amount")
            ratio = metrics.get("projected_amount_to_5d_ratio")
            if ratio is not None:
                snapshot["amount_change_pct"] = (float(ratio) - 1.0) * 100.0
    as_of_time = (
        str(snapshot.get("as_of_time")) if snapshot and snapshot.get("as_of_time") else None
    )
    sectors = _latest_sector_rows(database, trade_date, as_of_time, "REALTIME")
    indexes = _normalized_indexes(snapshot.get("indexes") if snapshot else None)
    stale_reason: str | None = None
    if not snapshot and not analysis:
        status = "no_data"
    elif not snapshot or not analysis:
        status = "incomplete"
    elif str(snapshot.get("quality_status") or "").upper() not in {"GOOD", "OK", "PASS"}:
        status = "quality_failed"
    else:
        status = "ok"
    target_day = date.fromisoformat(trade_date)
    current_day = today()
    current = now()
    completed_market_day = target_day < current_day or (
        target_day == current_day and current.time().replace(tzinfo=None) > time(15, 0)
    )
    if snapshot and target_day <= current_day and as_of_time:
        snapshot_time = parse_datetime(as_of_time)
        current_time = current.time().replace(tzinfo=None)
        snapshot_clock = snapshot_time.time().replace(tzinfo=None)
        interval_minutes = int(
            settings.schedule.get("jobs", {}).get("market_realtime", {}).get("interval_minutes", 10)
        )
        age_limit = int(settings.market.max_quote_lag_seconds)
        if current_time <= time(15, 0) and any(
            time.fromisoformat(start) <= current_time <= time.fromisoformat(end)
            for start, end in (
                raw.split("-", maxsplit=1) for raw in settings.market.realtime_sessions
            )
        ):
            age_limit = interval_minutes * 60 + int(settings.market.max_quote_lag_seconds)
            if (current - snapshot_time).total_seconds() > age_limit:
                stale_reason = (
                    f"最新实时快照停留在 {snapshot_clock.strftime('%H:%M')}，"
                    "已超过允许刷新间隔，不能作为当前行情。"
                )
        elif completed_market_day:
            minimum_close = time.fromisoformat(settings.market.eod_minimum_quote_time)
            if snapshot_clock < minimum_close:
                stale_reason = (
                    f"最新实时快照停留在 {snapshot_clock.strftime('%H:%M')}，"
                    "未覆盖收盘，以下数字只是历史盘中时点。"
                )
        if stale_reason:
            status = "stale"
    if status in {"stale", "no_data", "incomplete"} and completed_market_day:
        closing_summaries = _market_rows(database, "market_daily_summaries", trade_date, limit=1)
        closing_analyses = _market_rows(
            database,
            "market_analysis_results",
            trade_date,
            limit=1,
            analysis_type="EOD",
        )
        closing_summary = closing_summaries[0] if closing_summaries else None
        closing_analysis = closing_analyses[0] if closing_analyses else None
        if closing_summary and closing_analysis and bool(closing_summary.get("is_complete")):
            closing_metrics = closing_analysis.get("metrics")
            closing_quality = closing_analysis.get("data_quality")
            closing_metrics = closing_metrics if isinstance(closing_metrics, dict) else {}
            closing_quality = closing_quality if isinstance(closing_quality, dict) else {}
            snapshot = {
                **closing_summary,
                "scope": "沪深A股",
                "session": "CLOSED",
                "advancers": closing_summary.get("up_count"),
                "decliners": closing_summary.get("down_count"),
                "total_symbols": closing_summary.get("universe_count"),
                "median_pct_change": closing_metrics.get("market_median_change_pct"),
                "mean_pct_change": closing_metrics.get("market_mean_change_pct"),
                "max_lag_seconds": closing_quality.get("max_lag_seconds"),
                "amount_comparison_basis": "收盘成交额较5日均值",
            }
            analysis = closing_analysis
            as_of_time = str(closing_summary.get("as_of_time") or as_of_time)
            sectors = _latest_sector_rows(database, trade_date, as_of_time, "EOD")
            indexes = []
            status = "closed"
            stale_reason = "实时快照未覆盖收盘，已自动切换为 15:00 盘后汇总。"
    return {
        "meta": {
            "trade_date": trade_date,
            "available_dates": dates,
            "generated_at": iso_now(),
            "status": status,
            "stale_reason": stale_reason,
            "scope": "沪深A股",
            "as_of_time": as_of_time,
            "session": snapshot.get("session") if snapshot else None,
            "data_source": snapshot.get("data_source") if snapshot else None,
            "fetched_at": snapshot.get("fetched_at") if snapshot else None,
            "read_only": True,
        },
        "snapshot": snapshot,
        "indexes": indexes,
        "analysis": analysis,
        "sectors": sectors,
        "timeline": list(reversed(snapshots)),
    }


def market_eod_payload(database: Database, requested: str | None) -> dict[str, Any]:
    trade_date, dates = _market_date(database, requested)
    summaries = _market_rows(database, "market_daily_summaries", trade_date, limit=1)
    analyses = _market_rows(
        database,
        "market_analysis_results",
        trade_date,
        limit=1,
        analysis_type="EOD",
    )
    intraday = _market_rows(database, "market_intraday_snapshots", trade_date, limit=72)
    summary = summaries[0] if summaries else None
    analysis = analyses[0] if analyses else None
    as_of_time = None
    for row in (summary, analysis, intraday[0] if intraday else None):
        if row and (row.get("as_of_time") or row.get("event_time")):
            as_of_time = str(row.get("as_of_time") or row.get("event_time"))
            break
    sectors = _latest_sector_rows(database, trade_date, as_of_time, "EOD")
    if not summary and not analysis:
        status = "no_data"
    elif not summary or not analysis or not bool(summary.get("is_complete")):
        status = "incomplete"
    else:
        status = "ok"
    return {
        "meta": {
            "trade_date": trade_date,
            "available_dates": dates,
            "generated_at": iso_now(),
            "status": status,
            "as_of_time": as_of_time,
            "data_source": (
                (summary or {}).get("data_source") or (analysis or {}).get("data_source")
            ),
            "read_only": True,
            "report_url": (
                f"/reports/{trade_date}/market_review.html"
                if summary and summary.get("report_path")
                else None
            ),
        },
        "summary": summary,
        "analysis": analysis,
        "sectors": sectors,
        "intraday": list(reversed(intraday)),
    }


def copilot_payload(database: Database, requested: str | None) -> dict[str, Any]:
    """Return the latest read-only Copilot reasoning for a selected trade date."""

    validated = _validated_date(requested)
    date_rows = database.fetch_all(
        "SELECT DISTINCT trade_date FROM copilot_reasoning_runs ORDER BY trade_date DESC LIMIT 90"
    )
    dates = [str(row["trade_date"]) for row in date_rows]
    trade_date = validated or (dates[0] if dates else today().isoformat())
    row = database.fetch_one(
        "SELECT * FROM copilot_reasoning_runs WHERE trade_date=? "
        "ORDER BY as_of_time DESC,updated_at DESC LIMIT 1",
        (trade_date,),
    )
    if not row:
        return {
            "meta": {
                "trade_date": trade_date,
                "available_dates": dates,
                "generated_at": iso_now(),
                "available": False,
                "advisory_only": True,
                "execution_authority": "NONE",
            },
            "reasoning": None,
        }
    _decode_json_fields(
        [row],
        (
            "evidence_json",
            "hypotheses_json",
            "recommended_actions_json",
            "prohibited_actions_json",
            "limitations_json",
        ),
    )
    report_path = Path(str(row.get("report_path") or ""))
    row["report_available"] = report_path.is_file()
    row["report_url"] = f"/reports/{trade_date}/copilot.html" if report_path.is_file() else None
    feedback = database.fetch_all(
        "SELECT id,review_date,review_type,evaluation_version,source_trade_date,"
        "outcome_status,outcome_hash,outcome_json,lessons_json,created_at "
        "FROM copilot_feedback WHERE reasoning_id=? ORDER BY review_date DESC,id DESC",
        (str(row["reasoning_id"]),),
    )
    _decode_json_fields(feedback, ("outcome_json", "lessons_json"))
    row["feedback"] = feedback
    return {
        "meta": {
            "trade_date": trade_date,
            "available_dates": dates,
            "generated_at": iso_now(),
            "available": True,
            "advisory_only": True,
            "execution_authority": "NONE",
        },
        "reasoning": row,
    }


def _selected_date(database: Database, requested: str | None) -> tuple[str, list[str]]:
    dates = _activity_dates(database)
    if requested:
        try:
            date.fromisoformat(requested)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="日期必须为 YYYY-MM-DD") from exc
        return requested, dates
    return (dates[0] if dates else today().isoformat()), dates


def _latest_account(database: Database, trade_date: str, initial_cash: float) -> dict[str, Any]:
    row = database.fetch_one(
        "SELECT * FROM account_snapshots WHERE trade_date<=? "
        "ORDER BY trade_date DESC,event_time DESC,id DESC LIMIT 1",
        (trade_date,),
    )
    return row or {
        "trade_date": trade_date,
        "event_time": None,
        "cash": initial_cash,
        "frozen_cash": 0.0,
        "market_value": 0.0,
        "equity": initial_cash,
        "daily_pnl": 0.0,
        "drawdown": 0.0,
        "data_source": "initial_config",
    }


def dashboard_payload(
    database: Database, settings: Settings, requested: str | None
) -> dict[str, Any]:
    trade_date, dates = _selected_date(database, requested)
    kill_switches = read_kill_switches(settings.resolve(settings.app.paths.runtime))
    account = _latest_account(database, trade_date, settings.app.initial_cash)
    equity = float(account.get("equity") or 0)
    market_value = float(account.get("market_value") or 0)
    counts: dict[str, int] = {}
    for key, table in {
        "candidates": "candidates",
        "signals": "signals",
        "orders": "orders",
        "trades": "trades",
        "risk_events": "risk_events",
    }.items():
        row = database.fetch_one(
            f"SELECT COUNT(*) AS count FROM {table} WHERE trade_date=?", (trade_date,)
        )
        counts[key] = int(row["count"] if row else 0)

    regime = database.fetch_one(
        "SELECT * FROM market_regimes WHERE trade_date=? ORDER BY as_of_time DESC,id DESC LIMIT 1",
        (trade_date,),
    )
    if regime:
        _decode_json_fields([regime], ("reasons_json",))

    positions = _attach_stock_names(
        database,
        database.fetch_all("SELECT * FROM positions ORDER BY market_value DESC,symbol"),
    )
    candidates = _attach_stock_names(
        database,
        database.fetch_all(
            "SELECT * FROM candidates WHERE trade_date=? ORDER BY total_score DESC,symbol LIMIT 50",
            (trade_date,),
        ),
    )
    _decode_json_fields(candidates, ("score_json", "reasons_json", "warnings_json"))
    signals = _attach_stock_names(
        database,
        database.fetch_all(
            "SELECT signal_id,trade_date,strategy_id,symbol,side,score,quantity,limit_price,status,"
            "signal_version,expires_at,created_at,updated_at FROM signals WHERE trade_date=? "
            "ORDER BY score DESC,created_at DESC LIMIT 100",
            (trade_date,),
        ),
    )
    orders = _attach_stock_names(
        database,
        database.fetch_all(
            "SELECT * FROM orders WHERE trade_date=? ORDER BY created_at DESC LIMIT 100",
            (trade_date,),
        ),
    )
    trades = _attach_stock_names(
        database,
        database.fetch_all(
            "SELECT * FROM trades WHERE trade_date=? ORDER BY event_time DESC LIMIT 100",
            (trade_date,),
        ),
    )
    jobs = database.fetch_all(
        "SELECT run_id,job_name,trade_date,started_at,ended_at,duration_seconds,status,exit_code,error "
        "FROM job_runs ORDER BY started_at DESC LIMIT 40"
    )
    risks = _attach_stock_names(
        database,
        database.fetch_all(
            "SELECT * FROM risk_events WHERE trade_date=? ORDER BY event_time DESC,id DESC LIMIT 50",
            (trade_date,),
        ),
    )
    _decode_json_fields(risks, ("details_json",))
    equity_curve = database.fetch_all(
        "SELECT a.trade_date,a.event_time,a.equity,a.cash,a.market_value,a.drawdown "
        "FROM account_snapshots a JOIN (SELECT trade_date,MAX(id) AS id FROM account_snapshots "
        "GROUP BY trade_date ORDER BY trade_date DESC LIMIT 90) x ON a.id=x.id ORDER BY a.trade_date"
    )
    sources = []
    for label, table, time_field in (
        ("日线行情", "daily_bars", "fetched_at"),
        ("盘中快照", "intraday_snapshots", "event_time"),
        ("涨停池", "limit_up_records", "fetched_at"),
    ):
        row = database.fetch_one(
            f"SELECT COUNT(*) AS rows,MAX({time_field}) AS latest,"
            f"GROUP_CONCAT(DISTINCT data_source) AS providers FROM {table}"
        ) or {"rows": 0, "latest": None, "providers": None}
        sources.append({"label": label, "table": table, **row})

    filled = sum(1 for order in orders if order.get("status") == "FILLED")
    report = settings.resolve(settings.app.paths.reports) / trade_date / "report.html"
    mode = _dashboard_mode(settings)
    return {
        "meta": {
            "version": __version__,
            "generated_at": iso_now(),
            "trade_date": trade_date,
            "available_dates": dates,
            "mode": mode,
            "strategy_id": settings.app.strategy_id,
            "auto_refresh_seconds": settings.app.web.auto_refresh_seconds,
            "kill_switch": kill_switches.blocks_new_entries,
            "kill_switches": kill_switches.to_dict(),
            "report_available": report.exists(),
            "report_url": f"/report/{trade_date}" if report.exists() else None,
        },
        "summary": {
            **counts,
            "equity": equity,
            "cash": float(account.get("cash") or 0),
            "market_value": market_value,
            "exposure": market_value / equity if equity else 0.0,
            "total_pnl": equity - settings.app.initial_cash,
            "drawdown": float(account.get("drawdown") or 0),
            "fill_rate": filled / len(orders) if orders else 0.0,
        },
        "account": account,
        "regime": regime,
        "positions": positions,
        "candidates": candidates,
        "signals": signals,
        "orders": orders,
        "trades": trades,
        "jobs": jobs,
        "risk_events": risks,
        "equity_curve": equity_curve,
        "sources": sources,
    }


def _csv_rows(path: Path, limit: int = 300) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[dict[str, str]] = []
        for raw in reader:
            # Normalize headers (BOM / spaces) so symbol/name attach reliably.
            row = {
                str(key).lstrip("\ufeff").strip(): ("" if value is None else str(value))
                for key, value in raw.items()
                if key is not None
            }
            rows.append(row)
            if len(rows) >= limit:
                break
        return rows


def delete_backtest_run(
    database: Database, settings: Settings, backtest_id: str
) -> dict[str, Any]:
    """Delete one backtest_runs row and its report folder under reports/backtest."""

    row = database.fetch_one(
        "SELECT backtest_id,output_dir FROM backtest_runs WHERE backtest_id=?",
        (backtest_id,),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="回测记录不存在")
    removed_dir: str | None = None
    output = row.get("output_dir")
    folder: Path | None = None
    if output:
        base = (settings.resolve(settings.app.paths.reports) / "backtest").resolve()
        folder = Path(str(output)).resolve()
        try:
            folder.relative_to(base)
        except ValueError as exc:
            raise HTTPException(status_code=500, detail="回测输出目录越界，拒绝删除") from exc
    # Delete DB row first so a failed rmtree does not leave a live record pointing at a gone path.
    database.execute("DELETE FROM backtest_runs WHERE backtest_id=?", (backtest_id,))
    if folder is not None and folder.is_dir():
        import shutil

        shutil.rmtree(folder, ignore_errors=False)
        removed_dir = str(folder)
    return {
        "deleted": True,
        "backtest_id": backtest_id,
        "removed_output_dir": removed_dir,
        "generated_at": iso_now(),
    }


def _parse_backtest_metrics(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.pop("metrics_json", None)
    if not raw:
        row["metrics"] = None
        return row
    try:
        row["metrics"] = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        row["metrics"] = None
        row["metrics_error"] = "metrics_json 无法解析"
    return row


def backtest_payload(
    database: Database, settings: Settings, backtest_id: str | None
) -> dict[str, Any]:
    rows = database.fetch_all("SELECT * FROM backtest_runs ORDER BY started_at DESC LIMIT 50")
    for row in rows:
        _parse_backtest_metrics(row)
        row["detail_url"] = f"/api/backtests/{row['backtest_id']}"
    selected = None
    if backtest_id:
        selected = next((row for row in rows if row["backtest_id"] == backtest_id), None)
        if selected is None:
            # Detail may fall outside the latest-50 list; load by primary key.
            found = database.fetch_one(
                "SELECT * FROM backtest_runs WHERE backtest_id=?", (backtest_id,)
            )
            if found is None:
                raise HTTPException(status_code=404, detail="回测记录不存在")
            selected = _parse_backtest_metrics(dict(found))
            selected["detail_url"] = f"/api/backtests/{selected['backtest_id']}"
    elif rows:
        selected = rows[0]
    detail: dict[str, Any] | None = None
    if selected and selected.get("output_dir"):
        base = (settings.resolve(settings.app.paths.reports) / "backtest").resolve()
        folder = Path(str(selected["output_dir"])).resolve()
        try:
            relative = folder.relative_to(base)
        except ValueError as exc:
            raise HTTPException(status_code=500, detail="回测输出目录越界") from exc
        detail = {
            **selected,
            "trades": _attach_stock_names(database, _csv_rows(folder / "trades.csv")),
            "unfilled": _attach_stock_names(database, _csv_rows(folder / "unfilled.csv")),
            "risk_rejections": _attach_stock_names(
                database, _csv_rows(folder / "risk_rejections.csv")
            ),
            "monthly_returns": _csv_rows(folder / "monthly_returns.csv"),
            "equity": _csv_rows(folder / "equity.csv", 2000),
            "chart_url": (
                f"/reports/backtest/{relative.as_posix()}/equity_drawdown.png"
                if (folder / "equity_drawdown.png").is_file()
                else None
            ),
        }
    return {"runs": rows, "selected": detail, "generated_at": iso_now()}


def _tail(path: Path, lines: int) -> list[str]:
    if not path.exists():
        return []
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return content[-lines:]


def create_app(settings: Settings) -> FastAPI:
    database = Database(settings.database_path)
    database.initialize(settings.root / "migrations")
    static_dir = Path(__file__).parent / "static"
    reports_dir = settings.resolve(settings.app.paths.reports)
    action_runner = DashboardActionRunner(settings)
    action_token = secrets.token_urlsafe(32)
    app = FastAPI(
        title="A 股量化管理看板",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    app.mount("/reports", StaticFiles(directory=reports_dir, html=True), name="reports")

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": database.writable(),
            "version": __version__,
            "mode": _dashboard_mode(settings),
            "time": iso_now(),
        }

    @app.get("/api/actions")
    def actions() -> dict[str, Any]:
        return {"mode": _dashboard_mode(settings), "actions": action_runner.list_specs()}

    @app.get("/api/action-token")
    def get_action_token() -> dict[str, str]:
        return {"token": action_token}

    @app.post("/api/actions/{name}", status_code=status.HTTP_202_ACCEPTED)
    def start_action(
        name: str,
        request: Request,
        trade_date: str | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        token: str | None = Header(default=None, alias="X-Quant-Action-Token"),
    ) -> dict[str, Any]:
        if not token or not secrets.compare_digest(token, action_token):
            raise HTTPException(status_code=403, detail="页面操作令牌无效，请刷新页面后重试")
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            raise HTTPException(status_code=403, detail="拒绝跨站操作请求")
        try:
            parsed = date.fromisoformat(trade_date) if trade_date else None
            parsed_start = date.fromisoformat(start_date) if start_date else None
            parsed_end = date.fromisoformat(end_date) if end_date else None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="日期必须为 YYYY-MM-DD") from exc
        return action_runner.start(name, parsed, parsed_start, parsed_end)

    @app.get("/api/actions/status/{action_id}")
    def action_status(action_id: str) -> dict[str, Any]:
        return action_runner.get(action_id)

    @app.get("/api/dashboard")
    def dashboard(trade_date: str | None = Query(default=None)) -> dict[str, Any]:
        return dashboard_payload(database, settings, trade_date)

    @app.get("/api/backtests")
    def backtests() -> dict[str, Any]:
        return backtest_payload(database, settings, None)

    @app.get("/api/backtests/{backtest_id}")
    def backtest_detail(backtest_id: str) -> dict[str, Any]:
        if len(backtest_id) != 32 or any(char not in "0123456789abcdef" for char in backtest_id):
            raise HTTPException(status_code=404, detail="回测 ID 无效")
        return backtest_payload(database, settings, backtest_id)

    @app.delete("/api/backtests/{backtest_id}")
    def backtest_delete(
        request: Request,
        backtest_id: str,
        token: str | None = Header(default=None, alias="X-Quant-Action-Token"),
    ) -> dict[str, Any]:
        if len(backtest_id) != 32 or any(char not in "0123456789abcdef" for char in backtest_id):
            raise HTTPException(status_code=404, detail="回测 ID 无效")
        if not token or not secrets.compare_digest(token, action_token):
            raise HTTPException(status_code=403, detail="页面操作令牌无效，请刷新页面后重试")
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            raise HTTPException(status_code=403, detail="拒绝跨站操作请求")
        return delete_backtest_run(database, settings, backtest_id)

    @app.get("/api/market/realtime")
    def market_realtime(trade_date: str | None = Query(default=None)) -> dict[str, Any]:
        return market_realtime_payload(database, settings, trade_date)

    @app.get("/api/market/eod")
    def market_eod(trade_date: str | None = Query(default=None)) -> dict[str, Any]:
        return market_eod_payload(database, trade_date)

    @app.get("/api/copilot")
    def copilot(trade_date: str | None = Query(default=None)) -> dict[str, Any]:
        return copilot_payload(database, trade_date)

    @app.get("/report/{trade_date}", include_in_schema=False)
    def report(trade_date: str) -> FileResponse:
        try:
            parsed = date.fromisoformat(trade_date)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="日报日期无效") from exc
        path = reports_dir / parsed.isoformat() / "report.html"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="该交易日尚未生成日报")
        return FileResponse(path, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/api/logs/{name}")
    def logs(name: str, lines: int = Query(default=120, ge=10, le=500)) -> dict[str, Any]:
        if name not in LOG_NAMES:
            raise HTTPException(status_code=404, detail="未知日志名称")
        path = settings.resolve(settings.app.paths.logs) / f"{name}.log"
        return {"name": name, "lines": _tail(path, lines), "generated_at": iso_now()}

    return app
