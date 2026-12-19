# -*- coding: utf-8 -*-
"""风控：所有下单必须先过这里。硬线参数不合规直接拒单，不抛异常打断循环。

三道硬线（既定，不用再论证）：
  1. 单票占净值 ≤ MAX_POSITION_PCT（默认 10%）
  2. 当日亏损 ≤ MAX_DAILY_LOSS_PCT（默认 2%）→ 熔断，当日停止开仓
  3. 禁止市价单（ALLOW_MARKET_ORDER=false）

新增（run_loop 用，不影响旧调用）：
  · 最大同时持仓数 MAX_POSITIONS
  · 单日最大交易笔数 MAX_DAILY_TRADES
  · 按止损距离定量 size_by_stop()：单笔风险 ≤ MAX_RISK_PER_TRADE_PCT
  · 交易日以纽约时间切日，不是本机时区

单独运行：python risk.py
"""
import os, json, datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def _f(name, default):
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


def _i(name, default):
    try:
        return int(float(os.getenv(name, default)))
    except (TypeError, ValueError):
        return int(default)


def ny_today():
    return dt.datetime.now(NY).date().isoformat()


class RiskGuard:
    def __init__(self, equity: float, state_file="data/risk_state.json"):
        self.equity = float(equity)
        self.max_pos_pct = _f("MAX_POSITION_PCT", 10)
        self.max_daily_loss_pct = _f("MAX_DAILY_LOSS_PCT", 2)
        self.max_order_usd = _f("MAX_ORDER_USD", 5000)
        self.allow_market = os.getenv("ALLOW_MARKET_ORDER", "false").lower() == "true"
        self.max_positions = _i("MAX_POSITIONS", 5)
        self.max_daily_trades = _i("MAX_DAILY_TRADES", 10)
        self.max_risk_per_trade_pct = _f("MAX_RISK_PER_TRADE_PCT", 0.5)
        # PDT：净值 < 25k 时，任意滚动 5 个交易日内最多 3 笔日内 round-trip
        self.min_pdt_equity = _f("PDT_MIN_EQUITY", 25000)
        self.max_daytrades_5d = _i("PDT_MAX_DAYTRADES", 3)
        self.state_file = state_file
        self._load()

    # ── 状态 ────────────────────────────────────────────────
    def _blank(self, keep_daytrades=None):
        return {"date": ny_today(), "start_equity": self.equity, "realized": 0.0, "trades": 0,
                "daytrades": keep_daytrades if keep_daytrades is not None else []}

    def _load(self):
        try:
            s = json.load(open(self.state_file))
            if s.get("date") != ny_today():
                # 跨日重置当日计数，但 daytrades 要留着（PDT 看的是滚动 5 日）
                s = self._blank(keep_daytrades=s.get("daytrades", []))
        except Exception:
            s = self._blank()
        self.state = s
        self._save()

    def _save(self):
        d = os.path.dirname(self.state_file)
        if d:
            os.makedirs(d, exist_ok=True)
        json.dump(self.state, open(self.state_file, "w"), indent=1, ensure_ascii=False)

    def new_day_if_needed(self):
        """循环里每轮调用：跨日自动重置起始净值和交易计数（保留 daytrades）。"""
        if self.state.get("date") != ny_today():
            self.state = self._blank(keep_daytrades=self.state.get("daytrades", []))
            self._save()
            return True
        return False

    def note_trade(self, n=1):
        self.state["trades"] = self.state.get("trades", 0) + n
        self._save()

    # ── PDT（日内交易次数约束）────────────────────────────────
    def note_daytrade(self, symbol):
        """记一笔日内 round-trip（同日开仓+平仓）。只留最近 10 个交易日的记录。"""
        recs = self.state.setdefault("daytrades", [])
        recs.append({"date": ny_today(), "symbol": str(symbol).upper()})
        days = sorted({r["date"] for r in recs})[-10:]
        self.state["daytrades"] = [r for r in recs if r["date"] in days]
        self._save()

    def local_daytrades_5d(self):
        """本地记账口径：最近 5 个有记录的交易日内的 round-trip 笔数。"""
        recs = self.state.get("daytrades", [])
        days = sorted({r["date"] for r in recs})[-5:]
        return sum(1 for r in recs if r["date"] in days)

    def pdt_blocked(self, daytrade_count=None, is_intraday=False):
        """返回 (blocked, reason)。净值 ≥ PDT_MIN_EQUITY 时不限制。
        daytrade_count 传券商口径（Alpaca account.daytrade_count），缺省用本地记账。"""
        if not is_intraday:
            return False, ""
        if self.equity >= self.min_pdt_equity:
            return False, ""
        cnt = daytrade_count if daytrade_count is not None else self.local_daytrades_5d()
        if cnt >= self.max_daytrades_5d:
            return True, (f"PDT 限制：净值 {self.equity:,.0f} < {self.min_pdt_equity:,.0f}，"
                          f"近 5 个交易日已 {cnt} 笔日内交易（上限 {self.max_daytrades_5d}），"
                          f"禁止新的日内开仓")
        return False, ""

    # ── 指标 ────────────────────────────────────────────────
    @property
    def daily_pnl_pct(self):
        se = self.state.get("start_equity") or self.equity
        return (self.equity / se - 1) * 100 if se else 0.0

    @property
    def trades_today(self):
        return int(self.state.get("trades", 0))

    def halted(self):
        return self.daily_pnl_pct <= -self.max_daily_loss_pct

    def halted_reason(self):
        return (f"日内亏损 {self.daily_pnl_pct:.2f}% 触发熔断（上限 {self.max_daily_loss_pct}%），"
                f"今日停止开仓，仅允许平仓")

    # ── 闸门 ────────────────────────────────────────────────
    def check_order(self, symbol, qty, price, order_type="limit"):
        """返回 (ok, reason)。保持旧签名，run.py 仍可用。"""
        if self.halted():
            return False, self.halted_reason()
        if order_type.lower() == "market" and not self.allow_market:
            return False, "市价单被禁用（ALLOW_MARKET_ORDER=false），改用限价单"
        if qty < 1:
            return False, f"股数 {qty} 无效（限价单必须 ≥1 股）"
        notional = abs(qty * price)
        if notional > self.max_order_usd:
            return False, f"单笔 {notional:,.0f} 美元超过上限 {self.max_order_usd:,.0f}"
        cap = self.equity * self.max_pos_pct / 100
        if notional > cap:
            return False, (f"该笔占净值 {notional / self.equity * 100:.1f}%，"
                           f"超过单票上限 {self.max_pos_pct}%（{cap:,.0f} 美元）")
        return True, "ok"

    def check_open(self, symbol, open_positions, held_symbols=(), daytrade_count=None,
                   is_intraday=False):
        """开仓前额外检查：熔断、PDT、当日笔数、持仓数量、是否已持有。"""
        if self.halted():
            return False, self.halted_reason()
        blocked, why = self.pdt_blocked(daytrade_count, is_intraday)
        if blocked:
            return False, why
        if self.trades_today >= self.max_daily_trades:
            return False, f"今日已成交 {self.trades_today} 笔，达到上限 {self.max_daily_trades}"
        syms = {str(s).upper() for s in held_symbols}
        if symbol.upper() in syms:
            return False, f"已持有 {symbol}，不加仓（单票只做一次）"
        if len(open_positions) >= self.max_positions:
            return False, f"持仓 {len(open_positions)} 只，达到上限 {self.max_positions}"
        return True, "ok"

    # ── 定量 ────────────────────────────────────────────────
    def size_by_risk(self, price, stop_loss_pct=3.0):
        """按单票上限和单笔上限取小，算可买股数（旧接口，保留）。"""
        by_pos = self.equity * self.max_pos_pct / 100
        budget = min(by_pos, self.max_order_usd)
        return max(1, int(budget / price)) if price > 0 else 0

    def size_by_stop(self, price, stop, min_qty=1, max_qty=None):
        """按止损距离定量：单笔最大亏损 = 净值 × MAX_RISK_PER_TRADE_PCT。
        同时受单票上限、单笔金额上限约束。返回 (qty, explain)"""
        if price <= 0:
            return 0, "价格无效"
        per_share_risk = max(price - stop, price * 0.005)  # 止损太近时按 0.5% 兜底
        risk_budget = self.equity * self.max_risk_per_trade_pct / 100
        by_risk = risk_budget / per_share_risk
        by_pos = self.equity * self.max_pos_pct / 100 / price
        by_order = self.max_order_usd / price
        qty = int(min(by_risk, by_pos, by_order))
        if max_qty is not None:
            qty = min(qty, max_qty)
        why = (f"净值{self.equity:,.0f} 风险{self.max_risk_per_trade_pct}%={risk_budget:,.0f}美元 "
               f"每股风险{per_share_risk:.2f}→{by_risk:.1f}股；单票上限{by_pos:.1f}；单笔上限{by_order:.1f}")
        return max(qty, 0), why


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from config import load_env
        load_env()
    except Exception:
        pass
    eq = 30000.0
    rg = RiskGuard(eq, state_file="data/risk_state.selftest.json")
    print(f"净值 {eq:,.0f}  单票上限 {rg.max_pos_pct}% = {eq * rg.max_pos_pct / 100:,.0f} 美元")
    print(f"单笔上限 {rg.max_order_usd:,.0f}  最多持仓 {rg.max_positions} 只  "
          f"单日最多 {rg.max_daily_trades} 笔  单笔风险 {rg.max_risk_per_trade_pct}%")
    cases = [
        ("SPY", 1, 735.29, "limit"),
        ("SPY", 10, 735.29, "limit"),
        ("NVDA", 3, 190.0, "market"),
        ("AAPL", 5, 270.0, "limit"),
    ]
    print("\n下单检查:")
    for sym, q, px, typ in cases:
        ok, why = rg.check_order(sym, q, px, typ)
        print(f"  {sym:<5} {q:>3}股 @{px:>8.2f} {typ:<6} → {'✅' if ok else '⛔'} {why}")
    print("\n按止损定量 (NVDA 190 → 184):")
    qty, why = rg.size_by_stop(190.0, 184.0)
    print(f"  qty={qty}  {why}")
    print("\n持仓上限检查:")
    print(" ", rg.check_open("MSFT", [1, 2], held_symbols=["AAPL"]))
    print(" ", rg.check_open("AAPL", [1, 2], held_symbols=["AAPL"]))
    print(f"\n当日盈亏 {rg.daily_pnl_pct:+.2f}%  熔断={rg.halted()}  已成交 {rg.trades_today} 笔")
