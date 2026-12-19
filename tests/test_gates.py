#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闸门与风控的离线验证（不联网、不碰券商）。

覆盖：
  1. 动量信号在空头环境被拦截 / 多头环境放行
  2. ORB 突破的量能过滤（1.5x 放行、2.0x 拦截）
  3. ORB 突破在空头环境被拦截
  4. 回测层 gate_ok=False 直接不交易
  5. 风控：单票上限、单笔上限、市价单、日亏熔断、持仓数上限
  6. run_loop 的「信号 → 定量 → 下单」串联（Mock 券商）

运行：.venv/bin/python test_gates.py
"""
import os
import sys
import datetime as dt

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import pandas as pd
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
PASS = []


def check(name, cond, detail=""):
    PASS.append((name, bool(cond), detail))
    print(f"  {'✅' if cond else '❌'} {name}{('  | ' + detail) if detail else ''}")


# ── 造数据 ─────────────────────────────────────────────────
def fake_daily():
    idx = pd.date_range("2026-09-01", periods=30, freq="D")
    closes = [100 + i * 0.1 for i in range(29)] + [105.0]
    vols = [1_000_000] * 29 + [3_000_000]
    return pd.DataFrame({"Open": closes, "High": [c * 1.01 for c in closes],
                         "Low": [c * 0.99 for c in closes], "Close": closes,
                         "Volume": vols}, index=idx)


def fake_intraday(brk_vol=1600):
    t0 = dt.datetime(2026, 11, 6, 9, 30, tzinfo=NY)  # 周五
    rows, idx = [], []
    plan = [
        (0, 100.0, 100.5, 99.5, 100.2, 1000),   # 区间
        (5, 100.2, 100.4, 99.8, 100.0, 1000),
        (10, 100.0, 100.5, 99.6, 100.3, 1000),
        (15, 100.3, 100.45, 99.9, 100.1, 1000),  # 未破 100.5
        (20, 100.1, 101.20, 100.0, 101.0, brk_vol),  # 突破，量能可变
        (25, 101.0, 101.3, 100.8, 101.1, 1200),
    ]
    for m, o, h, l, c, v in plan:
        idx.append(t0 + dt.timedelta(minutes=m))
        rows.append({"Open": o, "High": h, "Low": l, "Close": c, "Volume": v})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


GATE_ON = {"risk_on": True, "reason": "SPY 800.00 > MA20 780.00（+2.56%）→ 多头环境，允许做多"}
GATE_OFF = {"risk_on": False, "reason": "SPY 735.29 ≤ MA20 763.36（-3.68%）→ 空头环境，禁止做多"}


def main():
    print("\n【1】动量信号 · 市场闸门")
    from strategy.momentum import signal
    df = fake_daily()
    s_on = signal(df, gate=GATE_ON, gate_enforced=True)
    s_off = signal(df, gate=GATE_OFF, gate_enforced=True)
    s_raw = signal(df, gate=None, gate_enforced=True)
    print(f"     原始信号 side={s_raw['side']} | {s_raw['reason']}")
    check("多头环境 → buy", s_on["side"] == "buy", s_on["reason"])
    check("空头环境 → none 且 gated", s_off["side"] == "none" and s_off.get("gated") is True,
          s_off["reason"])
    check("关闭闸门时信号仍可复现", s_raw["side"] == "buy")

    print("\n【2】ORB 量能过滤")
    import strategy.orb as orb
    import data_feed
    real = data_feed.intraday
    data_feed.intraday = lambda *a, **k: fake_intraday(brk_vol=1600)
    try:
        now = dt.datetime(2026, 11, 6, 11, 0, tzinfo=NY)
        sig = orb.live_signal("TEST", gate=GATE_ON, vol_mult=1.5, now=now)
        print(f"     vol_mult=1.5 → side={sig['side']} 量比={sig.get('vol_ratio')} | {sig['reason']}")
        check("量比 1.6 ≥ 1.5 → buy", sig["side"] == "buy", sig["reason"])

        sig2 = orb.live_signal("TEST", gate=GATE_ON, vol_mult=2.0, now=now)
        check("量比 1.6 < 2.0 → 不出信号", sig2["side"] == "none" and not sig2.get("vol_ok", True),
              sig2["reason"])

        sig3 = orb.live_signal("TEST", gate=GATE_OFF, vol_mult=1.5, now=now)
        check("空头环境突破 → 被闸门拦", sig3["side"] == "none" and sig3.get("gated") is True,
              sig3["reason"])

        sig4 = orb.live_signal("TEST", gate=GATE_ON, vol_mult=1.5,
                               now=dt.datetime(2026, 11, 6, 9, 42, tzinfo=NY))
        check("09:42 区间未成型 → 无信号", sig4["side"] == "none", sig4["reason"])
    finally:
        data_feed.intraday = real

    print("\n【3】ORB 回测层过滤")
    day = fake_intraday(brk_vol=1600)
    r_gate_off = orb.backtest_day(day, vol_mult=1.5, gate_ok=False)
    r_vol_off = orb.backtest_day(day, vol_mult=1.5, gate_ok=True)
    r_vol_hi = orb.backtest_day(day, vol_mult=2.0, gate_ok=True)
    check("gate_ok=False → 不交易", r_gate_off.get("traded") is False, str(r_gate_off))
    check("闸门开+量能达标 → 成交", r_vol_off.get("traded") is True,
          f"entry={r_vol_off.get('entry')} vol_ratio={r_vol_off.get('vol_ratio')}")
    check("量能阈值过高 → 不交易", r_vol_hi.get("traded") is False, str(r_vol_hi))

    print("\n【4】风控硬线")
    from risk import RiskGuard
    rg = RiskGuard(30000, state_file="data/risk_state.test.json")
    ok, why = rg.check_order("SPY", 10, 735.29, "limit")
    check("大额单被拒", not ok, why)
    ok, why = rg.check_order("SPY", 1, 735.29, "market")
    check("市价单被拒", not ok, why)
    ok, why = rg.check_order("SPY", 1, 735.29, "limit")
    check("合规限价单放行", ok, why)
    qty, why = rg.size_by_stop(735.29, 720.00)
    check("按止损定量 ≥1 股", qty >= 1, f"qty={qty} {why}")
    rg.state["start_equity"] = 30000
    rg.equity = 30000
    ok, why = rg.check_open("MSFT", [1, 2, 3, 4, 5], held_symbols=[])
    check("持仓数达上限 → 不开新仓", not ok, why)
    rg.equity = 30000 * 0.97  # -3%
    check("日亏 3% → 熔断", rg.halted(), rg.halted_reason())
    ok, why = rg.check_order("AAPL", 1, 340.0, "limit")
    check("熔断后拒单", not ok, why)

    print("\n【5】run_loop 串联：信号 → 定量 → 下单")
    from broker.mock_broker import MockBroker
    import run_loop as rl
    FAKE_NOW = dt.datetime(2026, 11, 6, 11, 0, tzinfo=NY)   # 周五盘中
    br = MockBroker(equity=30000, prices={"SPY": 735.29, "TEST": 101.1})
    loop = rl.TradingLoop(br, ["TEST"], dry_run=False, use_orb=True, use_momentum=False,
                          force_open=True, now_fn=lambda: FAKE_NOW,
                          state_file="data/loop_state.test.json")
    loop.rg = RiskGuard(30000, state_file="data/risk_state.test.json")
    loop.rg.equity = 30000
    loop.rg.state = {"date": rl.session.ny_date(FAKE_NOW).isoformat(), "start_equity": 30000,
                     "realized": 0.0, "trades": 0}
    loop.gate = GATE_ON
    loop.state = rl._blank_state()

    real_intraday = data_feed.intraday
    data_feed.intraday = lambda *a, **k: fake_intraday(brk_vol=1600)
    try:
        n = loop.entry_orders()
    finally:
        data_feed.intraday = real_intraday
    orders = br.open_orders()
    all_orders = list(br._orders.values())
    check("产生 1 笔开仓", n == 1, f"placed={n}")
    check("下单标的正确", len(all_orders) == 1 and all_orders[0].symbol == "TEST",
          str([(o.symbol, o.qty, o.limit_price, o.status) for o in all_orders]))
    if all_orders:
        o = all_orders[0]
        check("股数受单票上限约束（≤3000 美元）", o.qty * (o.limit_price or 0) <= 3000,
              f"qty={o.qty} 金额≈{o.qty * (o.limit_price or 0):.0f}")
        check("限价单非市价", o.limit_price is not None, f"limit={o.limit_price}")
    check("状态记录入场", "TEST" in loop.state["entered"], str(list(loop.state["entered"])))

    print("\n【6】同标的重复开仓被拦")
    data_feed.intraday = lambda *a, **k: fake_intraday(brk_vol=1600)
    try:
        n2 = loop.entry_orders()
    finally:
        data_feed.intraday = real_intraday
    check("已持有/已入场 → 不再开", n2 == 0, f"placed={n2}")

    print("\n【7】PDT 日内交易次数约束（净值 < 25k）")
    rg2 = RiskGuard(20000, state_file="data/risk_state.test2.json")
    rg2.equity = 20000
    rg2.state = {"date": rl.session.ny_date().isoformat(), "start_equity": 20000,
                 "realized": 0.0, "trades": 0, "daytrades": []}
    blocked, why = rg2.pdt_blocked(daytrade_count=2, is_intraday=True)
    check("已用 2/3 → 允许日内开仓", not blocked, why or "ok")
    blocked, why = rg2.pdt_blocked(daytrade_count=3, is_intraday=True)
    check("已用 3/3 → 拒绝日内开仓", blocked, why)
    blocked, why = rg2.pdt_blocked(daytrade_count=3, is_intraday=False)
    check("隔夜开仓不受 PDT 限制", not blocked, why or "ok")
    ok, why = rg2.check_order("SPY", 1, 700.0, "limit")
    ok2, why2 = rg2.check_open("SPY", [], held_symbols=[], daytrade_count=3, is_intraday=True)
    check("check_open 透传 PDT 拦截", not ok2, why2)
    rg2.equity = 30000
    blocked, why = rg2.pdt_blocked(daytrade_count=9, is_intraday=True)
    check("净值 ≥ 25k 不受 PDT 约束", not blocked, why or "ok")
    rg2.equity = 20000
    for i in range(3):
        rg2.note_daytrade(f"AAA{i}")
    check("本地 round-trip 记账 = 3", rg2.local_daytrades_5d() == 3,
          f"local_daytrades_5d={rg2.local_daytrades_5d()}")
    blocked, why = rg2.pdt_blocked(daytrade_count=None, is_intraday=True)
    check("无券商口径时用本地记账拦截", blocked, why)

    print("\n【8】价差闸门（IEX 盘后 7% 价差的实测教训）")
    br2 = MockBroker(equity=30000, prices={"TEST": 101.1}, spread_bps=100)   # 1% 价差
    loop2 = rl.TradingLoop(br2, ["TEST"], dry_run=False, use_orb=True, use_momentum=False,
                           force_open=True, now_fn=lambda: FAKE_NOW,
                           state_file="data/loop_state.test.json")
    loop2.rg = RiskGuard(30000, state_file="data/risk_state.test.json")
    loop2.rg.equity = 30000
    loop2.rg.state = {"date": rl.session.ny_date(FAKE_NOW).isoformat(), "start_equity": 30000,
                      "realized": 0.0, "trades": 0, "daytrades": []}
    loop2.gate = GATE_ON
    loop2.state = rl._blank_state()
    data_feed.intraday = lambda *a, **k: fake_intraday(brk_vol=1600)
    try:
        n3 = loop2.entry_orders()
    finally:
        data_feed.intraday = real_intraday
    check("价差 1% > 阈值 0.8% → 不下单", n3 == 0, f"placed={n3}")
    check("拦截原因已记录",
          any("价差" in str(v) for v in loop2.state["skipped"].values()),
          str(loop2.state["skipped"]))

    br3 = MockBroker(equity=30000, prices={"TEST": 101.1}, spread_bps=2)     # 0.02% 价差
    check("窄价差下 spread_pct 计算正确", abs(br3.quote_detail("TEST")["spread_pct"] - 0.02) < 0.05,
          f"spread_pct={br3.quote_detail('TEST')['spread_pct']}")

    print("\n" + "=" * 60)
    bad = [p for p in PASS if not p[1]]
    print(f"通过 {len(PASS) - len(bad)}/{len(PASS)}")
    for n, _, d in bad:
        print(f"  ✗ {n} | {d}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
