from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import Any

import pandas as pd


class DataProvider(ABC):
    name: str

    @abstractmethod
    def health_check(self) -> dict[str, Any]: ...

    @abstractmethod
    def get_trade_calendar(self, start: date, end: date) -> pd.DataFrame: ...

    @abstractmethod
    def get_stock_universe(self) -> pd.DataFrame: ...

    @abstractmethod
    def get_stock_basic(self) -> pd.DataFrame: ...

    @abstractmethod
    def get_sector_mapping(self, as_of: date | None = None) -> pd.DataFrame: ...

    @abstractmethod
    def get_daily_bars(
        self, symbol: str, start: date, end: date, adjust: str = ""
    ) -> pd.DataFrame: ...

    @abstractmethod
    def get_intraday_snapshot(self, symbols: list[str] | None = None) -> pd.DataFrame: ...

    @abstractmethod
    def get_index_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame: ...

    @abstractmethod
    def get_limit_up_pool(self, trade_date: date) -> pd.DataFrame: ...

    @abstractmethod
    def get_sector_strength(self) -> pd.DataFrame: ...
