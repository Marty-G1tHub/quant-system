from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from quant_system.backtest.pit_universe import PitUniverse
from quant_system.backtest.stats import (
    probabilistic_sharpe_ratio,
    sample_size_warnings,
    wilson_interval,
)
from quant_system.constants import LOT_SIZE, MarketRegime, Side
from quant_system.data.corporate_actions import apply_action, ex_reference_price, index_actions
from quant_system.features import compute_features
from quant_system.risk import RiskEngine
from quant_system.strategy.market_regime import classify_regime
from quant_system.strategy.position_allocator import (
    AllocationAccount,
    AllocationCandidate,
    AllocationLimits,
    AllocationMode,
    PositionAllocator,
)
from quant_system.strategy.st_rule import classify_row
from quant_system.strategy.registry import build_strategy
from quant_system.strategy.tail_limit import Candidate
from quant_system.strategy.trading_rules import PriceLimitRule, limit_prices, price_limit_rule

DEFAULT_STRATEGY: dict[str, Any] = {
    "max_candidates": 3,
    "minimum_score": 60.0,
    "exclude_bse": True,
    "minimum_amount": 100_000_000.0,
    "near_limit_ratio": 0.985,
    "one_word_max_turnover": 0.5,
    "max_consecutive_limit_ups": 5,
    "weights": {
        "market": 15.0,
        "trend": 15.0,
        "price_action": 25.0,
        "liquidity": 20.0,
        "sector": 15.0,
        "quality": 10.0,
    },
    "position": {
        "allocation_mode": "RANK_PRIORITY",
        "max_holdings": 3,
        "per_symbol_target": 0.30,
        "per_symbol_absolute_max": 0.35,
        "max_total_exposure": 0.90,
        "min_cash_ratio": 0.10,
        "neutral_multiplier": 0.50,
        "risk_off_multiplier": 0.0,
    },
}
DEFAULT_RISK: dict[str, Any] = {
    "max_drawdown_halt": 0.12,
    "consecutive_loss_days": 3,
    "max_daily_orders": 10,
    "minimum_order_value": 2_000.0,
    "minimum_available_cash": 10_000.0,
    "data_max_age_seconds": 180,
}
DEFAULT_BROKER: dict[str, Any] = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0005,
    "reject_buy_at_limit": True,
    "reject_sell_at_limit": True,
    # 单笔成交量不得超过上一交易日成交量（股）的该比例；<=0 表示关闭。日线代理看不到竞价/盘口，
    # 这是对流动性的保守上限（RQAlpha 默认 25%，Qlib 常用 20%，本系统取更保守的 5%）。
    "participation_rate": 0.05,
}


@dataclass
class BacktestPosition:
    symbol: str
    quantity: int
    average_cost: float
    buy_date: date
    entry_fees: float
    signal_date: date


@dataclass(frozen=True)
class PendingBuy:
    candidate: Candidate
    signal_date: date
    regime: MarketRegime
    allocated_weight: float


def run_daily_proxy_backtest(
    bars: pd.DataFrame,
    output_dir: Path,
    initial_cash: float = 1_000_000.0,
    *,
    strategy_config: dict[str, Any] | None = None,
    risk_config: dict[str, Any] | None = None,
    broker_config: dict[str, Any] | None = None,
    analysis_start: date | None = None,
    universe: pd.DataFrame | None = None,
    corporate_actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run a T+1, event-driven portfolio simulation over daily proxy data.

    A completed daily bar generates a signal only after that session closes. The
    order is attempted at the next trading day's open, and T+1 means the earliest
    exit is the following trading day's open. This deliberately changes the timing
    from the live 14:25 strategy so no same-bar close is used before it is known.

    ``universe``（universe_daily 行）给出时启用时点股票池：每个信号日只用当日上市、
    非停牌、状态已知的股票选股；状态未知排除并计数。``exclude_st``（默认 true）时
    ST/*ST/退市整理/ST 未知不买，已有持仓变 ST 仍可卖出。

    ``corporate_actions``（corporate_action_events 行）给出时，除权除息日开盘前：两源确认的
    送转增加股数、现金红利（差别化红利税后）进现金、成本相应下调，并用除权参考价算涨跌停；
    未确认事件只告警（corporate_action_warnings），不调整。
    """

    if initial_cash <= 0:
        raise ValueError("initial_cash 必须大于 0")
    output_dir.mkdir(parents=True, exist_ok=True)
    strategy_settings = _merged(DEFAULT_STRATEGY, strategy_config or {})
    risk_settings = {**DEFAULT_RISK, **(risk_config or {})}
    broker_settings = {**DEFAULT_BROKER, **(broker_config or {})}
    features = _prepare_features(bars, strategy_settings.get("trading_rules"))
    strategy = build_strategy(strategy_settings)
    exclude_st = bool(strategy_settings.get("exclude_st", True))
    pit = PitUniverse.from_frame(universe) if universe is not None else None
    actions = index_actions(corporate_actions or [])
    actions_by_day: dict[date, list[Any]] = {}
    for (_symbol, ex_day), action in actions.items():
        actions_by_day.setdefault(ex_day, []).append(action)
    actions_applied: list[dict[str, Any]] = []
    action_warnings: list[dict[str, Any]] = []
    trade_dates = sorted(features["trade_date"].unique())
    if analysis_start is not None:
        trade_dates = [value for value in trade_dates if value >= analysis_start]
    if not trade_dates:
        raise ValueError("回测输入没有有效交易日")

    cash = float(initial_cash)
    positions: dict[str, BacktestPosition] = {}
    pending_buys: dict[str, PendingBuy] = {}
    trades: list[dict[str, Any]] = []
    unfilled: list[dict[str, Any]] = []
    risk_rejections: list[dict[str, Any]] = []
    capacity_events: list[dict[str, Any]] = []
    equity_records: list[dict[str, Any]] = []
    order_ids: set[str] = set()
    last_close: dict[str, float] = {}
    # 容量上限只能使用“开盘前已知”的上一交易日成交量，不能用 D+1 全天成交量（否则是前视）
    last_volume: dict[str, float] = {}
    last_names: dict[str, str] = {}
    date_index = {value: index for index, value in enumerate(trade_dates)}

    for trade_date in trade_dates:
        day = features[features["trade_date"] == trade_date].copy()
        day_rows = {str(row["symbol"]): row for row in day.to_dict(orient="records")}
        for symbol_key, row in day_rows.items():
            name_value = row.get("name")
            if name_value is not None and str(name_value).strip():
                last_names[symbol_key] = str(name_value).strip()
        daily_orders = 0
        daily_buy_value = 0.0
        daily_turnover_value = 0.0
        participation_rate = float(broker_settings.get("participation_rate") or 0.0)

        # 除权除息：开盘前处理（只用两源确认事件；未确认只告警）
        for action in actions_by_day.get(trade_date, []):
            symbol = action.symbol
            if not action.confirmed:
                if symbol in positions:
                    action_warnings.append(
                        {
                            "trade_date": trade_date.isoformat(),
                            "symbol": symbol,
                            "reason": "CORPORATE_ACTION_UNCONFIRMED",
                        }
                    )
                continue
            if symbol in last_close:
                last_close[symbol] = ex_reference_price(last_close[symbol], action)
            position = positions.get(symbol)
            if position is None:
                continue
            result = apply_action(
                position.quantity,
                position.average_cost,
                action,
                holding_days=(trade_date - position.buy_date).days,
            )
            position.quantity = result.quantity_after
            position.average_cost = result.average_cost_after
            cash += result.cash_in
            actions_applied.append(
                {
                    "trade_date": trade_date.isoformat(),
                    "symbol": symbol,
                    "quantity_before": result.quantity_before,
                    "quantity_after": result.quantity_after,
                    "cash_in": result.cash_in,
                    "tax": result.tax,
                    "fraction_dropped": result.fraction_dropped,
                }
            )

        for symbol, position in list(positions.items()):
            if position.buy_date >= trade_date:
                continue
            row = day_rows.get(symbol)
            if row is None:
                unfilled.append(_unfilled(trade_date, symbol, "SELL", "NO_OPEN_QUOTE"))
                continue
            open_price = _number(row.get("open"))
            previous_close = _number(row.get("preclose")) or last_close.get(symbol, 0.0)
            if _number(row.get("volume")) <= 0:
                unfilled.append(_unfilled(trade_date, symbol, "SELL", "SUSPENDED"))
                continue
            if open_price <= 0 or previous_close <= 0:
                unfilled.append(_unfilled(trade_date, symbol, "SELL", "INVALID_OPEN"))
                continue
            _, limit_down = limit_prices(
                previous_close,
                _rule_from_row(row, symbol, trade_date, strategy_settings),
            )
            if (
                limit_down is not None
                and bool(broker_settings["reject_sell_at_limit"])
                and open_price <= limit_down + 0.001
            ):
                unfilled.append(_unfilled(trade_date, symbol, "SELL", "AT_LIMIT_DOWN"))
                continue
            exit_price = max(0.01, open_price * (1 - float(broker_settings["slippage_rate"])))
            sell_quantity = position.quantity
            if participation_rate > 0:
                cap = _volume_cap(last_volume.get(symbol, 0.0), participation_rate)
                if cap < sell_quantity:
                    capacity_events.append(
                        _capacity_event(trade_date, symbol, "SELL", sell_quantity, cap)
                    )
                    if cap <= 0:
                        unfilled.append(_unfilled(trade_date, symbol, "SELL", "VOLUME_CAP"))
                        continue
                    sell_quantity = cap
            event_time = _event_time(trade_date, 9, 25)
            client_id = f"backtest:{trade_date}:{symbol}:SELL"
            decision = RiskEngine.evaluate_constraints(
                risk_settings,
                Side.SELL,
                sell_quantity,
                exit_price,
                {"cash": cash, "equity": cash},
                MarketRegime.NEUTRAL,
                event_time,
                event_time,
                duplicate=client_id in order_ids,
                daily_order_count=daily_orders,
                available_quantity=position.quantity,
            )
            if not decision.allowed:
                risk_rejections.append(
                    _risk_rejection(trade_date, symbol, "SELL", decision.reasons)
                )
                continue
            order_ids.add(client_id)
            daily_orders += 1
            proceeds = exit_price * sell_quantity
            exit_fees = _fees(proceeds, Side.SELL, broker_settings)
            cash += proceeds - exit_fees
            daily_turnover_value += proceeds
            sold_fraction = sell_quantity / position.quantity
            sold_entry_fees = position.entry_fees * sold_fraction
            total_cost = position.average_cost * sell_quantity + sold_entry_fees
            pnl = proceeds - exit_fees - total_cost
            holding_days = date_index[trade_date] - date_index[position.buy_date]
            trades.append(
                {
                    "symbol": symbol,
                    "name": str(
                        (day_rows.get(symbol) or {}).get("name") or last_names.get(symbol) or ""
                    ),
                    "signal_date": position.signal_date.isoformat(),
                    "entry_date": position.buy_date.isoformat(),
                    "exit_date": trade_date.isoformat(),
                    "entry": position.average_cost,
                    "exit": exit_price,
                    "quantity": sell_quantity,
                    "entry_fees": sold_entry_fees,
                    "exit_fees": exit_fees,
                    "pnl": pnl,
                    "return": pnl / total_cost if total_cost else 0.0,
                    "holding_days": holding_days,
                }
            )
            if sell_quantity >= position.quantity:
                del positions[symbol]
            else:
                # 成交量上限造成部分成交：剩余仓位保留，次日继续尝试卖出
                position.quantity -= sell_quantity
                position.entry_fees -= sold_entry_fees

        opening_equity = cash + sum(
            position.quantity
            * _open_mark_price(symbol, day_rows, last_close, position.average_cost)
            for symbol, position in positions.items()
        )
        pending_for_today = list(pending_buys.values())
        pending_buys.clear()
        for pending in pending_for_today:
            candidate = pending.candidate
            if candidate.symbol in positions:
                risk_rejections.append(
                    _risk_rejection(trade_date, candidate.symbol, "BUY", ["已持有该股票"])
                )
                continue
            if len(positions) >= int(strategy_settings["position"]["max_holdings"]):
                risk_rejections.append(
                    _risk_rejection(trade_date, candidate.symbol, "BUY", ["达到最大持仓数量"])
                )
                continue
            row = day_rows.get(candidate.symbol)
            if row is None:
                unfilled.append(_unfilled(trade_date, candidate.symbol, "BUY", "NO_OPEN_QUOTE"))
                continue
            open_price = _number(row.get("open"))
            previous_close = _number(row.get("preclose")) or last_close.get(candidate.symbol, 0.0)
            if _number(row.get("volume")) <= 0:
                unfilled.append(_unfilled(trade_date, candidate.symbol, "BUY", "SUSPENDED"))
                continue
            if open_price <= 0 or previous_close <= 0:
                unfilled.append(_unfilled(trade_date, candidate.symbol, "BUY", "INVALID_OPEN"))
                continue
            limit_up, _ = limit_prices(
                previous_close,
                _rule_from_row(row, candidate.symbol, trade_date, strategy_settings),
            )
            if (
                limit_up is not None
                and bool(broker_settings["reject_buy_at_limit"])
                and open_price >= limit_up - 0.001
            ):
                unfilled.append(_unfilled(trade_date, candidate.symbol, "BUY", "AT_LIMIT_UP"))
                continue
            slipped_open = open_price * (1 + float(broker_settings["slippage_rate"]))
            entry_price = (
                min(max(0.01, limit_up - 0.01), slipped_open)
                if limit_up is not None
                else slipped_open
            )
            target_value = opening_equity * pending.allocated_weight
            current_exposure = sum(
                position.quantity
                * _open_mark_price(symbol, day_rows, last_close, position.average_cost)
                for symbol, position in positions.items()
            )
            exposure_room = max(
                0.0,
                opening_equity * float(strategy_settings["position"]["max_total_exposure"])
                - current_exposure,
            )
            cash_room = max(
                0.0,
                cash - opening_equity * float(strategy_settings["position"]["min_cash_ratio"]),
            )
            quantity = int(min(target_value, exposure_room, cash_room) / entry_price) // LOT_SIZE
            quantity *= LOT_SIZE
            if participation_rate > 0 and quantity > 0:
                cap = _volume_cap(last_volume.get(candidate.symbol, 0.0), participation_rate)
                if cap < quantity:
                    capacity_events.append(
                        _capacity_event(trade_date, candidate.symbol, "BUY", quantity, cap)
                    )
                    quantity = cap
            while (
                quantity > 0
                and entry_price * quantity
                + _fees(entry_price * quantity, Side.BUY, broker_settings)
                > cash
            ):
                quantity -= LOT_SIZE
            event_time = _event_time(trade_date, 9, 30)
            client_id = f"backtest:{pending.signal_date}:{candidate.symbol}:BUY"
            # 下单前 ST 复核：信号日后一夜变 ST（或成交日状态未知）也不能买
            buy_st_status = (
                pit.st_status(trade_date, candidate.symbol, row.get("name"))
                if pit is not None
                else classify_row(row)
            )
            decision = RiskEngine.evaluate_constraints(
                risk_settings,
                Side.BUY,
                quantity,
                entry_price,
                {
                    "cash": cash,
                    "market_value": current_exposure,
                    "equity": opening_equity,
                },
                pending.regime,
                event_time,
                event_time,
                duplicate=client_id in order_ids,
                daily_order_count=daily_orders,
                current_symbol_value=0.0,
                position_count=len(positions),
                daily_buy_value=daily_buy_value,
                daily_turnover_value=daily_turnover_value,
                opening_equity=opening_equity,
                peak_equity=max(
                    initial_cash,
                    opening_equity,
                    *(float(row["equity"]) for row in equity_records),
                ),
                st_status=buy_st_status if exclude_st else None,
                st_basis="pit_universe" if pit is not None else "input_bars",
            )
            if not decision.allowed:
                risk_rejections.append(
                    _risk_rejection(trade_date, candidate.symbol, "BUY", decision.reasons)
                )
                continue
            order_ids.add(client_id)
            daily_orders += 1
            value = entry_price * quantity
            fees = _fees(value, Side.BUY, broker_settings)
            cash -= value + fees
            daily_buy_value += value
            daily_turnover_value += value
            positions[candidate.symbol] = BacktestPosition(
                candidate.symbol,
                quantity,
                entry_price,
                trade_date,
                fees,
                pending.signal_date,
            )

        marked_equity = cash + sum(
            position.quantity * _mark_price(symbol, day_rows, last_close, position.average_cost)
            for symbol, position in positions.items()
        )
        equity_path = [initial_cash, *(float(row["equity"]) for row in equity_records)]
        historical_peak = max(*equity_path, marked_equity)
        consecutive_losses = _consecutive_loss_days(equity_records, initial_cash, marked_equity)
        regime = _regime(
            day,
            marked_equity,
            historical_peak,
            consecutive_losses,
            risk_settings,
        )
        signal_day = (
            pit.filter_day(trade_date, day, exclude_st=exclude_st) if pit is not None else day
        )
        snapshots = _snapshots(signal_day, trade_date)
        candidates = strategy.select(
            snapshots,
            signal_day,
            regime,
            as_of_date=trade_date,
        )
        eligible_candidates: list[Candidate] = []
        for candidate in candidates:
            if not candidate.auto_order_allowed:
                risk_rejections.append(
                    _risk_rejection(
                        trade_date,
                        candidate.symbol,
                        "BUY",
                        ["候选风险扣分达到自动下单上限"],
                    )
                )
                continue
            if candidate.symbol in positions or candidate.symbol in pending_buys:
                risk_rejections.append(
                    _risk_rejection(
                        trade_date,
                        candidate.symbol,
                        "BUY",
                        ["已持有该股票或已有待执行信号"],
                    )
                )
                continue
            eligible_candidates.append(candidate)
        position_settings = strategy_settings["position"]
        allocation_results = PositionAllocator.allocate(
            [
                AllocationCandidate(
                    candidate.symbol, candidate.total_score, candidate.current_price
                )
                for candidate in eligible_candidates
            ],
            AllocationAccount(
                equity=marked_equity,
                cash=cash,
                market_value=max(0.0, marked_equity - cash),
                position_count=len(positions),
                daily_new_exposure_value=0.0,
                symbol_market_values={
                    symbol: position.quantity
                    * _mark_price(symbol, day_rows, last_close, position.average_cost)
                    for symbol, position in positions.items()
                },
            ),
            AllocationLimits(
                max_holdings=int(position_settings["max_holdings"]),
                per_symbol_target=float(position_settings["per_symbol_target"]),
                per_symbol_absolute_max=float(position_settings["per_symbol_absolute_max"]),
                max_total_exposure=float(position_settings["max_total_exposure"]),
                min_cash_ratio=float(position_settings["min_cash_ratio"]),
                max_new_exposure_ratio=float(risk_settings.get("max_new_exposure_ratio", 0.60)),
                neutral_multiplier=float(position_settings["neutral_multiplier"]),
                risk_off_multiplier=float(position_settings["risk_off_multiplier"]),
                minimum_order_value=float(risk_settings["minimum_order_value"]),
            ),
            regime,
            mode=AllocationMode(str(position_settings.get("allocation_mode", "RANK_PRIORITY"))),
        )
        allocations = {item.symbol: item for item in allocation_results}
        for candidate in eligible_candidates:
            allocation = allocations[candidate.symbol]
            if allocation.rounded_quantity <= 0:
                risk_rejections.append(
                    _risk_rejection(
                        trade_date,
                        candidate.symbol,
                        "BUY",
                        list(allocation.reason_codes),
                    )
                )
                continue
            pending_buys[candidate.symbol] = PendingBuy(
                candidate,
                trade_date,
                regime,
                allocation.rounded_weight,
            )

        for symbol, row in day_rows.items():
            close = _number(row.get("close"))
            if close > 0:
                last_close[symbol] = close
            volume_today = _number(row.get("volume"))
            if volume_today > 0:
                last_volume[symbol] = volume_today
        closing_equity = cash + sum(
            position.quantity * last_close.get(symbol, position.average_cost)
            for symbol, position in positions.items()
        )
        equity_records.append(
            {
                "trade_date": trade_date.isoformat(),
                "cash": cash,
                "market_value": closing_equity - cash,
                "equity": closing_equity,
                "positions": len(positions),
                "regime": regime.value,
            }
        )

    for pending in pending_buys.values():
        unfilled.append(
            _unfilled(pending.signal_date, pending.candidate.symbol, "BUY", "NO_NEXT_TRADING_DAY")
        )

    return _write_outputs(
        output_dir,
        initial_cash,
        equity_records,
        trades,
        unfilled,
        risk_rejections,
        capacity_events,
        pit_metrics=(pit.metrics(set(features["symbol"].astype(str))) if pit is not None else None),
        exclude_st=exclude_st,
        corporate_action_stats={
            "corporate_actions_loaded": len(actions),
            "corporate_actions_confirmed": sum(a.confirmed for a in actions.values()),
            "corporate_actions_applied": len(actions_applied),
            "corporate_action_warnings": len(action_warnings),
            "corporate_action_adjusted": corporate_actions is not None,
        },
        corporate_action_rows=(actions_applied, action_warnings),
    )


def _prepare_features(
    bars: pd.DataFrame, trading_rules: dict[str, Any] | None = None
) -> pd.DataFrame:
    frame = bars.copy()
    frame["trade_date"] = pd.to_datetime(frame["trade_date"], errors="raise").dt.date
    for column in ("open", "high", "low", "close", "volume", "amount", "turnover"):
        if column not in frame:
            frame[column] = 0.0
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if "pct_change" not in frame:
        frame["pct_change"] = frame.groupby("symbol")["close"].pct_change(fill_method=None) * 100
    frame["pct_change"] = pd.to_numeric(frame["pct_change"], errors="coerce")
    result = compute_features(
        frame.sort_values(["symbol", "trade_date"]), trading_rules=trading_rules
    )
    if "listing_trading_days" not in result:
        result["listing_trading_days"] = result.groupby("symbol").cumcount() + 1
    result["status"] = result.get("status", "active")
    result["is_st"] = result.get("is_st", 0)
    return result


def _rule_from_row(
    row: dict[str, Any],
    symbol: str,
    trade_date: date,
    strategy_settings: dict[str, Any],
) -> PriceLimitRule:
    list_date_value = row.get("list_date")
    list_date = (
        pd.Timestamp(list_date_value).date()
        if list_date_value is not None and not pd.isna(list_date_value)
        else None
    )
    listing_days_value = row.get("listing_trading_days")
    listing_days = (
        int(listing_days_value)
        if listing_days_value is not None and not pd.isna(listing_days_value)
        else None
    )
    return price_limit_rule(
        symbol,
        str(row.get("name") or symbol),
        trade_date,
        list_date,
        listing_days,
        strategy_settings.get("trading_rules"),
    )


def _snapshots(day: pd.DataFrame, trade_date: date) -> pd.DataFrame:
    frame = day.copy()
    previous = frame["close"] / (1 + frame["pct_change"] / 100)
    frame["price"] = frame["close"]
    frame["prev_close"] = frame.get("preclose", previous)
    frame["name"] = frame.get("name", frame["symbol"])
    frame["event_time"] = _event_time(trade_date, 15, 0).isoformat()
    frame["is_suspended"] = ((frame["volume"] <= 0) | (frame["close"] <= 0)).astype(int)
    frame["limit_up"] = None
    frame["limit_down"] = None
    frame["volume_ratio"] = frame.get("volume_ratio", 0.0)
    frame["data_source"] = frame.get("data_source", "daily_proxy")
    return frame[
        [
            "symbol",
            "name",
            "event_time",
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
        ]
    ]


def _regime(
    day: pd.DataFrame,
    equity: float,
    historical_peak: float,
    consecutive_loss_days: int,
    risk_settings: dict[str, Any],
) -> MarketRegime:
    returns = pd.to_numeric(day["pct_change"], errors="coerce")
    volatility = returns.std(ddof=0) / 100 if len(returns.dropna()) else 0.0
    metrics = {
        "index_above_ma20_ratio": float((day["close"] > day["ma20"]).mean()),
        "market_up_ratio": float((returns > 0).mean()),
        "limit_down_count": int((returns <= -9.5).sum()),
        "market_volatility": float(volatility),
        "consecutive_loss_days": consecutive_loss_days,
        "system_drawdown": (max(0.0, 1 - equity / historical_peak) if historical_peak > 0 else 0.0),
        "kill_switch": False,
        "all_data_sources_down": False,
    }
    return classify_regime(
        metrics,
        max_drawdown_halt=float(risk_settings["max_drawdown_halt"]),
        consecutive_loss_limit=int(risk_settings["consecutive_loss_days"]),
    ).regime


def _consecutive_loss_days(
    equity_records: list[dict[str, Any]], initial_cash: float, current_equity: float
) -> int:
    values = [initial_cash, *(float(row["equity"]) for row in equity_records), current_equity]
    count = 0
    for previous, current in zip(reversed(values[:-1]), reversed(values[1:]), strict=True):
        if current >= previous:
            break
        count += 1
    return count


def _fees(value: float, side: Side, config: dict[str, Any]) -> float:
    commission = max(float(config["minimum_commission"]), value * float(config["commission_rate"]))
    transfer = value * float(config["transfer_fee_rate"])
    stamp = value * float(config["stamp_tax_rate_sell"]) if side == Side.SELL else 0.0
    return commission + transfer + stamp


def _number(value: Any) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0.0
    return numeric if np.isfinite(numeric) else 0.0


def _mark_price(
    symbol: str,
    day_rows: dict[str, dict[str, Any]],
    last_close: dict[str, float],
    fallback: float,
) -> float:
    row = day_rows.get(symbol)
    price = _number(row.get("close")) if row else 0.0
    return price or last_close.get(symbol, fallback)


def _open_mark_price(
    symbol: str,
    day_rows: dict[str, dict[str, Any]],
    last_close: dict[str, float],
    fallback: float,
) -> float:
    row = day_rows.get(symbol)
    price = _number(row.get("open")) if row else 0.0
    return price or last_close.get(symbol, fallback)


def _event_time(trade_date: date, hour: int, minute: int) -> datetime:
    return datetime.combine(trade_date, time(hour, minute), tzinfo=ZoneInfo("Asia/Shanghai"))


def _finite_or_none(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


def _volume_cap(prior_volume_shares: float, participation_rate: float) -> int:
    """按上一交易日成交量（股）和参与率计算本笔最多可成交的股数（向下取整到 100 股）。"""

    return int(max(0.0, prior_volume_shares) * participation_rate) // LOT_SIZE * LOT_SIZE


def _capacity_event(
    trade_date: date, symbol: str, side: str, wanted: int, allowed: int
) -> dict[str, Any]:
    return {
        "trade_date": trade_date.isoformat(),
        "symbol": symbol,
        "side": side,
        "wanted_quantity": wanted,
        "allowed_quantity": allowed,
    }


def _unfilled(trade_date: date, symbol: str, side: str, reason: str) -> dict[str, Any]:
    return {
        "trade_date": trade_date.isoformat(),
        "symbol": symbol,
        "side": side,
        "reason": reason,
    }


def _risk_rejection(trade_date: date, symbol: str, side: str, reasons: list[str]) -> dict[str, Any]:
    return {
        "trade_date": trade_date.isoformat(),
        "symbol": symbol,
        "side": side,
        "reasons": "；".join(reasons),
    }


def _merged(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merged(result[key], value)
        else:
            result[key] = value
    return result


def _write_outputs(
    output_dir: Path,
    initial_cash: float,
    equity_records: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    unfilled: list[dict[str, Any]],
    risk_rejections: list[dict[str, Any]],
    capacity_events: list[dict[str, Any]] | None = None,
    pit_metrics: dict[str, Any] | None = None,
    exclude_st: bool = True,
    corporate_action_stats: dict[str, Any] | None = None,
    corporate_action_rows: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    capacity_events = capacity_events or []
    equity = pd.DataFrame(equity_records)
    equity["trade_date"] = pd.to_datetime(equity["trade_date"])
    equity = equity.set_index("trade_date")
    equity["daily_return"] = (
        equity["equity"]
        .pct_change(fill_method=None)
        .fillna(equity["equity"].iloc[0] / initial_cash - 1)
    )
    equity["drawdown"] = equity["equity"] / equity["equity"].cummax() - 1
    daily_returns = equity["daily_return"]
    trade_columns = [
        "symbol",
        "name",
        "signal_date",
        "entry_date",
        "exit_date",
        "entry",
        "exit",
        "quantity",
        "entry_fees",
        "exit_fees",
        "pnl",
        "return",
        "holding_days",
    ]
    trade_frame = pd.DataFrame(trades, columns=trade_columns)
    if not trade_frame.empty and "name" in trade_frame.columns:
        trade_frame["name"] = trade_frame["name"].fillna("").astype(str)
    trade_returns = (
        pd.to_numeric(trade_frame["return"], errors="coerce")
        if not trade_frame.empty
        else pd.Series(dtype=float)
    )
    # equity 的第一行相对 initial_cash 已经过了一个交易日，因此区间数 = 行数（原先少算 1 天，
    # 会系统性高估短样本的年化收益）。
    periods = max(1, len(equity))
    total_return = float(equity["equity"].iloc[-1] / initial_cash - 1)
    annualized = (
        float((equity["equity"].iloc[-1] / initial_cash) ** (252 / periods) - 1)
        if equity["equity"].iloc[-1] > 0
        else -1.0
    )
    daily_std = float(daily_returns.std(ddof=1)) if len(daily_returns) > 1 else 0.0
    downside = daily_returns[daily_returns < 0]
    downside_std = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    max_drawdown = float(equity["drawdown"].min())
    wins = trade_returns[trade_returns > 0]
    losses = trade_returns[trade_returns < 0]
    monthly = equity["equity"].resample("ME").last().pct_change(fill_method=None)
    if len(monthly):
        monthly.iloc[0] = equity["equity"].resample("ME").last().iloc[0] / initial_cash - 1
    metrics = {
        "total_return": total_return,
        "annualized_return": annualized,
        "max_drawdown": max_drawdown,
        "sharpe": float(daily_returns.mean() / daily_std * np.sqrt(252)) if daily_std else 0.0,
        "sortino": (
            float(daily_returns.mean() / downside_std * np.sqrt(252)) if downside_std else 0.0
        ),
        "calmar": annualized / abs(max_drawdown) if max_drawdown else 0.0,
        "win_rate": float((trade_returns > 0).mean()) if len(trade_returns) else 0.0,
        "profit_loss_ratio": (
            float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) else 0.0
        ),
        "trade_count": len(trades),
        "average_holding_days": (
            float(trade_frame["holding_days"].mean()) if not trade_frame.empty else 0.0
        ),
        "max_consecutive_wins": _max_run(trade_returns > 0),
        "max_consecutive_losses": _max_run(trade_returns < 0),
        "unfilled_count": len(unfilled),
        "risk_rejection_count": len(risk_rejections),
        "capacity_limited_count": len(capacity_events),
        "win_rate_ci95": [
            round(value, 4)
            for value in wilson_interval(int((trade_returns > 0).sum()), len(trade_returns))
        ],
        "probabilistic_sharpe_ratio": _finite_or_none(probabilistic_sharpe_ratio(daily_returns)),
        "sample_warnings": sample_size_warnings(len(trades), len(equity)),
        "trading_days": len(equity),
        "daily_proxy": True,
        "backtest_mode": "DAILY_PROXY",
        "lookahead_free": True,
        "temporal_integrity_scope": "信号、入场、退出和组合估值时序",
        "entry_uses_next_open_only": True,
        "point_in_time_universe": bool(pit_metrics and pit_metrics["point_in_time_universe"]),
        "survivorship_bias": (
            bool(pit_metrics["survivorship_bias"]) if pit_metrics is not None else True
        ),
        "exclude_st": exclude_st,
        "st_rule": (
            "ST/*ST/退市整理/ST 状态未知 不买；持仓变 ST 可卖不可加"
            if exclude_st
            else "未启用 ST 排除"
        ),
        "future_adjustment_factor_used": False,
        "signal_timing": "D日收盘后",
        "entry_timing": "D+1交易日开盘",
        "earliest_exit_timing": "D+2交易日开盘",
        "data_quality": (
            "按 universe_daily 时点股票池选股（含退市股，状态未知排除并计数）"
            if pit_metrics is not None and pit_metrics["point_in_time_universe"]
            else (
                "提供了 universe 但存在缺失交易日（这些日不选股）"
                if pit_metrics is not None
                else "仅使用输入 daily_bars；未重建历史成分股时存在幸存者偏差"
            )
        ),
        "limitations": (
            "无穿越日线代理不复现 14:25 尾盘买入：D 日收盘后产生信号，D+1 开盘买入，"
            "最早 D+2 开盘卖出；无法还原盘中路径、封单队列、部分成交和真实竞价价格"
        ),
    }
    if pit_metrics is not None:
        metrics.update({key: value for key, value in pit_metrics.items() if key not in metrics})
    if corporate_action_stats is not None:
        metrics.update(corporate_action_stats)
    if corporate_action_rows is not None:
        applied_rows, warning_rows = corporate_action_rows
        pd.DataFrame(applied_rows).to_csv(
            output_dir / "corporate_actions_applied.csv", index=False, encoding="utf-8-sig"
        )
        pd.DataFrame(warning_rows).to_csv(
            output_dir / "corporate_action_warnings.csv", index=False, encoding="utf-8-sig"
        )
    trade_frame.to_csv(output_dir / "trades.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(unfilled, columns=["trade_date", "symbol", "side", "reason"]).to_csv(
        output_dir / "unfilled.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(
        risk_rejections,
        columns=["trade_date", "symbol", "side", "reasons"],
    ).to_csv(output_dir / "risk_rejections.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(
        capacity_events,
        columns=["trade_date", "symbol", "side", "wanted_quantity", "allowed_quantity"],
    ).to_csv(output_dir / "capacity_limited.csv", index=False, encoding="utf-8-sig")
    equity.reset_index().to_csv(output_dir / "equity.csv", index=False, encoding="utf-8-sig")
    monthly.rename("return").to_csv(output_dir / "monthly_returns.csv", encoding="utf-8-sig")
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    figure, axes = plt.subplots(2, 1, figsize=(10, 7), sharex=True)
    axes[0].plot(equity.index, equity["equity"])
    axes[0].axhline(initial_cash, color="grey", linewidth=0.8, linestyle="--")
    axes[0].set_title("Portfolio Equity Curve")
    axes[1].fill_between(equity.index, equity["drawdown"].to_numpy(), 0)
    axes[1].set_title("Drawdown")
    figure.tight_layout()
    figure.savefig(output_dir / "equity_drawdown.png", dpi=140)
    plt.close(figure)
    return metrics


def _max_run(mask: pd.Series) -> int:
    best = current = 0
    for value in mask:
        current = current + 1 if bool(value) else 0
        best = max(best, current)
    return best
