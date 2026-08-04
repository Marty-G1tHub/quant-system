from quant_system.constants import MarketRegime
from quant_system.strategy.market_regime import classify_regime


def test_halt_on_kill_switch() -> None:
    assert classify_regime({"kill_switch": True}).regime == MarketRegime.HALT


def test_risk_on() -> None:
    result = classify_regime(
        {
            "index_above_ma20_ratio": 1,
            "market_up_ratio": 0.75,
            "limit_down_count": 0,
            "market_volatility": 0.01,
        }
    )
    assert result.regime == MarketRegime.RISK_ON


def test_configurable_risk_thresholds() -> None:
    drawdown = classify_regime(
        {"system_drawdown": 0.08},
        max_drawdown_halt=0.08,
        consecutive_loss_limit=2,
    )
    assert drawdown.regime == MarketRegime.HALT

    losses = classify_regime(
        {
            "index_above_ma20_ratio": 1,
            "market_up_ratio": 0.75,
            "consecutive_loss_days": 2,
        },
        max_drawdown_halt=0.20,
        consecutive_loss_limit=2,
    )
    assert losses.regime == MarketRegime.RISK_OFF
    assert "系统连续亏损达到2日阈值" in losses.reasons

    pause = classify_regime({"loss_pause_active": True})
    assert pause.regime == MarketRegime.RISK_OFF
