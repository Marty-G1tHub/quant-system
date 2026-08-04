from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

import pandas as pd

from quant_system.clock import now, today
from quant_system.data.normalize import (
    add_metadata,
    exchange_of,
    normalize_symbol,
    numeric,
    require_columns,
)
from quant_system.data.providers.base import DataProvider
from quant_system.exceptions import DataProviderError, DataQualityError


def intraday_snapshot_window_open(value: datetime) -> bool:
    """仅在可核验为当日行情的交易时段接受无源端时间戳快照。"""

    local_time = value.timetz().replace(tzinfo=None)
    return time(9, 25) <= local_time <= time(11, 35) or time(12, 55) <= local_time <= time(15, 10)


class AkShareProvider(DataProvider):
    name = "akshare"

    @staticmethod
    def _ak() -> Any:
        try:
            import akshare
        except ImportError as exc:
            raise DataProviderError(
                "未安装 AKShare，请执行 pip install -r requirements.txt"
            ) from exc
        return akshare

    def health_check(self) -> dict[str, Any]:
        ak = self._ak()
        frame = ak.tool_trade_date_hist_sina()
        return {
            "provider": self.name,
            "ok": not frame.empty,
            "version": getattr(ak, "__version__", "unknown"),
            "rows": len(frame),
        }

    def get_trade_calendar(self, start: date, end: date) -> pd.DataFrame:
        frame = self._ak().tool_trade_date_hist_sina()
        require_columns(frame, {"trade_date"}, "AKShare 交易日历")
        dates = pd.to_datetime(frame["trade_date"]).dt.date
        result = pd.DataFrame({"trade_date": dates, "is_open": 1})
        result = result[(result["trade_date"] >= start) & (result["trade_date"] <= end)]
        return add_metadata(result.reset_index(drop=True), self.name)

    def get_stock_universe(self) -> pd.DataFrame:
        frame = self._ak().stock_zh_a_spot_em()
        require_columns(frame, {"代码", "名称", "最新价"}, "AKShare A 股快照")
        result = frame[["代码", "名称", "最新价"]].rename(
            columns={"代码": "symbol", "名称": "name", "最新价": "price"}
        )
        result["symbol"] = result["symbol"].map(normalize_symbol)
        result["exchange"] = result["symbol"].map(exchange_of)
        return add_metadata(result, self.name)

    def get_stock_basic(self) -> pd.DataFrame:
        result = self.get_stock_universe()[
            ["symbol", "name", "exchange", "data_source", "fetched_at"]
        ].copy()
        result["list_date"] = None
        result["delist_date"] = None
        result["security_type"] = "stock"
        result["status"] = "active"
        result["is_st"] = result["name"].str.upper().str.contains("ST").astype(int)
        return result

    def get_sector_mapping(self, as_of: date | None = None) -> pd.DataFrame:
        frame = self._ak().stock_industry_clf_hist_sw()
        require_columns(
            frame,
            {"symbol", "start_date", "industry_code"},
            "AKShare 申万行业分类",
        )
        cutoff = as_of or today()
        frame = frame.copy()
        frame["start_date"] = pd.to_datetime(frame["start_date"], errors="coerce").dt.date
        frame = frame[frame["start_date"].notna() & (frame["start_date"] <= cutoff)]
        frame = frame.sort_values("start_date").drop_duplicates("symbol", keep="last")
        name_column = next(
            (
                column
                for column in ("行业名称", "行业名称三级", "申万三级行业名称")
                if column in frame.columns
            ),
            None,
        )
        result = pd.DataFrame(
            {
                "symbol": frame["symbol"].map(normalize_symbol),
                "stock_name": frame.get("股票名称", ""),
                "sector_code": "SW_" + frame["industry_code"].astype(str),
                "sector_name": (
                    frame[name_column].astype(str)
                    if name_column
                    else frame["industry_code"].astype(str)
                ),
                "sector_type": "industry",
                "effective_date": frame["start_date"],
                "classification": "申万行业分类",
            }
        )
        return add_metadata(result.drop_duplicates("symbol", keep="last"), "akshare_sw")

    def get_daily_bars(self, symbol: str, start: date, end: date, adjust: str = "") -> pd.DataFrame:
        frame = self._ak().stock_zh_a_hist(
            symbol=normalize_symbol(symbol),
            period="daily",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust=adjust,
        )
        required = {"日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额"}
        require_columns(frame, required, f"AKShare {symbol} 日线")
        result = frame.rename(
            columns={
                "日期": "trade_date",
                "开盘": "open",
                "收盘": "close",
                "最高": "high",
                "最低": "low",
                "成交量": "volume",
                "成交额": "amount",
                "换手率": "turnover",
                "涨跌幅": "pct_change",
            }
        )
        result["symbol"] = normalize_symbol(symbol)
        result["trade_date"] = pd.to_datetime(result["trade_date"]).dt.date
        result = numeric(
            result, ["open", "close", "high", "low", "volume", "amount", "turnover", "pct_change"]
        )
        result["raw_price"] = int(adjust == "")
        result["adjustment"] = adjust or "raw"
        columns = [
            "symbol",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "amount",
            "turnover",
            "pct_change",
            "raw_price",
            "adjustment",
        ]
        return add_metadata(result[columns].drop_duplicates(["symbol", "trade_date"]), self.name)

    def get_intraday_snapshot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        current = now()
        if not intraday_snapshot_window_open(current):
            raise DataQualityError("AKShare 快照不含源端时间戳，非交易窗口拒绝作为实时行情")
        if self.get_trade_calendar(current.date(), current.date()).empty:
            raise DataQualityError("AKShare 快照在非交易日拒绝作为实时行情")
        frame = self._ak().stock_zh_a_spot_em()
        required = {
            "代码",
            "名称",
            "最新价",
            "今开",
            "最高",
            "最低",
            "成交量",
            "成交额",
            "涨跌幅",
            "换手率",
            "量比",
        }
        require_columns(frame, required, "AKShare 实时快照")
        result = frame.rename(
            columns={
                "代码": "symbol",
                "名称": "name",
                "最新价": "price",
                "今开": "open",
                "最高": "high",
                "最低": "low",
                "成交量": "volume",
                "成交额": "amount",
                "涨跌幅": "pct_change",
                "换手率": "turnover",
                "量比": "volume_ratio",
            }
        )
        result["symbol"] = result["symbol"].map(normalize_symbol)
        if symbols:
            wanted = {normalize_symbol(item) for item in symbols}
            result = result[result["symbol"].isin(wanted)]
        result = numeric(
            result,
            [
                "price",
                "open",
                "high",
                "low",
                "volume",
                "amount",
                "pct_change",
                "turnover",
                "volume_ratio",
            ],
        )
        previous_denominator = 1.0 + result["pct_change"] / 100.0
        result["prev_close"] = result["price"] / previous_denominator.where(
            previous_denominator > 0
        )
        result["event_time"] = current.isoformat()
        result["trade_date"] = current.date()
        result["limit_up"] = None
        result["limit_down"] = None
        result["is_suspended"] = (result["price"].fillna(0) <= 0).astype(int)
        columns = [
            "symbol",
            "event_time",
            "trade_date",
            "name",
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
            "is_suspended",
        ]
        return add_metadata(result[columns], self.name)

    def get_index_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        code = (
            symbol
            if symbol.startswith(("sh", "sz"))
            else ("sh" + symbol if symbol.startswith("0") else "sz" + symbol)
        )
        frame = self._ak().stock_zh_index_daily_em(symbol=code)
        require_columns(
            frame, {"date", "open", "close", "high", "low", "volume"}, "AKShare 指数日线"
        )
        result = frame.rename(columns={"date": "trade_date"})
        result["trade_date"] = pd.to_datetime(result["trade_date"]).dt.date
        result = result[(result["trade_date"] >= start) & (result["trade_date"] <= end)].copy()
        result["symbol"] = normalize_symbol(code)
        if "amount" not in result:
            result["amount"] = None
        return add_metadata(
            result[["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount"]],
            self.name,
        )

    def get_limit_up_pool(self, trade_date: date) -> pd.DataFrame:
        current = now()
        if trade_date > current.date():
            raise DataQualityError(f"禁止请求未来涨停池: {trade_date.isoformat()}")
        if trade_date == current.date() and (current.hour, current.minute) < (9, 25):
            raise DataQualityError("09:25 前不接受当日涨停池，防止把源端缓存误标为未来数据")
        frame = self._ak().stock_zt_pool_em(date=trade_date.strftime("%Y%m%d"))
        if frame.empty:
            return add_metadata(pd.DataFrame(columns=["symbol", "trade_date"]), self.name)
        require_columns(frame, {"代码", "名称", "最新价", "涨跌幅"}, "AKShare 涨停池")
        mapping = {
            "代码": "symbol",
            "名称": "name",
            "最新价": "latest_price",
            "涨跌幅": "pct_change",
            "成交额": "amount",
            "换手率": "turnover",
            "封板资金": "seal_amount",
            "首次封板时间": "first_seal_time",
            "最后封板时间": "last_seal_time",
            "炸板次数": "break_count",
            "涨停统计": "limit_stats",
            "连板数": "consecutive_count",
            "所属行业": "industry",
        }
        result = frame.rename(columns=mapping)
        result["symbol"] = result["symbol"].map(normalize_symbol)
        result["trade_date"] = trade_date
        for column in mapping.values():
            if column not in result:
                result[column] = None
        columns = [
            "symbol",
            "trade_date",
            "name",
            "latest_price",
            "pct_change",
            "amount",
            "turnover",
            "seal_amount",
            "first_seal_time",
            "last_seal_time",
            "break_count",
            "limit_stats",
            "consecutive_count",
            "industry",
        ]
        return add_metadata(result[columns], self.name)

    def get_sector_strength(self) -> pd.DataFrame:
        frame = self._ak().stock_board_industry_name_em()
        require_columns(
            frame, {"板块名称", "板块代码", "涨跌幅", "上涨家数", "下跌家数"}, "AKShare 行业板块"
        )
        result = frame.rename(
            columns={
                "板块名称": "sector_name",
                "板块代码": "sector_code",
                "涨跌幅": "change_pct",
                "上涨家数": "up_count",
                "下跌家数": "down_count",
            }
        )
        result["sector_type"] = "industry"
        result["limit_up_count"] = None
        return add_metadata(
            result[
                [
                    "sector_code",
                    "sector_name",
                    "sector_type",
                    "change_pct",
                    "up_count",
                    "down_count",
                    "limit_up_count",
                ]
            ],
            self.name,
        )
