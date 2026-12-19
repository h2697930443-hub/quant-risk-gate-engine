# -*- coding: utf-8 -*-
"""动量突破策略（日线）。

规则（保留原逻辑，只加闸门）：
  做多：收盘 > 个股 MA20 且 收盘 > 近 20 日高 × 0.97 且 量比 > 1.3 且 当日涨幅 > 1%
  平仓：跌破 MA10 或触发止损

【新增 · 市场闸门】空头环境禁止做多信号：
  基准（默认 SPY）收盘 ≤ MA20 时，任何 buy 信号直接降级为 none，
  理由写明被闸门拦下。sell 信号不受影响 —— 空头环境正是要平仓的时候。
  闸门实现：market_regime.py（60 秒缓存）

单独运行：
  python strategy/momentum.py                 # 扫描默认池
  python strategy/momentum.py AAPL,NVDA,SMH   # 指定标的
  python strategy/momentum.py SPY --no-gate   # 关掉闸门对比
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import data_feed

DEF_SYMBOLS = config.DEF_SYMBOLS


def fetch(symbol, period="6mo"):
    return data_feed.daily(symbol, period=period)


def market_gate(ttl=None):
    """当前市场闸门。返回 dict 或 None（取数失败时返回 None → 由调用方决定是否放行）。"""
    try:
        from market_regime import regime
        return regime(ttl=ttl)
    except Exception as e:
        return {"risk_on": None, "reason": f"闸门取数失败: {e}", "error": True}


def signal(df, gate=None, gate_enforced=True):
    """返回 dict(side, price, reason, stop, gated, ma20)"""
    if df is None or len(df) < 25:
        return {"side": "none", "reason": "数据不足", "gated": False}

    c = df["Close"]
    v = df["Volume"]
    close = float(c.iloc[-1])
    prev = float(c.iloc[-2])
    ma10 = float(c.rolling(10).mean().iloc[-1])
    ma20 = float(c.rolling(20).mean().iloc[-1])
    hi20 = float(c.iloc[-21:-1].max())
    vol20 = float(v.iloc[-21:-1].mean())
    vr = float(v.iloc[-1]) / vol20 if vol20 else 0.0
    chg = (close / prev - 1) * 100

    risk_on = None if gate is None else gate.get("risk_on")
    gate_reason = "" if gate is None else gate.get("reason", "")

    want_buy = (close > ma20) and (close > hi20 * 0.97) and (vr > 1.3) and (chg > 1)

    if want_buy:
        if gate_enforced and risk_on is False:
            return {"side": "none", "price": close, "gated": True, "ma20": ma20, "stop": None,
                    "reason": f"信号成立但被市场闸门拦截：{gate_reason}"}
        return {"side": "buy", "price": close, "gated": False, "ma20": ma20,
                "reason": (f"站上MA20({ma20:.2f}) 逼近20日高{hi20:.2f} 量比{vr:.2f} 涨{chg:.1f}%"),
                "stop": round(max(ma10, close * 0.97), 2)}

    if close < ma10:
        return {"side": "sell", "price": close, "gated": False, "ma20": ma20, "stop": None,
                "reason": f"跌破MA10({ma10:.2f})，平仓信号"}

    return {"side": "none", "price": close, "gated": False, "ma20": ma20, "stop": None,
            "reason": f"close={close:.2f} MA20={ma20:.2f} 20日高={hi20:.2f} 量比={vr:.2f} 涨{chg:+.1f}%"}


def scan(symbols=None, gate=None, use_gate=None):
    """扫描一组标的。use_gate=None 时读 REQUIRE_MARKET_GATE（默认 true）。"""
    symbols = symbols or DEF_SYMBOLS
    if use_gate is None:
        use_gate = config.envb("REQUIRE_MARKET_GATE", True)
    if use_gate and gate is None:
        gate = market_gate()

    out = []
    for s in symbols:
        try:
            df = fetch(s)
            sig = signal(df, gate=gate, gate_enforced=bool(use_gate))
            sig["symbol"] = s
        except Exception as e:
            sig = {"symbol": s, "side": "none", "reason": f"失败: {type(e).__name__}: {e}", "gated": False}
        out.append(sig)
    return out


def exit_check(df):
    """持仓退出检查：跌破 MA10 返回 True。"""
    if df is None or len(df) < 11:
        return False, "数据不足"
    c = df["Close"]
    close = float(c.iloc[-1])
    ma10 = float(c.rolling(10).mean().iloc[-1])
    if close < ma10:
        return True, f"收盘 {close:.2f} 跌破 MA10 {ma10:.2f}"
    return False, f"收盘 {close:.2f} 站在 MA10 {ma10:.2f} 上方"


if __name__ == "__main__":
    config.load_env()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    no_gate = "--no-gate" in sys.argv
    syms = [s.strip().upper() for s in args[0].split(",")] if args else DEF_SYMBOLS

    g = market_gate(ttl=0) if not no_gate else None
    if g:
        print(f"市场闸门: {'✅ 多头' if g.get('risk_on') else '⛔ 空头'}  {g.get('reason', '')}\n")
    elif no_gate:
        print("市场闸门: 已关闭（--no-gate）\n")

    for s in scan(syms, gate=g, use_gate=not no_gate):
        tag = {"buy": "✅买入", "sell": "🔴卖出", "none": "－  "}[s["side"]]
        if s.get("gated"):
            tag = "⛔闸门"
        print(f"  {s['symbol']:<6} {tag}  {s.get('price', 0):>9.2f}  {s['reason']}")
