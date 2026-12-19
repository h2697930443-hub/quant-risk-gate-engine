# -*- coding: utf-8 -*-
"""券商统一接口：换券商只改实现，策略代码不动。

必需实现（抽象）：equity / positions / quote / buy / sell / cancel_all
可选实现（有默认兜底）：quote_detail / open_orders / order_status / cancel / clock / account
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Position:
    symbol: str
    qty: float
    avg_price: float
    market_value: float = 0.0
    pnl: float = 0.0


@dataclass
class OrderResult:
    ok: bool
    order_id: str = ""
    msg: str = ""
    raw: dict = None


@dataclass
class Order:
    order_id: str
    symbol: str
    side: str
    qty: float
    limit_price: float = None
    status: str = ""
    filled_qty: float = 0.0
    filled_avg_price: float = None
    submitted_at: str = ""
    raw: dict = field(default_factory=dict)


class Broker(ABC):
    name = "base"

    # ── 必须实现 ────────────────────────────────────────────
    @abstractmethod
    def equity(self) -> float: ...

    @abstractmethod
    def positions(self) -> list: ...

    @abstractmethod
    def quote(self, symbol: str) -> float: ...

    @abstractmethod
    def buy(self, symbol: str, qty: int, limit_price: float = None) -> OrderResult: ...

    @abstractmethod
    def sell(self, symbol: str, qty: int, limit_price: float = None) -> OrderResult: ...

    @abstractmethod
    def cancel_all(self) -> dict: ...

    # ── 可选实现（默认兜底，不实现也能跑）────────────────────
    def quote_detail(self, symbol: str) -> dict:
        last = self.quote(symbol)
        return {"symbol": symbol, "last": last, "bid": None, "ask": None}

    def open_orders(self) -> list:
        return []

    def order_status(self, order_id: str) -> dict:
        return {"order_id": order_id, "status": "unknown"}

    def cancel(self, order_id: str) -> OrderResult:
        return OrderResult(False, order_id, f"{self.name} 不支持按单撤单")

    def clock(self) -> dict:
        return {"is_open": None, "next_open": None, "next_close": None}

    def account(self) -> dict:
        return {"equity": self.equity(), "status": "unknown", "trading_blocked": None}

    # ── 小工具 ──────────────────────────────────────────────
    def held_symbols(self) -> list:
        return [p.symbol.upper() for p in self.positions()]

    def position_of(self, symbol: str):
        sym = symbol.upper()
        for p in self.positions():
            if p.symbol.upper() == sym:
                return p
        return None
