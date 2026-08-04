from __future__ import annotations

import pandas as pd

from quant_system.data.normalize import numeric, require_columns
from quant_system.exceptions import DataQualityError


def sector_quote_coverage(mapping: pd.DataFrame, snapshots: pd.DataFrame) -> float:
    """Return the share of mapped stocks represented by a usable quote."""

    require_columns(mapping, {"symbol", "sector_code"}, "行业映射")
    require_columns(snapshots, {"symbol", "price", "pct_change"}, "行业聚合行情")
    mapped = set(mapping["symbol"].astype(str))
    usable = snapshots.copy()
    usable = numeric(usable, ["price", "pct_change"])
    usable = usable[(usable["price"] > 0) & usable["pct_change"].notna()]
    quoted = set(usable["symbol"].astype(str))
    return len(mapped.intersection(quoted)) / len(mapped) if mapped else 0.0


def aggregate_sector_strength(
    mapping: pd.DataFrame,
    snapshots: pd.DataFrame,
    *,
    min_constituents: int = 3,
) -> pd.DataFrame:
    """Aggregate stock quotes into explainable, classification-consistent sectors.

    The sector return is the median constituent return.  This is deliberately
    disclosed as a local proxy and is not presented as an exchange sector index.
    """

    if min_constituents <= 0:
        raise ValueError("min_constituents 必须大于 0")
    require_columns(
        mapping,
        {"symbol", "sector_code", "sector_name", "sector_type"},
        "行业映射",
    )
    require_columns(
        snapshots,
        {"symbol", "price", "pct_change", "limit_up", "is_suspended"},
        "行业聚合行情",
    )
    links = mapping[["symbol", "sector_code", "sector_name", "sector_type"]].copy()
    links["symbol"] = links["symbol"].astype(str)
    links = links.drop_duplicates(["symbol", "sector_code"])
    constituent_counts = links.groupby("sector_code")["symbol"].nunique()

    quotes = numeric(snapshots, ["price", "pct_change", "limit_up", "is_suspended"])
    quotes["symbol"] = quotes["symbol"].astype(str)
    quotes = quotes[
        (quotes["price"] > 0)
        & quotes["pct_change"].notna()
        & (quotes["is_suspended"].fillna(0) == 0)
    ].drop_duplicates("symbol", keep="last")
    joined = links.merge(
        quotes[["symbol", "price", "pct_change", "limit_up"]],
        on="symbol",
        how="inner",
    )
    if joined.empty:
        raise DataQualityError("行业映射与可用行情没有交集")

    rows: list[dict[str, object]] = []
    for sector_code, group in joined.groupby("sector_code", sort=True):
        quoted_count = int(group["symbol"].nunique())
        if quoted_count < min_constituents:
            continue
        total_count = int(constituent_counts.loc[sector_code])
        at_limit = group["limit_up"].notna() & (group["limit_up"] > 0)
        at_limit &= group["price"] >= group["limit_up"] - 0.001
        rows.append(
            {
                "sector_code": sector_code,
                "sector_name": str(group["sector_name"].iloc[0]),
                "sector_type": str(group["sector_type"].iloc[0]),
                "change_pct": float(group["pct_change"].median()),
                "up_count": int((group["pct_change"] > 0).sum()),
                "down_count": int((group["pct_change"] < 0).sum()),
                "limit_up_count": int(at_limit.sum()),
                "constituent_count": total_count,
                "quote_coverage": quoted_count / total_count if total_count else 0.0,
                "aggregation_method": "median_constituent_return",
            }
        )
    result = pd.DataFrame(rows)
    if result.empty:
        raise DataQualityError(f"没有行业达到最小有效成分股数量 {min_constituents}")
    return result
