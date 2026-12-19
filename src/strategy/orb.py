# -*- coding: utf-8 -*-
"""ORB 开盘区间突破（5 分钟线）。

原始规则：
  1. 09:30–09:45 ET 的最高/最低 = 区间（orb_minutes 可调）
  2. 09:45 后首次突破上沿 → 做多，止损设区间下沿，收盘前平仓，不留隔夜

【新增 · 两道过滤，缺一不做多】
  A. 市场闸门：基准（默认 SPY）在 MA20 下方 → 当天不出任何做多信号
  B. 突破量能：突破那根 bar 的成交量 ≥ 区间均量 × ORB_VOL_MULT（默认 1.5）

live_signal() 供 run_loop 每 5 分钟调用；backtest()/compare() 用于验证过滤效果。
单独运行：
  python strategy/orb.py                # SPY/SMH/QQQ 三档对比：裸 ORB / +闸门 / +闸门+量能
  python strategy/orb.py SPY            # 单标的
"""
import os
import sys
import datetime as dt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import data_feed

DEF_SYMBOLS = ["SPY", "SMH", "QQQ"]
OPEN_T = dt.time(9, 30)


def _ny():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


# ── 区间与突破 ──────────────────────────────────────────────
def split_orb(day_df, orb_minutes=15):
    """切出（区间 bars, 区间后 bars）。索引必须是 NY 时区。"""
    if day_df is None or len(day_df) == 0:
        return None, None
    orb_end = dt.datetime.combine(day_df.index[0].date(), OPEN_T, _ny()) + dt.timedelta(minutes=orb_minutes)
    orb = day_df[day_df.index < orb_end]
    after = day_df[day_df.index >= orb_end]
    return orb, after


def orb_range(day_df, orb_minutes=15):
    """返回 dict(hi, lo, vol_ref, bars, orb_end, ready)"""
    orb, after = split_orb(day_df, orb_minutes)
    if orb is None or len(orb) < max(2, orb_minutes // 5 - 1):
        return {"ready": False, "reason": f"区间未成型（{0 if orb is None else len(orb)} 根）",
                "hi": None, "lo": None, "vol_ref": None, "bars": 0}
    hi = float(orb["High"].max())
    lo = float(orb["Low"].min())
    vol_ref = float(orb["Volume"].mean())
    return {"ready": True, "hi": round(hi, 4), "lo": round(lo, 4), "vol_ref": vol_ref,
            "bars": len(orb), "after": after,
            "orb_end": str(orb.index[-1] + dt.timedelta(minutes=5)) if len(orb) else None}


# ── 实时信号 ────────────────────────────────────────────────
def live_signal(symbol, gate=None, orb_minutes=None, vol_mult=None, use_gate=None,
                max_chase_bars=2, now=None):
    """当日实时 ORB 信号。返回 dict(side, entry, stop, reason, ...)

    side: buy / none
    只有同时满足「已突破区间上沿」「突破 bar 量能达标」「市场闸门放行」「突破发生在最近
    max_chase_bars 根内」才给 buy，避免追已经跑掉半小时的票。
    """
    import session

    orb_minutes = int(orb_minutes or config.envi("ORB_MINUTES", 15))
    vol_mult = float(vol_mult if vol_mult is not None else config.envf("ORB_VOL_MULT", 1.5))
    if use_gate is None:
        use_gate = config.envb("REQUIRE_MARKET_GATE", True)

    now = session.now_ny(now)
    today = now.date()

    # 尾盘不开新仓：一是给不了持仓时间，二是实盘无法在最后一根 bar 内完成买卖
    cutoff = _cutoff_time()
    if now.time() >= cutoff:
        return {"symbol": symbol, "side": "none",
                "reason": f"已过 ORB 入场截止 {cutoff:%H:%M} ET（当前 {now:%H:%M}），当天不再开仓"}
    if not session.is_trading_day(today):
        return {"symbol": symbol, "side": "none", "reason": "非交易日"}

    open_dt = dt.datetime.combine(today, OPEN_T, _ny())
    if now < open_dt + dt.timedelta(minutes=orb_minutes):
        return {"symbol": symbol, "side": "none",
                "reason": f"区间成型中（{now:%H:%M} ET，需等 {orb_minutes} 分钟）"}

    df = data_feed.intraday(symbol, period="5d", ttl=45)
    day = df[df.index.date == today]
    if len(day) == 0:
        return {"symbol": symbol, "side": "none", "reason": "今日无 5 分钟数据（行情未推送或休市）"}

    r = orb_range(day, orb_minutes)
    if not r["ready"]:
        return {"symbol": symbol, "side": "none", "reason": r["reason"]}

    hi, lo, vol_ref = r["hi"], r["lo"], r["vol_ref"]
    after = r["after"]
    if len(after) == 0:
        return {"symbol": symbol, "side": "none", "hi": hi, "lo": lo,
                "reason": f"区间 {lo:.2f}–{hi:.2f} 已定型，等突破"}

    bars = list(after.iterrows())
    brk_i = None
    for i, (ts, row) in enumerate(bars):
        if float(row["High"]) >= hi:
            brk_i = i
            break
    if brk_i is None:
        last = float(bars[-1][1]["Close"])
        return {"symbol": symbol, "side": "none", "hi": hi, "lo": lo,
                "reason": f"未突破 区间 {lo:.2f}–{hi:.2f}，现价 {last:.2f}"
                          f"（距上沿 {(hi / last - 1) * 100:+.2f}%）"}

    brk_ts, brk_row = bars[brk_i]
    brk_vol = float(brk_row["Volume"])
    vol_ratio = brk_vol / vol_ref if vol_ref else 0.0
    bars_since = len(bars) - 1 - brk_i
    entry = hi
    stop = lo
    risk_pct = (entry - stop) / entry * 100 if entry else 0

    base = {"symbol": symbol, "hi": hi, "lo": lo, "entry": entry, "stop": stop,
            "risk_pct": round(risk_pct, 3), "vol_ratio": round(vol_ratio, 2),
            "bars_since_breakout": bars_since, "breakout_at": str(brk_ts)}

    if use_gate and gate is not None and gate.get("risk_on") is False:
        return {**base, "side": "none", "gated": True,
                "reason": f"已突破但市场闸门拦截：{gate.get('reason', '空头环境')}"}
    if vol_mult > 0 and vol_ratio < vol_mult:
        return {**base, "side": "none", "vol_ok": False,
                "reason": f"突破 @{brk_ts:%H:%M} 但量能不足：量比 {vol_ratio:.2f} < {vol_mult}"}
    if bars_since > max_chase_bars:
        return {**base, "side": "none", "stale": True,
                "reason": f"突破已过 {bars_since} 根（>{max_chase_bars}），不追"}

    last_px = float(bars[-1][1]["Close"])
    if last_px < hi:
        return {**base, "side": "none", "failed": True,
                "reason": f"突破后回落至 {last_px:.2f} < 上沿 {hi:.2f}，不做"}

    tp = config.envf("ORB_TAKE_PROFIT_PCT", 0)
    if tp and float(tp) > 0:
        base["take_profit"] = round(entry * (1 + float(tp) / 100), 2)
    return {**base, "side": "buy", "price": last_px,
            "reason": (f"突破 {hi:.2f}（区间 {lo:.2f}–{hi:.2f}）量比 {vol_ratio:.2f}，"
                       f"止损 {stop:.2f}（风险 {risk_pct:.2f}%）"),
            "target_1r": round(entry + (entry - stop), 2)}


# ── 回测 ────────────────────────────────────────────────────
def _cutoff_time(entry_cutoff=None):
    """入场截止时刻。默认 15:00 ET —— 之后的突破不给持仓时间，且回测里会出现
    「同一根 5 分钟 bar 内买入又卖出」的不可执行成交（这就是 78.6% 胜率的来源）。"""
    entry_cutoff = entry_cutoff or config.env("ORB_ENTRY_CUTOFF", "15:00")
    try:
        hh, mm = [int(x) for x in str(entry_cutoff).split(":")]
        return dt.time(hh, mm)
    except Exception:
        return dt.time(15, 0)


def backtest_day(day_df, orb_minutes=15, stop_buffer=0.0, vol_mult=0.0, gate_ok=True,
                 entry_cutoff=None, take_profit_pct=None):
    """单日回测。gate_ok=False 直接标记不交易；vol_mult>0 时要求突破 bar 量能达标；
    entry_cutoff 之后的突破不视为信号（默认 15:00 ET）。"""
    if not gate_ok:
        return {"traded": False, "reason": "市场闸门关闭"}
    r = orb_range(day_df, orb_minutes)
    if not r["ready"]:
        return {"traded": False}
    hi, lo, vol_ref = r["hi"], r["lo"], r["vol_ref"]
    after = r["after"]
    if len(after) < 2:
        return {"traded": False}

    entry = stop = None
    vol_ratio = None
    exit_px = exit_reason = None

    cutoff = _cutoff_time(entry_cutoff)
    tp = take_profit_pct if take_profit_pct is not None else config.envf("ORB_TAKE_PROFIT_PCT", 0)
    tp = float(tp) if tp and float(tp) > 0 else None
    for ts, row in after.iterrows():
        h = float(row["High"])
        l = float(row["Low"])
        if entry is None and ts.time() > cutoff:
            break                      # 超过入场截止时间，当日不再找信号
        if entry is None and h >= hi:
            vr = float(row["Volume"]) / vol_ref if vol_ref else 0.0
            if vol_mult > 0 and vr < vol_mult:
                continue  # 量能不足，忽略这次突破，等下一次
            entry = hi
            stop = lo - stop_buffer
            vol_ratio = round(vr, 2)
        if entry is not None and tp and float(row["High"]) >= entry * (1 + tp / 100):
            exit_px = entry * (1 + tp / 100)
            exit_reason = "止盈"
            break
        if entry is not None and l <= stop:
            exit_px = stop
            exit_reason = "止损"
            break

    if entry is None:
        return {"traded": False, "reason": "未突破或量能不足"}
    if exit_px is None:
        exit_px = float(after["Close"].iloc[-1])
        exit_reason = "收盘平"
    ret = (exit_px / entry - 1) * 100
    risk = (entry - stop) / entry * 100
    return {"traded": True, "entry": round(entry, 3), "exit": round(exit_px, 3),
            "ret": round(ret, 3), "r_multiple": round(ret / risk, 2) if risk else 0,
            "vol_ratio": vol_ratio, "reason": exit_reason}


def backtest(symbol, period="60d", interval="5m", orb_minutes=15,
             vol_mult=0.0, use_gate=False, bench=None, ma=None, entry_cutoff=None,
             take_profit_pct=None):
    """整段回测。use_gate=True 时按当天基准是否在 MA20 上方逐日开关。"""
    import pandas as pd

    gate_hist = None
    if use_gate:
        from market_regime import regime_history
        gate_hist = regime_history(bench, ma, period="1y")

    df = data_feed.intraday(symbol, period=period, interval=interval, ttl=1800)
    if df is None or df.empty:
        return []
    df = df.tz_convert("America/New_York")
    days = sorted({d.date() for d in df.index})
    trades = []
    for d in days:
        sub = df[df.index.date == d]
        if len(sub) < 10:
            continue
        ok = True if gate_hist is None else bool(gate_hist.get(d, False))
        r = backtest_day(sub, orb_minutes, vol_mult=vol_mult, gate_ok=ok,
                         entry_cutoff=entry_cutoff, take_profit_pct=take_profit_pct)
        if r and r.get("traded"):
            r["date"] = str(d)
            trades.append(r)
    return trades


def stats(trades):
    n = len(trades)
    if n == 0:
        return {"n": 0, "win": 0.0, "avg": 0.0, "total": 0.0}
    wins = sum(1 for t in trades if t["ret"] > 0)
    tot = sum(t["ret"] for t in trades)
    return {"n": n, "win": wins / n * 100, "avg": tot / n, "total": tot}


def compare(symbols=None, period="60d", orb_minutes=15, vol_mult=None):
    symbols = symbols or DEF_SYMBOLS
    vol_mult = float(vol_mult if vol_mult is not None else config.envf("ORB_VOL_MULT", 1.5))
    rows = []
    for s in symbols:
        bare = stats(backtest(s, period, orb_minutes=orb_minutes, vol_mult=0.0, use_gate=False))
        gated = stats(backtest(s, period, orb_minutes=orb_minutes, vol_mult=0.0, use_gate=True))
        full = stats(backtest(s, period, orb_minutes=orb_minutes, vol_mult=vol_mult, use_gate=True))
        rows.append((s, bare, gated, full))
    return rows


if __name__ == "__main__":
    config.load_env()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    syms = [x.strip().upper() for x in args[0].split(",")] if args else DEF_SYMBOLS
    vm = config.envf("ORB_VOL_MULT", 1.5)
    cut = config.env("ORB_ENTRY_CUTOFF", "15:00")
    print(f"ORB 回测（近 60 天 5 分钟线，入场截止 {cut} ET，比较档位的量能阈值固定 1.5x）\n")
    print(f"{'标的':<6} {'裸ORB':>22} {'+MA20闸门':>22} {'+闸门+量能':>22}")
    print(f"{'':<6} {'笔/胜率/累计':>22} {'笔/胜率/累计':>22} {'笔/胜率/累计':>22}")
    for s, bare, gated, full in compare(syms, vol_mult=1.5):
        def f(x):
            return f"{x['n']:>2}笔 {x['win']:>4.1f}% {x['total']:>+6.2f}%"
        print(f"{s:<6} {f(bare):>22} {f(gated):>22} {f(full):>22}")
    print("\n列说明：笔数 / 胜率 / 累计收益（单笔等权，不加杠杆）")
    print(f"当前 .env：ORB_VOL_MULT={vm}（0=关闭量能过滤）, ORB_ENTRY_CUTOFF={cut}")
    print("注意：「+闸门+量能」列在 1.5x 下样本仅 0–5 笔，且突破多发生在尾盘不可执行，")
    print("      实际推荐配置是 ORB_VOL_MULT=0 + ORB_ENTRY_CUTOFF=10:30")
