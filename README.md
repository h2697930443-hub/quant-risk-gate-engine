# Multi-Market Quantitative Risk-Gate & Statistical Falsification Engine

[English](README.md) | [简体中文](README.zh-CN.md)

> **Privacy & Compliance Notice**: All brokerage credentials, paper/live account identifiers, and `.env` secrets have been redacted. This repository contains the sanitized production risk-gate harness (`src/us_risk.py`, `src/market_regime.py`, `src/etf_state.py`, `src/limits.py`) and the 30-case automated risk-gate unit test suite (`tests/test_gates.py`).

## 1. Engineering Philosophy: Safety First, Falsify Before Deploying

Most retail trading scripts fail not because of signal generation, but because of **missing pre-trade risk gates**, **timezone/rounding bugs**, and **uncorrected multiple-hypothesis overfitting**. This system enforces hard, non-bypassable execution barriers before any order reaches a broker API.

```mermaid
flowchart LR
    S["Strategy Signal"] --> R["Regime Filter (SPY ≥ MA20)"]
    R --> G1["Gate 1: Limit Order Only (No Market Orders)"]
    G1 --> G2["Gate 2: Position Cap & Stop-Distance Sizing"]
    G2 --> G3["Gate 3: Daily Loss Circuit Breaker (-2%)"]
    G3 --> G4["Gate 4: Max Positions & NY Timezone Daily Cap"]
    G4 --> B["Broker Execution (Alpaca Paper / Dual-Leg Ledger)"]
```

---

## 2. Core Modules & Step-by-Step Logic

### 2.1 US Equities Pre-Trade Risk Gate (`src/us_risk.py` & `tests/test_gates.py`)
- **30/30 Risk-Gate Unit Tests Passing** (`tests/test_gates.py`) + **15/15 Alpaca Paper Integration Tests Passing**.
- **Hard Non-Bypassable Lines**:
  1. **Zero Market Orders (`ALLOW_MARKET_ORDER=false`)**: Every order must specify an explicit limit price.
  2. **Daily Drawdown Circuit Breaker (`MAX_DAILY_LOSS_PCT=2%`)**: Automatically halts new entries for the rest of the New York trading session once realized/unrealized daily loss crosses `-2%`.
  3. **Stop-Distance Position Sizing (`size_by_stop()`)**: Dynamically caps share quantity so single-trade stop-out risk never exceeds `MAX_RISK_PER_TRADE_PCT` and single-ticker exposure stays within `MAX_POSITION_PCT`.
  4. **New York Session Cutoff (`ZoneInfo("America/New_York")`)**: Daily trade counters and ORB entry cutoff (`10:30 ET`) use authoritative `America/New_York` time rather than host machine local time (preventing UTC+8 midnight drift).
  5. **Market Regime Filter (`src/market_regime.py`)**: Disables long entries whenever `SPY < MA20`.

### 2.2 A-Share Dual-Leg Momentum & 7 Hard Risk Gates (`src/etf_state.py`)
- **Leg A**: Cross-asset ETF weekly momentum rotation (`5%` stop-loss, Friday `14:45` rebalance).
- **Leg B**: Semiconductor ETF swing leg (`3%` stop-loss, no premature profit cap, `MA20 ± 1.5%` no-chase zone).
- **7 Hard Gates**: Volatility percentile filter, MA20 proximity block, chip-peak resistance block, per-trade stop-loss, 5-consecutive-loss circuit breaker, `-10%` monthly drawdown halt, and `+8%` monthly profit position halving (tech sector exposure capped at `≤ 50%`).

### 2.3 Exact Limit-Up / Limit-Down Price Math (`src/limits.py`)
- Python's built-in `round()` uses banker's rounding (round-half-to-even), which produces off-by-1-cent limit-up/down prices on A-share boards (`±10%`, `±20%`, `±5% ST`). `src/limits.py` implements exact decimal half-up tick arithmetic used across all backtest and live-watch pipelines.

### 2.4 Statistical Falsification Discipline (Bonferroni & Walk-Forward)
- Tested **51 short-term entry hypotheses** with Bonferroni multiple-testing correction — **all 51 were falsified** and discarded rather than curve-fit.
- Tested **6-segment walk-forward crypto strategies** (`t = 0.01 ~ 0.56`, far below the `t > 1.96` threshold) — falsified in 10 minutes before committing live capital.

---

## 3. Repository Structure

```text
quant-risk-gate-engine/
├── README.md                 # English documentation
├── README.zh-CN.md           # Chinese documentation
├── src/
│   ├── us_risk.py            # Pre-trade risk gates, NY timezone cutoff & stop-based sizing
│   ├── market_regime.py      # SPY MA20 market regime filter
│   ├── etf_state.py          # Dual-leg ETF state persistence & atomic ledger updates
│   └── limits.py             # Exact half-up limit-up / limit-down tick arithmetic
└── tests/
    └── test_gates.py         # 30 automated risk-gate unit tests (30/30 passing)
```
