# -*- coding: utf-8 -*-
"""Mock 券商：内存撮合，零依赖、零风险。

用途：
  1. 没填 key 时验证「查账户 → 查持仓 → 下 1 股限价单 → 撤单」全链路代码路径
  2. run_loop --dry-run 时把它当真实 Broker 传进去，跑的是同一份下单逻辑
  3. 单元测试信号→风控→下单的串联

撮合规则很笨，够用就行：
  · 买单限价 ≥ 最新价 → 立即成交；否则挂在 new
  · 卖单限价 ≤ 最新价 → 立即成交；否则挂在 new
  行情优先用传入的 prices 字典，没有才去 yfinance 拉。

单独运行：python -m broker.mock_broker
"""
import os
import sys
import datetime as dt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from .base import Broker, Position, OrderResult, Order


class MockBroker(Broker):
    name = "mock"

    def __init__(self, equity=30000.0, prices=None, use_network=False, spread_bps=2.0):
        self._equity = float(equity)
        self.spread_bps = float(spread_bps)   # 买卖价差，单位 bp；100 = 1%
        self.prices = {k.upper(): float(v) for k, v in (prices or {}).items()}
        self.use_network = use_network
        self._pos = {}          # symbol -> [qty, avg_price]
        self._orders = {}       # order_id -> Order
        self._seq = 0
        self.calls = []         # 审计用：记录每一次接口调用

    # ── 行情 ────────────────────────────────────────────────
    def _px(self, symbol):
        sym = symbol.upper()
        if sym in self.prices:
            return self.prices[sym]
        if self.use_network:
            import data_feed
            return float(data_feed.last_price(sym, ttl=60))
        raise KeyError(f"MockBroker 没有 {sym} 的报价，请传 prices={{'{sym}': 123.45}}")

    def quote(self, symbol):
        self.calls.append(("quote", symbol))
        return self._px(symbol)

    def quote_detail(self, symbol):
        last = self._px(symbol)
        half = max(round(last * self.spread_bps / 10000 / 2, 4), 0.01)
        bid, ask = round(last - half, 2), round(last + half, 2)
        mid = round((bid + ask) / 2, 4)
        return {"symbol": symbol.upper(), "last": last, "bid": bid, "ask": ask, "mid": mid,
                "spread_pct": round((ask - bid) / mid * 100, 4) if mid else None}

    # ── 账户 ────────────────────────────────────────────────
    def equity(self):
        self.calls.append(("equity",))
        mv = sum(q * self._px(s) for s, (q, _) in self._pos.items())
        return round(self._equity + mv, 2)

    def positions(self):
        self.calls.append(("positions",))
        out = []
        for sym, (qty, avg) in sorted(self._pos.items()):
            px = self._px(sym)
            out.append(Position(sym, qty, avg, round(qty * px, 2), round((px - avg) * qty, 2)))
        return out

    def account(self):
        return {"equity": self.equity(), "cash": self._equity, "buying_power": self._equity * 2,
                "status": "ACTIVE", "trading_blocked": False, "account_blocked": False,
                "pattern_day_trader": False, "daytrade_count": 0,
                "currency": "USD", "endpoint": "mock"}

    def clock(self):
        try:
            import session
            return {"is_open": session.is_open(), "next_open": str(session.next_open()),
                    "next_close": None, "now": str(session.now_ny())}
        except Exception:
            return {"is_open": True, "next_open": None, "next_close": None, "now": str(dt.datetime.now())}

    # ── 下单 ────────────────────────────────────────────────
    def _place(self, symbol, qty, side, limit_price):
        sym = symbol.upper()
        qty = int(qty)
        if qty < 1:
            return OrderResult(False, "", "股数必须 ≥1")
        px = self._px(sym)
        self._seq += 1
        oid = f"mock-{self._seq:04d}"
        fill = False
        if limit_price is None:
            fill = True
            exec_px = px
        else:
            limit_price = round(float(limit_price), 2)
            exec_px = limit_price
            fill = (side == "buy" and limit_price >= px) or (side == "sell" and limit_price <= px)
        status = "filled" if fill else "new"
        o = Order(oid, sym, side, qty, limit_price if limit_price else None, status,
                  float(qty) if fill else 0.0, exec_px if fill else None,
                  dt.datetime.now().isoformat(timespec="seconds"))
        self._orders[oid] = o
        self.calls.append((side, sym, qty, limit_price))
        if fill:
            self._apply(sym, qty if side == "buy" else -qty, exec_px)
        return OrderResult(True, oid, f"{side} {qty} {sym} @ {limit_price or 'MKT'} [{status}]",
                           {"id": oid, "status": status})

    def _apply(self, sym, dqty, px):
        q, avg = self._pos.get(sym, [0.0, 0.0])
        if dqty > 0:
            new_q = q + dqty
            self._pos[sym] = [new_q, (avg * q + px * dqty) / new_q if new_q else 0.0]
            self._equity -= px * dqty
        else:
            sell_q = min(q, -dqty)
            self._pos[sym] = [q - sell_q, avg]
            self._equity += px * sell_q
            if self._pos[sym][0] <= 0:
                self._pos.pop(sym, None)

    def buy(self, symbol, qty, limit_price=None):
        return self._place(symbol, qty, "buy", limit_price)

    def sell(self, symbol, qty, limit_price=None):
        return self._place(symbol, qty, "sell", limit_price)

    # ── 订单管理 ────────────────────────────────────────────
    def open_orders(self):
        return [o for o in self._orders.values() if o.status in ("new", "accepted", "partially_filled")]

    def order_status(self, order_id):
        o = self._orders.get(order_id)
        if not o:
            return {"order_id": order_id, "status": "not_found"}
        return {"order_id": o.order_id, "status": o.status, "symbol": o.symbol, "qty": o.qty,
                "filled_qty": o.filled_qty, "filled_avg_price": o.filled_avg_price,
                "limit_price": o.limit_price}

    def cancel(self, order_id):
        o = self._orders.get(order_id)
        if not o:
            return OrderResult(False, order_id, "订单不存在")
        if o.status not in ("new", "accepted", "partially_filled"):
            return OrderResult(False, order_id, f"订单状态 {o.status}，无法撤单")
        o.status = "canceled"
        return OrderResult(True, order_id, "已撤单")

    def cancel_all(self):
        n = 0
        for o in self._orders.values():
            if o.status in ("new", "accepted", "partially_filled"):
                o.status = "canceled"
                n += 1
        return {"ok": True, "msg": f"撤销 {n} 笔挂单"}

    # ── 测试辅助 ────────────────────────────────────────────
    def seed_position(self, symbol, qty, avg_price):
        self._pos[symbol.upper()] = [float(qty), float(avg_price)]
        return self


if __name__ == "__main__":
    b = MockBroker(equity=30000, prices={"SPY": 735.29, "NVDA": 190.0})
    print("账户:", b.account())
    print("下单价:", b.quote_detail("SPY"))
    r = b.buy("SPY", 1, limit_price=730.00)
    print("挂单:", r.ok, r.order_id, r.msg)
    print("挂单列表:", [(o.order_id, o.symbol, o.side, o.limit_price, o.status) for o in b.open_orders()])
    print("状态:", b.order_status(r.order_id))
    print("撤单:", b.cancel(r.order_id).msg)
    print("撤后状态:", b.order_status(r.order_id)["status"])
    r2 = b.buy("SPY", 1, limit_price=740.00)
    print("可成交单:", r2.msg, "| 持仓:", [(p.symbol, p.qty, p.avg_price) for p in b.positions()])
    print("净值:", b.equity())
