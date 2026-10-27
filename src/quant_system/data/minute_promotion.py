"""Promote minute_bar_staging rows into canonical minute_bars only when gates pass.

Default for free Sina 5m data is fail-closed: receive_time is FETCH_TIME_NOT_ORIGINAL.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from quant_system.clock import iso_now
from quant_system.data.market_point import (
    MarketDataPoint,
    SessionPhase,
    ValidationResult,
    ValidationStatus,
    validate_market_point,
)
from quant_system.data.minute_store import MinuteBarStore
from quant_system.data.visibility import is_bar_usable_for_execution_fill, is_visible_at_decision
from quant_system.database import Database
from quant_system.exceptions import DataQualityError
from quant_system.strategy.trading_rules import limit_prices, price_limit_rule

TZ = ZoneInfo("Asia/Shanghai")
TRUSTED_RECEIVE_QUALITIES = frozenset({"SOURCE_RECEIVE_TIME", "EXCHANGE_TIMESTAMP"})


class PromotionReason(StrEnum):
    RECEIVE_TIME_NOT_TRUSTED = "RECEIVE_TIME_NOT_TRUSTED"
    RECEIVE_TIME_RECONSTRUCTED = "RECEIVE_TIME_RECONSTRUCTED"
    NON_RAW_PRICE = "NON_RAW_PRICE"
    BAR_SEMANTICS_UNKNOWN = "BAR_SEMANTICS_UNKNOWN"
    OHLC_INVALID = "OHLC_INVALID"
    FUTURE_EVENT_TIME = "FUTURE_EVENT_TIME"
    DUPLICATE_OR_OUT_OF_ORDER = "DUPLICATE_OR_OUT_OF_ORDER"
    MISSING_1425_DECISION_BAR = "MISSING_1425_DECISION_BAR"
    MISSING_1430_EXECUTION_BAR = "MISSING_1430_EXECUTION_BAR"
    MISSING_NEXT_DAY_EXIT_BAR = "MISSING_NEXT_DAY_EXIT_BAR"
    CORPORATE_ACTION_BASE_MISSING = "CORPORATE_ACTION_BASE_MISSING"
    PREV_CLOSE_MISSING = "PREV_CLOSE_MISSING"
    COVERAGE_INSUFFICIENT = "COVERAGE_INSUFFICIENT"
    NO_STAGING_ROWS = "NO_STAGING_ROWS"
    POINT_VALIDATION_FAILED = "POINT_VALIDATION_FAILED"
    PROMOTED = "PROMOTED"


@dataclass(frozen=True)
class SymbolDayPromotionResult:
    symbol: str
    trade_date: str
    eligible: bool
    reason_codes: tuple[str, ...]
    staging_rows: int
    promoted_rows: int


@dataclass(frozen=True)
class PromotionReport:
    symbol_days_considered: int
    symbol_days_eligible: int
    promoted_rows: int
    rejected_symbol_days: int
    results: tuple[SymbolDayPromotionResult, ...]
    note: str


def evaluate_symbol_day_promotion(
    database: Database,
    *,
    symbol: str,
    trade_date: date,
    trading_rules: dict[str, Any] | None = None,
    now_value: datetime | None = None,
    require_trusted_receive_time: bool = True,
) -> SymbolDayPromotionResult:
    """Return whether one symbol-day may be promoted; does not write rows."""

    trade_date_text = trade_date.isoformat()
    rows = database.fetch_all(
        "SELECT * FROM minute_bar_staging WHERE symbol=? AND trade_date=? "
        "ORDER BY event_time ASC",
        (symbol, trade_date_text),
    )
    if not rows:
        return SymbolDayPromotionResult(
            symbol,
            trade_date_text,
            False,
            (PromotionReason.NO_STAGING_ROWS.value,),
            0,
            0,
        )

    reasons: list[str] = []
    clock = now_value or datetime.now(TZ)
    event_times: list[datetime] = []
    reconstructed_receive = False
    for row in rows:
        if int(row["raw_price"] or 0) != 1:
            reasons.append(PromotionReason.NON_RAW_PRICE.value)
        if str(row["bar_time_semantics"]).upper() != "END":
            reasons.append(PromotionReason.BAR_SEMANTICS_UNKNOWN.value)
        quality = str(row["receive_time_quality"] or "")
        if quality not in TRUSTED_RECEIVE_QUALITIES:
            if require_trusted_receive_time:
                reasons.append(PromotionReason.RECEIVE_TIME_NOT_TRUSTED.value)
            else:
                reconstructed_receive = True
        try:
            event_time = datetime.fromisoformat(str(row["event_time"]))
        except ValueError:
            reasons.append(PromotionReason.OHLC_INVALID.value)
            continue
        if event_time > clock:
            reasons.append(PromotionReason.FUTURE_EVENT_TIME.value)
        event_times.append(event_time)
        for key in ("open", "high", "low", "close", "volume", "amount"):
            value = float(row[key])
            if value < 0 or (key != "volume" and key != "amount" and value <= 0):
                reasons.append(PromotionReason.OHLC_INVALID.value)
        high = float(row["high"])
        low = float(row["low"])
        open_ = float(row["open"])
        close = float(row["close"])
        if high < max(open_, low, close) or low > min(open_, high, close):
            reasons.append(PromotionReason.OHLC_INVALID.value)

    if len(event_times) != len(set(event_times)):
        reasons.append(PromotionReason.DUPLICATE_OR_OUT_OF_ORDER.value)
    if event_times != sorted(event_times):
        reasons.append(PromotionReason.DUPLICATE_OR_OUT_OF_ORDER.value)

    decision_time = datetime.combine(trade_date, time(14, 25), tzinfo=TZ)
    submit_time = datetime.combine(trade_date, time(14, 30), tzinfo=TZ)
    has_decision = False
    has_execution = False
    for row in rows:
        event_time = datetime.fromisoformat(str(row["event_time"]))
        receive_time = _effective_receive_time(
            row, reconstruct_untrusted=not require_trusted_receive_time
        )
        visible = is_visible_at_decision(
            event_time=event_time,
            receive_time=receive_time,
            decision_time=decision_time,
        )
        # For 5m END bars, a 14:25 decision can use bars ending at/before 14:25
        # only if also received by decision time.
        if visible.visible and time(14, 20) <= event_time.timetz().replace(tzinfo=None) <= time(
            14, 25
        ):
            has_decision = True
        usable = is_bar_usable_for_execution_fill(
            bar_event_time=event_time,
            order_submitted_at=submit_time,
        )
        if usable.visible and event_time.timetz().replace(tzinfo=None) <= time(14, 45):
            has_execution = True
    if not has_decision:
        reasons.append(PromotionReason.MISSING_1425_DECISION_BAR.value)
    if not has_execution:
        reasons.append(PromotionReason.MISSING_1430_EXECUTION_BAR.value)
    if reconstructed_receive and not require_trusted_receive_time:
        # Informational only — not a hard fail when allow-untrusted path is used.
        pass

    next_open = database.fetch_one(
        "SELECT trade_date FROM trade_calendar WHERE is_open=1 AND trade_date>? "
        "ORDER BY trade_date LIMIT 1",
        (trade_date_text,),
    )
    if next_open is None:
        reasons.append(PromotionReason.MISSING_NEXT_DAY_EXIT_BAR.value)
    else:
        exit_rows = database.fetch_all(
            "SELECT event_time,source_received_at FROM minute_bar_staging "
            "WHERE symbol=? AND trade_date=? ORDER BY event_time",
            (symbol, str(next_open["trade_date"])),
        )
        has_exit = False
        for row in exit_rows:
            event_time = datetime.fromisoformat(str(row["event_time"]))
            clock_t = event_time.timetz().replace(tzinfo=None)
            if clock_t <= time(10, 0) and (
                clock_t >= time(9, 30) or clock_t == time(9, 25) or clock_t == time(9, 35)
            ):
                has_exit = True
                break
        if not has_exit:
            reasons.append(PromotionReason.MISSING_NEXT_DAY_EXIT_BAR.value)

    prev_close = _resolve_prev_close(database, symbol=symbol, trade_date=trade_date)
    if prev_close is None:
        reasons.append(PromotionReason.PREV_CLOSE_MISSING.value)
        reasons.append(PromotionReason.CORPORATE_ACTION_BASE_MISSING.value)

    unique_reasons = tuple(dict.fromkeys(reasons))
    eligible = not unique_reasons
    return SymbolDayPromotionResult(
        symbol,
        trade_date_text,
        eligible,
        unique_reasons if unique_reasons else (PromotionReason.PROMOTED.value,),
        len(rows),
        0,
    )


def promote_minute_staging(
    database: Database,
    *,
    symbols: list[str] | None = None,
    trade_dates: list[date] | None = None,
    trading_rules: dict[str, Any] | None = None,
    require_trusted_receive_time: bool = True,
    dry_run: bool = False,
) -> PromotionReport:
    """Attempt promotion for selected symbol-days; fail-closed per symbol-day."""

    where = ["1=1"]
    params: list[Any] = []
    if symbols:
        where.append(f"symbol IN ({','.join('?' for _ in symbols)})")
        params.extend(symbols)
    if trade_dates:
        where.append(f"trade_date IN ({','.join('?' for _ in trade_dates)})")
        params.extend(d.isoformat() for d in trade_dates)
    pairs = database.fetch_all(
        "SELECT DISTINCT symbol,trade_date FROM minute_bar_staging "
        f"WHERE {' AND '.join(where)} ORDER BY trade_date,symbol",
        tuple(params),
    )
    store = MinuteBarStore(database)
    results: list[SymbolDayPromotionResult] = []
    promoted_total = 0
    eligible_days = 0
    for pair in pairs:
        symbol = str(pair["symbol"])
        trade_date = date.fromisoformat(str(pair["trade_date"]))
        evaluation = evaluate_symbol_day_promotion(
            database,
            symbol=symbol,
            trade_date=trade_date,
            trading_rules=trading_rules,
            require_trusted_receive_time=require_trusted_receive_time,
        )
        if not evaluation.eligible:
            results.append(evaluation)
            continue
        eligible_days += 1
        if dry_run:
            results.append(
                SymbolDayPromotionResult(
                    evaluation.symbol,
                    evaluation.trade_date,
                    True,
                    (PromotionReason.PROMOTED.value,),
                    evaluation.staging_rows,
                    0,
                )
            )
            continue
        reason_codes = [PromotionReason.PROMOTED.value]
        if not require_trusted_receive_time:
            reason_codes.append(PromotionReason.RECEIVE_TIME_RECONSTRUCTED.value)
        promoted = _promote_rows(
            database,
            store,
            symbol=symbol,
            trade_date=trade_date,
            trading_rules=trading_rules,
            reconstruct_untrusted_receive=not require_trusted_receive_time,
        )
        promoted_total += promoted
        results.append(
            SymbolDayPromotionResult(
                evaluation.symbol,
                evaluation.trade_date,
                True,
                tuple(reason_codes),
                evaluation.staging_rows,
                promoted,
            )
        )
    note = (
        "晋级要求可信 receive_time；FETCH_TIME_NOT_ORIGINAL 的新浪暂存默认拒绝。"
        if require_trusted_receive_time
        else (
            "已启用 allow-untrusted-receive：以 bar 结束时刻重建 receive_time"
            "（与 event_time 对齐，非 +1s）；仅研究/骨架用，不宣称生产级时点真实性。"
        )
    )
    return PromotionReport(
        len(pairs),
        eligible_days,
        promoted_total,
        sum(1 for item in results if not item.eligible),
        tuple(results),
        note,
    )


def _effective_receive_time(
    row: dict[str, Any] | Any,
    *,
    reconstruct_untrusted: bool,
) -> datetime:
    """Trusted qualities keep source_received_at; untrusted may reconstruct from END bar."""

    event_time = datetime.fromisoformat(str(row["event_time"]))
    quality = str(row["receive_time_quality"] or "")
    raw = datetime.fromisoformat(str(row["source_received_at"]))
    if quality in TRUSTED_RECEIVE_QUALITIES:
        return raw
    if reconstruct_untrusted:
        # Research approximation: treat END bar as known at its end timestamp so
        # a 14:25 decision can see the 14:25 bar (fetch-time would be hours late).
        return event_time
    return raw


def _promote_rows(
    database: Database,
    store: MinuteBarStore,
    *,
    symbol: str,
    trade_date: date,
    trading_rules: dict[str, Any] | None,
    reconstruct_untrusted_receive: bool = False,
) -> int:
    rows = database.fetch_all(
        "SELECT * FROM minute_bar_staging WHERE symbol=? AND trade_date=? ORDER BY event_time",
        (symbol, trade_date.isoformat()),
    )
    prev_close = _resolve_prev_close(database, symbol=symbol, trade_date=trade_date)
    if prev_close is None:
        raise DataQualityError(PromotionReason.PREV_CLOSE_MISSING.value)
    _ensure_prev_close_base(
        database, symbol=symbol, trade_date=trade_date, prev_close=prev_close
    )
    basic = database.fetch_one("SELECT name,list_date FROM stock_basic WHERE symbol=?", (symbol,))
    name = str(basic["name"]) if basic else symbol
    list_date = None
    if basic and basic.get("list_date"):
        try:
            list_date = date.fromisoformat(str(basic["list_date"])[:10])
        except ValueError:
            list_date = None
    board = _board(symbol)
    exchange = "SH" if symbol.startswith(("5", "6", "9")) else "SZ"
    rule = price_limit_rule(symbol, name, trade_date, list_date, None, trading_rules)
    limit_up, limit_down = limit_prices(prev_close, rule)
    promoted = 0
    for row in rows:
        event_time = datetime.fromisoformat(str(row["event_time"]))
        receive_time = _effective_receive_time(
            row, reconstruct_untrusted=reconstruct_untrusted_receive
        )
        quality = str(row["receive_time_quality"] or "")
        source = str(row["source"])
        if (
            reconstruct_untrusted_receive
            and quality not in TRUSTED_RECEIVE_QUALITIES
            and "+receive_reconstructed" not in source
        ):
            source = f"{source}+receive_reconstructed"
        point = MarketDataPoint(
            symbol=symbol,
            exchange=exchange if board != "BSE" else "BJ",
            board=board,
            trade_date=trade_date,
            event_time=event_time,
            receive_time=receive_time,
            source=source,
            previous_close=prev_close,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row["volume"]),
            amount=float(row["amount"]),
            raw_price=True,
            adjusted_price=None,
            theoretical_limit_up=limit_up,
            theoretical_limit_down=limit_down,
            price_tick=0.01,
            suspension_status="TRADING",
            listing_days=None,
            stale_seconds=max(0.0, (receive_time - event_time).total_seconds()),
            session_phase=_session_phase(event_time),
            interval_seconds=int(row["interval_seconds"]),
            turnover=None,
        )
        validation = validate_market_point(point, decision_time=receive_time)
        if not validation.valid:
            raise DataQualityError(
                f"{PromotionReason.POINT_VALIDATION_FAILED.value}:"
                f"{','.join(validation.reason_codes)}"
            )
        reason_codes = list(validation.reason_codes)
        if reconstruct_untrusted_receive and quality not in TRUSTED_RECEIVE_QUALITIES:
            reason_codes.append(PromotionReason.RECEIVE_TIME_RECONSTRUCTED.value)
        store.insert(
            point,
            ValidationResult(ValidationStatus.VALID, tuple(reason_codes)),
            decision_time=receive_time,
            source_record_id=f"staging:{row['id']}",
        )
        promoted += 1
    return promoted


def _ensure_prev_close_base(
    database: Database,
    *,
    symbol: str,
    trade_date: date,
    prev_close: float,
) -> None:
    """Persist resolved prev close so later promotes/replay share the same base."""

    from quant_system.data.universe_pit import record_hash

    trade_date_text = trade_date.isoformat()
    existing = database.fetch_one(
        "SELECT id FROM corporate_action_bases WHERE symbol=? AND effective_date=? "
        "AND action_type='PREV_CLOSE_BASE' AND source=?",
        (symbol, trade_date_text, "minute_promotion_resolved"),
    )
    if existing:
        return
    fetched = iso_now()
    payload = {
        "symbol": symbol,
        "effective_date": trade_date_text,
        "action_type": "PREV_CLOSE_BASE",
        "raw_prev_close": prev_close,
        "source": "minute_promotion_resolved",
    }
    database.execute(
        "INSERT INTO corporate_action_bases("
        "symbol,effective_date,action_type,raw_prev_close,adjustment_factor,source,"
        "fetched_at,record_hash,reason_codes_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            symbol,
            trade_date_text,
            "PREV_CLOSE_BASE",
            prev_close,
            None,
            "minute_promotion_resolved",
            fetched,
            record_hash(payload),
            "[]",
            fetched,
        ),
    )


def _resolve_prev_close(database: Database, *, symbol: str, trade_date: date) -> float | None:
    action = database.fetch_one(
        "SELECT raw_prev_close FROM corporate_action_bases "
        "WHERE symbol=? AND effective_date=? AND action_type='PREV_CLOSE_BASE' "
        "AND raw_prev_close IS NOT NULL ORDER BY fetched_at DESC LIMIT 1",
        (symbol, trade_date.isoformat()),
    )
    if action and action["raw_prev_close"]:
        return float(action["raw_prev_close"])
    snap = database.fetch_one(
        "SELECT prev_close FROM intraday_snapshots WHERE symbol=? AND trade_date=? "
        "AND prev_close IS NOT NULL AND prev_close>0 "
        "ORDER BY event_time DESC LIMIT 1",
        (symbol, trade_date.isoformat()),
    )
    if snap and snap["prev_close"]:
        return float(snap["prev_close"])
    bar = database.fetch_one(
        "SELECT close FROM daily_bars WHERE symbol=? AND trade_date<? AND adjustment='raw' "
        "ORDER BY trade_date DESC LIMIT 1",
        (symbol, trade_date.isoformat()),
    )
    if bar and bar["close"]:
        return float(bar["close"])
    return None


def _session_phase(event_time: datetime) -> SessionPhase:
    clock = event_time.timetz().replace(tzinfo=None)
    if clock <= time(9, 30):
        return SessionPhase.OPEN_AUCTION
    if clock <= time(11, 30):
        return SessionPhase.MORNING
    if clock >= time(14, 57):
        return SessionPhase.CLOSE_AUCTION
    return SessionPhase.AFTERNOON


def _board(symbol: str) -> str:
    if symbol.startswith(("4", "8", "92")):
        return "BSE"
    if symbol.startswith("688"):
        return "STAR"
    if symbol.startswith(("300", "301")):
        return "CHINEXT"
    return "MAIN"


def report_to_dict(report: PromotionReport) -> dict[str, Any]:
    return {
        "symbol_days_considered": report.symbol_days_considered,
        "symbol_days_eligible": report.symbol_days_eligible,
        "promoted_rows": report.promoted_rows,
        "rejected_symbol_days": report.rejected_symbol_days,
        "note": report.note,
        "results": [
            {
                "symbol": item.symbol,
                "trade_date": item.trade_date,
                "eligible": item.eligible,
                "reason_codes": list(item.reason_codes),
                "staging_rows": item.staging_rows,
                "promoted_rows": item.promoted_rows,
            }
            for item in report.results
        ],
        "generated_at": iso_now(),
    }
