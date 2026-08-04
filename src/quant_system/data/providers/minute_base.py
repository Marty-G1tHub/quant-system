from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

import pandas as pd


class MinuteDataProvider(ABC):
    name: str

    @abstractmethod
    def health_check(self) -> dict[str, Any]: ...

    @abstractmethod
    def get_minute_bars(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        interval: str = "5m",
    ) -> pd.DataFrame: ...
