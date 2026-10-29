from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from quant_system.backtest import BacktestMode, run_backtest_mode
from quant_system.broker.base import OrderRequest
from quant_system.calendar import bootstrap_window
from quant_system.clock import iso_now, now, parse_datetime, today
from quant_system.constants import MarketRegime, Side
from quant_system.copilot.feedback import review_pending_copilot
from quant_system.copilot.job import run_copilot
from quant_system.data.corporate_actions import load_actions
from quant_system.data.minute_promotion import promote_minute_staging, report_to_dict
from quant_system.data.normalize import normalize_volume_to_shares
from quant_system.data.provider_manager import ProviderManager
from quant_system.data.providers import SinaMinuteProvider
from quant_system.data.universe_writer import write_observed_universe_day
from quant_system.exceptions import (
    BacktestCapabilityError,
    ConfigurationError,
    DataProviderError,
    DataQualityError,
)
from quant_system.execution import MorningExitWorkflow
from quant_system.features import compute_features
from quant_system.jobs.context import AppContext
from quant_system.jobs.market_analysis import (
    latest_closed_trade_date,
    run_market_eod,
    run_market_realtime,
)
from quant_system.jobs.runner import canonical_job_name, run_with_audit
from quant_system.reporting import generate_daily_report, generate_market_review
from quant_system.risk import RiskEngine, read_kill_switches
from quant_system.strategy.market_regime import classify_regime
from quant_system.strategy.position_allocator import (
    AllocationAccount,
    AllocationCandidate,
    AllocationLimits,
    AllocationMode,
    PositionAllocator,
)
from quant_system.strategy.tail_limit import TailLimitStrategy


def init_db(context: AppContext) -> dict[str, Any]:
    context.database.initialize(context.settings.root / "migrations")
    context.broker.connect()
    account = context.broker.sync_account()
    return {"database": str(context.settings.database_path), "account": account}


def update_calendar(context: AppContext) -> dict[str, Any]:
    start, end = bootstrap_window()
    frame = context.providers.call("get_trade_calendar", start, end)
    calendar_dates = pd.to_datetime(frame["trade_date"], errors="coerce").dt.date
    frame = frame.loc[calendar_dates.between(start, end)].copy()
    if frame.empty:
        raise DataQualityError("交易日历没有处于请求区间内的有效记录")
    rows = [
        (str(row.trade_date), int(row.is_open), row.data_source, row.fetched_at)
        for row in frame.itertuples()
    ]
    context.database.executemany(
        "INSERT INTO trade_calendar(trade_date,is_open,data_source,fetched_at) VALUES(?,?,?,?) ON CONFLICT(trade_date) DO UPDATE SET is_open=excluded.is_open,data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        rows,
    )
    return {"rows": len(rows), "start": str(start), "end": str(end)}


def update_history(
    context: AppContext, symbols: list[str] | None = None, days: int = 180
) -> dict[str, Any]:
    end, start = today(), today() - timedelta(days=days * 2)
    if symbols is None:
        batch_size = int(context.settings.data.get("history_batch_size", 100))
        symbols = [
            str(row["symbol"])
            for row in context.database.fetch_all(
                "SELECT b.symbol FROM stock_basic b LEFT JOIN "
                "(SELECT symbol,MAX(trade_date) AS last_date FROM daily_bars "
                "WHERE adjustment='raw' AND trade_date<=? GROUP BY symbol) d "
                "ON b.symbol=d.symbol "
                "WHERE b.status='active' ORDER BY COALESCE(d.last_date,''),b.symbol LIMIT ?",
                (end.isoformat(), batch_size),
            )
        ]
        if not symbols:
            symbols = list(context.settings.data["smoke_symbols"])
    total = 0
    history_provider_order = [
        str(item)
        for item in context.settings.data.get("history_provider_order", ["baostock", "akshare"])
    ]
    for symbol in symbols:
        frame = context.providers.call(
            "get_daily_bars",
            symbol,
            start,
            end,
            adjust="",
            provider_names=history_provider_order,
            max_attempts=1,
            timeout_seconds=float(context.settings.data.get("reference_data_timeout_seconds", 60)),
        )
        bar_dates = pd.to_datetime(frame["trade_date"], errors="coerce").dt.date
        frame = frame.loc[bar_dates.between(start, end)].copy()
        if frame.empty:
            raise DataQualityError(
                f"{symbol} 日线没有处于 {start.isoformat()} 至 {end.isoformat()} 的有效记录"
            )
        # AKShare 日线成交量实际为“手”，BaoStock 为“股”；入库前统一成“股”
        frame = normalize_volume_to_shares(frame)
        rows = [
            (
                r.symbol,
                str(r.trade_date),
                r.open,
                r.high,
                r.low,
                r.close,
                r.volume,
                r.amount,
                r.turnover if pd.notna(r.turnover) else None,
                r.pct_change if pd.notna(r.pct_change) else None,
                int(r.raw_price),
                r.adjustment,
                r.data_source,
                r.fetched_at,
            )
            for r in frame.itertuples()
        ]
        context.database.executemany(
            "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,turnover,pct_change,raw_price,adjustment,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,trade_date,adjustment) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,amount=excluded.amount,turnover=excluded.turnover,pct_change=excluded.pct_change,data_source=excluded.data_source,fetched_at=excluded.fetched_at",
            rows,
        )
        total += len(rows)
    return {"symbols": symbols, "rows": total}


def update_minute_data(
    context: AppContext,
    symbols: list[str] | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    """Fetch recent raw minute bars into staging; decisions cannot consume staging rows."""

    maximum_symbols = int(context.settings.data["minute_max_symbols_per_run"])
    if symbols is None:
        selected = context.database.fetch_all(
            "SELECT symbol,0 AS priority FROM positions "
            "UNION SELECT symbol,1 AS priority FROM candidates WHERE trade_date=("
            "SELECT MAX(trade_date) FROM candidates) "
            "ORDER BY priority,symbol LIMIT ?",
            (maximum_symbols,),
        )
        symbols = [str(row["symbol"]) for row in selected]
        if not symbols:
            symbols = [str(value) for value in context.settings.data["smoke_symbols"]]
    symbols = list(dict.fromkeys(symbols))
    if len(symbols) > maximum_symbols:
        raise ValueError(f"单次分钟行情最多允许 {maximum_symbols} 只股票")
    history_days = days or int(context.settings.data["minute_history_days"])
    if not 1 <= history_days <= 120:
        raise ValueError("minute history days 必须在 1..120 之间")
    interval = str(context.settings.data["minute_interval"])
    request_timeout = float(context.settings.data["minute_request_timeout_seconds"])
    manager = ProviderManager(
        [SinaMinuteProvider(timeout_seconds=min(15.0, request_timeout))],
        context.settings.resolve(context.settings.app.paths.cache),
        max_retries=int(context.settings.data["max_retries"]),
        retry_base=float(context.settings.data["retry_base_seconds"]),
        min_interval=float(context.settings.data["minimum_request_interval_seconds"]),
        request_timeout=request_timeout,
        cache_ttl_seconds=0,
    )
    end = now()
    start = end - timedelta(days=history_days)
    inserted = 0
    received = 0
    failures: list[dict[str, str]] = []
    for symbol in symbols:
        try:
            frame = manager.call(
                "get_minute_bars",
                symbol,
                start,
                end,
                interval,
                provider_names=["sina_minute"],
                allow_cache=False,
            )
            fetched_at = iso_now()
            rows = [
                (
                    str(row.symbol),
                    str(row.trade_date),
                    row.event_time.isoformat(),
                    str(row.source_time),
                    fetched_at,
                    "FETCH_TIME_NOT_ORIGINAL",
                    int(row.interval_seconds),
                    str(row.bar_time_semantics),
                    float(row.open),
                    float(row.high),
                    float(row.low),
                    float(row.close),
                    float(row.volume),
                    float(row.amount),
                    int(row.raw_price),
                    str(row.data_source),
                    "RAW_UNVALIDATED",
                    fetched_at,
                    "Asia/Shanghai",
                )
                for row in frame.itertuples(index=False)
            ]
            received += len(rows)
            inserted += context.database.executemany(
                "INSERT OR IGNORE INTO minute_bar_staging(symbol,trade_date,event_time,"
                "source_time,source_received_at,receive_time_quality,interval_seconds,"
                "bar_time_semantics,open,high,low,close,volume,amount,raw_price,source,"
                "validation_status,created_at,timezone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
        except (DataProviderError, DataQualityError, TimeoutError, OSError, ValueError) as exc:
            failures.append(
                {"symbol": symbol, "reason_code": "MINUTE_PROVIDER_FAILED", "error": repr(exc)}
            )
    if received == 0:
        raise DataProviderError(f"分钟行情全部失败: {failures}")
    return {
        "provider": "sina_minute",
        "interval": interval,
        "requested_symbols": symbols,
        "received_rows": received,
        "inserted_rows": inserted,
        "duplicate_rows": received - inserted,
        "failures": failures,
        "validation_status": "RAW_UNVALIDATED",
        "receive_time_quality": "FETCH_TIME_NOT_ORIGINAL",
        "usable_for_live_orders": False,
        "promotable": False,
        "promotion_note": "staging 默认 RAW_UNVALIDATED；请运行 promote-minute-data（可信 receive_time 门禁）",
    }


def promote_minute_data(
    context: AppContext,
    symbols: list[str] | None = None,
    trade_date: date | None = None,
    dry_run: bool = False,
    *,
    allow_untrusted_receive: bool = False,
) -> dict[str, Any]:
    """Attempt staging→minute_bars promotion; fail-closed per symbol-day.

    Default rejects FETCH_TIME_NOT_ORIGINAL. With allow_untrusted_receive=True,
    rebuild receive_time from END bar (+1s) for research/skeleton only.
    """

    report = promote_minute_staging(
        context.database,
        symbols=symbols,
        trade_dates=[trade_date] if trade_date else None,
        trading_rules=context.settings.trading_rules,
        require_trusted_receive_time=not allow_untrusted_receive,
        dry_run=dry_run,
    )
    payload = report_to_dict(report)
    payload["dry_run"] = dry_run
    payload["allow_untrusted_receive"] = bool(allow_untrusted_receive)
    payload["receive_reconstruction"] = bool(allow_untrusted_receive)
    payload["production_grade_timestamp"] = not allow_untrusted_receive
    payload["usable_for_intraday"] = report.promoted_rows > 0
    payload["usable_for_production_intraday"] = (
        report.promoted_rows > 0
        and report.rejected_symbol_days == 0
        and not allow_untrusted_receive
    )
    return payload


def _record_data_quality(
    context: AppContext,
    *,
    provider: str,
    severity: str,
    check_name: str,
    details: dict[str, Any],
) -> None:
    context.database.execute(
        "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,"
        "check_name,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            iso_now(),
            today().isoformat(),
            provider,
            severity,
            check_name,
            json.dumps(details, ensure_ascii=False, default=str),
            iso_now(),
        ),
    )


def _cached_sector_mapping(context: AppContext) -> pd.DataFrame:
    return pd.DataFrame(
        context.database.fetch_all(
            "WITH latest AS ("
            "SELECT symbol,MAX(effective_date) AS effective_date "
            "FROM stock_sector_mapping GROUP BY symbol) "
            "SELECT m.symbol,s.sector_code,s.sector_name,s.sector_type,m.effective_date,"
            "m.data_source,m.fetched_at "
            "FROM stock_sector_mapping m JOIN latest l ON l.symbol=m.symbol "
            "AND l.effective_date=m.effective_date "
            "JOIN sectors s ON s.sector_code=m.sector_code"
        )
    )


def _persist_sector_placeholders(context: AppContext, mapping: pd.DataFrame) -> None:
    rows = [
        (
            str(row["sector_code"]),
            str(row["sector_name"]),
            str(row["sector_type"]),
            str(row["data_source"]),
            str(row["fetched_at"]),
        )
        for row in mapping[
            ["sector_code", "sector_name", "sector_type", "data_source", "fetched_at"]
        ]
        .drop_duplicates("sector_code")
        .to_dict(orient="records")
    ]
    context.database.executemany(
        "INSERT OR IGNORE INTO sectors(sector_code,sector_name,sector_type,data_source,"
        "fetched_at) VALUES(?,?,?,?,?)",
        rows,
    )


def _persist_sector_strength(context: AppContext, sectors: pd.DataFrame) -> None:
    def nullable(row: dict[str, Any], key: str) -> Any:
        value = row.get(key)
        return None if value is None or pd.isna(value) else value

    rows = [
        (
            str(row["sector_code"]),
            str(row["sector_name"]),
            str(row["sector_type"]),
            nullable(row, "change_pct"),
            nullable(row, "up_count"),
            nullable(row, "down_count"),
            nullable(row, "limit_up_count"),
            str(row["data_source"]),
            str(row["fetched_at"]),
            nullable(row, "constituent_count"),
            nullable(row, "quote_coverage"),
            nullable(row, "aggregation_method"),
        )
        for row in sectors.to_dict(orient="records")
    ]
    context.database.executemany(
        "INSERT INTO sectors(sector_code,sector_name,sector_type,change_pct,up_count,"
        "down_count,limit_up_count,data_source,fetched_at,constituent_count,quote_coverage,"
        "aggregation_method) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(sector_code) DO UPDATE SET sector_name=excluded.sector_name,"
        "sector_type=excluded.sector_type,change_pct=excluded.change_pct,"
        "up_count=excluded.up_count,down_count=excluded.down_count,"
        "limit_up_count=excluded.limit_up_count,data_source=excluded.data_source,"
        "fetched_at=excluded.fetched_at,constituent_count=excluded.constituent_count,"
        "quote_coverage=excluded.quote_coverage,aggregation_method=excluded.aggregation_method",
        rows,
    )


def update_reference_data(context: AppContext, days: int = 180) -> dict[str, Any]:
    """Refresh reference dimensions and locally aggregated industry strength."""

    basic = context.providers.call(
        "get_stock_basic",
        provider_names=["baostock", "akshare"],
        max_attempts=1,
        timeout_seconds=float(context.settings.data.get("reference_data_timeout_seconds", 60)),
    )
    basic_rows = [
        (
            r.symbol,
            r.name,
            r.exchange,
            str(r.list_date) if pd.notna(r.list_date) else None,
            str(r.delist_date) if pd.notna(r.delist_date) else None,
            r.security_type,
            r.status,
            int(r.is_st),
            r.data_source,
            r.fetched_at,
        )
        for r in basic.itertuples()
    ]
    context.database.executemany(
        "INSERT INTO stock_basic(symbol,name,exchange,list_date,delist_date,security_type,status,is_st,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET name=excluded.name,exchange=excluded.exchange,list_date=COALESCE(excluded.list_date,stock_basic.list_date),delist_date=excluded.delist_date,security_type=excluded.security_type,status=excluded.status,is_st=excluded.is_st,data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        basic_rows,
    )
    end, start = today(), today() - timedelta(days=days * 2)
    index_rows: list[tuple[Any, ...]] = []
    for symbol in context.settings.data.get("index_symbols", ["000001", "399001", "399006"]):
        frame = context.providers.call(
            "get_index_bars",
            str(symbol),
            start,
            end,
            provider_names=["baostock", "akshare"],
            max_attempts=1,
            timeout_seconds=float(context.settings.data.get("reference_data_timeout_seconds", 60)),
        )
        index_dates = pd.to_datetime(frame["trade_date"], errors="coerce").dt.date
        frame = frame.loc[index_dates.between(start, end)].copy()
        if frame.empty:
            raise DataQualityError(
                f"指数 {symbol} 没有处于 {start.isoformat()} 至 {end.isoformat()} 的有效记录"
            )
        index_rows.extend(
            (
                r.symbol,
                str(r.trade_date),
                r.open,
                r.high,
                r.low,
                r.close,
                r.volume,
                r.amount if pd.notna(r.amount) else None,
                r.data_source,
                r.fetched_at,
            )
            for r in frame.itertuples()
        )
    context.database.executemany(
        "INSERT INTO index_bars(symbol,trade_date,open,high,low,close,volume,amount,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,trade_date) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,amount=excluded.amount,data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        index_rows,
    )
    mapping_from_cache = False
    try:
        mapping = context.providers.call(
            "get_sector_mapping",
            today(),
            provider_names=["baostock", "akshare"],
            max_attempts=1,
            timeout_seconds=float(context.settings.data.get("reference_data_timeout_seconds", 60)),
        )
    except DataProviderError as exc:
        mapping = _cached_sector_mapping(context)
        mapping_from_cache = True
        if mapping.empty:
            raise DataQualityError("实时行业映射失败且本地没有可用缓存") from exc
        cached_times = [
            parse_datetime(str(value))
            for value in mapping["fetched_at"].dropna().astype(str)
            if value
        ]
        maximum_cache_age = timedelta(
            days=int(context.settings.data.get("sector_mapping_max_age_days", 7))
        )
        if not cached_times or now() - max(cached_times) > maximum_cache_age:
            raise DataQualityError(f"行业映射缓存超过允许期限 {maximum_cache_age.days} 天") from exc
        _record_data_quality(
            context,
            provider="sector_mapping_cache",
            severity="WARNING",
            check_name="sector_mapping_live_fallback",
            details={"reason": str(exc), "cached_rows": len(mapping)},
        )

    active_symbols = set(basic.loc[basic["status"].astype(str) == "active", "symbol"].astype(str))
    mapping_dates = pd.to_datetime(mapping["effective_date"], errors="coerce").dt.date
    mapping = mapping.loc[mapping_dates.le(today())].copy()
    mapping = mapping[mapping["symbol"].astype(str).isin(active_symbols)].copy()
    mapped_symbols = set(mapping["symbol"].astype(str))
    mapping_coverage = len(mapped_symbols) / len(active_symbols) if active_symbols else 0.0
    minimum_mapping_coverage = float(context.settings.data.get("sector_mapping_min_coverage", 0.85))
    if mapping_coverage < minimum_mapping_coverage:
        _record_data_quality(
            context,
            provider=str(mapping["data_source"].iloc[0]) if not mapping.empty else "none",
            severity="ERROR",
            check_name="sector_mapping_coverage",
            details={
                "coverage": mapping_coverage,
                "minimum": minimum_mapping_coverage,
                "active_stocks": len(active_symbols),
                "mapped_stocks": len(mapped_symbols),
            },
        )
        raise DataQualityError(
            f"行业映射覆盖率 {mapping_coverage:.2%} 低于阈值 {minimum_mapping_coverage:.2%}"
        )

    inactive_reclassified = 0
    if set(basic["data_source"].astype(str)) == {"baostock"}:
        fresh_basic_at = str(basic["fetched_at"].max())
        inactive_reclassified = context.database.execute(
            "UPDATE stock_basic SET status='inactive',security_type='non_stock' "
            "WHERE data_source='baostock' AND fetched_at<>? AND status<>'inactive'",
            (fresh_basic_at,),
        )

    _persist_sector_placeholders(context, mapping)
    mapping_rows = [
        (
            str(row["symbol"]),
            str(row["sector_code"]),
            str(row["effective_date"]),
            str(row["data_source"]),
            str(row["fetched_at"]),
        )
        for row in mapping.to_dict(orient="records")
    ]
    context.database.executemany(
        "INSERT INTO stock_sector_mapping(symbol,sector_code,effective_date,data_source,"
        "fetched_at) VALUES(?,?,?,?,?) ON CONFLICT(symbol,sector_code,effective_date) "
        "DO UPDATE SET data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        mapping_rows,
    )

    expected_sector_date = today()
    if (now().hour, now().minute) < (9, 30):
        previous_trade_day = context.database.fetch_one(
            "SELECT MAX(trade_date) AS trade_date FROM trade_calendar "
            "WHERE is_open=1 AND trade_date<?",
            (today().isoformat(),),
        )
        if previous_trade_day and previous_trade_day["trade_date"]:
            expected_sector_date = date.fromisoformat(str(previous_trade_day["trade_date"]))
    local_strength = context.providers.call(
        "get_sector_strength",
        mapping,
        expected_trade_date=expected_sector_date,
        min_quote_coverage=float(context.settings.data.get("sector_quote_min_coverage", 0.8)),
        min_constituents=int(context.settings.data.get("sector_min_constituents", 3)),
        provider_names=["tencent"],
        max_attempts=1,
        timeout_seconds=float(context.settings.data.get("sector_strength_timeout_seconds", 90)),
    )
    _persist_sector_strength(context, local_strength)

    external_sector_rows = 0
    try:
        external_strength = context.providers.call(
            "get_sector_strength",
            provider_names=["akshare"],
            max_attempts=1,
            timeout_seconds=float(context.settings.data.get("request_timeout_seconds", 20)),
        )
        _persist_sector_strength(context, external_strength)
        external_sector_rows = len(external_strength)
    except DataProviderError as exc:
        _record_data_quality(
            context,
            provider="akshare",
            severity="WARNING",
            check_name="external_sector_enrichment",
            details={
                "reason": str(exc),
                "fallback": "tencent_local_aggregate",
                "local_sector_rows": len(local_strength),
            },
        )
    universe_pit = update_universe_pit(context, trade_date=today())
    return {
        "stock_basic": len(basic_rows),
        "index_bars": len(index_rows),
        "sectors": len(local_strength),
        "external_sectors": external_sector_rows,
        "stock_sector_mapping": len(mapping_rows),
        "sector_mapping_coverage": round(mapping_coverage, 6),
        "sector_mapping_from_cache": mapping_from_cache,
        "sector_strength_trade_date": expected_sector_date.isoformat(),
        "legacy_non_stocks_reclassified": inactive_reclassified,
        "universe_pit": universe_pit,
    }


def update_universe_pit(
    context: AppContext,
    trade_date: date | None = None,
) -> dict[str, Any]:
    """Write a single-day observed PIT snapshot (no multi-day stock_basic backfill)."""

    target = trade_date or today()
    return write_observed_universe_day(
        context.database,
        trade_date=target,
        observation_time=now(),
        trading_rules=context.settings.trading_rules,
        source="observed_asof_local",
    )


def backfill_universe_pit(
    context: AppContext,
    start: date,
    end: date,
    *,
    symbols: list[str] | None = None,
    fetch_daily_status: bool = True,
    dry_run: bool = False,
    max_symbols: int | None = None,
    chunk_size: int = 80,
    resume: bool = True,
) -> dict[str, Any]:
    """Historical universe_daily from free BaoStock membership + optional day flags.

    Accurate free layers:
    - list/delist from stock_basic (prefer local after update-reference; else BaoStock)
    - isST/tradestatus from BaoStock daily K when fetch_daily_status=True

    Large windows are written in symbol chunks with progress under runtime/.
    """

    import logging

    from quant_system.data.baostock_status_bulk import fetch_daily_status_flags_bulk
    from quant_system.data.universe_backfill import (
        SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
        filter_membership_for_window,
        load_membership_from_local_basic,
        membership_from_stock_basic_rows,
        symbols_already_complete,
        write_historical_universe_days,
    )

    logger = logging.getLogger("data")
    if start > end:
        raise ValueError("start 不得晚于 end")
    trade_dates = [
        date.fromisoformat(str(row["trade_date"]))
        for row in context.database.fetch_all(
            "SELECT trade_date FROM trade_calendar WHERE is_open=1 "
            "AND trade_date>=? AND trade_date<=? ORDER BY trade_date",
            (start.isoformat(), end.isoformat()),
        )
    ]
    if not trade_dates:
        raise DataQualityError("区间内无开市交易日，无法回填 universe_daily")

    membership = load_membership_from_local_basic(context.database)
    if not membership:
        basic = context.providers.call(
            "get_stock_basic",
            provider_names=["baostock"],
            max_attempts=2,
            allow_cache=True,
        )
        membership = membership_from_stock_basic_rows(basic.to_dict(orient="records"))
    membership = filter_membership_for_window(membership, start=start, end=end)
    if symbols:
        wanted = set(symbols)
        membership = [row for row in membership if row["symbol"] in wanted]
    if max_symbols is not None and max_symbols > 0:
        membership = membership[: int(max_symbols)]
    if not membership:
        raise DataQualityError("股票池成员为空，请先 update-reference-data 或检查 --symbols")

    symbol_list = [str(item["symbol"]) for item in membership]
    skipped: list[str] = []
    if resume and fetch_daily_status and not dry_run:
        done = symbols_already_complete(
            context.database,
            symbols=symbol_list,
            trade_dates=trade_dates,
            source=SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
        )
        if done:
            skipped = sorted(done)
            membership = [row for row in membership if row["symbol"] not in done]
            symbol_list = [str(item["symbol"]) for item in membership]

    if dry_run:
        return {
            "dry_run": True,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "trade_days": len(trade_dates),
            "membership_symbols": len(symbol_list) + len(skipped),
            "pending_symbols": len(symbol_list),
            "already_complete_symbols": len(skipped),
            "chunk_size": int(chunk_size),
            "source": SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
            "note": "未写入；确认后去掉 --dry-run。大区间将分块拉取 BaoStock 日状态。",
        }

    progress_path = (
        context.settings.resolve(context.settings.app.paths.runtime)
        / "universe_backfill_progress.json"
    )
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    total_written = 0
    status_errors: list[str] = []
    chunks_done = 0
    membership_by_symbol = {str(item["symbol"]): item for item in membership}
    chunk = max(1, int(chunk_size))

    def _write_progress(payload: dict[str, Any]) -> None:
        progress_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if not fetch_daily_status:
        report = write_historical_universe_days(
            context.database,
            trade_dates=trade_dates,
            membership_rows=list(membership_by_symbol.values()),
            daily_status=None,
            trading_rules=context.settings.trading_rules,
            source=SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
            require_daily_status=False,
        )
        report["status_errors"] = []
        report["status_error_count"] = 0
        report["membership_symbols"] = len(membership_by_symbol) + len(skipped)
        report["already_complete_symbols"] = len(skipped)
        return report

    for offset in range(0, len(symbol_list), chunk):
        batch_symbols = symbol_list[offset : offset + chunk]
        batch_membership = [membership_by_symbol[sym] for sym in batch_symbols]
        chunk_base = offset
        chunk_no = chunks_done + 1

        def _progress(
            i: int,
            n: int,
            sym: str,
            state: str,
            *,
            _base: int = chunk_base,
            _chunk_no: int = chunk_no,
        ) -> None:
            if i == 1 or i == n or i % 20 == 0:
                logger.info(
                    "universe backfill status %s/%s symbol=%s state=%s chunk=%s",
                    _base + i,
                    len(symbol_list),
                    sym,
                    state,
                    _chunk_no,
                )

        daily_status, errors = fetch_daily_status_flags_bulk(
            batch_symbols,
            start,
            end,
            sleep_seconds=0.03,
            on_progress=_progress,
        )
        status_errors.extend(errors)
        report = write_historical_universe_days(
            context.database,
            trade_dates=trade_dates,
            membership_rows=batch_membership,
            daily_status=daily_status,
            trading_rules=context.settings.trading_rules,
            source=SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
            require_daily_status=False,
        )
        total_written += int(report.get("universe_rows") or 0)
        chunks_done += 1
        _write_progress(
            {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "trade_days": len(trade_dates),
                "pending_total": len(symbol_list),
                "completed_in_run": min(offset + len(batch_symbols), len(symbol_list)),
                "chunks_done": chunks_done,
                "universe_rows_written_run": total_written,
                "status_error_count": len(status_errors),
                "last_symbols": batch_symbols[:5],
                "updated_at": iso_now(),
            }
        )

    return {
        "source": SOURCE_BAOSTOCK_MEMBERSHIP_STATUS,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "trade_dates": [d.isoformat() for d in trade_dates],
        "trade_days": len(trade_dates),
        "membership_symbols": len(symbol_list) + len(skipped),
        "processed_symbols": len(symbol_list),
        "already_complete_symbols": len(skipped),
        "universe_rows": total_written,
        "chunks_done": chunks_done,
        "status_errors": status_errors[:100],
        "status_error_count": len(status_errors),
        "progress_path": str(progress_path.resolve()),
        "fetched_at_semantics": "trade_date_1420_reconstructed",
        "note": "3个月级回填：分块会话复用；可重复运行 resume 跳过已完整 symbol",
    }


def update_snapshot(
    context: AppContext,
    symbols: list[str] | None = None,
    limit_pool_date: date | None = None,
    include_limit_pool: bool = True,
) -> dict[str, Any]:
    expected_snapshot_date = limit_pool_date or today()
    if symbols:
        requested_count = len(set(symbols))
        frame, snapshot_coverage = _candidate_snapshot_with_fallback(
            context, symbols, expected_snapshot_date
        )
    else:
        universe = [
            str(row["symbol"])
            for row in context.database.fetch_all(
                "SELECT symbol FROM stock_basic WHERE status='active' "
                "AND security_type='stock' ORDER BY symbol"
            )
        ]
        if not universe:
            raise DataQualityError("股票基础表没有在市股票，不能更新全市场快照")
        requested_count = len(set(universe))
        try:
            frame = context.providers.call(
                "get_market_snapshot",
                universe,
                provider_names=["tencent"],
                max_attempts=1,
                timeout_seconds=float(
                    context.settings.data.get("market_snapshot_timeout_seconds", 120)
                ),
            )
            snapshot_coverage = _require_snapshot_coverage(
                context, frame, requested_count, "tencent", expected_snapshot_date
            )
        except (DataProviderError, DataQualityError) as exc:
            _record_data_quality(
                context,
                provider="tencent",
                severity="WARNING",
                check_name="full_market_snapshot_fallback",
                details={"reason": str(exc), "fallback": "akshare"},
            )
            frame = context.providers.call(
                "get_intraday_snapshot",
                None,
                provider_names=["akshare"],
                max_attempts=1,
                timeout_seconds=float(
                    context.settings.data.get("market_snapshot_timeout_seconds", 120)
                ),
            )
            snapshot_coverage = _require_snapshot_coverage(
                context, frame, requested_count, "akshare", expected_snapshot_date
            )
    frame = _observable_snapshot_frame(frame, expected_snapshot_date, now())
    if frame.empty:
        raise DataQualityError(
            f"{expected_snapshot_date.isoformat()} 没有截止当前时点可观察的快照记录"
        )
    rows = [
        (
            r.symbol,
            r.event_time,
            str(r.trade_date),
            r.name,
            r.price,
            r.prev_close,
            r.open,
            r.high,
            r.low,
            r.volume,
            r.amount,
            r.turnover,
            r.pct_change,
            r.volume_ratio,
            r.limit_up,
            r.limit_down,
            int(r.is_suspended),
            r.data_source,
            r.fetched_at,
        )
        for r in frame.itertuples()
    ]
    context.database.executemany(
        "INSERT OR IGNORE INTO intraday_snapshots(symbol,event_time,trade_date,name,price,prev_close,open,high,low,volume,amount,turnover,pct_change,volume_ratio,limit_up,limit_down,is_suspended,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    pool_rows: list[tuple[Any, ...]] = []
    if include_limit_pool:
        pool_date = limit_pool_date or today()
        pool = context.providers.call(
            "get_limit_up_pool",
            pool_date,
            allow_empty=bool(context.settings.data["allow_empty_limit_up_pool"]),
        )
        if not pool.empty:
            pool_dates = pd.to_datetime(pool["trade_date"], errors="coerce").dt.date
            pool = pool.loc[pool_dates.eq(pool_date)].copy()
            if pool.empty:
                raise DataQualityError(f"涨停池返回日期与请求日期 {pool_date.isoformat()} 不一致")
        pool_rows = [
            (
                r.symbol,
                str(r.trade_date),
                r.name,
                r.latest_price,
                r.pct_change,
                r.amount,
                r.turnover,
                r.seal_amount,
                str(r.first_seal_time or ""),
                str(r.last_seal_time or ""),
                r.break_count,
                str(r.limit_stats or ""),
                r.consecutive_count,
                str(r.industry or ""),
                r.data_source,
                r.fetched_at,
            )
            for r in pool.itertuples()
        ]
    if pool_rows:
        context.database.executemany(
            "INSERT INTO limit_up_records(symbol,trade_date,name,latest_price,pct_change,amount,turnover,seal_amount,first_seal_time,last_seal_time,break_count,limit_stats,consecutive_count,industry,data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,trade_date) DO UPDATE SET latest_price=excluded.latest_price,pct_change=excluded.pct_change,amount=excluded.amount,turnover=excluded.turnover,break_count=excluded.break_count,consecutive_count=excluded.consecutive_count,fetched_at=excluded.fetched_at",
            pool_rows,
        )
    return {
        "snapshots": len(rows),
        "snapshot_source": str(frame["data_source"].iloc[0]),
        "snapshot_coverage": round(snapshot_coverage, 6),
        "limit_up": len(pool_rows),
        "event_time": frame["event_time"].iloc[0] if len(frame) else None,
    }


def _candidate_snapshot_with_fallback(
    context: AppContext,
    symbols: list[str],
    expected_date: date,
) -> tuple[pd.DataFrame, float]:
    failures: list[str] = []
    provider_order = [
        str(item)
        for item in context.settings.data.get(
            "candidate_snapshot_provider_order", ["tencent", "akshare"]
        )
    ]
    for provider in provider_order:
        try:
            frame = context.providers.call(
                "get_intraday_snapshot",
                symbols,
                provider_names=[provider],
                max_attempts=1,
            )
            coverage = _require_snapshot_coverage(
                context, frame, len(set(symbols)), provider, expected_date
            )
            return frame, coverage
        except (DataProviderError, DataQualityError) as exc:
            failures.append(f"{provider}: {exc}")
            _record_data_quality(
                context,
                provider=provider,
                severity="WARNING",
                check_name="candidate_snapshot_fallback",
                details={"reason": str(exc), "expected_date": expected_date.isoformat()},
            )
    raise DataProviderError("候选快照全部数据源失败: " + "; ".join(failures))


def _require_snapshot_coverage(
    context: AppContext,
    frame: pd.DataFrame,
    requested_count: int,
    provider: str,
    expected_date: date,
) -> float:
    required = {"symbol", "trade_date", "price", "event_time", "fetched_at"}
    missing = required.difference(frame.columns)
    if missing:
        raise DataQualityError(f"{provider} 快照缺少字段: {sorted(missing)}")
    observable = _observable_snapshot_frame(frame, expected_date, now())
    prices = pd.to_numeric(observable["price"], errors="coerce")
    usable = observable.loc[prices.gt(0), "symbol"]
    coverage = usable.astype(str).nunique() / requested_count if requested_count else 0.0
    minimum = float(context.settings.market.minimum_stock_coverage)
    if coverage < minimum:
        raise DataQualityError(
            f"{provider} {expected_date.isoformat()} 快照覆盖率 "
            f"{coverage:.2%} 低于阈值 {minimum:.2%}"
        )
    return coverage


def _observable_snapshot_frame(
    frame: pd.DataFrame,
    expected_date: date,
    as_of_time: datetime,
) -> pd.DataFrame:
    """Return only timestamp-valid snapshot rows observable by ``as_of_time``."""

    required = {"trade_date", "event_time", "fetched_at"}
    missing = required.difference(frame.columns)
    if missing:
        raise DataQualityError(f"快照缺少时点字段: {sorted(missing)}")
    trade_dates = pd.to_datetime(frame["trade_date"], errors="coerce").dt.date
    events = pd.to_datetime(frame["event_time"], errors="coerce", utc=True)
    fetched = pd.to_datetime(frame["fetched_at"], errors="coerce", utc=True)
    cutoff = pd.Timestamp(as_of_time).tz_convert("UTC")
    mask = trade_dates.eq(expected_date) & events.notna() & fetched.notna()
    mask &= events.le(cutoff) & fetched.le(cutoff)
    return frame.loc[mask].copy()


def _completed_daily_cutoff(
    context: AppContext,
    quote_date: date,
    signal_time: datetime,
) -> date:
    if signal_time.date() == quote_date and signal_time.time() >= time(15, 0):
        return quote_date
    row = context.database.fetch_one(
        "SELECT MAX(trade_date) AS trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<?",
        (quote_date.isoformat(),),
    )
    if not row or not row.get("trade_date"):
        raise DataQualityError(f"{quote_date.isoformat()} 之前没有已完成交易日")
    return date.fromisoformat(str(row["trade_date"]))


def _latest_features(
    context: AppContext,
    symbols: list[str],
    *,
    completed_through: date,
    as_of_time: datetime,
    enforce_fetch_cutoff: bool,
) -> pd.DataFrame:
    if not symbols:
        return pd.DataFrame(columns=["symbol"])
    placeholders = ",".join("?" for _ in symbols)
    sql = (
        f"SELECT * FROM daily_bars WHERE symbol IN ({placeholders}) "
        "AND adjustment='raw' AND trade_date<=?"
    )
    parameters: list[Any] = [*symbols, completed_through.isoformat()]
    if enforce_fetch_cutoff:
        sql += " AND julianday(fetched_at)<=julianday(?)"
        parameters.append(as_of_time.isoformat())
    sql += " ORDER BY symbol,trade_date"
    bars = pd.DataFrame(context.database.fetch_all(sql, tuple(parameters)))
    if bars.empty:
        return pd.DataFrame(columns=["symbol"])
    basic_sql = f"SELECT symbol,name,list_date,status,is_st FROM stock_basic WHERE symbol IN ({placeholders})"
    basic_parameters: list[Any] = [*symbols]
    if enforce_fetch_cutoff:
        basic_sql += " AND julianday(fetched_at)<=julianday(?)"
        basic_parameters.append(as_of_time.isoformat())
    basic = pd.DataFrame(context.database.fetch_all(basic_sql, tuple(basic_parameters)))
    if not basic.empty:
        bars = bars.merge(basic, on="symbol", how="left")
    calendar_dates = pd.to_datetime(
        [
            row["trade_date"]
            for row in context.database.fetch_all(
                "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<=? "
                "ORDER BY trade_date",
                (completed_through.isoformat(),),
            )
        ],
        errors="coerce",
    ).values.astype("datetime64[D]")
    if len(calendar_dates) and "list_date" in bars:
        trade_values = pd.to_datetime(bars["trade_date"], errors="coerce").values.astype(
            "datetime64[D]"
        )
        parsed_list_dates = pd.to_datetime(bars["list_date"], errors="coerce")
        list_values = parsed_list_dates.values.astype("datetime64[D]")
        valid = ~pd.isna(parsed_list_dates)
        ages = pd.Series(pd.NA, index=bars.index, dtype="Int64")
        ages.loc[valid] = calendar_dates.searchsorted(
            trade_values[valid], side="right"
        ) - calendar_dates.searchsorted(list_values[valid], side="left")
        bars["listing_trading_days"] = ages
    settings = getattr(context, "settings", None)
    trading_rules = getattr(settings, "trading_rules", None)
    features = compute_features(bars, trading_rules)
    latest = features.sort_values("trade_date").groupby("symbol", as_index=False).tail(1)
    sector = pd.DataFrame(
        context.database.fetch_all(
            "WITH latest_map AS ("
            "SELECT symbol,MAX(effective_date) AS effective_date "
            "FROM stock_sector_mapping WHERE effective_date<=? GROUP BY symbol) "
            f"SELECT m.symbol,AVG(s.change_pct) AS sector_change_pct "
            "FROM stock_sector_mapping m JOIN latest_map l ON l.symbol=m.symbol "
            "AND l.effective_date=m.effective_date "
            "JOIN sectors s ON s.sector_code=m.sector_code "
            f"WHERE m.symbol IN ({placeholders}) AND s.change_pct IS NOT NULL "
            "AND julianday(m.fetched_at)<=julianday(?) "
            "AND julianday(s.fetched_at)<=julianday(?) "
            "GROUP BY m.symbol",
            (
                completed_through.isoformat(),
                *symbols,
                as_of_time.isoformat(),
                as_of_time.isoformat(),
            ),
        )
    )
    if not sector.empty:
        latest = latest.merge(sector, on="symbol", how="left")
    for row in latest.to_dict(orient="records"):
        serializable = {
            key: (None if pd.isna(value) else value)
            for key, value in row.items()
            if key not in {"data_source", "fetched_at"}
        }
        context.database.execute(
            "INSERT OR REPLACE INTO features(symbol,as_of_time,trade_date,feature_json,data_source,created_at) VALUES(?,?,?,?,?,?)",
            (
                row["symbol"],
                as_of_time.isoformat(),
                str(row["trade_date"]),
                json.dumps(serializable, ensure_ascii=False, default=str),
                str(row.get("data_source", "database")),
                iso_now(),
            ),
        )
    return latest


def _index_trend_ratio(
    context: AppContext, completed_through: date, as_of_time: datetime
) -> float | None:
    expected = [str(item) for item in context.settings.data.get("index_symbols", [])]
    if not expected:
        return None
    placeholders = ",".join("?" for _ in expected)
    frame = pd.DataFrame(
        context.database.fetch_all(
            f"SELECT symbol,trade_date,close FROM index_bars WHERE symbol IN ({placeholders}) "
            "AND trade_date<=? AND julianday(fetched_at)<=julianday(?) "
            "ORDER BY symbol,trade_date",
            (*expected, completed_through.isoformat(), as_of_time.isoformat()),
        )
    )
    if frame.empty:
        return None
    values: list[bool] = []
    for _, group in frame.groupby("symbol"):
        closes = pd.to_numeric(group["close"], errors="coerce").dropna()
        if len(closes) < 20:
            continue
        values.append(float(closes.iloc[-1]) > float(closes.iloc[-20:].mean()))
    return float(sum(values) / len(values)) if len(values) == len(expected) else None


def _account_risk_metrics(
    context: AppContext,
    as_of_time: datetime,
    *,
    as_of_date: date | None = None,
) -> tuple[int, float]:
    # Use signal/quote day so historical_replay does not read through wall-clock today.
    cutoff = (as_of_date or as_of_time.date()).isoformat()
    completed_days = context.database.fetch_all(
        "SELECT pnl FROM strategy_daily_report WHERE trade_date<? ORDER BY trade_date DESC",
        (cutoff,),
    )
    consecutive_losses = 0
    for row in completed_days:
        if float(row.get("pnl") or 0.0) >= 0:
            break
        consecutive_losses += 1
    latest = context.database.fetch_one(
        "SELECT drawdown FROM account_snapshots WHERE julianday(event_time)<=julianday(?) "
        "ORDER BY event_time DESC,id DESC LIMIT 1",
        (as_of_time.isoformat(),),
    )
    latest_drawdown = float(latest.get("drawdown") or 0.0) if latest else 0.0
    return consecutive_losses, max(0.0, latest_drawdown)


def _loss_pause_active(
    context: AppContext,
    consecutive_losses: int,
    *,
    as_of_date: date | None = None,
    persist: bool = True,
) -> bool:
    """Return whether new entries should pause after consecutive losses.

    When ``persist`` is False (historical_replay / smoke), compute pause state without
    writing ``loss_pause_until`` into the shared live paper settings table.
    """

    pause_days = int(context.settings.risk.get("loss_pause_days", 0))
    if pause_days <= 0:
        return False
    as_of = as_of_date or today()
    setting = context.database.fetch_one(
        "SELECT value FROM system_settings WHERE key='loss_pause_until'"
    )
    pause_until = date.fromisoformat(str(setting["value"])) if setting else None
    threshold = int(context.settings.risk["consecutive_loss_days"])
    if consecutive_losses >= threshold and (pause_until is None or pause_until < as_of):
        rows = context.database.fetch_all(
            "SELECT trade_date FROM trade_calendar WHERE trade_date>=? AND is_open=1 "
            "ORDER BY trade_date LIMIT ?",
            (as_of.isoformat(), pause_days),
        )
        pause_until = (
            date.fromisoformat(str(rows[-1]["trade_date"]))
            if rows
            else as_of + timedelta(days=pause_days - 1)
        )
        if persist:
            context.database.execute(
                "INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                ("loss_pause_until", pause_until.isoformat(), iso_now()),
            )
    return pause_until is not None and as_of <= pause_until


def _effective_max_holdings(
    context: AppContext,
    *,
    as_of_date: date | None = None,
) -> tuple[int, float | None, int]:
    configured = int(context.settings.strategy["position"]["max_holdings"])
    lookback = int(context.settings.risk.get("win_rate_lookback_days", 20))
    cutoff = (as_of_date or today()).isoformat()
    rows = context.database.fetch_all(
        "SELECT pnl FROM strategy_daily_report WHERE trades_count>0 AND trade_date<? "
        "ORDER BY trade_date DESC LIMIT ?",
        (cutoff, lookback),
    )
    sample_size = len(rows)
    minimum = int(context.settings.risk.get("win_rate_min_days", 10))
    if sample_size < minimum:
        return configured, None, sample_size
    win_rate = sum(float(row.get("pnl") or 0.0) > 0 for row in rows) / sample_size
    if win_rate < float(context.settings.risk["low_win_rate"]):
        configured = min(
            configured,
            int(context.settings.risk.get("low_win_rate_max_holdings", 1)),
        )
    return configured, win_rate, sample_size


def _snapshots_as_of(
    context: AppContext,
    quote_date: date,
    as_of_time: datetime,
    *,
    enforce_fetch_cutoff: bool,
) -> pd.DataFrame:
    inner = (
        "SELECT s.*,ROW_NUMBER() OVER(PARTITION BY symbol "
        "ORDER BY event_time DESC,id DESC) AS latest_rank FROM intraday_snapshots s "
        "WHERE trade_date=? AND julianday(event_time)<=julianday(?)"
    )
    parameters: list[Any] = [quote_date.isoformat(), as_of_time.isoformat()]
    if enforce_fetch_cutoff:
        inner += " AND julianday(fetched_at)<=julianday(?)"
        parameters.append(as_of_time.isoformat())
    sql = f"SELECT * FROM ({inner}) WHERE latest_rank=1"
    return pd.DataFrame(context.database.fetch_all(sql, tuple(parameters)))


def generate_signals(
    context: AppContext,
    force_neutral: bool = False,
    pool_trade_date: date | None = None,
    snapshot_trade_date: date | None = None,
    candidate_symbols: list[str] | None = None,
    as_of_time: datetime | None = None,
    historical_replay: bool = False,
) -> dict[str, Any]:
    context.broker.connect()
    account = context.broker.sync_account()
    signal_time = as_of_time or now()
    quote_date = snapshot_trade_date or signal_time.date()
    consecutive_losses, system_drawdown = _account_risk_metrics(
        context, signal_time, as_of_date=quote_date
    )
    # Historical/smoke must not stamp live loss_pause_until from wall-clock or research runs.
    loss_pause_active = _loss_pause_active(
        context,
        consecutive_losses,
        as_of_date=quote_date,
        persist=not historical_replay,
    )
    if quote_date != signal_time.date() and not historical_replay:
        raise DataQualityError("实时信号的快照交易日必须与 as_of_time 同日")
    snapshots = _snapshots_as_of(
        context,
        quote_date,
        signal_time,
        enforce_fetch_cutoff=not historical_replay,
    )
    if snapshots.empty:
        raise RuntimeError("当日快照为空，请先运行 update-snapshot")
    pool_date = pool_trade_date or (quote_date if historical_replay else today())
    pool_symbols = [
        row["symbol"]
        for row in context.database.fetch_all(
            "SELECT symbol FROM limit_up_records WHERE trade_date=?", (pool_date.isoformat(),)
        )
    ]
    if candidate_symbols:
        requested = set(str(symbol) for symbol in candidate_symbols)
        symbols = [symbol for symbol in pool_symbols if symbol in requested] or list(requested)
    else:
        symbols = (
            pool_symbols
            or snapshots.sort_values("pct_change", ascending=False)["symbol"].head(100).tolist()
        )
    symbols = list(dict.fromkeys(str(symbol) for symbol in symbols))
    from quant_system.data.universe_pit import filter_symbols_for_tail_limit

    universe_filter = filter_symbols_for_tail_limit(
        context.database,
        symbols,
        trade_date=quote_date,
        as_of=signal_time,
    )
    universe_pit_rejections: list[dict[str, Any]] = []
    # Live path: empty universe_daily is fail-closed — auto-write observed day once.
    if not universe_filter.gate_active and not historical_replay:
        try:
            update_universe_pit(context, trade_date=quote_date)
        except Exception as exc:  # noqa: BLE001
            raise DataQualityError(
                "UNIVERSE_DAY_EMPTY:当日 universe_daily 缺失且自动写入失败；"
                f"{type(exc).__name__}:{exc}"
            ) from exc
        universe_filter = filter_symbols_for_tail_limit(
            context.database,
            symbols,
            trade_date=quote_date,
            as_of=signal_time,
        )
    if universe_filter.gate_active or historical_replay:
        if universe_filter.day_row_count <= 0:
            raise DataQualityError(
                "UNIVERSE_DAY_EMPTY:需要 universe_daily；"
                "请先 update-universe-pit 或 backfill-universe-pit"
            )
        if universe_filter.gate_active:
            universe_pit_rejections = [dict(item) for item in universe_filter.rejections]
            symbols = list(universe_filter.allowed_symbols)
            if not symbols:
                # Still run regime path with empty candidates rather than invent pool.
                symbols = []
    completed_through = _completed_daily_cutoff(context, quote_date, signal_time)
    latest = (
        _latest_features(
            context,
            symbols,
            completed_through=completed_through,
            as_of_time=signal_time,
            enforce_fetch_cutoff=not historical_replay,
        )
        if symbols
        else pd.DataFrame(columns=["symbol"])
    )
    selected_snapshots = (
        snapshots[snapshots["symbol"].isin(symbols)].copy()
        if symbols
        else snapshots.iloc[0:0].copy()
    )
    if symbols:
        basic_count = context.database.fetch_one(
            f"SELECT COUNT(*) AS n FROM stock_basic WHERE symbol IN ({','.join('?' for _ in symbols)})",
            tuple(symbols),
        )
        sector_cutoff = (
            signal_time
            - timedelta(
                seconds=int(context.settings.data.get("sector_strength_max_age_seconds", 900))
            )
        ).isoformat(timespec="seconds")
        sector_quality = context.database.fetch_one(
            "WITH latest_map AS ("
            "SELECT symbol,MAX(effective_date) AS effective_date "
            "FROM stock_sector_mapping WHERE effective_date<=? "
            "AND julianday(fetched_at)<=julianday(?) GROUP BY symbol) "
            "SELECT COUNT(DISTINCT m.symbol) AS mapped_n,"
            "COUNT(DISTINCT CASE WHEN s.change_pct IS NOT NULL AND s.fetched_at>=? "
            "AND julianday(s.fetched_at)<=julianday(?) "
            "THEN m.symbol END) AS strength_n "
            "FROM stock_sector_mapping m JOIN latest_map l ON l.symbol=m.symbol "
            "AND l.effective_date=m.effective_date "
            "LEFT JOIN sectors s ON s.sector_code=m.sector_code "
            f"WHERE m.symbol IN ({','.join('?' for _ in symbols)})",
            (
                completed_through.isoformat(),
                signal_time.isoformat(),
                sector_cutoff,
                signal_time.isoformat(),
                *symbols,
            ),
        )
    else:
        basic_count = {"n": 0}
        sector_quality = {"mapped_n": 0, "strength_n": 0}
    index_ratio = _index_trend_ratio(context, completed_through, signal_time)
    reference_issues: list[str] = []
    if symbols and (not basic_count or int(basic_count["n"]) < len(symbols)):
        reference_issues.append("股票基础信息不完整")
    mapped_count = int(sector_quality["mapped_n"]) if sector_quality else 0
    strength_count = int(sector_quality["strength_n"]) if sector_quality else 0
    if symbols and mapped_count < len(symbols):
        reference_issues.append(f"候选股票板块映射不完整({mapped_count}/{len(symbols)})")
    if symbols and strength_count < len(symbols):
        reference_issues.append(f"候选股票行业强度缺失或过期({strength_count}/{len(symbols)})")
    if index_ratio is None:
        reference_issues.append("主要指数 MA20 数据不完整")
    if reference_issues:
        context.database.execute(
            "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,check_name,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (
                iso_now(),
                quote_date.isoformat(),
                "database",
                "ERROR",
                "reference_data_gate",
                json.dumps(reference_issues, ensure_ascii=False),
                iso_now(),
            ),
        )
    up_ratio = float((pd.to_numeric(snapshots["pct_change"], errors="coerce") > 0).mean())
    metrics = {
        "index_above_ma20_ratio": index_ratio or 0.0,
        "market_up_ratio": up_ratio,
        "limit_down_count": int(
            (pd.to_numeric(snapshots["pct_change"], errors="coerce") <= -9.5).sum()
        ),
        "market_volatility": float(
            pd.to_numeric(snapshots["pct_change"], errors="coerce").std() / 100
        ),
        "consecutive_loss_days": consecutive_losses,
        "system_drawdown": system_drawdown,
        "loss_pause_active": loss_pause_active,
        "kill_switch": read_kill_switches(
            context.settings.resolve(context.settings.app.paths.runtime)
        ).blocks_new_entries,
        "all_data_sources_down": bool(reference_issues),
    }
    max_drawdown_halt = float(context.settings.risk["max_drawdown_halt"])
    consecutive_loss_limit = int(context.settings.risk["consecutive_loss_days"])
    regime_result = classify_regime(
        metrics,
        max_drawdown_halt=max_drawdown_halt,
        consecutive_loss_limit=consecutive_loss_limit,
    )
    if force_neutral and regime_result.regime in {MarketRegime.RISK_OFF, MarketRegime.HALT}:
        # Smoke/historical path only: keep selection path testable without claiming live regime.
        regime_result = classify_regime(
            {
                **metrics,
                "market_up_ratio": 0.5,
                "limit_down_count": 0,
                "market_volatility": 0.01,
                "all_data_sources_down": False,
                "kill_switch": False,
                "loss_pause_active": False,
                "system_drawdown": 0.0,
            },
            max_drawdown_halt=max_drawdown_halt,
            consecutive_loss_limit=consecutive_loss_limit,
        )
    record_date = quote_date if historical_replay else today()
    effective_max_holdings, win_rate, win_rate_sample = _effective_max_holdings(
        context, as_of_date=quote_date
    )
    context.database.execute(
        "INSERT INTO market_regimes(trade_date,as_of_time,regime,score,reasons_json,created_at) VALUES(?,?,?,?,?,?)",
        (
            record_date.isoformat(),
            signal_time.isoformat(),
            regime_result.regime.value,
            regime_result.score,
            json.dumps(regime_result.reasons, ensure_ascii=False),
            iso_now(),
        ),
    )
    position_count = len(context.broker.get_positions())
    available_slots = max(0, effective_max_holdings - position_count)
    strategy_config = {
        **context.settings.strategy,
        "max_candidates": min(int(context.settings.strategy["max_candidates"]), available_slots),
        "trading_rules": context.settings.trading_rules,
    }
    candidates = TailLimitStrategy(strategy_config).select(
        selected_snapshots,
        latest,
        regime_result.regime,
        as_of_date=quote_date,
    )
    positions = context.broker.get_positions()
    daily_buys = context.database.fetch_one(
        "SELECT COALESCE(SUM(quantity*price),0) AS value FROM trades "
        "WHERE trade_date=? AND side='BUY' AND julianday(event_time)<=julianday(?)",
        (record_date.isoformat(), signal_time.isoformat()),
    )
    position_settings = context.settings.strategy["position"]
    allocation_results = PositionAllocator.allocate(
        [
            AllocationCandidate(candidate.symbol, candidate.total_score, candidate.current_price)
            for candidate in candidates
            if candidate.auto_order_allowed
        ],
        AllocationAccount(
            equity=float(account["equity"]),
            cash=float(account["cash"]),
            market_value=float(account.get("market_value", 0.0)),
            position_count=len(positions),
            daily_new_exposure_value=float(daily_buys["value"] if daily_buys else 0.0),
            symbol_market_values={
                str(position["symbol"]): float(position.get("market_value", 0.0))
                for position in positions
            },
        ),
        AllocationLimits(
            max_holdings=effective_max_holdings,
            per_symbol_target=float(position_settings["per_symbol_target"]),
            per_symbol_absolute_max=float(position_settings["per_symbol_absolute_max"]),
            max_total_exposure=float(position_settings["max_total_exposure"]),
            min_cash_ratio=float(position_settings["min_cash_ratio"]),
            max_new_exposure_ratio=float(context.settings.risk["max_new_exposure_ratio"]),
            neutral_multiplier=float(position_settings["neutral_multiplier"]),
            risk_off_multiplier=float(position_settings["risk_off_multiplier"]),
            minimum_order_value=float(context.settings.risk["minimum_order_value"]),
        ),
        regime_result.regime,
        mode=AllocationMode(str(position_settings["allocation_mode"])),
        block_new_entries=read_kill_switches(
            context.settings.resolve(context.settings.app.paths.runtime)
        ).blocks_new_entries,
    )
    allocations = {item.symbol: item for item in allocation_results}
    signal_count = 0
    created_signal_count = 0
    signal_ids: list[str] = []
    for candidate in candidates:
        context.database.execute(
            "INSERT INTO candidates(trade_date,as_of_time,symbol,name,total_score,score_json,reasons_json,warnings_json,theoretical_limit,current_price,recommended_position,auto_order_allowed,data_source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(trade_date,symbol,as_of_time) DO UPDATE SET name=excluded.name,total_score=excluded.total_score,score_json=excluded.score_json,reasons_json=excluded.reasons_json,warnings_json=excluded.warnings_json,theoretical_limit=excluded.theoretical_limit,current_price=excluded.current_price,recommended_position=excluded.recommended_position,auto_order_allowed=excluded.auto_order_allowed,data_source=excluded.data_source,created_at=excluded.created_at",
            (
                record_date.isoformat(),
                candidate.data_time,
                candidate.symbol,
                candidate.name,
                candidate.total_score,
                json.dumps(candidate.scores, ensure_ascii=False),
                json.dumps(candidate.reasons, ensure_ascii=False),
                json.dumps(candidate.warnings, ensure_ascii=False),
                candidate.theoretical_limit,
                candidate.current_price,
                candidate.recommended_position,
                int(candidate.auto_order_allowed),
                candidate.data_source,
                iso_now(),
            ),
        )
        if not candidate.auto_order_allowed:
            continue
        allocation = allocations.get(candidate.symbol)
        quantity = allocation.rounded_quantity if allocation else 0
        if quantity <= 0:
            continue
        version = "v1"
        signal_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{record_date}:{context.settings.app.strategy_id}:{candidate.symbol}:BUY:{version}",
        ).hex
        expires = signal_time.replace(hour=14, minute=45, second=0, microsecond=0).isoformat()
        limit_price = min(candidate.current_price * 1.001, candidate.theoretical_limit - 0.01)
        inserted = context.database.execute(
            "INSERT OR IGNORE INTO signals(signal_id,trade_date,strategy_id,symbol,side,score,quantity,limit_price,status,signal_version,expires_at,payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                signal_id,
                record_date.isoformat(),
                context.settings.app.strategy_id,
                candidate.symbol,
                Side.BUY.value,
                candidate.total_score,
                quantity,
                round(limit_price, 2),
                "CREATED",
                version,
                expires,
                json.dumps(
                    {
                        **candidate.to_dict(),
                        "allocation": allocation.to_dict() if allocation else None,
                    },
                    ensure_ascii=False,
                ),
                iso_now(),
                iso_now(),
            ),
        )
        signal_ids.append(signal_id)
        signal_count += 1
        created_signal_count += max(inserted, 0)
    context.notifier.notify(
        "signals_generated",
        f"生成 {signal_count} 条信号",
        candidates=len(candidates),
        regime=regime_result.regime.value,
    )
    return {
        "regime": regime_result.regime.value,
        "candidates": len(candidates),
        "signals": signal_count,
        "created_signals": created_signal_count,
        "signal_ids": signal_ids,
        "allocations": [item.to_dict() for item in allocation_results],
        "effective_max_holdings": effective_max_holdings,
        "recent_win_rate": win_rate,
        "win_rate_sample_days": win_rate_sample,
        "universe_pit_gate_active": bool(universe_filter.gate_active),
        "universe_pit_day_rows": int(universe_filter.day_row_count),
        "universe_pit_rejections": universe_pit_rejections[:50],
        "universe_pit_rejection_count": len(universe_pit_rejections),
    }


def execute_buy(
    context: AppContext,
    ignore_expiry: bool = False,
    simulation_as_of: bool = False,
    signal_ids: list[str] | None = None,
    snapshot_trade_date: date | None = None,
) -> dict[str, Any]:
    context.broker.connect()
    account = context.broker.sync_account()
    evaluation_time = now()
    # Historical/smoke path: align ledger day with snapshot/signal day (not wall-clock today).
    trade_day = snapshot_trade_date or today()
    stale_positions: list[dict[str, str]] = []
    maximum_age = int(context.settings.risk["data_max_age_seconds"])
    for position in context.broker.get_positions():
        if int(position.get("quantity") or 0) <= 0:
            continue
        symbol = str(position["symbol"])
        held_quote = context.database.fetch_one(
            "SELECT event_time,fetched_at FROM intraday_snapshots WHERE symbol=? "
            "AND trade_date=? AND julianday(event_time)<=julianday(?) "
            "AND julianday(fetched_at)<=julianday(?) "
            "ORDER BY event_time DESC,id DESC LIMIT 1",
            (
                symbol,
                trade_day.isoformat(),
                evaluation_time.isoformat(),
                evaluation_time.isoformat(),
            ),
        )
        if not held_quote:
            stale_positions.append({"symbol": symbol, "reason": "缺少当日持仓行情"})
            continue
        event_age = (
            evaluation_time - parse_datetime(str(held_quote["event_time"]))
        ).total_seconds()
        fetch_age = (
            evaluation_time - parse_datetime(str(held_quote["fetched_at"]))
        ).total_seconds()
        # simulation_as_of relaxes freshness window but still requires a quote row.
        if not simulation_as_of and (
            min(event_age, fetch_age) < 0 or max(event_age, fetch_age) > maximum_age
        ):
            stale_positions.append(
                {
                    "symbol": symbol,
                    "reason": f"持仓行情过期 event={event_age:.0f}s fetched={fetch_age:.0f}s",
                }
            )
    if stale_positions:
        context.database.execute(
            "INSERT INTO risk_events(event_time,trade_date,severity,rule_name,symbol,"
            "order_id,allowed,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                iso_now(),
                trade_day.isoformat(),
                "ERROR",
                "stale_position_quotes",
                None,
                None,
                0,
                json.dumps(stale_positions, ensure_ascii=False),
                iso_now(),
            ),
        )
        context.notifier.notify(
            "risk_rejected",
            "持仓行情缺失或过期，禁止新增仓位",
            positions=stale_positions,
        )
        return {"orders": 0, "details": [], "blocked_positions": stale_positions}
    regime_row = context.database.fetch_one(
        "SELECT regime FROM market_regimes WHERE trade_date=? "
        "AND julianday(as_of_time)<=julianday(?) "
        "ORDER BY as_of_time DESC,id DESC LIMIT 1",
        (trade_day.isoformat(), evaluation_time.isoformat()),
    )
    regime = MarketRegime(regime_row["regime"]) if regime_row else MarketRegime.HALT
    signal_sql = (
        "SELECT * FROM signals WHERE trade_date=? AND side='BUY' AND status='CREATED' "
        "AND julianday(created_at)<=julianday(?)"
    )
    signal_parameters: list[Any] = [trade_day.isoformat(), evaluation_time.isoformat()]
    if signal_ids is not None:
        if not signal_ids:
            context.broker.sync_account()
            return {"orders": 0, "details": [], "selected_signal_ids": []}
        signal_sql += f" AND signal_id IN ({','.join('?' for _ in signal_ids)})"
        signal_parameters.extend(signal_ids)
    signal_sql += " ORDER BY score DESC"
    signals = context.database.fetch_all(signal_sql, tuple(signal_parameters))
    risk = RiskEngine(
        context.database,
        {
            **context.settings.risk,
            "position": {
                **context.settings.strategy["position"],
                "max_holdings": _effective_max_holdings(context, as_of_date=trade_day)[0],
            },
        },
        context.settings.resolve(context.settings.app.paths.runtime),
    )
    orders: list[dict[str, Any]] = []
    for signal in signals:
        if not ignore_expiry and evaluation_time > parse_datetime(signal["expires_at"]):
            context.database.execute(
                "UPDATE signals SET status='EXPIRED',updated_at=? WHERE signal_id=?",
                (iso_now(), signal["signal_id"]),
            )
            continue
        client_id = f"{signal['trade_date']}:{signal['strategy_id']}:{signal['symbol']}:BUY:{signal['signal_version']}"
        quote_date = snapshot_trade_date or trade_day
        snapshot = context.database.fetch_one(
            "SELECT * FROM intraday_snapshots WHERE symbol=? AND trade_date=? "
            "AND julianday(event_time)<=julianday(?) "
            "AND julianday(fetched_at)<=julianday(?) "
            "ORDER BY event_time DESC,id DESC LIMIT 1",
            (
                signal["symbol"],
                quote_date.isoformat(),
                evaluation_time.isoformat(),
                evaluation_time.isoformat(),
            ),
        )
        if snapshot is None:
            context.database.execute(
                "UPDATE signals SET status='RISK_REJECTED',updated_at=? WHERE signal_id=?",
                (iso_now(), signal["signal_id"]),
            )
            context.database.execute(
                "INSERT INTO risk_events(event_time,trade_date,severity,rule_name,symbol,"
                "order_id,allowed,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    iso_now(),
                    trade_day.isoformat(),
                    "ERROR",
                    "missing_buy_snapshot",
                    signal["symbol"],
                    None,
                    0,
                    json.dumps(
                        {"snapshot_trade_date": quote_date.isoformat()},
                        ensure_ascii=False,
                    ),
                    iso_now(),
                ),
            )
            continue
        execution_block: str | None = None
        if bool(snapshot.get("is_suspended")):
            execution_block = "股票停牌，禁止买入"
        elif (
            snapshot.get("limit_up") is not None
            and float(snapshot.get("price") or 0) >= float(snapshot["limit_up"]) - 0.001
        ):
            execution_block = "当前已处于涨停价，禁止模拟买入成交"
        if execution_block:
            context.database.execute(
                "UPDATE signals SET status='RISK_REJECTED',updated_at=? WHERE signal_id=?",
                (iso_now(), signal["signal_id"]),
            )
            context.database.execute(
                "INSERT INTO risk_events(event_time,trade_date,severity,rule_name,symbol,"
                "order_id,allowed,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    iso_now(),
                    trade_day.isoformat(),
                    "ERROR",
                    "buy_execution_gate",
                    signal["symbol"],
                    None,
                    0,
                    json.dumps({"reason": execution_block}, ensure_ascii=False),
                    iso_now(),
                ),
            )
            continue
        quote_time = evaluation_time if simulation_as_of else parse_datetime(snapshot["event_time"])
        decision = risk.evaluate_order(
            signal["symbol"],
            Side.BUY,
            int(signal["quantity"]),
            float(signal["limit_price"]),
            account,
            regime,
            quote_time,
            client_id,
            trade_date=trade_day,
            evaluation_time=evaluation_time,
            quote_price=float(snapshot["price"]) if snapshot.get("price") else None,
        )
        if not decision.allowed:
            context.database.execute(
                "UPDATE signals SET status='RISK_REJECTED',updated_at=? WHERE signal_id=?",
                (iso_now(), signal["signal_id"]),
            )
            continue
        request = OrderRequest(
            client_id,
            signal["signal_id"],
            signal["symbol"],
            Side.BUY,
            int(signal["quantity"]),
            float(signal["limit_price"]),
            market_price=float(snapshot["price"]),
            suspended=bool(snapshot.get("is_suspended")),
            limit_up=(
                float(snapshot["limit_up"]) if snapshot.get("limit_up") is not None else None
            ),
        )
        order = context.broker.place_order(request)
        context.database.execute(
            "UPDATE signals SET status=?,updated_at=? WHERE signal_id=?",
            (order.get("status", "SUBMITTED"), iso_now(), signal["signal_id"]),
        )
        orders.append(order)
        account = context.broker.get_account()
    context.broker.sync_account()
    return {
        "orders": len(orders),
        "details": orders,
        "selected_signal_ids": [str(signal["signal_id"]) for signal in signals],
    }


def _refresh_exit_quotes(context: AppContext) -> dict[str, Any]:
    context.broker.connect()
    context.broker.sync_account()
    symbols = {
        str(position["symbol"])
        for position in context.broker.get_positions()
        if int(position.get("sellable_quantity") or 0) > 0
    }
    symbols.update(
        str(row["symbol"])
        for row in context.database.fetch_all(
            "SELECT symbol FROM exit_plans WHERE trade_date=? AND status IN "
            "('PLANNED','SUBMITTED','UNFILLED','PARTIALLY_FILLED','DATA_ERROR')",
            (today().isoformat(),),
        )
    )
    if not symbols:
        return {"symbols": 0, "status": "NO_POSITIONS"}
    try:
        result = update_snapshot(context, sorted(symbols), include_limit_pool=False)
        return {"symbols": len(symbols), "status": "UPDATED", "result": result}
    except (DataProviderError, DataQualityError, RuntimeError) as exc:
        context.notifier.notify(
            "sell_quote_refresh_failed",
            f"卖出行情更新失败，将由退出状态机记录并重试: {exc}",
            level="ERROR",
        )
        return {"symbols": len(symbols), "status": "FAILED", "error": str(exc)}


def plan_exits(context: AppContext) -> dict[str, Any]:
    refresh = _refresh_exit_quotes(context)
    return {**MorningExitWorkflow(context).plan(), "quote_refresh": refresh}


def submit_exit_auction(context: AppContext) -> dict[str, Any]:
    refresh = _refresh_exit_quotes(context)
    return {**MorningExitWorkflow(context).submit(), "quote_refresh": refresh}


def check_exit_auction(context: AppContext) -> dict[str, Any]:
    refresh = _refresh_exit_quotes(context)
    return {**MorningExitWorkflow(context).check(), "quote_refresh": refresh}


def fallback_exit(context: AppContext) -> dict[str, Any]:
    refresh = _refresh_exit_quotes(context)
    return {**MorningExitWorkflow(context).fallback(), "quote_refresh": refresh}


def execute_sell(context: AppContext) -> dict[str, Any]:
    """Compatibility dispatcher; never submits an auction order after its window."""

    current = now().time().replace(tzinfo=None)
    plan_time = time.fromisoformat(context.settings.exit.auction_plan_time)
    submit_time = time.fromisoformat(context.settings.exit.auction_submit_time)
    result_time = time.fromisoformat(context.settings.exit.auction_result_time)
    fallback_time = time.fromisoformat(context.settings.exit.continuous_fallback_time)
    if current < plan_time:
        return {"status": "SKIPPED", "reason": "尚未到退出计划时间"}
    if current < submit_time:
        planned = plan_exits(context)
        return {**planned, "orders": 0, "blocked": []}
    if current < result_time:
        planned = plan_exits(context)
        submitted = submit_exit_auction(context)
        return {
            "phase": "PLAN_AND_SUBMIT",
            "orders": int(submitted.get("orders", 0)),
            "details": submitted.get("details", []),
            "blocked": ([submitted["blocked"]] if submitted.get("blocked") else []),
            "planned": planned,
            "submitted": submitted,
        }
    if current < fallback_time:
        checked = check_exit_auction(context)
        return {**checked, "orders": 0, "blocked": []}
    checked = check_exit_auction(context)
    fallback = fallback_exit(context)
    return {
        "phase": "CHECK_AND_FALLBACK",
        "orders": int(fallback.get("orders", 0)),
        "details": fallback.get("details", []),
        "blocked": ([fallback["blocked"]] if fallback.get("blocked") else []),
        "checked": checked,
        "fallback": fallback,
    }


def reconcile(context: AppContext) -> dict[str, Any]:
    context.broker.connect()
    account = context.broker.sync_account()
    positions = context.broker.get_positions()
    orders = context.broker.get_orders()
    trades = context.broker.get_trades()
    issues: list[str] = []
    position_market_value = sum(float(row.get("market_value") or 0.0) for row in positions)
    if abs(position_market_value - float(account.get("market_value") or 0.0)) > 0.01:
        issues.append("账户持仓市值与持仓明细不一致")
    if (
        abs(
            float(account.get("cash") or 0.0)
            + float(account.get("market_value") or 0.0)
            - float(account.get("equity") or 0.0)
        )
        > 0.01
    ):
        issues.append("账户权益不等于现金与持仓市值之和")
    if any(
        int(row.get("quantity") or 0) <= 0
        or int(row.get("sellable_quantity") or 0) < 0
        or int(row.get("sellable_quantity") or 0) > int(row.get("quantity") or 0)
        for row in positions
    ):
        issues.append("持仓数量或 T+1 可卖数量异常")
    trade_quantity_by_order: dict[str, int] = {}
    for trade in trades:
        order_id = str(trade.get("order_id") or "")
        trade_quantity_by_order[order_id] = trade_quantity_by_order.get(order_id, 0) + int(
            trade.get("quantity") or 0
        )
    if any(
        int(order.get("filled_quantity") or 0)
        != trade_quantity_by_order.get(str(order.get("order_id") or ""), 0)
        for order in orders
    ):
        issues.append("委托累计成交数量与成交明细不一致")
    if issues:
        context.database.execute(
            "INSERT INTO risk_events(event_time,trade_date,severity,rule_name,symbol,order_id,"
            "allowed,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                iso_now(),
                today().isoformat(),
                "ERROR",
                "account_reconciliation",
                None,
                None,
                0,
                json.dumps(issues, ensure_ascii=False),
                iso_now(),
            ),
        )
        if bool(context.settings.risk.get("reconcile_mismatch_halt", True)):
            kill_switch = (
                context.settings.resolve(context.settings.app.paths.runtime) / "KILL_SWITCH"
            )
            kill_switch.parent.mkdir(parents=True, exist_ok=True)
            kill_switch.touch(exist_ok=True)
        context.notifier.notify(
            "reconcile_mismatch",
            "账户对账不一致，已禁止后续新增仓位",
            level="ERROR",
            issues=issues,
        )
    return {
        "account": account,
        "positions": len(positions),
        "orders": len(orders),
        "trades": len(trades),
        "status": "MISMATCH" if issues else "MATCHED",
        "issues": issues,
    }


def ensure_market_eod(context: AppContext, target: date) -> dict[str, Any]:
    """Return a complete EOD result, reusing only a previously completed summary."""

    existing = context.database.fetch_one(
        "SELECT * FROM market_daily_summaries WHERE trade_date=?",
        (target.isoformat(),),
    )
    if not existing or not bool(existing.get("is_complete")):
        return run_market_eod(context, target)

    report_value = existing.get("report_path")
    if not report_value or not Path(str(report_value)).exists():
        report_path = generate_market_review(
            context.database,
            context.settings.resolve(context.settings.app.paths.reports),
            target,
        )
        existing["report_path"] = str(report_path)

    quality_raw = existing.get("quality_json") or "{}"
    source_status_raw = existing.get("source_status_json") or "[]"
    quality = json.loads(str(quality_raw))
    source_status = json.loads(str(source_status_raw))
    if not isinstance(quality, dict) or not isinstance(source_status, list):
        raise DataQualityError(f"{target.isoformat()} 盘后摘要质量字段格式无效")
    core_count = int(quality.get("core_index_count") or 0)
    expected_count = int(quality.get("expected_core_index_count") or 0)
    sector_count = context.database.fetch_one(
        "SELECT COUNT(*) AS count FROM sector_rotation_snapshots "
        "WHERE trade_date=? AND analysis_type='EOD'",
        (target.isoformat(),),
    ) or {"count": 0}
    return {
        "trade_date": target.isoformat(),
        "as_of": existing.get("as_of_time"),
        "regime": existing.get("market_regime"),
        "score": existing.get("score"),
        "confidence": existing.get("confidence"),
        "quality": quality.get("status", "UNKNOWN"),
        "coverage": quality.get("stock_coverage_ratio"),
        "core_indices": f"{core_count}/{expected_count}",
        "sector_rows": int(sector_count.get("count") or 0),
        "report": existing.get("report_path"),
        "source_status": source_status,
        "reused": True,
    }


def eod(context: AppContext) -> dict[str, Any]:
    reconcile_result = reconcile(context)
    target = today()
    market_result = ensure_market_eod(context, target)
    copilot_result = run_copilot(context, target)
    copilot_feedback = review_pending_copilot(context.database, target)
    path = generate_daily_report(
        context.database,
        context.settings.resolve(context.settings.app.paths.reports),
        target,
        context.settings.app.strategy_id,
    )
    context.notifier.notify("eod_completed", "每日复盘完成", report=str(path))
    return {
        **reconcile_result,
        "report": str(path),
        "market_analysis": market_result,
        "copilot": copilot_result,
        "copilot_feedback": copilot_feedback,
    }


def backup(context: AppContext) -> dict[str, Any]:
    destination = (
        context.settings.resolve(context.settings.app.paths.backups)
        / f"quant_system_{today().isoformat()}_{now():%H%M%S}.db"
    )
    return {"backup": str(context.database.backup(destination))}


def backtest(
    context: AppContext,
    start: date | None = None,
    end: date | None = None,
    mode: BacktestMode | None = None,
) -> dict[str, Any]:
    effective_mode = mode or BacktestMode(context.settings.backtest.mode)
    if effective_mode == BacktestMode.INTRADAY_REALISTIC:
        from quant_system.backtest.replay_manifest import FrozenProviderGuard, build_replay_manifest

        if start is None or end is None:
            raise BacktestCapabilityError(
                "INTRADAY_REALISTIC 必须显式提供 --start 与 --end 以冻结 ReplayManifest"
            )
        canonical = context.database.fetch_one(
            "SELECT COUNT(*) AS n FROM minute_bars WHERE validation_status='VALID' "
            "AND trade_date>=? AND trade_date<=?",
            (start.isoformat(), end.isoformat()),
        )
        staging = context.database.fetch_one("SELECT COUNT(*) AS n FROM minute_bar_staging")
        schema = context.database.fetch_one("SELECT MAX(version) AS v FROM schema_migrations")
        universe_count = context.database.fetch_one(
            "SELECT COUNT(DISTINCT trade_date) AS n FROM universe_daily"
        )
        action_count = context.database.fetch_one(
            "SELECT COUNT(*) AS n FROM corporate_action_bases"
        )
        canonical_rows = int(canonical["n"] if canonical else 0)
        staging_rows = int(staging["n"] if staging else 0)
        schema_version = int(schema["v"] if schema and schema["v"] is not None else 0)
        universe_version = f"universe_days={int(universe_count['n'] if universe_count else 0)}"
        corporate_action_version = f"actions={int(action_count['n'] if action_count else 0)}"
        if canonical_rows <= 0:
            manifest = build_replay_manifest(
                mode=BacktestMode.INTRADAY_REALISTIC.value,
                start=start,
                end=end,
                universe_version=universe_version,
                minute_data_hashes=[],
                corporate_action_version=corporate_action_version,
                config_hash=context.settings.config_hash,
                schema_version=schema_version,
                allow_network_providers=False,
                extra={
                    "validated_minute_rows": canonical_rows,
                    "staging_rows": staging_rows,
                },
            )
            FrozenProviderGuard(manifest).close_network()
            raise BacktestCapabilityError(
                "INTRADAY_CANONICAL_DATA_UNAVAILABLE:"
                f"replay_manifest_hash={manifest.replay_manifest_hash};"
                f"validated_rows={canonical_rows};staging_rows={staging_rows};"
                f"universe_version={universe_version};"
                f"corporate_action_version={corporate_action_version};"
                "网络 Provider 已禁用；暂存分钟栏不可晋级；未执行 DAILY_PROXY 降级。"
            )
        from quant_system.backtest.intraday_replay import run_frozen_intraday_replay

        backtest_id = uuid.uuid4().hex
        started_at = iso_now()
        output = (
            context.settings.resolve(context.settings.app.paths.reports)
            / "backtest"
            / "INTRADAY_REALISTIC"
            / f"{start.isoformat()}_{end.isoformat()}_{now():%Y%m%d_%H%M%S}"
        )
        context.database.execute(
            "INSERT INTO backtest_runs(backtest_id,requested_start,requested_end,status,initial_cash,"
            "output_dir,started_at,timezone) VALUES(?,?,?,?,?,?,?,?)",
            (
                backtest_id,
                start.isoformat(),
                end.isoformat(),
                "RUNNING",
                context.settings.app.initial_cash,
                str(output),
                started_at,
                "Asia/Shanghai",
            ),
        )
        # Align allocator floors with live risk.yaml (not weaker entry_decision defaults).
        strategy_position = {
            **dict(context.settings.strategy.get("position") or {}),
            "max_new_exposure_ratio": float(context.settings.risk["max_new_exposure_ratio"]),
            "minimum_order_value": float(context.settings.risk["minimum_order_value"]),
        }
        strategy_config = {
            **context.settings.strategy,
            "position": strategy_position,
            "trading_rules": context.settings.trading_rules,
        }
        try:
            result = run_frozen_intraday_replay(
                context.database,
                start=start,
                end=end,
                initial_cash=float(context.settings.app.initial_cash),
                paper_config=dict(context.settings.broker["paper"]),
                config_hash=context.settings.config_hash,
                schema_version=schema_version,
                output_dir=output,
                universe_version=universe_version,
                corporate_action_version=corporate_action_version,
                participation_rate=float(context.settings.backtest.participation_rate),
                entry_strategy="tail_limit",
                strategy_config=strategy_config,
                strategy_id=str(context.settings.app.strategy_id),
            )
            metrics = {
                key: result.get(key)
                for key in (
                    "total_return",
                    "trade_count",
                    "fills",
                    "bars_processed",
                    "daily_proxy",
                    "intraday_realistic",
                    "capital_consistent_multi_day",
                    "replay_manifest_hash",
                    "event_stream_hash",
                    "entry_strategy",
                    "status",
                )
                if key in result
            }
            unique_symbols = context.database.fetch_one(
                "SELECT COUNT(DISTINCT symbol) AS n FROM minute_bars "
                "WHERE validation_status='VALID' AND trade_date>=? AND trade_date<=?",
                (start.isoformat(), end.isoformat()),
            )
            context.database.execute(
                "UPDATE backtest_runs SET status='SUCCESS',metrics_json=?,input_start=?,input_end=?,"
                "input_rows=?,input_symbols=?,ended_at=? WHERE backtest_id=?",
                (
                    json.dumps(metrics, ensure_ascii=False),
                    start.isoformat(),
                    end.isoformat(),
                    int(result.get("bars_processed") or 0),
                    int(unique_symbols["n"] if unique_symbols else 0),
                    iso_now(),
                    backtest_id,
                ),
            )
            return {**result, "backtest_id": backtest_id, "output_dir": str(output)}
        except Exception as exc:
            context.database.execute(
                "UPDATE backtest_runs SET status='FAILED',error=?,ended_at=? WHERE backtest_id=?",
                (str(exc), iso_now(), backtest_id),
            )
            raise
    if start and end and start > end:
        raise ValueError("回测起始日期不得晚于结束日期")
    warmup_start = start
    if start:
        warmup_days = int(context.settings.strategy["backtest_warmup_trading_days"])
        rows = context.database.fetch_all(
            "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<? "
            "ORDER BY trade_date DESC LIMIT ?",
            (start.isoformat(), warmup_days),
        )
        if rows:
            warmup_start = date.fromisoformat(str(rows[-1]["trade_date"]))
    where = ["adjustment='raw'"]
    parameters: list[Any] = []
    if warmup_start:
        where.append("trade_date>=?")
        parameters.append(warmup_start.isoformat())
    if end:
        where.append("trade_date<=?")
        parameters.append(end.isoformat())
    bars = pd.DataFrame(
        context.database.fetch_all(
            f"SELECT * FROM daily_bars WHERE {' AND '.join(where)} ORDER BY symbol,trade_date",
            tuple(parameters),
        )
    )
    if bars.empty:
        raise RuntimeError("无日线数据，请先运行 update-history")
    basic = pd.DataFrame(
        context.database.fetch_all("SELECT symbol,name,list_date FROM stock_basic")
    )
    if not basic.empty:
        basic["symbol"] = basic["symbol"].astype(str)
        bars["symbol"] = bars["symbol"].astype(str)
        bars = bars.merge(basic, on="symbol", how="left", suffixes=("", "_basic"))
        if "name_basic" in bars:
            bars["name"] = (
                bars["name"].fillna(bars["name_basic"]) if "name" in bars else bars["name_basic"]
            )
            bars = bars.drop(columns=["name_basic"])
    open_dates = pd.to_datetime(
        [
            row["trade_date"]
            for row in context.database.fetch_all(
                "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date<=? "
                "ORDER BY trade_date",
                ((end or today()).isoformat(),),
            )
        ],
        errors="coerce",
    ).values.astype("datetime64[D]")
    if len(open_dates) and "list_date" in bars:
        trade_values = pd.to_datetime(bars["trade_date"], errors="coerce").values.astype(
            "datetime64[D]"
        )
        list_values = pd.to_datetime(bars["list_date"], errors="coerce").values.astype(
            "datetime64[D]"
        )
        valid = ~pd.isna(pd.to_datetime(bars["list_date"], errors="coerce"))
        ages = pd.Series(pd.NA, index=bars.index, dtype="Int64")
        ages.loc[valid] = open_dates.searchsorted(
            trade_values[valid], side="right"
        ) - open_dates.searchsorted(list_values[valid], side="left")
        bars["listing_trading_days"] = ages
    backtest_id = uuid.uuid4().hex
    started_at = iso_now()
    folder = (
        context.settings.resolve(context.settings.app.paths.reports)
        / "backtest"
        / effective_mode.value.lower()
        / (
            now().strftime("%Y%m%d_%H%M%S")
            + f"_{start.isoformat() if start else 'all'}_{end.isoformat() if end else 'all'}"
        )
    )
    context.database.execute(
        "INSERT INTO backtest_runs(backtest_id,requested_start,requested_end,status,initial_cash,"
        "output_dir,started_at,timezone) VALUES(?,?,?,?,?,?,?,?)",
        (
            backtest_id,
            str(start) if start else None,
            str(end) if end else None,
            "RUNNING",
            context.settings.app.initial_cash,
            str(folder),
            started_at,
            "Asia/Shanghai",
        ),
    )
    pit_kwargs: dict[str, Any] = {}
    if effective_mode == BacktestMode.DAILY_PROXY:
        # 时点股票池：按当日 universe_daily 选股（含退市股），状态未知排除并计数
        universe_where = ["1=1"]
        universe_params: list[Any] = []
        if warmup_start:
            universe_where.append("trade_date>=?")
            universe_params.append(warmup_start.isoformat())
        if end:
            universe_where.append("trade_date<=?")
            universe_params.append(end.isoformat())
        universe_frame = pd.DataFrame(
            context.database.fetch_all(
                "SELECT id,trade_date,symbol,is_listed,is_st,is_suspended,st_known,halt_known,"
                f"delist_date,fetched_at FROM universe_daily WHERE {' AND '.join(universe_where)}",
                tuple(universe_params),
            )
        )
        if not universe_frame.empty:
            pit_kwargs["universe"] = universe_frame
        # 除权除息：只有表存在时接入；两源确认才调整，未确认只告警
        if context.database.fetch_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='corporate_action_events'"
        ):
            pit_kwargs["corporate_actions"] = load_actions(
                context.database.fetch_all,
                (warmup_start or date(1990, 1, 1)).isoformat(),
                (end or date(2100, 1, 1)).isoformat(),
            )
    try:
        metrics = run_backtest_mode(
            effective_mode,
            bars,
            folder,
            context.settings.app.initial_cash,
            strategy_config={
                **context.settings.strategy,
                "trading_rules": context.settings.trading_rules,
            },
            risk_config=context.settings.risk,
            broker_config=context.settings.broker["paper"],
            analysis_start=start,
            **pit_kwargs,
        )
        observed_dates = pd.to_datetime(bars["trade_date"], errors="coerce").dt.date
        result = {
            **metrics,
            "backtest_id": backtest_id,
            "output_dir": str(folder),
            "input_start": min(observed_dates).isoformat(),
            "input_end": max(observed_dates).isoformat(),
            "input_rows": len(bars),
            "input_symbols": int(bars["symbol"].astype(str).nunique()),
        }
        context.database.execute(
            "UPDATE backtest_runs SET status='SUCCESS',metrics_json=?,input_start=?,input_end=?,"
            "input_rows=?,input_symbols=?,ended_at=? WHERE backtest_id=?",
            (
                json.dumps(metrics, ensure_ascii=False),
                result["input_start"],
                result["input_end"],
                result["input_rows"],
                result["input_symbols"],
                iso_now(),
                backtest_id,
            ),
        )
        return result
    except Exception as exc:
        context.database.execute(
            "UPDATE backtest_runs SET status='FAILED',error=?,ended_at=? WHERE backtest_id=?",
            (str(exc), iso_now(), backtest_id),
        )
        raise


def smoke_test(context: AppContext, requested_date: str = "latest") -> dict[str, Any]:
    if str(context.settings.broker.get("mode")) != "paper":
        raise ConfigurationError("smoke-test 仅允许 Paper 模式")
    init_db(context)
    update_calendar(context)
    if requested_date == "latest":
        comparison = "<=" if (now().hour, now().minute) >= (9, 25) else "<"
        latest_row = context.database.fetch_one(
            "SELECT MAX(trade_date) AS trade_date FROM trade_calendar "
            f"WHERE trade_date{comparison}? AND is_open=1",
            (today().isoformat(),),
        )
        if not latest_row or not latest_row["trade_date"]:
            raise RuntimeError("交易日历中找不到最近交易日")
        market_date = date.fromisoformat(str(latest_row["trade_date"]))
    else:
        market_date = date.fromisoformat(requested_date)
    pool = context.providers.call("get_limit_up_pool", market_date, allow_empty=False)
    symbols = pool["symbol"].astype(str).head(3).tolist()
    if not symbols:
        symbols = list(context.settings.data["smoke_symbols"])
    update_history(context, symbols, days=120)
    update_snapshot(context, symbols, limit_pool_date=market_date)
    # Historical smoke needs PIT rows for market_date; write observed snapshot when missing.
    if market_date != today():
        try:
            update_universe_pit(context, trade_date=market_date)
        except Exception as exc:  # noqa: BLE001 — smoke continues with explicit note
            _record_data_quality(
                context,
                provider="smoke_test",
                severity="WARNING",
                check_name="smoke_universe_pit",
                details={"trade_date": market_date.isoformat(), "error": str(exc)},
            )
    generated = generate_signals(
        context,
        force_neutral=True,
        pool_trade_date=market_date,
        snapshot_trade_date=market_date,
        candidate_symbols=symbols,
        historical_replay=market_date != today(),
    )
    executed = execute_buy(
        context,
        ignore_expiry=True,
        simulation_as_of=True,
        signal_ids=[str(item) for item in generated.get("signal_ids", [])],
        snapshot_trade_date=market_date,
    )
    report = generate_daily_report(
        context.database,
        context.settings.resolve(context.settings.app.paths.reports),
        today(),
        context.settings.app.strategy_id,
        {
            "smoke_test": True,
            "market_data_date": market_date.isoformat(),
            "historical_replay": market_date != today(),
            "historical_replay_is_performance_test": False,
        },
    )
    return {
        "symbols": symbols,
        "generated": generated,
        "executed": executed,
        "report": str(report),
        "market_data_date": market_date.isoformat(),
        "live_account_modified": False,
    }


def run_named_job(
    context: AppContext,
    name: str,
    force_window: bool = False,
    report_date: date | None = None,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
    backtest_mode: str | None = None,
    minute_symbols: list[str] | None = None,
    minute_days: int | None = None,
    promote_dry_run: bool = False,
    allow_untrusted_receive: bool = False,
) -> Any:
    canonical_name = canonical_job_name(name)
    mapping = {
        "init_db": (lambda: init_db(context), False),
        "update_calendar": (lambda: update_calendar(context), False),
        "update_history": (lambda: update_history(context), False),
        "update_minute_data": (
            lambda: update_minute_data(context, minute_symbols, minute_days),
            False,
        ),
        "promote_minute_data": (
            lambda: promote_minute_data(
                context,
                symbols=minute_symbols,
                trade_date=report_date,
                dry_run=promote_dry_run,
                allow_untrusted_receive=allow_untrusted_receive,
            ),
            False,
        ),
        "update_snapshot": (lambda: update_snapshot(context), True),
        "close_update": (lambda: update_snapshot(context), True),
        "update_reference_data": (lambda: update_reference_data(context), True),
        "update_universe_pit": (lambda: update_universe_pit(context, report_date), False),
        "backfill_universe_pit": (
            lambda: backfill_universe_pit(
                context,
                backtest_start or (report_date or today()),
                backtest_end or (report_date or today()),
                symbols=minute_symbols,
                dry_run=promote_dry_run,
            ),
            False,
        ),
        "market_realtime": (lambda: run_market_realtime(context), True),
        "market_eod": (lambda: run_market_eod(context, report_date), False),
        "copilot": (
            lambda: run_copilot(context, report_date or latest_closed_trade_date(context)),
            False,
        ),
        "copilot_review": (
            lambda: {
                "through_date": (report_date or latest_closed_trade_date(context)).isoformat(),
                "reviews": review_pending_copilot(
                    context.database, report_date or latest_closed_trade_date(context)
                ),
            },
            False,
        ),
        "generate_signals": (lambda: generate_signals(context), True),
        "execute_buy": (lambda: execute_buy(context), True),
        "execute_sell": (lambda: execute_sell(context), True),
        "plan_exits": (lambda: plan_exits(context), True),
        "submit_exit_auction": (lambda: submit_exit_auction(context), True),
        "check_exit_auction": (lambda: check_exit_auction(context), True),
        "fallback_exit": (lambda: fallback_exit(context), True),
        "reconcile": (lambda: reconcile(context), True),
        "morning_sync": (lambda: reconcile(context), True),
        "morning_reconcile": (lambda: reconcile(context), True),
        "eod": (lambda: eod(context), True),
        "backtest": (
            lambda: backtest(
                context,
                backtest_start,
                backtest_end,
                BacktestMode(backtest_mode) if backtest_mode else None,
            ),
            False,
        ),
        "report": (
            lambda: {
                "report": str(
                    generate_daily_report(
                        context.database,
                        context.settings.resolve(context.settings.app.paths.reports),
                        report_date or today(),
                        context.settings.app.strategy_id,
                    )
                )
            },
            False,
        ),
        "backup": (lambda: backup(context), False),
    }
    if canonical_name not in mapping:
        raise ValueError(f"未知任务: {name}")
    function, require_trade_day = mapping[canonical_name]
    return run_with_audit(
        context,
        canonical_name,
        function,
        require_trade_day=require_trade_day,
        force_window=force_window,
    )
