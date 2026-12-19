#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日复盘：对比「昨日/早盘预期」与「今日实际」，量化偏差。

用法：
  python3 daily_review.py                 # 自动找昨天的预期文件对比今日实际
  python3 daily_review.py --date 2026-11-09

预期文件：data/expectations/YYYY-MM-DD.md（由 9:15 / 15:30 任务写入）
实际数据：站点涨停梯队 + 新浪行情
"""
import argparse, datetime, glob, json, os, re, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib

HERE = os.path.dirname(os.path.abspath(__file__))

def read_expectation(date):
    p = os.path.join(HERE, "data", "expectations", f"{date}.md")
    if not os.path.exists(p): return None
    return open(p, encoding="utf-8").read()

def live(sym):
    try:
        req = urllib.request.Request(f"https://hq.sinajs.cn/list={sym}",
              headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        p = raw.split('"')[1].split(",")
        return {"open": float(p[1]), "prev": float(p[2]), "close": float(p[3]),
                "high": float(p[4]), "low": float(p[5])}
    except Exception:
        return None

def parse_expectation(txt):
    """从预期文件里抓关键数字"""
    out = {}
    def grab(pat):
        m = re.search(pat, txt)
        return m.group(1) if m else None
    out["limit_up_pred"] = grab(r"涨停[^\d]{0,6}(\d{1,3})\s*家")
    out["buy_range"] = re.findall(r"(\d\.\d{2,3})\s*[–\-~]\s*(\d\.\d{2,3})", txt)
    out["action"] = "不买" if "不买" in txt or "不碰" in txt else ("买" if "可买" in txt or "买 " in txt else "未明")
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--date")
    a = ap.parse_args()
    today = a.date or datetime.date.today().isoformat()
    # 找上一个有预期文件的日期
    files = sorted(glob.glob(os.path.join(HERE, "data", "expectations", "*.md")))
    # 优先读"当天"的预期文件（那是盘前写的今日预期），没有再往前找
    prev = None
    cur_file = os.path.join(HERE, "data", "expectations", f"{today}.md")
    if os.path.exists(cur_file):
        prev = today
    else:
        for f in reversed(files):
            d = os.path.basename(f)[:-3]
            if d < today:
                prev = d; break
    print(f"复盘日期：{today}" + (f"  对比基准：{prev}" if prev else "  （无历史预期）"))
    print("=" * 60)

    # 实际数据
    tok = lib.token()
    lad = lib.get("/limit-ladder", tok) if tok else None
    act = {}
    if lad:
        items = lad.get("items") or []
        act["trade_date"] = lad.get("trade_date")
        act["limit_up"] = lad.get("limit_up_count")
        act["broken"] = lad.get("broken_count")
        act["seal_rate"] = lad.get("seal_rate")
        act["highest"] = lad.get("highest_level")
        act["broken_rate"] = round(act["broken"] / (act["limit_up"] + act["broken"]) * 100, 1) if act["limit_up"] else 0
    tech = live("sz159516")
    idx = live("sh000001")
    sz = live("sz399001")

    print(f"\n【今日实际】{act.get('trade_date','')}")
    if act:
        print(f"  涨停 {act['limit_up']} 家（炸板 {act['broken']}，炸板率 {act['broken_rate']}%）封板率 {act['seal_rate']}% 最高 {act['highest']} 板")
    if tech:
        print(f"  159516  开 {tech['open']:.3f}  收 {tech['close']:.3f}（{(tech['close']/tech['prev']-1)*100:+.2f}%）高 {tech['high']:.3f} 低 {tech['low']:.3f}")
    if idx:
        print(f"  上证 {idx['close']:.2f}（{(idx['close']/idx['prev']-1)*100:+.2f}%）")
    if sz:
        print(f"  深证 {sz['close']:.2f}（{(sz['close']/sz['prev']-1)*100:+.2f}%）")

    # 对比
    if prev:
        txt = read_expectation(prev)
        if txt:
            pred = parse_expectation(txt)
            print(f"\n【昨日预期 vs 今日实际】")
            if pred["limit_up_pred"] and act.get("limit_up"):
                p = int(pred["limit_up_pred"]); r = act["limit_up"]
                print(f"  涨停家数：预期 {p} 家 → 实际 {r} 家  偏差 {r-p:+d} 家（{'低估' if r>p else '高估' if r<p else '准确'}）")
            if tech and pred["buy_range"]:
                lo, hi = float(pred["buy_range"][0][0]), float(pred["buy_range"][0][1])
                print(f"  159516 买点区间：预期 {lo}–{hi}")
                hit = "进入区间" if lo <= tech["low"] <= hi or lo <= tech["close"] <= hi or lo <= tech["high"] <= hi else "未进入"
                print(f"    今日 低{tech['low']:.3f} 高{tech['high']:.3f} 收{tech['close']:.3f} → {hit}")
            print(f"  昨日结论：{pred['action']}")
    else:
        print("\n  （首次运行，无历史预期可对比，从明天开始才有偏差数据）")

    # 纪律检查
    print(f"\n【今日纪律检查】")
    holds, cash = [], 0
    try:
        st = json.load(open(os.path.join(HERE, "data", "etf_state.json")))
        holds = st.get("holdings") or []; cash = st.get("cash") or 0
    except Exception:
        pass
    print(f"  持仓：{holds if holds else '空仓'}   现金 ¥{cash:,.0f}")
    if not holds and act.get("broken_rate", 0) > 50:
        print(f"  炸板率 {act['broken_rate']}% >50%，今天空仓是对的")
    return 0

if __name__ == "__main__":
    sys.exit(main())
