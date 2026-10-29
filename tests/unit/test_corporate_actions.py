"""除权除息对持仓的影响：纯函数、DAILY_PROXY 回测、PaperBroker。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from quant_system.backtest import run_daily_proxy_backtest
from quant_system.broker.paper import PaperBroker
from quant_system.clock import today
from quant_system.data.corporate_actions import (
    CorporateAction,
    apply_action,
    dividend_tax_rate,
    ex_reference_price,
)
from quant_system.database import Database

sys.path.insert(0, str(Path(__file__).parent))
from test_backtest_engine import _bars, _strategy  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
RISK = {"minimum_available_cash": 0.0, "minimum_order_value": 100.0}


def _action(**kw: object) -> CorporateAction:
    base = {"symbol": "600001", "ex_date": date(2026, 6, 1), "confirmed": True}
    base.update(kw)
    return CorporateAction(**base)  # type: ignore[arg-type]


def test_tax_rate_tiers() -> None:
    assert dividend_tax_rate(None) == 0.20
    assert dividend_tax_rate(5) == 0.20
    assert dividend_tax_rate(30) == 0.20
    assert dividend_tax_rate(31) == 0.10
    assert dividend_tax_rate(365) == 0.10
    assert dividend_tax_rate(366) == 0.0


def test_cash_dividend_goes_to_cash_and_lowers_cost() -> None:
    result = apply_action(1000, 10.0, _action(cash_per_share=0.5), holding_days=400)
    assert result.quantity_after == 1000
    assert result.cash_gross == 500.0 and result.tax == 0.0 and result.cash_in == 500.0
    assert result.average_cost_after == pytest.approx(9.5)


def test_short_holding_dividend_is_taxed_20pct() -> None:
    result = apply_action(1000, 10.0, _action(cash_per_share=0.5), holding_days=3)
    assert result.tax == 100.0 and result.cash_in == 400.0
    assert result.average_cost_after == pytest.approx(9.6)


def test_bonus_and_transfer_raise_quantity_and_keep_total_cost() -> None:
    # 10 送 2 转 3 派 1 元（每股 0.2/0.3/0.1），持有 > 1 年免税
    action = _action(cash_per_share=0.1, bonus_per_share=0.2, transfer_per_share=0.3)
    result = apply_action(1000, 15.0, action, holding_days=400)
    assert result.shares_added == 500 and result.quantity_after == 1500
    assert result.cash_in == 100.0
    assert result.average_cost_after * 1500 == pytest.approx(15.0 * 1000 - 100.0)


def test_bonus_shares_taxed_on_par_value_transfer_not() -> None:
    bonus = apply_action(1000, 10.0, _action(bonus_per_share=0.1), holding_days=10)
    transfer = apply_action(1000, 10.0, _action(transfer_per_share=0.1), holding_days=10)
    assert bonus.tax == pytest.approx(100 * 1.0 * 0.20)
    assert transfer.tax == 0.0


def test_fractional_shares_are_floored_and_reported() -> None:
    result = apply_action(333, 10.0, _action(transfer_per_share=0.3), holding_days=400)
    assert result.shares_added == 99
    assert result.fraction_dropped == pytest.approx(0.9)


def test_unconfirmed_action_cannot_adjust() -> None:
    with pytest.raises(ValueError):
        apply_action(100, 10.0, _action(cash_per_share=0.1, confirmed=False))


def test_ex_reference_price() -> None:
    action = _action(cash_per_share=0.5, transfer_per_share=0.5)
    assert ex_reference_price(15.5, action) == pytest.approx(10.0)


def _event(ex: date, status: str, **kw: float) -> dict[str, object]:
    return {
        "symbol": "600001",
        "ex_date": ex.isoformat(),
        "cash_per_share": kw.get("cash", 0.0),
        "bonus_per_share": kw.get("bonus", 0.0),
        "transfer_per_share": kw.get("transfer", 0.0),
        "status": status,
        "sources_json": '["ftshare","eastmoney"]',
    }


def _ex_day() -> date:
    return sorted(_bars()["trade_date"].unique())[27]


def test_backtest_applies_confirmed_action_on_ex_date(tmp_path: Path) -> None:
    base = run_daily_proxy_backtest(
        _bars(), tmp_path / "a", 100_000.0, strategy_config=_strategy(), risk_config=RISK
    )
    adjusted = run_daily_proxy_backtest(
        _bars(),
        tmp_path / "b",
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        corporate_actions=[_event(_ex_day(), "CONFIRMED", cash=0.2, transfer=0.5)],
    )
    assert adjusted["corporate_actions_applied"] == 1
    assert adjusted["corporate_action_warnings"] == 0
    trades_a = pd.read_csv(tmp_path / "a" / "trades.csv")
    trades_b = pd.read_csv(tmp_path / "b" / "trades.csv")
    qty = int(trades_a["quantity"].iloc[0])
    assert int(trades_b["quantity"].iloc[0]) == qty + qty // 2
    applied = pd.read_csv(tmp_path / "b" / "corporate_actions_applied.csv")
    assert applied["cash_in"].iloc[0] == pytest.approx(round(qty * 0.2, 2) * 0.8)
    assert base["corporate_action_adjusted"] is False


def test_backtest_unconfirmed_action_only_warns(tmp_path: Path) -> None:
    base = run_daily_proxy_backtest(
        _bars(), tmp_path / "a", 100_000.0, strategy_config=_strategy(), risk_config=RISK
    )
    warned = run_daily_proxy_backtest(
        _bars(),
        tmp_path / "b",
        100_000.0,
        strategy_config=_strategy(),
        risk_config=RISK,
        corporate_actions=[_event(_ex_day(), "UNCONFIRMED", cash=0.2, transfer=0.5)],
    )
    assert warned["corporate_actions_applied"] == 0
    assert warned["corporate_action_warnings"] == 1
    assert warned["total_return"] == pytest.approx(base["total_return"])


def _broker(tmp_path: Path) -> tuple[Database, PaperBroker]:
    database = Database(tmp_path / "ca.db")
    database.initialize(MIGRATIONS)
    broker = PaperBroker(database, {"exclude_st": False}, 1_000_000)
    broker.connect()
    database.execute(
        "INSERT INTO positions(symbol,quantity,sellable_quantity,average_cost,market_price,"
        "market_value,unrealized_pnl,last_buy_date,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            "600001",
            1000,
            1000,
            15.0,
            15.0,
            15000.0,
            0.0,
            (today() - timedelta(days=400)).isoformat(),
            "x",
        ),
    )
    return database, broker


def _insert_event(database: Database, ex: date, status: str) -> None:
    database.execute(
        "INSERT INTO corporate_action_events(symbol,ex_date,cash_per_share,bonus_per_share,"
        "transfer_per_share,status,sources_json,fetched_at,record_hash,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        ("600001", ex.isoformat(), 0.1, 0.2, 0.3, status, "[]", "x", "h", "x"),
    )


def test_paper_broker_applies_confirmed_once(tmp_path: Path) -> None:
    database, broker = _broker(tmp_path)
    _insert_event(database, today(), "CONFIRMED")
    cash_before = broker._cash()
    first = broker.apply_corporate_actions()
    assert len(first["applied"]) == 1
    position = database.fetch_one("SELECT * FROM positions WHERE symbol='600001'")
    assert position["quantity"] == 1500 and position["sellable_quantity"] == 1500
    assert position["average_cost"] * 1500 == pytest.approx(15000.0 - 100.0)
    assert broker._cash() == pytest.approx(cash_before + 100.0)
    # 幂等：再跑一次（含 sync_account）不重复入账
    assert broker.apply_corporate_actions()["applied"] == []
    broker.sync_account()
    assert database.fetch_one("SELECT quantity FROM positions")["quantity"] == 1500
    assert broker._cash() == pytest.approx(cash_before + 100.0)


def test_paper_broker_unconfirmed_only_warns(tmp_path: Path) -> None:
    database, broker = _broker(tmp_path)
    _insert_event(database, today(), "UNCONFIRMED")
    result = broker.apply_corporate_actions()
    assert result["applied"] == [] and len(result["warnings"]) == 1
    assert database.fetch_one("SELECT quantity FROM positions")["quantity"] == 1000
    broker.apply_corporate_actions()
    count = database.fetch_one(
        "SELECT COUNT(*) AS n FROM data_quality_events WHERE check_name='CORPORATE_ACTION_UNCONFIRMED'"
    )
    assert count["n"] == 1


def test_paper_broker_skips_event_before_last_buy(tmp_path: Path) -> None:
    database, broker = _broker(tmp_path)
    _insert_event(database, today() - timedelta(days=500), "CONFIRMED")
    assert broker.apply_corporate_actions()["applied"] == []
