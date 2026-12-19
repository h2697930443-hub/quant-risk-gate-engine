#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""熊市停手过滤器：找出能提前识别熊市、避免亏钱的信号。

测试四种过滤器（在现有 A 规则基础上叠加）：
  F1  MA20 上行（20日斜率 > 0）
  F2  MA60 上行（60日斜率 > 0）
  F3  价格在 MA60 上方
  F4  距 60 日高点距离 < 15%（不在深跌中）
"""
import json, statistics as st, os

CACHE = "data/bt_cache/sz399363.json"

def ma(cl, n, i):
    return sum(cl[i-n+1:i+1])/n if i >= n-1 else None

def run(bars, filt=None, stop=3.0, hold=3, cost=0.02):
    cl = [b["c"] for b in bars]
    n = len(cl); trades = []
    i = 65
    while i + hold < n:
        ma20 = ma(cl, 20, i); ma20_prev = ma(cl, 20, i-10)
        ma60 = ma(cl, 60, i)
        if ma20 is None or ma20_prev is None or ma60 is None: i += 1; continue
        gap20 = (cl[i]/ma20-1)*100
        buy = (-6 <= gap20 < -3) or (-3 <= gap20 < -1.5) or (gap20 > 3)
        if buy and filt:
            if filt == "F1" and not (ma20 > ma20_prev): buy = False
            elif filt == "F2":
                ma60_prev = ma(cl, 60, i-10)
                if not (ma60_prev and ma60 > ma60_prev): buy = False
            elif filt == "F3" and not (cl[i] > ma60): buy = False
            elif filt == "F4":
                hi60 = max(cl[max(0,i-59):i+1])
                if (hi60-cl[i])/hi60*100 > 15: buy = False
        if buy:
            e = cl[i]; ex = e
            for d in range(1, hold+1):
                k = min(i+d, n-1)
                if (cl[k]/e-1)*100 < -stop: ex = e*(1-stop/100); break
                ex = cl[k]
            trades.append({"d": bars[i]["d"], "ret": (ex/e-1)*100-cost})
            i += hold
        else:
            i += 1
    return trades

def seg(bars, s, e): return [b for b in bars if s <= b["d"] <= e]

def rep(tag, t):
    if len(t) < 5: return f"{tag:<14} {len(t):>3}笔（少）"
    r = [x["ret"] for x in t]
    return f"{tag:<14} {len(t):>3}笔  均{st.mean(r):>+6.2f}%  胜{sum(1 for x in r if x>0)/len(r)*100:>3.0f}%  累计{sum(r):>+7.1f}%"

if __name__ == "__main__":
    bars = json.load(open(CACHE))
    periods = [("牛市 2020-2021", "2020-04-01","2021-12-31"),
               ("熊市 2022", "2022-01-01","2022-12-31"),
               ("震荡 2023-2026", "2023-01-01","2026-11-09"),
               ("全程", "2020-01-01","2026-11-09")]
    filters = [None, "F1", "F2", "F3", "F4"]
    labels = {None:"无过滤", "F1":"F1 MA20上行", "F2":"F2 MA60上行", "F3":"F3 价>MA60", "F4":"F4 距高点<15%"}
    for name, s, e in periods:
        b = seg(bars, s, e)
        if len(b) < 60: continue
        print(f"=== {name}（{len(b)} 天）===")
        for f in filters:
            print("  " + rep(labels[f], run(b, f)))
        print()
