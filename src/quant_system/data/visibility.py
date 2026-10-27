"""Point-in-time visibility rules for decisions and execution bars."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class VisibilityReason(StrEnum):
    VISIBLE = "VISIBLE"
    EVENT_AFTER_DECISION = "EVENT_AFTER_DECISION"
    RECEIVED_AFTER_DECISION = "RECEIVED_AFTER_DECISION"
    BAR_NOT_AVAILABLE_AT_SUBMIT = "BAR_NOT_AVAILABLE_AT_SUBMIT"
    BAR_USABLE_FOR_FILL = "BAR_USABLE_FOR_FILL"


@dataclass(frozen=True)
class VisibilityResult:
    visible: bool
    reason_code: str


def is_visible_at_decision(
    *,
    event_time: datetime,
    receive_time: datetime,
    decision_time: datetime,
) -> VisibilityResult:
    """14:25 (or any decision): both event and receive must be known by decision_time."""

    if event_time > decision_time:
        return VisibilityResult(False, VisibilityReason.EVENT_AFTER_DECISION.value)
    if receive_time > decision_time:
        return VisibilityResult(False, VisibilityReason.RECEIVED_AFTER_DECISION.value)
    return VisibilityResult(True, VisibilityReason.VISIBLE.value)


def is_bar_usable_for_execution_fill(
    *,
    bar_event_time: datetime,
    order_submitted_at: datetime,
) -> VisibilityResult:
    """Bar event_time is the bar *end* time.

    An order submitted at 14:30:00 must not fill against the bar that ends at
    14:30:00; the first usable 5-minute bar typically ends at 14:35:00.
    """

    if bar_event_time <= order_submitted_at:
        return VisibilityResult(False, VisibilityReason.BAR_NOT_AVAILABLE_AT_SUBMIT.value)
    return VisibilityResult(True, VisibilityReason.BAR_USABLE_FOR_FILL.value)
