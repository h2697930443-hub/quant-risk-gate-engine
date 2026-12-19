#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ETF 实际持仓状态读写。任务判断"资金能不能用来打板"时读这个，不是读策略建议。

用法：
  python3 etf_state.py show                          # 看当前状态
  python3 etf_state.py set --cash 30000 --hold ''    # 设为空仓
  python3 etf_state.py set --cash 1700 --hold '511010:200:141.449'
  python3 etf_state.py check                         # 输出打板资格（任务用这个）
"""
import argparse, json, os, sys, datetime

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "etf_state.json")
STOCK_ETFS = {"510300", "510500", "159915", "588000", "513100", "513500", "518880"}

def load():
    try:
        return json.load(open(PATH))
    except Exception:
        return {"holdings": [], "cash": 30000}

def save(s):
    s["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(s, open(PATH, "w"), ensure_ascii=False, indent=1)

def gate():
    """返回 (可否打板, 原因, 可用资金)"""
    s = load()
    hs = s.get("holdings") or []
    cash = float(s.get("cash") or 0)
    if not hs:
        return True, f"空仓，可用现金 ¥{cash:,.0f}", cash
    codes = {h.split(":")[0] for h in hs}
    if codes & STOCK_ETFS:
        names = "、".join(sorted(codes & STOCK_ETFS))
        return False, f"持股票类 ETF（{names}），资金占用，打板静默", cash
    if codes == {"511010"}:
        return True, f"持国债 511010，T+0 可变现（卖出成本 ¥0.5/笔），现金 ¥{cash:,.0f}", cash
    return True, f"持仓 {'、'.join(sorted(codes))}，请人工确认", cash

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show"); sub.add_parser("check")
    st = sub.add_parser("set")
    st.add_argument("--cash", type=float, required=True)
    st.add_argument("--hold", default="", help="逗号分隔，格式 代码:份数:成本价")
    a = ap.parse_args()

    if a.cmd == "show":
        s = load()
        print(json.dumps(s, ensure_ascii=False, indent=1))
    elif a.cmd == "set":
        holds = [h.strip() for h in a.hold.split(",") if h.strip()]
        save({"holdings": holds, "cash": a.cash})
        print(f"已更新：持仓 {holds or '空仓'}，现金 ¥{a.cash:,.0f}")
    else:
        ok, why, cash = gate()
        print(f"{'✅ 打板可做' if ok else '❌ 打板静默'}｜{why}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
