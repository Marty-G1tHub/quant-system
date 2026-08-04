from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from quant_system.data.normalize import normalize_symbol, numeric, require_columns
from quant_system.data.providers.minute_base import MinuteDataProvider
from quant_system.exceptions import DataProviderError, DataQualityError

INTERVAL_SCALE = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}
MAX_DATA_LEN = 1970
JSONP_PATTERN = re.compile(r"var\s+_m=\((.*)\)\s*;?\s*$", re.DOTALL)


class SinaMinuteProvider(MinuteDataProvider):
    """Recent unadjusted minute OHLCV from Sina's public K-line endpoint."""

    name = "sina_minute"
    endpoint = (
        "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_m=/" "CN_MarketDataService.getKLineData"
    )

    def __init__(self, timeout_seconds: float = 15.0, data_len: int = MAX_DATA_LEN) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        if not 1 <= data_len <= MAX_DATA_LEN:
            raise ValueError(f"data_len 必须在 1..{MAX_DATA_LEN} 之间")
        self.timeout_seconds = timeout_seconds
        self.data_len = data_len

    @staticmethod
    def _market_symbol(symbol: str) -> str:
        code = normalize_symbol(symbol)
        if code.startswith("6"):
            return "sh" + code
        if code.startswith(("0", "3")):
            return "sz" + code
        raise DataProviderError(f"新浪分钟源暂不支持该证券代码: {code}")

    def _request(self, symbol: str, interval: str) -> list[dict[str, Any]]:
        if interval not in INTERVAL_SCALE:
            raise DataProviderError(f"新浪分钟周期不支持: {interval}")
        try:
            response = requests.get(
                self.endpoint,
                params={
                    "symbol": self._market_symbol(symbol),
                    "scale": str(INTERVAL_SCALE[interval]),
                    "ma": "no",
                    "datalen": str(self.data_len),
                },
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://finance.sina.com.cn/",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise DataProviderError(f"新浪分钟行情请求失败: {exc!r}") from exc
        response.encoding = "gbk"
        match = JSONP_PATTERN.search(response.text)
        if match is None:
            raise DataQualityError("新浪分钟行情 JSONP 包装格式变化")
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise DataQualityError(f"新浪分钟行情 JSON 解析失败: {exc!r}") from exc
        if not isinstance(payload, list):
            raise DataQualityError(f"新浪分钟行情返回类型异常: {type(payload).__name__}")
        return payload

    def health_check(self) -> dict[str, Any]:
        current = datetime.now(ZoneInfo("Asia/Shanghai"))
        frame = self.get_minute_bars("600000", current.replace(hour=0, minute=0), current)
        return {
            "provider": self.name,
            "ok": not frame.empty,
            "rows": len(frame),
            "maximum_rows_per_request": self.data_len,
            "supports_open_auction": False,
        }

    def get_minute_bars(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        interval: str = "5m",
    ) -> pd.DataFrame:
        if start > end:
            raise ValueError("分钟行情开始时间不得晚于结束时间")
        payload = self._request(symbol, interval)
        if not payload:
            raise DataQualityError("新浪分钟行情返回空数据")
        frame = pd.DataFrame(payload)
        required = {"day", "open", "high", "low", "close", "volume", "amount"}
        require_columns(frame, required, "新浪分钟行情")
        event_times = pd.to_datetime(frame["day"], errors="coerce")
        if event_times.isna().any():
            raise DataQualityError("新浪分钟行情存在无法解析的时间戳")
        timezone = ZoneInfo("Asia/Shanghai")
        frame["event_time"] = event_times.dt.tz_localize(timezone)
        start_time = _localize(start, timezone)
        end_time = _localize(end, timezone)
        frame = frame[(frame["event_time"] >= start_time) & (frame["event_time"] <= end_time)]
        if frame.empty:
            raise DataQualityError(
                f"新浪分钟源可用历史不足请求区间: {start_time.isoformat()}..{end_time.isoformat()}"
            )
        frame = frame.rename(columns={"day": "source_time"})
        frame["symbol"] = normalize_symbol(symbol)
        frame["trade_date"] = frame["event_time"].dt.date
        frame["interval_seconds"] = INTERVAL_SCALE[interval] * 60
        frame["bar_time_semantics"] = "END"
        frame["raw_price"] = 1
        frame["data_source"] = self.name
        frame = numeric(frame, ["open", "high", "low", "close", "volume", "amount"])
        if frame[["open", "high", "low", "close"]].isna().any().any():
            raise DataQualityError("新浪分钟行情价格字段包含非数值")
        if (frame[["open", "high", "low", "close"]] <= 0).any().any():
            raise DataQualityError("新浪分钟行情包含非正价格")
        if (frame["high"] < frame[["open", "low", "close"]].max(axis=1)).any() or (
            frame["low"] > frame[["open", "high", "close"]].min(axis=1)
        ).any():
            raise DataQualityError("新浪分钟行情 OHLC 关系异常")
        if frame.duplicated(["symbol", "event_time"]).any():
            raise DataQualityError("新浪分钟行情存在重复时间戳")
        if not frame["event_time"].is_monotonic_increasing:
            raise DataQualityError("新浪分钟行情时间倒序")
        return frame[
            [
                "symbol",
                "trade_date",
                "event_time",
                "source_time",
                "interval_seconds",
                "bar_time_semantics",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "amount",
                "raw_price",
                "data_source",
            ]
        ].reset_index(drop=True)


def _localize(value: datetime, timezone: ZoneInfo) -> datetime:
    return value.replace(tzinfo=timezone) if value.tzinfo is None else value.astimezone(timezone)
