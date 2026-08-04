from __future__ import annotations

import pytest
from pydantic import ValidationError

from quant_system.settings import DataSettings, load_settings


def test_data_settings_reject_unknown_provider() -> None:
    settings = load_settings()
    value = dict(settings.data)
    value["fallback_providers"] = ["invented"]

    with pytest.raises(ValidationError, match="不支持的数据源"):
        DataSettings.model_validate(value)


def test_copilot_configuration_cannot_receive_execution_authority() -> None:
    settings = load_settings()

    assert settings.copilot.advisory_only is True
    assert settings.copilot.execution_authority == "NONE"
    assert settings.copilot.requires_human_confirmation is True


def test_backtest_mode_cannot_enable_implicit_fallback() -> None:
    settings = load_settings()

    assert settings.backtest.mode == "DAILY_PROXY"
    assert settings.backtest.allow_mode_fallback is False
    assert settings.backtest.queue_model == "CONSERVATIVE"
