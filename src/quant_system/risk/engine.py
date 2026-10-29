from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from quant_system.clock import iso_now, now, today
from quant_system.constants import LOT_SIZE, MarketRegime, Side
from quant_system.database import Database
from quant_system.risk.kill_switch import read_kill_switches
from quant_system.strategy.st_rule import lookup_st_status


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reasons: list[str]


class RiskEngine:
    def __init__(self, database: Database, config: dict[str, Any], runtime_dir: Path) -> None:
        self.database = database
        self.config = config
        self.runtime_dir = runtime_dir

    def evaluate_order(
        self,
        symbol: str,
        side: Side,
        quantity: int,
        price: float,
        account: dict[str, float],
        regime: MarketRegime,
        quote_time: datetime,
        client_order_id: str,
        *,
        trade_date: date | None = None,
        evaluation_time: datetime | None = None,
        quote_price: float | None = None,
    ) -> RiskDecision:
        # Ledger day must follow the caller's trade day (historical smoke ≠ wall-clock today).
        evaluation_time = evaluation_time or now()
        trade_day = (trade_date or today()).isoformat()
        duplicate = bool(
            self.database.fetch_one(
                "SELECT order_id FROM orders WHERE client_order_id=? "
                "AND julianday(created_at)<=julianday(?)",
                (client_order_id, evaluation_time.isoformat()),
            )
        )
        count = self.database.fetch_one(
            "SELECT COUNT(*) AS n FROM orders WHERE trade_date=? "
            "AND julianday(created_at)<=julianday(?)",
            (trade_day, evaluation_time.isoformat()),
        )
        position = self.database.fetch_one(
            "SELECT market_value,sellable_quantity FROM positions WHERE symbol=?", (symbol,)
        )
        position_count = self.database.fetch_one("SELECT COUNT(*) AS n FROM positions")
        turnover = self.database.fetch_one(
            "SELECT COALESCE(SUM(quantity*price),0) AS total,"
            "COALESCE(SUM(CASE WHEN side='BUY' THEN quantity*price ELSE 0 END),0) AS buys "
            "FROM trades WHERE trade_date=? AND julianday(event_time)<=julianday(?)",
            (trade_day, evaluation_time.isoformat()),
        )
        opening = self.database.fetch_one(
            "SELECT equity FROM account_snapshots WHERE trade_date=? "
            "AND julianday(event_time)<=julianday(?) "
            "ORDER BY event_time,id LIMIT 1",
            (trade_day, evaluation_time.isoformat()),
        )
        peak = self.database.fetch_one(
            "SELECT MAX(equity) AS equity FROM account_snapshots "
            "WHERE julianday(event_time)<=julianday(?)",
            (evaluation_time.isoformat(),),
        )
        resolved_quote_price = quote_price
        if resolved_quote_price is None:
            quote = self.database.fetch_one(
                "SELECT price FROM intraday_snapshots WHERE symbol=? AND trade_date=? "
                "AND julianday(event_time)<=julianday(?) "
                "AND julianday(fetched_at)<=julianday(?) "
                "ORDER BY event_time DESC,id DESC LIMIT 1",
                (
                    symbol,
                    trade_day,
                    evaluation_time.isoformat(),
                    evaluation_time.isoformat(),
                ),
            )
            if quote and quote["price"]:
                resolved_quote_price = float(quote["price"])
        st_status: str | None = None
        st_basis = ""
        if side == Side.BUY and bool(self.config.get("exclude_st", True)):
            st_status, st_basis = lookup_st_status(self.database.fetch_one, symbol, trade_day)
        decision = self.evaluate_constraints(
            self.config,
            side,
            quantity,
            price,
            account,
            regime,
            quote_time,
            evaluation_time,
            kill_switch=read_kill_switches(self.runtime_dir).blocks_new_entries,
            duplicate=duplicate,
            daily_order_count=int(count["n"]) if count else 0,
            current_symbol_value=float(position["market_value"]) if position else 0.0,
            position_count=int(position_count["n"]) if position_count else 0,
            available_quantity=int(position["sellable_quantity"]) if position else 0,
            daily_buy_value=float(turnover["buys"]) if turnover else 0.0,
            daily_turnover_value=float(turnover["total"]) if turnover else 0.0,
            opening_equity=float(opening["equity"]) if opening else None,
            peak_equity=float(peak["equity"]) if peak and peak["equity"] is not None else None,
            quote_price=resolved_quote_price,
            st_status=st_status,
            st_basis=st_basis,
        )
        self.database.execute(
            "INSERT INTO risk_events(event_time,trade_date,severity,rule_name,symbol,order_id,allowed,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                evaluation_time.isoformat(),
                trade_day,
                "INFO" if decision.allowed else "WARN",
                "pre_trade",
                symbol,
                client_order_id,
                int(decision.allowed),
                json.dumps(decision.reasons, ensure_ascii=False),
                iso_now(),
            ),
        )
        return decision

    @staticmethod
    def evaluate_constraints(
        config: dict[str, Any],
        side: Side,
        quantity: int,
        price: float,
        account: dict[str, float],
        regime: MarketRegime,
        quote_time: datetime,
        evaluation_time: datetime,
        *,
        kill_switch: bool = False,
        duplicate: bool = False,
        daily_order_count: int = 0,
        current_symbol_value: float = 0.0,
        position_count: int = 0,
        available_quantity: int | None = None,
        daily_buy_value: float = 0.0,
        daily_turnover_value: float = 0.0,
        opening_equity: float | None = None,
        peak_equity: float | None = None,
        quote_price: float | None = None,
        st_status: str | None = None,
        st_basis: str = "",
    ) -> RiskDecision:
        """Evaluate deterministic order gates without database side effects.

        Live execution supplies database-derived state through :meth:`evaluate_order`;
        historical simulation supplies the state held by its event ledger.
        """

        reasons: list[str] = []
        if side == Side.BUY and kill_switch:
            reasons.append("KILL_SWITCH 存在")
        # ST 硬规则：只拦买入；已有持仓变 ST 后允许卖出。st_status=None 表示调用方未提供（
        # 历史回测在选股阶段已按 PIT 状态过滤），此处不重复判断。
        if side == Side.BUY and st_status is not None and bool(config.get("exclude_st", True)):
            if st_status == "ST":
                reasons.append(
                    f"ST_BLOCKED:ST/*ST/退市整理股票禁止买入（依据 {st_basis or '调用方'}）"
                )
            elif st_status != "NOT_ST":
                reasons.append(
                    f"ST_STATUS_UNKNOWN:ST 状态未知按 ST 处理，禁止买入（依据 {st_basis or '调用方'}）"
                )
        if side == Side.BUY and regime in {MarketRegime.RISK_OFF, MarketRegime.HALT}:
            reasons.append(f"市场状态 {regime.value} 禁止新开仓")
        # 卖出允许“清仓零股”：A 股规则下不足 100 股的零股必须一次性卖出，
        # 且持仓 250 股时可以一笔卖出 250 股；只有买入必须是 100 股整数倍。
        odd_lot_liquidation = (
            side == Side.SELL
            and available_quantity is not None
            and quantity > 0
            and quantity == available_quantity
        )
        if quantity <= 0 or (quantity % LOT_SIZE != 0 and not odd_lot_liquidation):
            reasons.append("买入数量必须为正的 100 股整数手（卖出仅允许整手或一次性清仓零股）")
        if price <= 0:
            reasons.append("委托价格无效")
        elif side == Side.BUY and price * quantity < float(config["minimum_order_value"]):
            # 最低金额只用于避免碎单买入；卖出（尤其是止损/清仓）不能被它卡住
            reasons.append("委托金额低于最低有效金额")
        age = (evaluation_time - quote_time).total_seconds()
        if age < 0 or age > int(config["data_max_age_seconds"]):
            reasons.append(f"行情时间异常或过期 {age:.0f} 秒")
        if duplicate:
            reasons.append("重复幂等订单")
        if daily_order_count >= int(config["max_daily_orders"]):
            reasons.append("达到单日最大下单次数")
        equity = float(account.get("equity", 0))
        order_value = price * quantity
        if side == Side.SELL and available_quantity is not None and quantity > available_quantity:
            reasons.append("委托数量超过 T+1 可卖数量")
        if side == Side.BUY and account.get("cash", 0) - price * quantity < float(
            config["minimum_available_cash"]
        ):
            reasons.append("下单后可用现金低于安全线")
        position_config = config.get("position", {})
        if side == Side.BUY and equity <= 0:
            reasons.append("账户权益无效")
        if side == Side.BUY and equity > 0:
            symbol_limit = float(position_config.get("per_symbol_absolute_max", 1.0))
            if (current_symbol_value + order_value) / equity > symbol_limit + 1e-12:
                reasons.append("单只股票仓位超过绝对上限")
            total_limit = float(position_config.get("max_total_exposure", 1.0))
            if (float(account.get("market_value", 0)) + order_value) / equity > total_limit + 1e-12:
                reasons.append("总股票仓位超过上限")
            max_holdings = int(position_config.get("max_holdings", 2**31 - 1))
            if current_symbol_value <= 0 and position_count >= max_holdings:
                reasons.append("达到最大持仓数量")
            if (daily_buy_value + order_value) / equity > float(
                config.get("max_new_exposure_ratio", 1.0)
            ) + 1e-12:
                reasons.append("超过单日最大新增仓位")
            if (daily_turnover_value + order_value) / equity > float(
                config.get("max_daily_turnover_ratio", float("inf"))
            ) + 1e-12:
                reasons.append("超过单日最大成交金额")
        current_equity = float(account.get("equity", 0))
        # 单日亏损/回撤熔断的目的是“停止开新仓”。若卖出也被拦，账户越亏越卖不出去，
        # 熔断反而放大风险，所以这两条只约束买入（与 NautilusTrader 的 REDUCING 状态一致）。
        if (
            side == Side.BUY
            and opening_equity
            and current_equity
            < opening_equity * (1 - float(config.get("max_daily_loss_ratio", 1.0)))
        ):
            reasons.append("达到单日最大亏损")
        if (
            side == Side.BUY
            and peak_equity
            and current_equity < peak_equity * (1 - float(config.get("max_drawdown_halt", 1.0)))
        ):
            reasons.append("达到最大回撤熔断线")
        if side == Side.BUY and quote_price and quote_price > 0:
            chase = price / quote_price - 1
            if chase > float(config.get("max_chase_ratio", float("inf"))):
                reasons.append("超过最大追价比例")
            if chase > float(config.get("max_slippage_ratio", float("inf"))):
                reasons.append("超过最大允许滑点")
        return RiskDecision(not reasons, reasons or ["全部风控通过"])
