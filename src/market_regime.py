# -*- coding: utf-8 -*-
"""市场闸门：基准指数（默认 SPY）相对 MA20 的多空状态。空头环境禁止做多信号。

判定口径（与已验证结论一致：MA20 上下决定生死）：
  risk_on = 现价 > MA20
  MA20 用最近 20 个交易日收盘，最后一根用实时价替换当日未完成日线，
  这样盘中闸门跟着价格动，而不是被昨日收盘钉死。

单独运行：python market_regime.py
         python market_regime.py QQQ 50
"""
import os, sys, json, time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import data_feed
import config
import session

CACHE = os.path.join(config.DATA_DIR, "regime_cache.json")


def _sma(vals):
    return sum(vals) / len(vals) if vals else 0.0


def _bar_date(idx_last):
    return idx_last.date() if hasattr(idx_last, "date") else idx_last


def regime(benchmark=None, ma=None, ttl=None, live_price=True):
    """返回 dict(benchmark, close, ma, dist_pct, risk_on, asof, source, reason)"""
    benchmark = (benchmark or config.env("REGIME_BENCHMARK", "SPY")).upper()
    ma = int(ma or config.envi("REGIME_MA", 20))
    ttl = int(ttl if ttl is not None else config.envi("REGIME_TTL_SEC", 120))

    if ttl > 0 and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE))
            if (c.get("benchmark") == benchmark and c.get("ma") == ma
                    and time.time() - c.get("ts", 0) < ttl):
                return c["data"]
        except Exception:
            pass

    df = data_feed.daily(benchmark, period="6mo", ttl=max(ttl, 60))
    closes = [float(x) for x in df["Close"].tolist() if x == x]
    today = session.ny_date()
    last_day = _bar_date(df.index[-1])

    # 日线是否已含今日这根；今日是否还在交易（周末/节假日实时价就是上一交易日收盘，
    # 此时绝不能当新 bar 追加，否则窗口错位、MA 偏掉）。
    same_day = last_day >= today
    new_bar = session.is_trading_day(today) and today > last_day and session.phase() != "holiday"

    px = closes[-1]
    src = "日线收盘"
    if live_price and (same_day or new_bar):
        try:
            lp = data_feed.last_price(benchmark, ttl=int(os.getenv("REGIME_PRICE_TTL_SEC", "300")))
            if lp and lp > 0:
                px = lp
                src = "实时价替换当日" if same_day else "实时价补当日"
        except Exception:
            pass

    if same_day:
        series = closes[:-1] + [px]          # 用实时价替换当日未完成 bar
    elif new_bar:
        series = closes + [px]               # 今日还没有日线，追加一根
    else:
        px = closes[-1]                      # 非交易日/数据未更新：退回最后收盘
        src = "日线收盘"
        series = closes[:]
    window = series[-ma:]
    ma_val = _sma(window)
    dist = (px / ma_val - 1) * 100 if ma_val else 0.0
    risk_on = px > ma_val

    out = {
        "benchmark": benchmark,
        "close": round(px, 4),
        "ma": round(ma_val, 4),
        "ma_period": ma,
        "dist_pct": round(dist, 3),
        "risk_on": bool(risk_on),
        "bars": len(closes),
        "window": len(window),
        "source": src,
        "asof": str(df.index[-1])[:10],
        "reason": (f"{benchmark} {px:.2f} {'>' if risk_on else '≤'} MA{ma} {ma_val:.2f}"
                   f"（{dist:+.2f}%）→ {'多头环境，允许做多' if risk_on else '空头环境，禁止做多'}"),
    }
    if ttl > 0:
        try:
            os.makedirs(config.DATA_DIR, exist_ok=True)
            json.dump({"ts": time.time(), "benchmark": benchmark, "ma": ma, "data": out},
                      open(CACHE, "w"), ensure_ascii=False, indent=1)
        except Exception:
            pass
    return out


def allow_long(benchmark=None, ma=None, ttl=None):
    """给策略用的布尔闸门：返回 (ok, reason, regime_dict)"""
    r = regime(benchmark, ma, ttl)
    return r["risk_on"], r["reason"], r


def regime_history(benchmark=None, ma=None, period="1y"):
    """历史逐日闸门：{date: risk_on}，回测用「当天基准是否在 MA20 上方」。"""
    benchmark = (benchmark or config.env("REGIME_BENCHMARK", "SPY")).upper()
    ma = int(ma or config.envi("REGIME_MA", 20))
    df = data_feed.daily(benchmark, period=period, ttl=3600)
    closes = [float(x) for x in df["Close"].tolist()]
    idx = list(df.index)
    out = {}
    for i in range(ma - 1, len(closes)):
        out[_bar_date(idx[i])] = closes[i] > _sma(closes[i - ma + 1:i + 1])
    return out


if __name__ == "__main__":
    bench = sys.argv[1] if len(sys.argv) > 1 else None
    ma = int(sys.argv[2]) if len(sys.argv) > 2 else None
    r = regime(bench, ma, ttl=0)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    ok, _, _ = allow_long(bench, ma, ttl=0)
    print("\n闸门:", "✅ 允许做多" if ok else "⛔ 禁止做多（只平不开）")
    h = regime_history(bench, ma)
    print("\n最近 10 日闸门:")
    for d in sorted(h)[-10:]:
        print(f"  {d}  {'✅ risk_on ' if h[d] else '⛔ risk_off'}")
