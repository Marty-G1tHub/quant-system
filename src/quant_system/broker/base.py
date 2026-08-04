from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from quant_system.constants import Side


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    signal_id: str | None
    symbol: str
    side: Side
    quantity: int
    limit_price: float
    market_price: float | None = None
    order_type: str = "LIMIT"
    suspended: bool = False
    limit_up: float | None = None
    limit_down: float | None = None
    price_tick: float = 0.01


class Broker(ABC):
    @property
    @abstractmethod
    def connected(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def connect(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def disconnect(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_account(self) -> dict[str, float]:
        raise NotImplementedError

    @abstractmethod
    def get_positions(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def get_orders(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def get_trades(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def place_order(self, request: OrderRequest) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def cancel_all(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def sync_account(self) -> dict[str, float]:
        raise NotImplementedError
