import pandas as pd

from quant_system.data.bar_audit import audit_daily_bars


def _row(symbol: str, day: str, close: float, volume: float = 100_000, amount: float | None = None):
    return {
        "symbol": symbol,
        "trade_date": day,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": volume,
        "amount": amount if amount is not None else close * volume,
    }


def test_audit_flags_known_problems() -> None:
    bars = pd.DataFrame(
        [
            _row("000001", "2026-07-01", 10.0),
            _row("000001", "2026-07-02", 10.0),
            _row("000001", "2026-07-02", 10.0),  # 重复键
            _row("000002", "2026-07-01", 10.0),
            _row("000002", "2026-07-02", 5.0),  # 未复权除权/脏数据跳变
            _row("000003", "2026-07-01", 10.0, volume=1000, amount=1000 * 10.0 * 100),  # 手/股错配
        ]
    )
    report = audit_daily_bars(bars)
    assert "duplicate_key" in report.issues
    assert "close_jump_beyond_limit_unadjusted_or_dirty" in report.issues
    assert "volume_unit_mismatch" in report.issues
    assert report.sparse_symbols == 3


def test_audit_clean_data() -> None:
    bars = pd.DataFrame([_row("600000", f"2026-07-0{i}", 10.0 + i * 0.1) for i in range(1, 6)])
    assert audit_daily_bars(bars).issues == {}
