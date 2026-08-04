from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

import pandas as pd

from quant_system.exceptions import BacktestCapabilityError

REQUIRED_COLUMNS = {
    "symbol",
    "trade_date",
    "event_time",
    "receive_time",
    "session_phase",
    "validation_status",
    "raw_price",
    "source",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "previous_close",
}


@dataclass(frozen=True)
class IntradayCoverageReport:
    expected_symbol_days: int
    covered_signal_points: int
    covered_entry_windows: int
    covered_next_day_exits: int
    fully_covered_symbol_days: int
    coverage_ratio: float
    reason_codes: tuple[str, ...]

    @property
    def acceptable(self) -> bool:
        return not self.reason_codes


def assess_intraday_coverage(
    minute_bars: pd.DataFrame,
    expected_symbol_days: pd.DataFrame,
    *,
    minimum_ratio: float,
    signal_time: time = time(14, 25),
    entry_time: time = time(14, 30),
    maximum_signal_lag_minutes: int = 2,
) -> IntradayCoverageReport:
    """Assess whether the source can reproduce the live signal/buy/next-day-exit clock."""

    missing = sorted(REQUIRED_COLUMNS.difference(minute_bars.columns))
    if missing:
        raise BacktestCapabilityError("INTRADAY_MISSING_COLUMNS:" + ",".join(missing))
    pairs = expected_symbol_days[["symbol", "trade_date"]].copy()
    pairs["symbol"] = pairs["symbol"].astype(str)
    pairs["trade_date"] = pd.to_datetime(pairs["trade_date"], errors="raise").dt.date
    pairs = pairs.drop_duplicates().sort_values(["trade_date", "symbol"])
    expected = len(pairs)
    if expected == 0:
        raise BacktestCapabilityError("INTRADAY_EXPECTED_UNIVERSE_EMPTY")

    bars = minute_bars.copy()
    bars["symbol"] = bars["symbol"].astype(str)
    bars["trade_date"] = pd.to_datetime(bars["trade_date"], errors="raise").dt.date
    bars["event_time"] = pd.to_datetime(bars["event_time"], errors="raise")
    bars["receive_time"] = pd.to_datetime(bars["receive_time"], errors="raise")
    bars = bars[
        (bars["validation_status"] == "VALID")
        & bars["raw_price"].astype(bool)
        & (bars["receive_time"] >= bars["event_time"])
    ].copy()
    bars["event_clock"] = bars["event_time"].dt.time
    bars["receive_clock"] = bars["receive_time"].dt.time
    lower_signal = time(signal_time.hour, max(0, signal_time.minute - maximum_signal_lag_minutes))

    signal_pairs = _pair_set(
        bars[
            (bars["event_clock"] >= lower_signal)
            & (bars["event_clock"] <= signal_time)
            & (bars["receive_clock"] <= signal_time)
        ]
    )
    entry_pairs = _pair_set(
        bars[(bars["event_clock"] > entry_time) & (bars["event_clock"] <= time(14, 45))]
    )
    exit_pairs = _pair_set(
        bars[
            (bars["session_phase"] == "OPEN_AUCTION")
            | ((bars["event_clock"] >= time(9, 30)) & (bars["event_clock"] <= time(10, 0)))
        ]
    )
    open_dates = sorted(set(pairs["trade_date"]).union(set(bars["trade_date"])))
    next_date = {value: open_dates[index + 1] for index, value in enumerate(open_dates[:-1])}
    fully_covered = 0
    signal_covered = 0
    entry_covered = 0
    exit_covered = 0
    for row in pairs.itertuples(index=False):
        pair = (str(row.symbol), row.trade_date)
        has_signal = pair in signal_pairs
        has_entry = pair in entry_pairs
        following = next_date.get(row.trade_date)
        has_exit = following is not None and (str(row.symbol), following) in exit_pairs
        signal_covered += int(has_signal)
        entry_covered += int(has_entry)
        exit_covered += int(has_exit)
        fully_covered += int(has_signal and has_entry and has_exit)
    ratio = fully_covered / expected
    reasons: list[str] = []
    if ratio < minimum_ratio:
        reasons.append("INTRADAY_COVERAGE_BELOW_THRESHOLD")
    if signal_covered < expected:
        reasons.append("MISSING_1425_POINT_IN_TIME_DATA")
    if entry_covered < expected:
        reasons.append("MISSING_1430_EXECUTION_DATA")
    if exit_covered < expected:
        reasons.append("MISSING_NEXT_DAY_EXIT_DATA")
    return IntradayCoverageReport(
        expected,
        signal_covered,
        entry_covered,
        exit_covered,
        fully_covered,
        ratio,
        tuple(reasons),
    )


def require_intraday_coverage(
    minute_bars: pd.DataFrame,
    expected_symbol_days: pd.DataFrame,
    *,
    minimum_ratio: float,
) -> IntradayCoverageReport:
    report = assess_intraday_coverage(
        minute_bars,
        expected_symbol_days,
        minimum_ratio=minimum_ratio,
    )
    if not report.acceptable:
        raise BacktestCapabilityError(
            ";".join(report.reason_codes)
            + f";coverage={report.coverage_ratio:.4f};required={minimum_ratio:.4f}"
        )
    return report


def _pair_set(frame: pd.DataFrame) -> set[tuple[str, date]]:
    return {
        (str(row.symbol), row.trade_date)
        for row in frame[["symbol", "trade_date"]].drop_duplicates().itertuples(index=False)
    }
