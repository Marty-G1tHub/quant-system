from __future__ import annotations

import pandas as pd
import pytest

from quant_system.data.sector_aggregation import (
    aggregate_sector_strength,
    sector_quote_coverage,
)
from quant_system.exceptions import DataQualityError


def _mapping() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": ["000001", "000002", "000003", "000004"],
            "sector_code": ["CSRC_J66"] * 4,
            "sector_name": ["货币金融服务"] * 4,
            "sector_type": ["industry"] * 4,
        }
    )


def _snapshots() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": ["000001", "000002", "000003", "000004"],
            "price": [11.0, 12.0, 9.0, 10.0],
            "pct_change": [1.0, 2.0, -1.0, 0.0],
            "limit_up": [11.0, 13.0, 11.0, 11.0],
            "is_suspended": [0, 0, 0, 0],
        }
    )


def test_local_sector_aggregation_is_explainable() -> None:
    result = aggregate_sector_strength(_mapping(), _snapshots(), min_constituents=3)

    row = result.iloc[0]
    assert row["change_pct"] == 0.5
    assert row["up_count"] == 2
    assert row["down_count"] == 1
    assert row["limit_up_count"] == 1
    assert row["constituent_count"] == 4
    assert row["quote_coverage"] == 1.0
    assert row["aggregation_method"] == "median_constituent_return"


def test_sector_quote_coverage_excludes_missing_quotes() -> None:
    assert sector_quote_coverage(_mapping(), _snapshots().iloc[:3]) == 0.75


def test_sector_aggregation_rejects_too_few_constituents() -> None:
    with pytest.raises(DataQualityError, match="最小有效成分股"):
        aggregate_sector_strength(_mapping(), _snapshots().iloc[:2], min_constituents=3)
