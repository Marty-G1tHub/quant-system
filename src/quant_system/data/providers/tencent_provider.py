from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from quant_system.data.normalize import (
    add_metadata,
    exchange_of,
    normalize_symbol,
    numeric,
    volume_to_shares,
)
from quant_system.data.providers.base import DataProvider
from quant_system.data.sector_aggregation import (
    aggregate_sector_strength,
    sector_quote_coverage,
)
from quant_system.exceptions import DataProviderError, DataQualityError


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


class TencentProvider(DataProvider):
    """腾讯免登录逐笔快照降级源。

    该接口适合按候选代码小批量查询，不用于拉取全市场股票列表或历史数据。
    """

    name = "tencent"
    endpoint = "https://qt.gtimg.cn/q="

    DEFAULT_CORE_INDICES = (
        "sh000001",
        "sz399001",
        "sz399006",
        "sh000300",
        "sh000852",
    )

    @staticmethod
    def _market_symbol(symbol: str) -> str:
        code = normalize_symbol(symbol)
        return f"{exchange_of(code).lower()}{code}"

    def _request(self, symbols: list[str]) -> str:
        return self._request_market_codes([self._market_symbol(symbol) for symbol in symbols])

    def _request_market_codes(self, market_codes: list[str]) -> str:
        """Query explicit Tencent market codes.

        Explicit prefixes are required for indices because ``000001`` is both
        the Shanghai Composite index and a Shenzhen-listed stock code.
        """

        query = ",".join(market_codes)
        try:
            response = requests.get(
                self.endpoint + query,
                headers={"Referer": "https://gu.qq.com/", "User-Agent": "Mozilla/5.0"},
                timeout=15,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise DataProviderError(f"腾讯行情请求失败: {exc!r}") from exc
        return response.content.decode("gb18030", errors="strict")

    @staticmethod
    def _parse_line(line: str) -> dict[str, Any] | None:
        if '="' not in line:
            return None
        variable, payload_text = line.split('="', maxsplit=1)
        market_code = variable.strip().removeprefix("v_").lower()
        payload = payload_text.rsplit('"', maxsplit=1)[0]
        fields = payload.split("~")
        if len(fields) < 38 or not fields[2]:
            return None
        try:
            source_time = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(
                tzinfo=ZoneInfo("Asia/Shanghai")
            )
            amount_parts = fields[35].split("/")
            amount = float(amount_parts[2]) if len(amount_parts) >= 3 else None
            price = float(fields[3])
            prev_close = float(fields[4])
        except (ValueError, IndexError) as exc:
            raise DataQualityError(f"腾讯行情字段格式变化: {fields[:38]!r}") from exc
        return {
            "symbol": normalize_symbol(fields[2]),
            "market_code": market_code,
            "event_time": source_time.isoformat(timespec="seconds"),
            "trade_date": source_time.date(),
            "name": fields[1],
            "price": price,
            "prev_close": prev_close,
            "open": fields[5],
            "high": fields[33],
            "low": fields[34],
            # 腾讯成交量：主板/创业板为“手”，科创板为“股”；统一换算为“股”
            "volume": volume_to_shares(_float_or_none(fields[36]), amount, price, fields[2]),
            "amount": amount,
            "turnover": fields[38] if len(fields) > 38 else None,
            "pct_change": fields[32],
            "volume_ratio": fields[49] if len(fields) > 49 else None,
            "limit_up": fields[47] if len(fields) > 47 else None,
            "limit_down": fields[48] if len(fields) > 48 else None,
            "is_suspended": int(price <= 0 or prev_close <= 0),
        }

    def health_check(self) -> dict[str, Any]:
        frame = self.get_intraday_snapshot(["000001"])
        return {"provider": self.name, "ok": not frame.empty, "rows": len(frame)}

    def _snapshot_frame(self, symbols: list[str] | None, *, require_all: bool) -> pd.DataFrame:
        if not symbols:
            raise DataProviderError("腾讯降级源必须提供候选股票代码，不能拉取全市场快照")
        records: list[dict[str, Any]] = []
        normalized = list(dict.fromkeys(normalize_symbol(item) for item in symbols))
        for start in range(0, len(normalized), 60):
            text = self._request(normalized[start : start + 60])
            records.extend(
                record
                for line in text.splitlines()
                if (record := self._parse_line(line)) is not None
            )
        frame = pd.DataFrame(records)
        if frame.empty:
            raise DataQualityError("腾讯行情返回空数据")
        missing = set(normalized).difference(frame["symbol"].astype(str))
        if missing and require_all:
            raise DataQualityError(f"腾讯行情缺少股票: {sorted(missing)}")
        frame = numeric(
            frame,
            [
                "price",
                "prev_close",
                "open",
                "high",
                "low",
                "volume",
                "amount",
                "turnover",
                "pct_change",
                "volume_ratio",
                "limit_up",
                "limit_down",
            ],
        )
        return add_metadata(frame, self.name)

    def get_intraday_snapshot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        return self._snapshot_frame(symbols, require_all=True)

    def get_market_snapshot(self, symbols: list[str]) -> pd.DataFrame:
        """Return a best-effort full-market batch for coverage-based validation."""

        return self._snapshot_frame(symbols, require_all=False)

    def get_market_index_snapshot(self, market_codes: list[str] | None = None) -> pd.DataFrame:
        """Return source-timestamped snapshots for the configured core indices."""

        requested = list(dict.fromkeys(market_codes or self.DEFAULT_CORE_INDICES))
        invalid = [
            item
            for item in requested
            if len(item) != 8 or item[:2] not in {"sh", "sz", "bj"} or not item[2:].isdigit()
        ]
        if invalid:
            raise DataProviderError(f"腾讯指数代码必须带交易所前缀: {invalid}")
        records: list[dict[str, Any]] = []
        for start in range(0, len(requested), 60):
            text = self._request_market_codes(requested[start : start + 60])
            records.extend(
                record
                for line in text.splitlines()
                if (record := self._parse_line(line)) is not None
            )
        frame = pd.DataFrame(records)
        if frame.empty:
            raise DataQualityError("腾讯核心指数行情返回空数据")
        received = set(frame["market_code"].astype(str))
        missing = set(requested).difference(received)
        if missing:
            raise DataQualityError(f"腾讯核心指数行情缺失: {sorted(missing)}")
        frame = numeric(
            frame,
            [
                "price",
                "prev_close",
                "open",
                "high",
                "low",
                "volume",
                "amount",
                "pct_change",
            ],
        )
        return add_metadata(frame, self.name)

    def get_sector_mapping(self, as_of: date | None = None) -> pd.DataFrame:
        del as_of
        return self._unsupported("get_sector_mapping")

    @staticmethod
    def _unsupported(method: str) -> pd.DataFrame:
        raise DataProviderError(f"腾讯降级源不支持 {method}")

    def get_trade_calendar(self, start: date, end: date) -> pd.DataFrame:
        return self._unsupported("get_trade_calendar")

    def get_stock_universe(self) -> pd.DataFrame:
        return self._unsupported("get_stock_universe")

    def get_stock_basic(self) -> pd.DataFrame:
        return self._unsupported("get_stock_basic")

    def get_daily_bars(self, symbol: str, start: date, end: date, adjust: str = "") -> pd.DataFrame:
        return self._unsupported("get_daily_bars")

    def get_index_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        return self._unsupported("get_index_bars")

    def get_limit_up_pool(self, trade_date: date) -> pd.DataFrame:
        return self._unsupported("get_limit_up_pool")

    def get_sector_strength(
        self,
        mapping: pd.DataFrame | None = None,
        *,
        expected_trade_date: date | None = None,
        min_quote_coverage: float = 0.8,
        min_constituents: int = 3,
    ) -> pd.DataFrame:
        if mapping is None or mapping.empty:
            raise DataProviderError("腾讯本地行业聚合需要股票行业映射")
        snapshots = self._snapshot_frame(mapping["symbol"].astype(str).tolist(), require_all=False)
        if expected_trade_date is not None:
            snapshots = snapshots[snapshots["trade_date"] == expected_trade_date]
            if snapshots.empty:
                raise DataQualityError(f"腾讯行业聚合没有 {expected_trade_date.isoformat()} 的行情")
        coverage = sector_quote_coverage(mapping, snapshots)
        if coverage < min_quote_coverage:
            raise DataQualityError(
                f"腾讯行业聚合行情覆盖率 {coverage:.2%} 低于阈值 {min_quote_coverage:.2%}"
            )
        result = aggregate_sector_strength(
            mapping,
            snapshots,
            min_constituents=min_constituents,
        )
        return add_metadata(result, "tencent_local_aggregate")
