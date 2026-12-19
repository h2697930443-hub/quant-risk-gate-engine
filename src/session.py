# -*- coding: utf-8 -*-
"""美股交易时段判定（纯标准库，zoneinfo）。节假日与提前收盘日已内置 2026–2027。

单独运行：python session.py
"""
import datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

OPEN = dt.time(9, 30)
CLOSE = dt.time(16, 0)
EARLY_CLOSE = dt.time(13, 0)
PREMARKET = dt.time(4, 0)
AFTERHOURS_END = dt.time(20, 0)

# 全天休市
HOLIDAYS = {
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}

# 13:00 ET 提前收盘
EARLY_CLOSES = {
    "2026-07-02", "2026-11-27", "2026-12-24",
    "2027-11-26",
}


def now_ny(now=None):
    if now is None:
        return dt.datetime.now(NY)
    if now.tzinfo is None:
        return now.replace(tzinfo=NY)
    return now.astimezone(NY)


def ny_date(now=None):
    return now_ny(now).date()


def is_trading_day(d=None):
    d = d or ny_date()
    if isinstance(d, dt.datetime):
        d = d.astimezone(NY).date()
    if d.weekday() >= 5:
        return False
    return d.isoformat() not in HOLIDAYS


def close_time(d=None):
    d = d or ny_date()
    return EARLY_CLOSE if d.isoformat() in EARLY_CLOSES else CLOSE


def phase(now=None):
    """pre / open / post / closed / holiday"""
    t = now_ny(now)
    d = t.date()
    if not is_trading_day(d):
        return "holiday"
    ct = close_time(d)
    if PREMARKET <= t.time() < OPEN:
        return "pre"
    if OPEN <= t.time() < ct:
        return "open"
    if ct <= t.time() < AFTERHOURS_END:
        return "post"
    return "closed"


def is_open(now=None, pad_minutes=0):
    """盘中判定。pad_minutes>0 则开盘后 N 分钟内视为未开盘（等区间成型）。"""
    t = now_ny(now)
    d = t.date()
    if not is_trading_day(d):
        return False
    ct = close_time(d)
    start = dt.datetime.combine(d, OPEN, NY) + dt.timedelta(minutes=pad_minutes)
    end = dt.datetime.combine(d, ct, NY)
    return start <= t < end


def minutes_to_close(now=None):
    t = now_ny(now)
    d = t.date()
    return (dt.datetime.combine(d, close_time(d), NY) - t).total_seconds() / 60.0


def minutes_since_open(now=None):
    t = now_ny(now)
    return (t - dt.datetime.combine(t.date(), OPEN, NY)).total_seconds() / 60.0


def next_open(now=None):
    """返回下一个开盘时刻（NY 时区）。"""
    t = now_ny(now)
    d = t.date()
    for i in range(0, 15):
        day = d + dt.timedelta(days=i)
        if not is_trading_day(day):
            continue
        cand = dt.datetime.combine(day, OPEN, NY)
        if cand > t:
            return cand
    return None


def seconds_to_next_open(now=None, cap=1800):
    nxt = next_open(now)
    if nxt is None:
        return cap
    return max(1.0, min(cap, (nxt - now_ny(now)).total_seconds()))


def describe(now=None):
    t = now_ny(now)
    p = phase(t)
    label = {"pre": "盘前", "open": "盘中", "post": "盘后", "closed": "已收盘", "holiday": "休市"}[p]
    if p == "open":
        return f"{t:%Y-%m-%d %H:%M ET} {label}  距收盘 {minutes_to_close(t):.0f} 分钟"
    nxt = next_open(t)
    return f"{t:%Y-%m-%d %H:%M ET} {label}  下一开盘 {nxt:%Y-%m-%d %H:%M} ET" if nxt else f"{t:%Y-%m-%d %H:%M ET} {label}"


if __name__ == "__main__":
    print("现在     :", describe())
    print("纽约日期 :", ny_date())
    print("是否盘中 :", is_open(pad_minutes=15))
    n = 0
    t = now_ny()
    print("\n未来 10 个交易日:")
    for i in range(1, 25):
        d = t.date() + dt.timedelta(days=i)
        if is_trading_day(d):
            n += 1
            flag = " (13:00 提前收盘)" if d.isoformat() in EARLY_CLOSES else ""
            print(f"  {d} {d.strftime('%a')}{flag}")
            if n >= 10:
                break
