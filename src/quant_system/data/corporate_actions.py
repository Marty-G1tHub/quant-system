"""除权除息对持仓的影响（模拟盘与 DAILY_PROXY 回测共用）。

规则（宁慢勿错）：
- 只有 status=CONFIRMED（两个独立来源一致）的事件才调整持仓；UNCONFIRMED 只告警。
- 送股（bonus，来自未分配利润）与转增（transfer，来自资本公积）都增加股数：
  新增股数 = floor(持仓 × (送+转) 每股比例)，零碎股按保守口径舍去并记录。
- 现金红利进现金；红利税按持有期差别化（≤1 月 20%、1 月~1 年 10%、>1 年 0），
  在除息日按当日持有天数预扣（真实券商在卖出时补扣，这里保守一次扣足）。
  送股按面值 1 元/股计入应税所得，转增不征税。
- 持仓总成本扣减到账现金，平均成本 = (原成本×原股数 − 税后现金) / 新股数。
- 除权参考价 = (前收 − 每股现金) / (1 + 送转比例)，用于除权日涨跌停计算。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

PAR_VALUE = 1.0


@dataclass(frozen=True)
class CorporateAction:
    symbol: str
    ex_date: date
    cash_per_share: float = 0.0
    bonus_per_share: float = 0.0
    transfer_per_share: float = 0.0
    confirmed: bool = False
    sources: tuple[str, ...] = field(default_factory=tuple)

    @property
    def share_ratio(self) -> float:
        return float(self.bonus_per_share) + float(self.transfer_per_share)

    @property
    def is_noop(self) -> bool:
        return self.cash_per_share <= 0 and self.share_ratio <= 0


@dataclass(frozen=True)
class ActionResult:
    quantity_before: int
    quantity_after: int
    average_cost_before: float
    average_cost_after: float
    cash_gross: float
    tax: float
    shares_added: int
    fraction_dropped: float

    @property
    def cash_in(self) -> float:
        return self.cash_gross - self.tax


def dividend_tax_rate(holding_days: int | None) -> float:
    """差别化红利税（财税〔2015〕101 号）。持有天数未知按 20% 保守处理。"""
    if holding_days is None or holding_days <= 30:
        return 0.20
    if holding_days <= 365:
        return 0.10
    return 0.0


def apply_action(
    quantity: int,
    average_cost: float,
    action: CorporateAction,
    holding_days: int | None = None,
) -> ActionResult:
    if quantity <= 0:
        raise ValueError("持仓数量必须大于 0")
    if not action.confirmed:
        raise ValueError("未确认的公司行为不能调整持仓")
    if action.cash_per_share < 0 or action.share_ratio < 0:
        raise ValueError("公司行为比例不能为负")
    exact_added = quantity * action.share_ratio
    shares_added = int(math.floor(exact_added + 1e-9))
    fraction = max(0.0, exact_added - shares_added)
    rate = dividend_tax_rate(holding_days)
    cash_gross = round(quantity * action.cash_per_share, 2)
    bonus_shares = int(math.floor(quantity * action.bonus_per_share + 1e-9))
    tax = round((cash_gross + bonus_shares * PAR_VALUE) * rate, 2)
    new_quantity = quantity + shares_added
    new_cost = (average_cost * quantity - (cash_gross - tax)) / new_quantity
    return ActionResult(
        quantity_before=quantity,
        quantity_after=new_quantity,
        average_cost_before=average_cost,
        average_cost_after=new_cost,
        cash_gross=cash_gross,
        tax=tax,
        shares_added=shares_added,
        fraction_dropped=fraction,
    )


def ex_reference_price(prev_close: float, action: CorporateAction) -> float:
    if prev_close <= 0:
        return prev_close
    return (prev_close - action.cash_per_share) / (1.0 + action.share_ratio)


def action_from_row(row: dict[str, Any]) -> CorporateAction:
    import json

    ex = row["ex_date"]
    ex_date = ex if isinstance(ex, date) else date.fromisoformat(str(ex)[:10])
    sources_raw = row.get("sources_json") or "[]"
    try:
        sources = tuple(json.loads(sources_raw)) if isinstance(sources_raw, str) else ()
    except ValueError:
        sources = ()
    return CorporateAction(
        symbol=str(row["symbol"])[:6],
        ex_date=ex_date,
        cash_per_share=float(row.get("cash_per_share") or 0.0),
        bonus_per_share=float(row.get("bonus_per_share") or 0.0),
        transfer_per_share=float(row.get("transfer_per_share") or 0.0),
        confirmed=str(row.get("status")) == "CONFIRMED",
        sources=sources,
    )


def index_actions(rows: list[dict[str, Any]]) -> dict[tuple[str, date], CorporateAction]:
    out: dict[tuple[str, date], CorporateAction] = {}
    for row in rows:
        action = action_from_row(row)
        if not action.is_noop:
            out[(action.symbol, action.ex_date)] = action
    return out


def load_actions(
    fetch_all: Callable[[str, tuple[Any, ...]], list[dict[str, Any]]],
    start: str,
    end: str,
) -> list[dict[str, Any]]:
    return fetch_all(
        "SELECT symbol,ex_date,cash_per_share,bonus_per_share,transfer_per_share,status,"
        "sources_json FROM corporate_action_events WHERE ex_date BETWEEN ? AND ?",
        (start, end),
    )
