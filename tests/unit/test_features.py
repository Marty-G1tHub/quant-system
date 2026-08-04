from datetime import date, timedelta

import numpy as np
import pandas as pd

from quant_system.features import compute_features


def bars(rows: int = 30) -> pd.DataFrame:
    close = np.linspace(10, 13, rows)
    return pd.DataFrame(
        {
            "symbol": ["600000"] * rows,
            "trade_date": [date(2026, 1, 1) + timedelta(days=index) for index in range(rows)],
            "open": close - 0.05,
            "high": close + 0.1,
            "low": close - 0.1,
            "close": close,
            "volume": np.linspace(1_000_000, 2_000_000, rows),
            "amount": np.linspace(20_000_000, 40_000_000, rows),
            "pct_change": pd.Series(close).pct_change(fill_method=None).fillna(0) * 100,
        }
    )


def test_features_do_not_backfill_future() -> None:
    result = compute_features(bars())
    assert pd.isna(result.iloc[0]["ma20"])
    assert pd.notna(result.iloc[-1]["ma20"])
    assert result.iloc[-1]["return_20d"] > 0
    assert result.iloc[-1]["atr14"] > 0


def test_short_sample_is_explicit_nan() -> None:
    result = compute_features(bars(5))
    assert result["ma20"].isna().all()
    assert result["volatility20"].isna().all()


def test_appending_future_rows_cannot_change_existing_features() -> None:
    original = bars(30)
    extended = pd.concat(
        [
            original,
            pd.DataFrame(
                {
                    "symbol": ["600000"],
                    "trade_date": [date(2099, 1, 1)],
                    "open": [9999.0],
                    "high": [9999.0],
                    "low": [9999.0],
                    "close": [9999.0],
                    "volume": [9999.0],
                    "amount": [9999.0],
                    "pct_change": [9999.0],
                }
            ),
        ],
        ignore_index=True,
    )

    baseline = compute_features(original)
    with_future = compute_features(extended).iloc[: len(original)]

    pd.testing.assert_frame_equal(
        baseline.reset_index(drop=True),
        with_future.reset_index(drop=True),
        check_dtype=False,
    )
