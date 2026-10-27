from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from quant_system.analysis import (
    MarketAnalysisResult,
    analyze_eod_market,
    analyze_realtime_market,
)
from quant_system.clock import iso_now, now, parse_datetime, today
from quant_system.data.normalize import add_metadata, normalize_volume_to_shares, numeric
from quant_system.data.sector_aggregation import aggregate_sector_strength
from quant_system.exceptions import DataProviderError, DataQualityError
from quant_system.jobs.context import AppContext
from quant_system.reporting import generate_market_review
from quant_system.strategy.trading_rules import limit_prices, price_limit_rule


@dataclass(frozen=True)
class CollectedMarketData:
    """Normalized inputs plus source evidence for one market-analysis run."""

    trade_date: date
    as_of: datetime
    market_session: str
    universe_count: int
    stocks: pd.DataFrame
    indices: pd.DataFrame
    sectors: pd.DataFrame
    history: pd.DataFrame
    source_status: tuple[dict[str, Any], ...]

    @property
    def data_source(self) -> str:
        sources: set[str] = set()
        for frame in (self.stocks, self.indices, self.sectors):
            if "data_source" in frame:
                sources.update(frame["data_source"].dropna().astype(str))
        return "+".join(sorted(sources)) or "unavailable"


def market_session(value: datetime) -> str:
    """Classify an Asia/Shanghai timestamp without treating stale data as live."""

    current = value.time().replace(tzinfo=None)
    if current < time(9, 15):
        return "PRE_OPEN"
    if current < time(9, 30):
        return "AUCTION"
    if current <= time(11, 30):
        return "MORNING"
    if current < time(13, 0):
        return "LUNCH_BREAK"
    if current <= time(15, 0):
        return "AFTERNOON"
    return "CLOSED"


def in_realtime_session(context: AppContext, value: datetime) -> bool:
    current = value.time().replace(tzinfo=None)
    for raw in context.settings.market.realtime_sessions:
        start_text, separator, end_text = raw.partition("-")
        if not separator:
            raise ValueError(f"无效实时分析时段: {raw!r}")
        start, end = time.fromisoformat(start_text), time.fromisoformat(end_text)
        if start <= current <= end:
            return True
    return False


def analysis_bucket(context: AppContext, value: datetime) -> datetime:
    """Map retries to the latest configured collection bucket."""

    interval = int(
        context.settings.schedule.get("jobs", {})
        .get("market_realtime", {})
        .get("interval_minutes", 10)
    )
    if interval <= 0:
        raise ValueError("market_realtime.interval_minutes 必须大于 0")
    candidates: list[datetime] = []
    for raw in context.settings.market.realtime_sessions:
        start_text, separator, end_text = raw.partition("-")
        if not separator:
            raise ValueError(f"无效实时分析时段: {raw!r}")
        cursor = datetime.combine(value.date(), time.fromisoformat(start_text), tzinfo=value.tzinfo)
        end = datetime.combine(value.date(), time.fromisoformat(end_text), tzinfo=value.tzinfo)
        while cursor <= end:
            candidates.append(cursor)
            cursor += timedelta(minutes=interval)
    candidates.extend(
        datetime.combine(value.date(), time.fromisoformat(raw), tzinfo=value.tzinfo)
        for raw in context.settings.market.key_checkpoints
    )
    eligible = [item for item in candidates if item <= value]
    return max(eligible) if eligible else value.replace(second=0, microsecond=0)


def latest_closed_trade_date(context: AppContext, value: datetime | None = None) -> date:
    current = value or now()
    operator = "<=" if current.time().replace(tzinfo=None) >= time(15, 0) else "<"
    row = context.database.fetch_one(
        f"SELECT MAX(trade_date) AS trade_date FROM trade_calendar "
        f"WHERE is_open=1 AND trade_date{operator}?",
        (current.date().isoformat(),),
    )
    if row and row.get("trade_date"):
        return date.fromisoformat(str(row["trade_date"]))
    fallback = context.database.fetch_one(
        f"SELECT MAX(trade_date) AS trade_date FROM intraday_snapshots "
        f"WHERE trade_date{operator}? AND julianday(event_time)<=julianday(?)",
        (current.date().isoformat(), current.isoformat()),
    )
    if fallback and fallback.get("trade_date"):
        return date.fromisoformat(str(fallback["trade_date"]))
    raise DataQualityError("交易日历与本地快照均无法确定最近已收盘交易日")


def _analysis_config(context: AppContext, universe_count: int) -> dict[str, Any]:
    value = context.settings.market.model_dump(mode="json")
    value["quality"] = {
        "expected_stock_count": universe_count,
        "min_stock_coverage": context.settings.market.minimum_stock_coverage,
        "core_index_symbols": [item.symbol for item in context.settings.market.core_indices],
        "max_lag_seconds": context.settings.market.max_quote_lag_seconds,
    }
    value["thresholds"] = {
        "risk_on_score": context.settings.market.risk_on_score,
        "neutral_score": context.settings.market.risk_off_score,
    }
    value["display"] = {"sector_top_count": context.settings.market.sector_top_n}
    return value


def _active_universe(context: AppContext, target: date) -> pd.DataFrame:
    frame = pd.DataFrame(
        context.database.fetch_all(
            "SELECT symbol,name,list_date,is_st,exchange,"
            "CASE WHEN list_date IS NULL THEN NULL ELSE ("
            "SELECT COUNT(*) FROM trade_calendar c WHERE c.is_open=1 "
            "AND c.trade_date>=stock_basic.list_date AND c.trade_date<=?) END "
            "AS listing_trading_days FROM stock_basic "
            "WHERE security_type='stock' "
            "AND (list_date IS NULL OR list_date<=?) "
            "AND (delist_date IS NULL OR delist_date>=?) "
            "AND (status='active' OR delist_date IS NOT NULL) ORDER BY symbol",
            (target.isoformat(), target.isoformat(), target.isoformat()),
        )
    )
    if frame.empty:
        raise DataQualityError("股票基础表没有在市 A 股，请先运行 update-reference-data")
    frame["symbol"] = frame["symbol"].astype(str)
    return frame.drop_duplicates("symbol", keep="last")


def _provider_attempt(
    context: AppContext,
    provider: str,
    symbols: list[str],
) -> pd.DataFrame:
    timeout = float(context.settings.data.get("market_snapshot_timeout_seconds", 120))
    if provider == "tencent":
        return context.providers.call(
            "get_market_snapshot",
            symbols,
            provider_names=[provider],
            max_attempts=1,
            timeout_seconds=timeout,
        )
    if provider == "akshare":
        return context.providers.call(
            "get_intraday_snapshot",
            None,
            provider_names=[provider],
            max_attempts=1,
            timeout_seconds=timeout,
        )
    raise ValueError(f"市场快照不支持数据源 {provider!r}")


def _stock_quotes(
    context: AppContext,
    universe: pd.DataFrame,
    target: date,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    symbols = universe["symbol"].astype(str).tolist()
    attempts: list[dict[str, Any]] = []
    best = pd.DataFrame()
    best_count = 0
    for provider in context.settings.market.market_snapshot_provider_order:
        if provider == "akshare" and target != today():
            attempts.append(
                {
                    "provider": provider,
                    "ok": False,
                    "skipped": True,
                    "reason": "AKShare 全市场快照无源端时间戳，不用于历史收盘日回补",
                }
            )
            continue
        try:
            raw = _provider_attempt(context, provider, symbols)
            if "trade_date" not in raw:
                raise DataQualityError(f"{provider} 市场快照缺少 trade_date")
            dates = pd.to_datetime(raw["trade_date"], errors="coerce").dt.date
            frame = raw.loc[dates == target].copy()
            frame = numeric(frame, ["price", "pct_change", "prev_close"])
            usable = frame["price"].gt(0) & frame["pct_change"].notna()
            usable_count = int(frame.loc[usable, "symbol"].astype(str).nunique())
            coverage = usable_count / len(symbols) if symbols else 0.0
            attempts.append(
                {
                    "provider": provider,
                    "ok": usable_count > 0,
                    "rows": len(raw),
                    "target_rows": len(frame),
                    "usable_symbols": usable_count,
                    "coverage": round(coverage, 6),
                    "trade_dates": sorted({str(item) for item in dates.dropna()}),
                }
            )
            if usable_count > best_count:
                best, best_count = frame, usable_count
            if coverage >= context.settings.market.minimum_stock_coverage:
                break
        except (DataProviderError, DataQualityError, OSError, ValueError, KeyError) as exc:
            attempts.append({"provider": provider, "ok": False, "error": repr(exc)})
    if best.empty:
        return best, attempts
    best["symbol"] = best["symbol"].astype(str)
    best = best[best["symbol"].isin(set(symbols))].drop_duplicates("symbol", keep="last")
    coverage = best_count / len(symbols) if symbols else 0.0
    best["quote_coverage"] = coverage
    return _enrich_price_limits(best, universe, target, context.settings.trading_rules), attempts


def _enrich_price_limits(
    frame: pd.DataFrame,
    universe: pd.DataFrame,
    target: date,
    trading_rules: dict[str, Any] | None = None,
) -> pd.DataFrame:
    basic = universe.set_index("symbol").to_dict(orient="index")
    value = frame.copy()
    for column in ("limit_up", "limit_down"):
        if column not in value:
            value[column] = None
    limit_up: list[float | None] = []
    limit_down: list[float | None] = []
    for row in value.to_dict(orient="records"):
        existing_up = pd.to_numeric(pd.Series([row.get("limit_up")]), errors="coerce").iloc[0]
        existing_down = pd.to_numeric(pd.Series([row.get("limit_down")]), errors="coerce").iloc[0]
        if (
            pd.notna(existing_up)
            and pd.notna(existing_down)
            and float(existing_up) > 0
            and float(existing_down) > 0
        ):
            limit_up.append(float(existing_up))
            limit_down.append(float(existing_down))
            continue
        previous = pd.to_numeric(pd.Series([row.get("prev_close")]), errors="coerce").iloc[0]
        symbol = str(row["symbol"])
        metadata = basic.get(symbol, {})
        list_date_value = metadata.get("list_date")
        parsed_list_date = (
            date.fromisoformat(str(list_date_value)[:10])
            if list_date_value and not pd.isna(list_date_value)
            else None
        )
        if pd.isna(previous) or float(previous) <= 0:
            limit_up.append(None)
            limit_down.append(None)
            continue
        listing_days_value = metadata.get("listing_trading_days")
        listing_days = (
            int(listing_days_value)
            if listing_days_value is not None and not pd.isna(listing_days_value)
            else None
        )
        rule = price_limit_rule(
            symbol,
            str(row.get("name") or metadata.get("name", "")),
            target,
            parsed_list_date,
            listing_days,
            trading_rules,
        )
        up, down = limit_prices(float(previous), rule)
        limit_up.append(up)
        limit_down.append(down)
    value["limit_up"] = limit_up
    value["limit_down"] = limit_down
    prices = pd.to_numeric(value["price"], errors="coerce")
    highs = pd.to_numeric(value.get("high", pd.Series(index=value.index)), errors="coerce")
    upper_limits = pd.to_numeric(pd.Series(limit_up, index=value.index), errors="coerce")
    lower_limits = pd.to_numeric(pd.Series(limit_down, index=value.index), errors="coerce")
    value["is_limit_up"] = upper_limits.notna() & prices.ge(upper_limits - 0.001)
    value["is_limit_down"] = lower_limits.notna() & prices.le(lower_limits + 0.001)
    value["is_broken_limit"] = (
        upper_limits.notna() & highs.ge(upper_limits - 0.001) & ~value["is_limit_up"]
    )
    return value


def _index_quotes(context: AppContext, target: date) -> tuple[pd.DataFrame, dict[str, Any]]:
    market_codes = [item.market_code for item in context.settings.market.core_indices]
    try:
        raw = context.providers.call(
            "get_market_index_snapshot",
            market_codes,
            provider_names=["tencent"],
            max_attempts=1,
            timeout_seconds=float(
                context.settings.data.get("market_snapshot_timeout_seconds", 120)
            ),
        )
        dates = pd.to_datetime(raw["trade_date"], errors="coerce").dt.date
        frame = raw.loc[dates == target].copy()
        expected = {item.market_code for item in context.settings.market.core_indices}
        observed = set(frame.get("market_code", pd.Series(dtype="object")).astype(str))
        return frame, {
            "provider": "tencent_indices",
            "ok": bool(expected.intersection(observed)),
            "rows": len(frame),
            "coverage": round(len(expected.intersection(observed)) / len(expected), 6),
            "missing": sorted(expected.difference(observed)),
            "trade_dates": sorted({str(item) for item in dates.dropna()}),
        }
    except (DataProviderError, DataQualityError, OSError, ValueError, KeyError) as exc:
        return pd.DataFrame(), {"provider": "tencent_indices", "ok": False, "error": repr(exc)}


def _sector_mapping(
    context: AppContext,
    target: date,
    as_of: datetime,
    *,
    enforce_fetch_cutoff: bool,
) -> pd.DataFrame:
    latest_sql = (
        "SELECT symbol,MAX(effective_date) AS effective_date "
        "FROM stock_sector_mapping WHERE effective_date<=?"
    )
    parameters: list[Any] = [target.isoformat()]
    if enforce_fetch_cutoff:
        latest_sql += " AND julianday(fetched_at)<=julianday(?)"
        parameters.append(as_of.isoformat())
    latest_sql += " GROUP BY symbol"
    sql = (
        "SELECT m.symbol,m.sector_code,s.sector_name,s.sector_type "
        "FROM stock_sector_mapping m JOIN sectors s ON s.sector_code=m.sector_code "
        f"JOIN ({latest_sql}) latest "
        "ON latest.symbol=m.symbol AND latest.effective_date=m.effective_date"
    )
    if enforce_fetch_cutoff:
        sql += " WHERE julianday(m.fetched_at)<=julianday(?)"
        parameters.append(as_of.isoformat())
    return pd.DataFrame(context.database.fetch_all(sql, tuple(parameters)))


def _sectors(
    context: AppContext,
    stocks: pd.DataFrame,
    target: date,
    as_of: datetime,
    *,
    enforce_fetch_cutoff: bool,
) -> pd.DataFrame:
    mapping = _sector_mapping(
        context,
        target,
        as_of,
        enforce_fetch_cutoff=enforce_fetch_cutoff,
    )
    if mapping.empty or stocks.empty:
        return pd.DataFrame()
    try:
        aggregated = aggregate_sector_strength(
            mapping,
            stocks,
            min_constituents=context.settings.market.sector_min_constituents,
        )
    except DataQualityError:
        return pd.DataFrame()
    quotes = stocks[[column for column in ("symbol", "amount", "pct_change") if column in stocks]]
    joined = mapping.merge(quotes, on="symbol", how="inner")
    if "amount" in joined:
        amounts = pd.to_numeric(joined["amount"], errors="coerce").groupby(joined["sector_code"])
        aggregated["total_amount"] = aggregated["sector_code"].map(amounts.sum())
    aggregated["flat_count"] = (
        aggregated["constituent_count"] - aggregated["up_count"] - aggregated["down_count"]
    ).clip(lower=0)
    denominator = (
        aggregated["up_count"] + aggregated["down_count"] + aggregated["flat_count"]
    ).replace(0, pd.NA)
    aggregated["up_ratio"] = aggregated["up_count"] / denominator
    aggregated["event_time"] = stocks["event_time"].max() if "event_time" in stocks else iso_now()
    aggregated["trade_date"] = stocks["trade_date"].iloc[0]
    return add_metadata(aggregated, "local_market_aggregate")


def _history(context: AppContext, target: date) -> pd.DataFrame:
    cutoff = target.isoformat()
    index_history = pd.DataFrame(
        context.database.fetch_all(
            "SELECT symbol,trade_date,open,high,low,close,volume,NULL AS amount,"
            "'INDEX' AS asset_type,data_source "
            "FROM index_bars WHERE trade_date<? ORDER BY trade_date,symbol",
            (cutoff,),
        )
    )
    market_amounts = pd.DataFrame(
        context.database.fetch_all(
            "SELECT 'MARKET_TOTAL' AS symbol,trade_date,NULL AS open,NULL AS high,NULL AS low,"
            "NULL AS close,NULL AS volume,total_amount AS amount,'STOCK' AS asset_type,data_source "
            "FROM market_daily_summaries WHERE trade_date<? ORDER BY trade_date",
            (cutoff,),
        )
    )
    if index_history.empty:
        return market_amounts
    if market_amounts.empty:
        return index_history
    return pd.concat([index_history, market_amounts], ignore_index=True)


def collect_market_data(
    context: AppContext,
    target: date,
    *,
    analysis_type: str,
    requested_as_of: datetime | None = None,
) -> CollectedMarketData:
    collection_as_of = requested_as_of or now()
    universe = _active_universe(context, target)
    stocks, stock_status = _stock_quotes(context, universe, target)
    indices, index_status = _index_quotes(context, target)
    sectors = _sectors(
        context,
        stocks,
        target,
        collection_as_of,
        enforce_fetch_cutoff=analysis_type != "EOD",
    )
    if analysis_type == "EOD":
        event_times: list[datetime] = []
        for frame in (stocks, indices):
            if "event_time" in frame:
                event_times.extend(
                    parse_datetime(str(value)) for value in frame["event_time"].dropna().astype(str)
                )
        effective_as_of = max(event_times) if event_times else requested_as_of or now()
    elif requested_as_of is None:
        # A live collection can take tens of seconds.  The decision timestamp is
        # the completion time, otherwise valid quotes observed during the request
        # are incorrectly classified as future rows.
        effective_as_of = now()
    else:
        # Explicit cutoffs are used by deterministic point-in-time tests/replays
        # and must never be advanced to the wall clock.
        effective_as_of = requested_as_of
    status = [*stock_status, index_status]
    if target != today():
        status.append(
            {
                "provider": "local_stock_basic",
                "ok": False,
                "limitation": (
                    "仅按 list_date/delist_date 近似历史股票池；ST 状态与名称不是完整时点历史"
                ),
            }
        )
    status.append(
        {
            "provider": "local_sector_aggregate",
            "ok": not sectors.empty,
            "rows": len(sectors),
        }
    )
    return CollectedMarketData(
        trade_date=target,
        as_of=effective_as_of,
        market_session=market_session(effective_as_of),
        universe_count=len(universe),
        stocks=stocks,
        indices=indices,
        sectors=sectors,
        history=_history(context, target),
        source_status=tuple(status),
    )


def _without_intraday_times(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.drop(
        columns=[
            column
            for column in (
                "event_time",
                "source_time",
                "source_timestamp",
                "quote_time",
                "fetched_at",
            )
            if column in frame
        ]
    )


def _metric(result: MarketAnalysisResult, name: str, default: Any = 0) -> Any:
    value = result.metrics.get(name, default)
    return default if value is None else value


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _sqlite_value(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    item = getattr(value, "item", None)
    return item() if callable(item) else value


def _persist_eod_daily_bars(context: AppContext, frame: pd.DataFrame) -> tuple[int, int]:
    """Persist validated closing stock snapshots as unadjusted daily bars."""

    if frame.empty:
        return 0, 0
    value = frame.copy()
    close = pd.to_numeric(value.get("price"), errors="coerce")
    open_price = pd.to_numeric(value.get("open"), errors="coerce")
    high = pd.to_numeric(value.get("high"), errors="coerce")
    low = pd.to_numeric(value.get("low"), errors="coerce")
    suspended = pd.to_numeric(
        value.get("is_suspended", pd.Series(0, index=value.index)), errors="coerce"
    ).fillna(0)
    valid = close.gt(0) & open_price.gt(0) & high.gt(0) & low.gt(0) & suspended.eq(0)
    rejected = value.loc[~valid].copy()
    value = value.loc[valid].copy()
    # 入库口径统一为“股”（腾讯/AKShare 主板为手，BaoStock 为股）
    value = normalize_volume_to_shares(value, price_column="price")
    if not rejected.empty:
        event_time = iso_now()
        rejected_symbols = rejected.get("symbol", pd.Series(dtype="object")).astype(str).tolist()
        trade_date = str(rejected.iloc[0].get("trade_date") or "")
        sources = sorted(
            rejected.get("data_source", pd.Series(dtype="object")).dropna().astype(str).unique()
        )
        context.database.execute(
            "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,"
            "check_name,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (
                event_time,
                trade_date,
                "+".join(sources) or "eod_snapshot",
                "WARNING",
                "eod_daily_bar_rejected",
                _json(
                    {
                        "count": len(rejected),
                        "symbols": rejected_symbols,
                        "reason": "OHLC 非正数或停牌，未写入收盘日线",
                    }
                ),
                event_time,
            ),
        )
    if value.empty:
        return 0, len(rejected)
    rows = [
        (
            str(row.symbol),
            str(row.trade_date),
            _sqlite_value(row.open),
            _sqlite_value(row.high),
            _sqlite_value(row.low),
            _sqlite_value(row.price),
            _sqlite_value(getattr(row, "volume", None)),
            _sqlite_value(getattr(row, "amount", None)),
            _sqlite_value(getattr(row, "turnover", None)),
            _sqlite_value(getattr(row, "pct_change", None)),
            1,
            "raw",
            str(row.data_source),
            str(row.fetched_at),
        )
        for row in value.itertuples()
    ]
    context.database.executemany(
        "INSERT INTO daily_bars(symbol,trade_date,open,high,low,close,volume,amount,"
        "turnover,pct_change,raw_price,adjustment,data_source,fetched_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,trade_date,adjustment) DO UPDATE SET "
        "open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,"
        "volume=excluded.volume,amount=excluded.amount,turnover=excluded.turnover,"
        "pct_change=excluded.pct_change,raw_price=excluded.raw_price,"
        "data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        rows,
    )
    return len(rows), len(rejected)


def _persist_eod_index_bars(context: AppContext, frame: pd.DataFrame) -> int:
    """Persist validated closing index snapshots as daily index bars."""

    if frame.empty:
        return 0
    value = frame.copy()
    close = pd.to_numeric(value.get("price"), errors="coerce")
    open_price = pd.to_numeric(value.get("open"), errors="coerce")
    high = pd.to_numeric(value.get("high"), errors="coerce")
    low = pd.to_numeric(value.get("low"), errors="coerce")
    value = value.loc[close.gt(0) & open_price.gt(0) & high.gt(0) & low.gt(0)].copy()
    if value.empty:
        return 0
    rows = [
        (
            str(row.symbol),
            str(row.trade_date),
            _sqlite_value(row.open),
            _sqlite_value(row.high),
            _sqlite_value(row.low),
            _sqlite_value(row.price),
            _sqlite_value(getattr(row, "volume", None)),
            _sqlite_value(getattr(row, "amount", None)),
            str(row.data_source),
            str(row.fetched_at),
        )
        for row in value.itertuples()
    ]
    context.database.executemany(
        "INSERT INTO index_bars(symbol,trade_date,open,high,low,close,volume,amount,"
        "data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(symbol,trade_date) DO UPDATE SET open=excluded.open,"
        "high=excluded.high,low=excluded.low,close=excluded.close,"
        "volume=excluded.volume,amount=excluded.amount,"
        "data_source=excluded.data_source,fetched_at=excluded.fetched_at",
        rows,
    )
    return len(rows)


def _persist_stock_snapshots(context: AppContext, frame: pd.DataFrame) -> int:
    if frame.empty:
        return 0
    columns = (
        "symbol",
        "event_time",
        "trade_date",
        "name",
        "price",
        "prev_close",
        "open",
        "high",
        "low",
        "volume",
        "amount",
        "turnover",
        "pct_change",
        "volume_ratio",
        "limit_up",
        "limit_down",
        "is_suspended",
        "data_source",
        "fetched_at",
    )
    rows = [
        tuple(_sqlite_value(row.get(column)) for column in columns)
        for row in frame.to_dict(orient="records")
    ]
    return context.database.executemany(
        "INSERT OR IGNORE INTO intraday_snapshots("
        + ",".join(columns)
        + ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )


def _persist_snapshot(
    context: AppContext,
    data: CollectedMarketData,
    result: MarketAnalysisResult,
) -> int:
    fetched_at = iso_now()
    indices = data.indices.to_dict(orient="records") if not data.indices.empty else []
    amount = float(_metric(result, "market_amount", 0.0))
    projected_ratio = result.metrics.get("projected_amount_to_5d_ratio")
    amount_change = (float(projected_ratio) - 1.0) * 100.0 if projected_ratio is not None else None
    source_status = [dict(item) for item in data.source_status]
    persisted_as_of = analysis_bucket(context, result.as_of)
    parameters = (
        data.trade_date.isoformat(),
        persisted_as_of.isoformat(timespec="seconds"),
        data.market_session,
        _json(indices),
        data.universe_count,
        result.data_quality.usable_stock_count,
        int(_metric(result, "up_count")),
        int(_metric(result, "down_count")),
        int(_metric(result, "flat_count")),
        int(_metric(result, "limit_up_count")),
        int(_metric(result, "limit_down_count")),
        float(_metric(result, "market_up_ratio")),
        float(_metric(result, "market_median_change_pct")),
        amount,
        amount_change,
        result.data_quality.stock_coverage_ratio,
        result.data_quality.max_lag_seconds,
        result.data_quality.status.value,
        _json(source_status),
        data.data_source,
        fetched_at,
        fetched_at,
        fetched_at,
        context.settings.app.timezone,
    )
    context.database.execute(
        "INSERT INTO market_intraday_snapshots("
        "trade_date,as_of_time,market_session,indices_json,universe_count,quoted_count,"
        "up_count,down_count,flat_count,limit_up_count,limit_down_count,advancing_ratio,"
        "median_change_pct,total_amount,amount_change_pct,quote_coverage,source_lag_seconds,"
        "quality_status,source_status_json,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trade_date,as_of_time,data_source) DO UPDATE SET "
        "indices_json=excluded.indices_json,universe_count=excluded.universe_count,"
        "quoted_count=excluded.quoted_count,up_count=excluded.up_count,down_count=excluded.down_count,"
        "flat_count=excluded.flat_count,limit_up_count=excluded.limit_up_count,"
        "limit_down_count=excluded.limit_down_count,advancing_ratio=excluded.advancing_ratio,"
        "median_change_pct=excluded.median_change_pct,total_amount=excluded.total_amount,"
        "amount_change_pct=excluded.amount_change_pct,quote_coverage=excluded.quote_coverage,"
        "source_lag_seconds=excluded.source_lag_seconds,quality_status=excluded.quality_status,"
        "source_status_json=excluded.source_status_json,fetched_at=excluded.fetched_at,"
        "updated_at=excluded.updated_at",
        parameters,
    )
    row = context.database.fetch_one(
        "SELECT id FROM market_intraday_snapshots WHERE trade_date=? AND as_of_time=? "
        "AND data_source=?",
        (
            data.trade_date.isoformat(),
            persisted_as_of.isoformat(timespec="seconds"),
            data.data_source,
        ),
    )
    if not row:
        raise RuntimeError("市场快照保存后无法读取主键")
    return int(row["id"])


def _persist_analysis(
    context: AppContext,
    data: CollectedMarketData,
    result: MarketAnalysisResult,
    snapshot_id: int,
) -> int:
    timestamp = iso_now()
    quality = asdict(result.data_quality)
    quality["status"] = result.data_quality.status.value
    metrics: dict[str, Any] = dict(result.metrics)
    metrics["scores"] = asdict(result.scores)
    metrics["input_cutoff_time"] = result.as_of.isoformat(timespec="seconds")
    persisted_as_of = analysis_bucket(context, result.as_of)
    headline = result.summary.split("。", maxsplit=1)[0].strip() or result.regime.value
    parameters = (
        result.trade_date.isoformat(),
        result.analysis_type.value,
        persisted_as_of.isoformat(timespec="seconds"),
        snapshot_id,
        context.settings.market.analysis_version,
        result.regime.value,
        result.score,
        result.confidence,
        headline,
        result.summary,
        _json(metrics),
        _json(result.reasons),
        _json(result.warnings),
        _json(quality),
        _json(data.source_status),
        int(result.allow_strategy_evaluation),
        data.data_source,
        timestamp,
        timestamp,
        timestamp,
        context.settings.app.timezone,
    )
    context.database.execute(
        "INSERT INTO market_analysis_results("
        "trade_date,analysis_type,as_of_time,market_snapshot_id,analysis_version,regime,"
        "score,confidence,headline,summary,metrics_json,reasons_json,risks_json,quality_json,"
        "source_status_json,is_actionable,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trade_date,analysis_type,as_of_time,analysis_version) DO UPDATE SET "
        "market_snapshot_id=excluded.market_snapshot_id,regime=excluded.regime,score=excluded.score,"
        "confidence=excluded.confidence,headline=excluded.headline,summary=excluded.summary,"
        "metrics_json=excluded.metrics_json,reasons_json=excluded.reasons_json,"
        "risks_json=excluded.risks_json,quality_json=excluded.quality_json,"
        "source_status_json=excluded.source_status_json,is_actionable=excluded.is_actionable,"
        "data_source=excluded.data_source,fetched_at=excluded.fetched_at,updated_at=excluded.updated_at",
        parameters,
    )
    row = context.database.fetch_one(
        "SELECT id FROM market_analysis_results WHERE trade_date=? AND analysis_type=? "
        "AND as_of_time=? AND analysis_version=?",
        (
            result.trade_date.isoformat(),
            result.analysis_type.value,
            persisted_as_of.isoformat(timespec="seconds"),
            context.settings.market.analysis_version,
        ),
    )
    if not row:
        raise RuntimeError("市场分析保存后无法读取主键")
    return int(row["id"])


def _persist_sectors(
    context: AppContext,
    data: CollectedMarketData,
    result: MarketAnalysisResult,
) -> int:
    if data.sectors.empty:
        return 0
    timestamp = iso_now()
    frame = data.sectors.sort_values("change_pct", ascending=False).reset_index(drop=True)
    persisted_as_of = analysis_bucket(context, result.as_of)
    top_n = context.settings.market.sector_top_n
    rows: list[tuple[Any, ...]] = []
    count = len(frame)
    for offset, row in frame.iterrows():
        values = row.to_dict()
        rank = offset + 1
        up_count = int(values.get("up_count") or 0)
        down_count = int(values.get("down_count") or 0)
        flat_count = int(values.get("flat_count") or 0)
        denominator = up_count + down_count + flat_count
        rotation = "LEADING" if rank <= top_n else "LAGGING" if rank > count - top_n else "NEUTRAL"
        change = float(values.get("change_pct") or 0.0)
        momentum = max(0.0, min(100.0, 50.0 + change * 10.0))
        rows.append(
            (
                result.trade_date.isoformat(),
                persisted_as_of.isoformat(timespec="seconds"),
                result.analysis_type.value,
                str(values.get("sector_code")),
                str(values.get("sector_name")),
                str(values.get("sector_type", "industry")),
                rank,
                change,
                up_count / denominator if denominator else None,
                up_count,
                down_count,
                flat_count,
                int(values.get("limit_up_count") or 0),
                int(values.get("constituent_count") or denominator),
                values.get("quote_coverage"),
                values.get("total_amount"),
                None,
                momentum,
                rotation,
                _json({"aggregation_method": values.get("aggregation_method")}),
                _json({"analysis_quality": result.data_quality.status.value}),
                str(values.get("data_source", data.data_source)),
                str(values.get("fetched_at", timestamp)),
                timestamp,
                timestamp,
                context.settings.app.timezone,
            )
        )
    return context.database.executemany(
        "INSERT INTO sector_rotation_snapshots("
        "trade_date,as_of_time,analysis_type,sector_code,sector_name,sector_type,rank_no,"
        "change_pct,advancing_ratio,up_count,down_count,flat_count,limit_up_count,"
        "constituent_count,quote_coverage,total_amount,amount_change_pct,momentum_score,"
        "rotation_signal,metrics_json,quality_json,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trade_date,as_of_time,analysis_type,sector_type,sector_code) DO UPDATE SET "
        "rank_no=excluded.rank_no,change_pct=excluded.change_pct,advancing_ratio=excluded.advancing_ratio,"
        "up_count=excluded.up_count,down_count=excluded.down_count,flat_count=excluded.flat_count,"
        "limit_up_count=excluded.limit_up_count,constituent_count=excluded.constituent_count,"
        "quote_coverage=excluded.quote_coverage,total_amount=excluded.total_amount,"
        "momentum_score=excluded.momentum_score,rotation_signal=excluded.rotation_signal,"
        "metrics_json=excluded.metrics_json,quality_json=excluded.quality_json,"
        "data_source=excluded.data_source,fetched_at=excluded.fetched_at,updated_at=excluded.updated_at",
        rows,
    )


def _persist_daily_summary(
    context: AppContext,
    data: CollectedMarketData,
    result: MarketAnalysisResult,
    analysis_id: int,
) -> None:
    timestamp = iso_now()
    quality = asdict(result.data_quality)
    quality["status"] = result.data_quality.status.value
    indices = data.indices.to_dict(orient="records") if not data.indices.empty else []
    leading = [asdict(item) for item in result.top_sectors]
    lagging = [asdict(item) for item in result.bottom_sectors]
    projected_ratio = result.metrics.get("projected_amount_to_5d_ratio")
    amount_change = (float(projected_ratio) - 1.0) * 100.0 if projected_ratio is not None else None
    parameters = (
        result.trade_date.isoformat(),
        result.as_of.isoformat(timespec="seconds"),
        analysis_id,
        result.regime.value,
        result.score,
        result.confidence,
        _json(indices),
        data.universe_count,
        float(_metric(result, "market_up_ratio")),
        int(_metric(result, "up_count")),
        int(_metric(result, "down_count")),
        int(_metric(result, "flat_count")),
        int(_metric(result, "limit_up_count")),
        int(_metric(result, "limit_down_count")),
        float(_metric(result, "market_amount")),
        amount_change,
        _json(leading),
        _json(lagging),
        result.summary.split("。", maxsplit=1)[0] or result.regime.value,
        result.summary,
        _json({**result.metrics, "scores": asdict(result.scores)}),
        _json(result.reasons),
        _json(result.warnings),
        _json(quality),
        _json(data.source_status),
        int(result.data_quality.status.value != "HALT"),
        None,
        data.data_source,
        timestamp,
        timestamp,
        timestamp,
        context.settings.app.timezone,
    )
    context.database.execute(
        "INSERT INTO market_daily_summaries("
        "trade_date,as_of_time,analysis_result_id,market_regime,score,confidence,core_indices_json,"
        "universe_count,advancing_ratio,up_count,down_count,flat_count,limit_up_count,"
        "limit_down_count,total_amount,amount_change_pct,leading_sectors_json,lagging_sectors_json,"
        "headline,summary,metrics_json,reasons_json,risks_json,quality_json,source_status_json,"
        "is_complete,report_path,data_source,fetched_at,created_at,updated_at,timezone"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trade_date) DO UPDATE SET as_of_time=excluded.as_of_time,"
        "analysis_result_id=excluded.analysis_result_id,market_regime=excluded.market_regime,"
        "score=excluded.score,confidence=excluded.confidence,core_indices_json=excluded.core_indices_json,"
        "universe_count=excluded.universe_count,advancing_ratio=excluded.advancing_ratio,"
        "up_count=excluded.up_count,down_count=excluded.down_count,flat_count=excluded.flat_count,"
        "limit_up_count=excluded.limit_up_count,limit_down_count=excluded.limit_down_count,"
        "total_amount=excluded.total_amount,amount_change_pct=excluded.amount_change_pct,"
        "leading_sectors_json=excluded.leading_sectors_json,lagging_sectors_json=excluded.lagging_sectors_json,"
        "headline=excluded.headline,summary=excluded.summary,metrics_json=excluded.metrics_json,"
        "reasons_json=excluded.reasons_json,risks_json=excluded.risks_json,quality_json=excluded.quality_json,"
        "source_status_json=excluded.source_status_json,is_complete=excluded.is_complete,"
        "data_source=excluded.data_source,fetched_at=excluded.fetched_at,updated_at=excluded.updated_at",
        parameters,
    )


def _record_quality_event(
    context: AppContext, result: MarketAnalysisResult, data: CollectedMarketData
) -> None:
    if result.data_quality.status.value == "GOOD":
        return
    context.database.execute(
        "INSERT INTO data_quality_events(event_time,trade_date,provider,severity,check_name,"
        "details_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            result.as_of.isoformat(timespec="seconds"),
            result.trade_date.isoformat(),
            data.data_source,
            "ERROR" if result.data_quality.status.value == "HALT" else "WARNING",
            "market_analysis_quality_gate",
            _json(
                {
                    "status": result.data_quality.status.value,
                    "issues": result.data_quality.issues,
                    "source_status": data.source_status,
                }
            ),
            iso_now(),
        ),
    )


def run_market_realtime(
    context: AppContext, requested_as_of: datetime | None = None
) -> dict[str, Any]:
    current = requested_as_of or now()
    if not in_realtime_session(context, current):
        return {
            "status": "SKIPPED",
            "reason": "当前不在配置的盘中分析时段",
            "market_session": market_session(current),
            "as_of": current.isoformat(timespec="seconds"),
        }
    data = collect_market_data(
        context,
        current.date(),
        analysis_type="REALTIME",
        requested_as_of=None if requested_as_of is None else current,
    )
    config = _analysis_config(context, data.universe_count)
    result = analyze_realtime_market(
        data.indices, data.stocks, data.sectors, data.history, config, data.as_of
    )
    _persist_stock_snapshots(context, data.stocks)
    snapshot_id = _persist_snapshot(context, data, result)
    _persist_analysis(context, data, result, snapshot_id)
    sector_rows = _persist_sectors(context, data, result)
    _record_quality_event(context, result, data)
    context.notifier.notify(
        "market_realtime_completed",
        f"今日大盘分析完成: {result.regime.value} / {result.score:.2f}",
        quality=result.data_quality.status.value,
        coverage=result.data_quality.stock_coverage_ratio,
    )
    return {
        "trade_date": result.trade_date.isoformat(),
        "as_of": result.as_of.isoformat(timespec="seconds"),
        "regime": result.regime.value,
        "score": result.score,
        "confidence": result.confidence,
        "quality": result.data_quality.status.value,
        "coverage": result.data_quality.stock_coverage_ratio,
        "core_indices": f"{result.data_quality.core_index_count}/{result.data_quality.expected_core_index_count}",
        "max_lag_seconds": result.data_quality.max_lag_seconds,
        "allow_strategy_evaluation": result.allow_strategy_evaluation,
        "sector_rows": sector_rows,
        "source_status": data.source_status,
    }


def run_market_eod(context: AppContext, trade_date: date | None = None) -> dict[str, Any]:
    target = trade_date or latest_closed_trade_date(context)
    data = collect_market_data(context, target, analysis_type="EOD")
    config = _analysis_config(context, data.universe_count)
    result = analyze_eod_market(
        _without_intraday_times(data.indices),
        _without_intraday_times(data.stocks),
        _without_intraday_times(data.sectors),
        data.history,
        config,
        datetime.combine(target, time(15, 10), tzinfo=now().tzinfo),
    )
    daily_bar_rows, rejected_daily_bars = _persist_eod_daily_bars(context, data.stocks)
    index_bar_rows = _persist_eod_index_bars(context, data.indices)
    _persist_stock_snapshots(context, data.stocks)
    snapshot_id = _persist_snapshot(context, data, result)
    analysis_id = _persist_analysis(context, data, result, snapshot_id)
    sector_rows = _persist_sectors(context, data, result)
    _persist_daily_summary(context, data, result, analysis_id)
    _record_quality_event(context, result, data)
    report = generate_market_review(
        context.database,
        context.settings.resolve(context.settings.app.paths.reports),
        result.trade_date,
    )
    context.notifier.notify(
        "market_eod_completed",
        f"大盘盘后分析完成: {result.regime.value} / {result.score:.2f}",
        report=str(report),
        quality=result.data_quality.status.value,
    )
    return {
        "trade_date": result.trade_date.isoformat(),
        "as_of": result.as_of.isoformat(timespec="seconds"),
        "regime": result.regime.value,
        "score": result.score,
        "confidence": result.confidence,
        "quality": result.data_quality.status.value,
        "coverage": result.data_quality.stock_coverage_ratio,
        "core_indices": f"{result.data_quality.core_index_count}/{result.data_quality.expected_core_index_count}",
        "sector_rows": sector_rows,
        "daily_bars": daily_bar_rows,
        "daily_bars_rejected": rejected_daily_bars,
        "index_bars": index_bar_rows,
        "report": str(report),
        "source_status": data.source_status,
    }
