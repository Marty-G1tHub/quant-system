from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pandas as pd

from quant_system.clock import today
from quant_system.data.normalize import (
    add_metadata,
    baostock_code,
    exchange_of,
    normalize_symbol,
    numeric,
    require_columns,
)
from quant_system.data.providers.base import DataProvider
from quant_system.exceptions import DataProviderError


class BaoStockProvider(DataProvider):
    name = "baostock"

    @staticmethod
    def _bs() -> Any:
        try:
            import baostock
        except ImportError as exc:
            raise DataProviderError(
                "未安装 BaoStock，请执行 pip install -r requirements.txt"
            ) from exc
        return baostock

    @contextmanager
    def _session(self) -> Iterator[Any]:
        bs = self._bs()
        login = bs.login()
        if login.error_code != "0":
            raise DataProviderError(f"BaoStock 登录失败 {login.error_code}: {login.error_msg}")
        try:
            yield bs
        finally:
            bs.logout()

    @staticmethod
    def _frame(result: Any) -> pd.DataFrame:
        rows: list[list[str]] = []
        while result.error_code == "0" and result.next():
            rows.append(result.get_row_data())
        if result.error_code != "0":
            raise DataProviderError(f"BaoStock {result.error_code}: {result.error_msg}")
        return pd.DataFrame(rows, columns=result.fields)

    def health_check(self) -> dict[str, Any]:
        with self._session() as bs:
            frame = self._frame(
                bs.query_trade_dates(start_date=today().isoformat(), end_date=today().isoformat())
            )
        return {
            "provider": self.name,
            "ok": not frame.empty,
            "version": getattr(self._bs(), "__version__", "0.9.3"),
        }

    def get_trade_calendar(self, start: date, end: date) -> pd.DataFrame:
        with self._session() as bs:
            frame = self._frame(
                bs.query_trade_dates(start_date=start.isoformat(), end_date=end.isoformat())
            )
        require_columns(frame, {"calendar_date", "is_trading_day"}, "BaoStock 交易日历")
        result = frame.rename(columns={"calendar_date": "trade_date", "is_trading_day": "is_open"})
        result["trade_date"] = pd.to_datetime(result["trade_date"]).dt.date
        result["is_open"] = pd.to_numeric(result["is_open"], errors="coerce").fillna(0).astype(int)
        return add_metadata(result, self.name)

    def get_stock_universe(self) -> pd.DataFrame:
        basic = self.get_stock_basic()
        result = basic[basic["status"] == "active"][["symbol", "name", "exchange"]].copy()
        result["price"] = None
        return add_metadata(result[["symbol", "name", "exchange", "price"]], self.name)

    def get_stock_basic(self) -> pd.DataFrame:
        with self._session() as bs:
            frame = self._frame(bs.query_stock_basic())
        require_columns(
            frame,
            {"code", "code_name", "ipoDate", "outDate", "type", "status"},
            "BaoStock 股票基础信息",
        )
        frame = frame[frame["type"].astype(str) == "1"].copy()
        result = frame.rename(
            columns={
                "code": "provider_code",
                "code_name": "name",
                "ipoDate": "list_date",
                "outDate": "delist_date",
            }
        )
        result["symbol"] = result["provider_code"].map(normalize_symbol)
        result["exchange"] = result["symbol"].map(exchange_of)
        result["list_date"] = pd.to_datetime(result["list_date"], errors="coerce").dt.date
        result["delist_date"] = pd.to_datetime(result["delist_date"], errors="coerce").dt.date
        result["security_type"] = "stock"
        result["status"] = (
            frame["status"].astype(str).map({"1": "active", "0": "delisted"}).fillna("unknown")
        )
        result["is_st"] = result["name"].str.upper().str.contains("ST").astype(int)
        columns = [
            "symbol",
            "name",
            "exchange",
            "list_date",
            "delist_date",
            "security_type",
            "status",
            "is_st",
        ]
        return add_metadata(result[columns].drop_duplicates("symbol"), self.name)

    @staticmethod
    def _sector_identity(value: str) -> tuple[str, str]:
        text = value.strip()
        matched = re.match(r"^([A-Za-z]\d{1,4})(.+)$", text)
        if matched:
            return f"CSRC_{matched.group(1).upper()}", matched.group(2).strip()
        digest = hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
        return f"BAO_{digest.upper()}", text

    def get_sector_mapping(self, as_of: date | None = None) -> pd.DataFrame:
        with self._session() as bs:
            frame = self._frame(bs.query_stock_industry(date=(as_of or today()).isoformat()))
        require_columns(
            frame,
            {"updateDate", "code", "code_name", "industry", "industryClassification"},
            "BaoStock 行业分类",
        )
        frame = frame[frame["industry"].fillna("").astype(str).str.strip() != ""].copy()
        identities = frame["industry"].astype(str).map(self._sector_identity)
        result = pd.DataFrame(
            {
                "symbol": frame["code"].map(normalize_symbol),
                "stock_name": frame["code_name"].astype(str),
                "sector_code": identities.map(lambda item: item[0]),
                "sector_name": identities.map(lambda item: item[1]),
                "sector_type": "industry",
                "effective_date": pd.to_datetime(frame["updateDate"], errors="coerce").dt.date,
                "classification": frame["industryClassification"].astype(str),
            }
        )
        fallback_date = as_of or today()
        result["effective_date"] = result["effective_date"].map(
            lambda value: fallback_date if pd.isna(value) else value
        )
        result = result.drop_duplicates("symbol", keep="last")
        return add_metadata(result, self.name)

    def _history_bars(
        self,
        symbol: str,
        provider_code: str,
        start: date,
        end: date,
        adjust: str = "",
    ) -> pd.DataFrame:
        flag = {"": "3", "qfq": "2", "hfq": "1"}.get(adjust, "3")
        fields = "date,code,open,high,low,close,preclose,volume,amount,adjustflag,turn,tradestatus,pctChg,isST"
        with self._session() as bs:
            frame = self._frame(
                bs.query_history_k_data_plus(
                    provider_code,
                    fields,
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    frequency="d",
                    adjustflag=flag,
                )
            )
        require_columns(
            frame,
            {"date", "open", "high", "low", "close", "volume", "amount"},
            f"BaoStock {symbol} 日线",
        )
        result = frame.rename(
            columns={"date": "trade_date", "turn": "turnover", "pctChg": "pct_change"}
        )
        result["symbol"] = normalize_symbol(symbol)
        result["trade_date"] = pd.to_datetime(result["trade_date"]).dt.date
        result = numeric(
            result, ["open", "high", "low", "close", "volume", "amount", "turnover", "pct_change"]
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
        return add_metadata(result[columns], self.name)

    def get_daily_bars(self, symbol: str, start: date, end: date, adjust: str = "") -> pd.DataFrame:
        return self._history_bars(symbol, baostock_code(symbol), start, end, adjust)

    def get_daily_status_flags(
        self, symbol: str, start: date, end: date
    ) -> pd.DataFrame:
        """Day-level ST / suspension flags for PIT universe (free BaoStock daily K)."""

        provider_code = baostock_code(symbol)
        fields = "date,code,isST,tradestatus"
        with self._session() as bs:
            frame = self._frame(
                bs.query_history_k_data_plus(
                    provider_code,
                    fields,
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    frequency="d",
                    adjustflag="3",
                )
            )
        require_columns(frame, {"date", "isST", "tradestatus"}, f"BaoStock {symbol} 日状态")
        result = pd.DataFrame(
            {
                "symbol": normalize_symbol(symbol),
                "trade_date": pd.to_datetime(frame["date"], errors="coerce").dt.date,
                "is_st": pd.to_numeric(frame["isST"], errors="coerce").fillna(0).astype(int),
                # tradestatus: 1=normal trading, 0=suspended (BaoStock convention)
                "is_suspended": (
                    pd.to_numeric(frame["tradestatus"], errors="coerce").fillna(1).astype(int) == 0
                ).astype(int),
            }
        )
        return add_metadata(result.dropna(subset=["trade_date"]), self.name)

    def get_intraday_snapshot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        raise DataProviderError("BaoStock 不提供可靠盘中全市场快照，仅作为日线与日历备用源")

    def get_index_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        code = normalize_symbol(symbol)
        if code.startswith("000"):
            provider_code = f"sh.{code}"
        elif code.startswith("399"):
            provider_code = f"sz.{code}"
        else:
            provider_code = baostock_code(code)
        return self._history_bars(code, provider_code, start, end)

    def get_limit_up_pool(self, trade_date: date) -> pd.DataFrame:
        raise DataProviderError("BaoStock 不提供涨停池")

    def get_sector_strength(self) -> pd.DataFrame:
        raise DataProviderError("BaoStock 不提供实时行业强度")
