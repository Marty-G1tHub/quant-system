"""ST 硬规则（Marty 2026-10-29）：ST/*ST/退市整理/状态未知 不买；持仓变 ST 可卖不可加。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from quant_system.broker.base import OrderRequest
from quant_system.broker.paper import PaperBroker
from quant_system.clock import today
from quant_system.constants import MarketRegime, Side
from quant_system.database import Database
from quant_system.risk.engine import RiskEngine
from quant_system.settings import load_settings
from quant_system.strategy.st_rule import (
    classify_st,
    entry_block_reason,
    lookup_st_status,
    name_marks_st,
)
from quant_system.strategy.tail_limit import TailLimitStrategy

MIGRATIONS = Path(__file__).parents[2] / "migrations"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ST中天", True),
        ("*ST海伦", True),
        ("S*ST前锋", True),
        ("退市海越", True),
        ("海越退", True),
        ("st测试", True),
        ("平安银行", False),
        (None, False),
    ],
)
def test_name_marks_st(name: object, expected: bool) -> None:
    assert name_marks_st(name) is expected


def test_classify_st_unknown_counts_as_blocked() -> None:
    assert classify_st("平安银行", 0, 1) == "NOT_ST"
    assert classify_st("平安银行", 1, 1) == "ST"
    assert classify_st("平安银行", None, None) == "UNKNOWN"
    assert classify_st("平安银行", float("nan"), None) == "UNKNOWN"
    assert classify_st("平安银行", 0, 0) == "UNKNOWN"
    assert classify_st("*ST某某", 0, 1) == "ST"
    assert entry_block_reason("ST") == "ST_BLOCKED"
    assert entry_block_reason("UNKNOWN") == "ST_STATUS_UNKNOWN"
    assert entry_block_reason("NOT_ST") is None
    assert entry_block_reason("ST", exclude_st=False) is None


def _strategy_inputs(name: str, is_st: object) -> tuple[pd.DataFrame, pd.DataFrame]:
    snapshots = pd.DataFrame(
        [
            {
                "symbol": "002879",
                "name": name,
                "price": 18.05,
                "prev_close": 16.41,
                "high": 18.05,
                "low": 16.50,
                "amount": 500_000_000,
                "turnover": 10,
                "pct_change": 9.99,
                "is_suspended": 0,
                "event_time": datetime.now().astimezone().isoformat(),
                "data_source": "fixture",
            }
        ]
    )
    features = pd.DataFrame(
        [
            {
                "symbol": "002879",
                "return_20d": 0.2,
                "ma20": 15.0,
                "volatility20": 0.3,
                "max_drawdown20": -0.05,
                "gap": 0.02,
                "listing_trading_days": 100,
                "status": "active",
                "is_st": is_st,
            }
        ]
    )
    return snapshots, features


@pytest.mark.parametrize(
    ("name", "is_st", "exclude_st", "expected"),
    [
        ("长缆科技", 0, True, 1),
        ("长缆科技", 1, True, 0),
        ("*ST长缆", 0, True, 0),
        ("长缆退", 0, True, 0),
        ("长缆科技", None, True, 0),  # 未知按 ST
        ("长缆科技", 1, False, 1),  # 显式关闭规则时才放行
    ],
)
def test_tail_limit_strategy_applies_st_rule(
    name: str, is_st: object, exclude_st: bool, expected: int
) -> None:
    config = {**load_settings().strategy, "minimum_score": 0, "exclude_st": exclude_st}
    snapshots, features = _strategy_inputs(name, is_st)
    result = TailLimitStrategy(config).select(snapshots, features, MarketRegime.NEUTRAL)
    assert len(result) == expected


def test_default_settings_enable_exclude_st() -> None:
    settings = load_settings()
    assert settings.strategy["exclude_st"] is True
    assert settings.risk["exclude_st"] is True
    assert settings.broker["paper"]["exclude_st"] is True


def _database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "st.db")
    database.initialize(MIGRATIONS)
    return database


def _basic(database: Database, symbol: str, name: str, is_st: int) -> None:
    database.execute(
        "INSERT INTO stock_basic(symbol,name,exchange,list_date,security_type,status,is_st,"
        "data_source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (symbol, name, "SH", "2010-01-01", "stock", "active", is_st, "test", "2026-01-01"),
    )


def test_lookup_prefers_point_in_time_universe(tmp_path: Path) -> None:
    database = _database(tmp_path)
    _basic(database, "600010", "测试一", 0)
    database.execute(
        "INSERT INTO universe_daily(trade_date,symbol,is_listed,is_tradable,is_st,is_suspended,"
        "st_known,halt_known,board,limit_rule_version,source,effective_at,fetched_at,record_hash,reason_codes_json,"
        "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2026-10-28", "600010", 1, 1, 1, 0, 1, 1, "MAIN", "MAIN", "t", "x", "x", "h", "[]", "x"),
    )
    assert lookup_st_status(database.fetch_one, "600010", "2026-10-28")[0] == "ST"
    assert lookup_st_status(database.fetch_one, "600010", "2026-10-27") == (
        "NOT_ST",
        "stock_basic",
    )
    assert lookup_st_status(database.fetch_one, "600099", "2026-10-28") == ("UNKNOWN", "missing")


def _risk(side: Side, st_status: str | None) -> list[str]:
    config = {**load_settings().risk, "position": load_settings().strategy["position"]}
    moment = datetime.now().astimezone()
    decision = RiskEngine.evaluate_constraints(
        config,
        side,
        100,
        10.0,
        {"cash": 1_000_000, "equity": 1_000_000},
        MarketRegime.NEUTRAL,
        moment,
        moment,
        available_quantity=100,
        st_status=st_status,
    )
    return decision.reasons


def test_risk_constraints_block_st_buy_but_allow_sell() -> None:
    assert any(reason.startswith("ST_BLOCKED") for reason in _risk(Side.BUY, "ST"))
    assert any(reason.startswith("ST_STATUS_UNKNOWN") for reason in _risk(Side.BUY, "UNKNOWN"))
    assert not any(reason.startswith("ST_") for reason in _risk(Side.BUY, "NOT_ST"))
    assert not any(reason.startswith("ST_") for reason in _risk(Side.SELL, "ST"))


PAPER = {
    "commission_rate": 0.0003,
    "minimum_commission": 5.0,
    "stamp_tax_rate_sell": 0.0005,
    "transfer_fee_rate": 0.00001,
    "slippage_rate": 0.0,
    "partial_fill_ratio": 1.0,
    "reject_buy_at_limit": True,
    "reject_sell_at_limit": True,
}


def test_paper_broker_rejects_st_and_unknown_buys_but_allows_selling_holding(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    _basic(database, "600010", "ST测试", 1)
    broker = PaperBroker(database, PAPER, 1_000_000)
    broker.connect()
    st_buy = broker.place_order(OrderRequest("b1", None, "600010", Side.BUY, 100, 10.0))
    assert st_buy["status"] == "REJECTED" and "ST_BLOCKED" in st_buy["message"]
    unknown = broker.place_order(OrderRequest("b2", None, "600099", Side.BUY, 100, 10.0))
    assert unknown["status"] == "REJECTED" and "ST_STATUS_UNKNOWN" in unknown["message"]
    # 已有持仓变 ST：可卖
    database.execute(
        "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,"
        "market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("600010", 100, 100, 10.0, 10.0, 1000.0, 0.0, today().isoformat(), "x"),
    )
    sell = broker.place_order(OrderRequest("s1", None, "600010", Side.SELL, 100, 10.0))
    assert sell["status"] == "FILLED"
    # 关闭规则才允许买
    relaxed = PaperBroker(database, {**PAPER, "exclude_st": False}, 1_000_000)
    relaxed.connect()
    assert (
        relaxed.place_order(OrderRequest("b3", None, "600010", Side.BUY, 100, 10.0))["status"]
        == "FILLED"
    )
