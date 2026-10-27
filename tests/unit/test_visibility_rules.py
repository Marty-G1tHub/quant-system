from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from quant_system.data.visibility import (
    is_bar_usable_for_execution_fill,
    is_visible_at_decision,
)

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "visibility"


def _load(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "filename",
    [
        "decision_1425_receive_before.json",
        "decision_1425_receive_after.json",
    ],
)
def test_decision_visibility_fixtures(filename: str) -> None:
    payload = _load(filename)
    result = is_visible_at_decision(
        event_time=datetime.fromisoformat(payload["event_time"]),
        receive_time=datetime.fromisoformat(payload["receive_time"]),
        decision_time=datetime.fromisoformat(payload["decision_time"]),
    )
    assert result.visible is payload["expected_visible"]
    assert result.reason_code == payload["expected_reason"]


@pytest.mark.parametrize(
    "filename",
    [
        "execution_1430_bar_ending_1430.json",
        "execution_1430_first_usable_1435.json",
    ],
)
def test_execution_bar_usability_fixtures(filename: str) -> None:
    payload = _load(filename)
    result = is_bar_usable_for_execution_fill(
        bar_event_time=datetime.fromisoformat(payload["bar_event_time"]),
        order_submitted_at=datetime.fromisoformat(payload["order_submitted_at"]),
    )
    assert result.visible is payload["expected_usable"]
    assert result.reason_code == payload["expected_reason"]
