#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""标的池筛选器：把「稳重」翻译成 5 条硬条件，用数据筛，不靠人挑。

为什么是规则不是名单：
  名单不可回测、不可复现、不能每周更新；规则可以。这套系统要的是「信号来了能机械执行」，
  一旦池子里有主观偏好，人就会在信号出现时犹豫（"这公司估值太高"），执行纪律就废了。

5 条硬条件（阈值都可在 .env 覆盖）：
  1. 趋势向上   收盘 > MA20 且 MA20 五日斜率 > 0
  2. 长期多头   收盘 > MA50
  3. 波动可控   ATR% < SCREEN_MAX_ATR（默认 3.0%）
  4. 流动性足   20 日日均成交额 > SCREEN_MIN_DOLLAR_VOL（默认 3 亿美元）
  5. 接近高点   距 52 周高 < SCREEN_MAX_DIST_HI（默认 15%）

用法：
  python screener.py                     # 筛默认池
  python screener.py --universe AAPL,NVDA,SPY
  python screener.py --min-pass 4        # 放宽到 4 条
  python screener.py --json              # 输出 JSON，供 run_loop 读取池子
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import config

# 默认候选：大市值 + 宽基 ETF。换池子改这里或传 --universe
DEF_UNIVERSE = [
    "AAPL", "NVDA", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "AVGO", "BRK-B", "LLY",
    "WMT", "JPM", "V", "ORCL", "NFLX", "XOM", "COST", "JNJ", "PG", "ABBV", "BAC",
    "AMD", "KO", "HD", "CRM", "UNH", "IBM", "GE", "MA",
    "SPY", "QQQ", "SMH", "IWM", "DIA",
]


def metrics(sym, ma=20, ma_long=50):
    import yfinance as yf
    d = yf.download(sym, period="1y", interval="1d", progress=False, auto_adjust=True, threads=False)
    if d is None or len(d) == 0:
        return None
    if hasattr(d.columns, "nlevels") and d.columns.nlevels > 1:
        d.columns = d.columns.get_level_values(0)
    d = d.dropna()
    if len(d) < 60:
        return None
    c, v = d["Close"], d["Volume"]
    px = float(c.iloc[-1])
    ma20 = float(c.rolling(ma).mean().iloc[-1])
    ma20_prev = float(c.rolling(ma).mean().iloc[-6])
    ma_long_v = float(c.rolling(ma_long).mean().iloc[-1])
    atr = float((d["High"] - d["Low"]).rolling(14).mean().iloc[-1] / px * 100)
    dv = float((c * v).rolling(20).mean().iloc[-1]) / 1e6
    hi52 = float(c.rolling(252, min_periods=120).max().iloc[-1])
    return dict(sym=sym, px=round(px, 2), ma20=round(ma20, 2), ma_long=round(ma_long_v, 2),
                slope=round((ma20 / ma20_prev - 1) * 100, 2), atr=round(atr, 2),
                dv=round(dv, 0), dist_hi=round((px / hi52 - 1) * 100, 1),
                ret20=round((px / float(c.iloc[-21]) - 1) * 100, 1),
                vol=round(float(c.pct_change().std() * 100 * (252 ** 0.5)), 1))


def evaluate(m, cfg):
    checks = {
        "趋势向上": (m["px"] > m["ma20"]) and (m["slope"] > 0),
        "长期多头": m["px"] > m["ma_long"],
        "波动可控": m["atr"] < cfg["max_atr"],
        "流动性足": m["dv"] > cfg["min_dv"],
        "接近高点": m["dist_hi"] > -cfg["max_dist_hi"],
    }
    m["pass"] = sum(checks.values())
    m["failed"] = [k for k, ok in checks.items() if not ok]
    return m


def run(universe=None, min_pass=5, as_json=False):
    cfg = {
        "max_atr": config.envf("SCREEN_MAX_ATR", 3.0),
        "min_dv": config.envf("SCREEN_MIN_DOLLAR_VOL", 300),
        "max_dist_hi": config.envf("SCREEN_MAX_DIST_HI", 15.0),
    }
    syms = universe or DEF_UNIVERSE
    rows = []
    for s in syms:
        try:
            m = metrics(s)
            if m:
                rows.append(evaluate(m, cfg))
        except Exception:
            pass
    rows.sort(key=lambda x: (-x["pass"], x["atr"]))
    hit = [r for r in rows if r["pass"] >= min_pass]

    if as_json:
        return {"passed": [r["sym"] for r in hit], "rows": rows, "cfg": cfg}

    print(f"候选 {len(rows)} 只 | 硬条件：趋势向上 / 长期多头 / ATR%<{cfg['max_atr']} / "
          f"日均成交额>${cfg['min_dv']:.0f}M / 距52周高<{cfg['max_dist_hi']:.0f}%")
    print(f"通过 ≥{min_pass} 条：{len(hit)} 只\n")
    if hit:
        print(f"{'代码':<7}{'价格':>9}{'ATR%':>7}{'日均$M':>10}{'距高点':>8}{'20日涨幅':>9}{'年化波动':>9}")
        for r in hit:
            print(f"{r['sym']:<7}{r['px']:>9.2f}{r['atr']:>7.2f}{r['dv']:>10,.0f}"
                  f"{r['dist_hi']:>+8.1f}{r['ret20']:>+9.1f}{r['vol']:>8.1f}%")
    else:
        print("  没有标的达标 —— 这种时候正确动作是空仓，不是降低标准")
    near = [r for r in rows if r["pass"] == min_pass - 1][:8]
    if near:
        print(f"\n差一条的（看缺什么）：")
        for r in near:
            print(f"  {r['sym']:<6} 缺：{'、'.join(r['failed'])}")
    return {"passed": [r["sym"] for r in hit], "rows": rows}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default=None)
    ap.add_argument("--min-pass", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    config.load_env()
    u = [x.strip().upper() for x in a.universe.split(",")] if a.universe else None
    out = run(u, a.min_pass, a.json)
    if a.json:
        print(json.dumps(out["passed"]))
